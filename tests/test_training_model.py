"""Checks for the trainable YOLO26 weights (needs requirements-training.txt, skipped without it)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("ultralytics")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cv2

from services.tool_detector import StationeryDetector, ToolStabilizer, detector


def test_stabilizer_debounce() -> None:
    stab = ToolStabilizer()
    # 1st frame alone should not switch yet when require_streak=True
    assert stab.update([{"label": "pen", "tool": "pen", "confidence": 0.88}], require_streak=True) is None
    # 2nd consecutive frame locks in "pen"
    assert stab.update([{"label": "pen", "tool": "pen", "confidence": 0.84}], require_streak=True) == "pen"
    # Empty frame keeps last active tool ("pen")
    assert stab.update([], require_streak=True) == "pen"
    # Single noisy 1-frame blip of "eraser" does not override "pen"
    assert stab.update([{"label": "eraser", "tool": "eraser", "confidence": 0.75}], require_streak=True) == "pen"
    # Second frame of "eraser" switches cleanly to "eraser"
    assert stab.update([{"label": "eraser", "tool": "eraser", "confidence": 0.81}], require_streak=True) == "eraser"


def test_stabilizer_combines_weak_frames() -> None:
    def seen(tool: str, conf: float) -> list[dict]:
        return [{"label": tool, "tool": tool, "confidence": conf}]

    # Blurry pencil: never confident, sometimes missed, once mistaken for a pen
    stab = ToolStabilizer()
    for frame in (seen("pencil", 0.4), [], seen("pencil", 0.38), seen("pen", 0.35), seen("pencil", 0.45), seen("pencil", 0.4)):
        stab.update(frame)
    assert stab.active_tool == "pencil"

    # A few faint background blips never pick a tool
    stab = ToolStabilizer()
    for frame in (seen("pen", 0.25), [], [], seen("pencil", 0.3), [], seen("pen", 0.25)):
        stab.update(frame)
    assert stab.active_tool is None


def test_game_weights_load() -> None:
    status = detector.status()
    assert status["ready"] is True, f"Detector not ready: {status}"
    assert set(status["classes"]) == {"pen", "pencil", "eraser"}


def test_general_model_detects_each_class(monkeypatch) -> None:
    """At least 60% of close-up validation photos of each class are detected.

    LVIS images are left out: they show tiny, distant objects, while players hold tools up to the camera.
    """
    monkeypatch.setenv("YOLO26_WEIGHTS", str(ROOT / "models" / "stationery_yolo26_general.pt"))
    general = StationeryDetector()
    images = ROOT / "datasets" / "stationery" / "images" / "val"
    labels = ROOT / "datasets" / "stationery" / "labels" / "val"
    if not images.exists():
        pytest.skip("datasets/stationery is missing; run `python scripts/build_dataset.py` first")

    for cls_id, name in enumerate(("pen", "pencil", "eraser")):
        photos = []
        for label in sorted(labels.glob("*.txt")):
            classes = {int(line.split()[0]) for line in label.read_text().splitlines() if line.strip()}
            if classes == {cls_id} and not label.stem.startswith("lvis_"):
                photos.append(images / f"{label.stem}.jpg")
        assert photos, f"No close-up validation images of a {name}"
        hits = sum(
            any(d["label"] == name for d in general.detect_frame(cv2.imread(str(p)), single_shot=True)["detections"])
            for p in photos
        )
        assert hits / len(photos) >= 0.6, f"{name}: only {hits} of {len(photos)} detected"
