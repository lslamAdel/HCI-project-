"""End-to-end verification tests for YOLO26 pen, pencil, and eraser integration in Skribble."""
from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app as skribble_app
from services.tool_detector import ToolStabilizer, detector


def test_stabilizer_debounce() -> None:
    stab = ToolStabilizer(window=3, min_hits=2, switch_conf=0.42)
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


def test_model_and_flask_endpoints() -> None:
    status = detector.status()
    assert status["ready"] is True, f"Detector not ready: {status}"
    assert set(status["classes"]) == {"pen", "pencil", "eraser"}, f"Unexpected classes: {status['classes']}"

    skribble_app.app.config["TESTING"] = True
    client = skribble_app.app.test_client()

    r_status = client.get("/api/yolo/status")
    assert r_status.status_code == 200
    body = r_status.get_json()
    assert body["ready"] is True
    assert set(body["classes"]) == {"pen", "pencil", "eraser"}


def test_detects_each_class_on_validation_images() -> None:
    """Real inference on validation images covering pen (0), pencil (1), eraser (2)."""
    skribble_app.app.config["TESTING"] = True
    client = skribble_app.app.test_client()
    val_img_dir = ROOT / "datasets" / "stationery" / "images" / "val"
    val_lbl_dir = ROOT / "datasets" / "stationery" / "labels" / "val"
    detected_classes: set[str] = set()

    if not val_img_dir.exists():
        pytest.skip("datasets/stationery is missing; run `python scripts/build_dataset.py` first")

    for cls_id, expected_name in [(0, "pen"), (1, "pencil"), (2, "eraser")]:
        candidates = []
        for lbl_file in sorted(val_lbl_dir.glob("*.txt")):
            lines = [ln for ln in lbl_file.read_text().splitlines() if ln.strip()]
            if lines and all(int(ln.split()[0]) == cls_id for ln in lines):
                img_file = val_img_dir / f"{lbl_file.stem}.jpg"
                if img_file.exists():
                    candidates.append(img_file)
        for img_file in candidates[:12]:
            raw = img_file.read_bytes()
            resp = client.post(
                "/api/yolo/detect",
                data={"image": (io.BytesIO(raw), img_file.name), "annotate": "true"},
                content_type="multipart/form-data",
            )
            assert resp.status_code == 200
            res = resp.get_json()
            assert res["ok"] is True
            if any(d["label"] == expected_name for d in res["detections"]):
                detected_classes.add(expected_name)
                assert res["annotated_image"].startswith("data:image/jpeg;base64,")
                break

    assert detected_classes == {"pen", "pencil", "eraser"}, (
        f"Expected validation hits for all 3 classes, got: {detected_classes}"
    )


def test_draw_page_renders_yolo_ui() -> None:
    skribble_app.app.config["TESTING"] = True
    client = skribble_app.app.test_client()
    for difficulty in ("casual", "professional"):
        with client.session_transaction() as sess:
            sess["username"] = "Player1"
            sess["game"] = {
                "id": "testgame123",
                "player1": "Player1",
                "player2": "Guest",
                "difficulty": difficulty,
                "seconds": 60,
                "rounds": 4,
                "round": 1,
                "word": "Rocket",
                "scores": {"Player1": 0, "Guest": 0},
            }
        resp = client.get("/game/draw")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert "YOLO26 Tool Cam" in html
        assert 'data-tool="pencil"' in html
        assert 'data-tool="pen"' in html
        assert 'data-tool="eraser"' in html
        assert 'id="cam-video"' in html
        assert 'id="cam-boxes"' in html


if __name__ == "__main__":
    test_stabilizer_debounce()
    print("[PASS] test_stabilizer_debounce")
    test_draw_page_renders_yolo_ui()
    print("[PASS] test_draw_page_renders_yolo_ui")
    test_model_and_flask_endpoints()
    print("[PASS] test_model_and_flask_endpoints")
    try:
        test_detects_each_class_on_validation_images()
        print("[PASS] test_detects_each_class_on_validation_images")
        print("All YOLO26 integration tests passed!")
    except pytest.skip.Exception as exc:
        print(f"[SKIP] test_detects_each_class_on_validation_images: {exc}")
