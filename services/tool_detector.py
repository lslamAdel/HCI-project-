"""YOLO26 pen, pencil, and eraser detection service for Skribble.

Uses a closed-set fine-tuned Ultralytics YOLO26 model (`models/stationery_yolo26.pt`)
trained on `pen`, `pencil`, and `eraser` bounding boxes (no zero-shot).
"""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"
OPENVINO_CACHE = MODELS_DIR / ".openvino"

# Live frames use a low threshold because ToolStabilizer combines several frames before switching.
LIVE_CONF = 0.2

# Each live frame is checked several ways and the scores are averaged: (colour-corrected?, image size).
# Colour correction handles yellowish or bluish light, and the larger size helps with far-away objects.
LIVE_VIEWS = ((False, 512), (True, 512), (True, 640))
FAST_VIEWS = ((True, 512),)       # used instead when a laptop can't keep up
SLOW_FRAME_MS = 130.0

# Canonical class -> Skribble drawing tool mapping
CLASS_TO_TOOL = {
    "pen": "pen",
    "pencil": "pencil",
    "eraser": "eraser",
}

# BGR colors for OpenCV annotation overlays
CLASS_COLORS_BGR = {
    "pen": (214, 96, 132),      # grape/ink
    "pencil": (95, 180, 240),   # warm amber
    "eraser": (130, 115, 235),  # coral/pink
}


def resolve_weights_path() -> Path:
    env_path = os.environ.get("YOLO26_WEIGHTS")
    if env_path:
        p = Path(env_path)
        if p.exists():
            return p
    for name in ("stationery_yolo26.pt", "stationery_yolo26s.pt", "stationery_yolo26n.pt"):
        candidate = MODELS_DIR / name
        if candidate.exists():
            return candidate
    return MODELS_DIR / "stationery_yolo26.pt"


def correct_colors(frame_bgr: np.ndarray) -> np.ndarray:
    """Shift the light parts of the picture (walls, paper) to the white they had in our training clips."""
    pixels = frame_bgr[::4, ::4].reshape(-1, 3).astype(np.float32)
    light = np.maximum(np.percentile(pixels, 90, axis=0), 1.0)
    gains = np.clip(np.array([1.03, 0.97, 1.0]) * light.mean() / light, 0.75, 1.35)
    return cv2.convertScaleAbs(cv2.multiply(frame_bgr.astype(np.float32), (*gains.tolist(), 0.0)))


class ToolStabilizer:
    """Combines evidence from several webcam frames into one steady tool choice.

    Each frame adds its confidence to the class it saw, and older evidence fades. A moving, blurry
    pen that is only half-recognised in each frame still wins, while a one-frame mistake does not.
    """

    def __init__(self, decay: float = 0.8, switch_score: float = 1.0, lead: float = 1.4, cap: float = 2.0) -> None:
        self.decay = decay                # how much evidence survives each frame
        self.switch_score = switch_score  # evidence needed to switch (more than one frame can give)
        self.lead = lead                  # the winner must beat the runner-up by this factor
        self.cap = cap                    # keeps old evidence from delaying a real tool change
        self.scores: dict[str, float] = {}
        self.active_tool: str | None = None

    def leading_tool(self) -> str | None:
        return max(self.scores, key=self.scores.get) if self.scores else None

    def update(self, detections: list[dict[str, Any]], require_streak: bool = True) -> str | None:
        best: dict[str, float] = {}
        for d in detections:
            if d["tool"] in CLASS_TO_TOOL.values():
                best[d["tool"]] = max(best.get(d["tool"], 0.0), d["confidence"])

        if not require_streak:
            if best:
                self.active_tool = max(best, key=best.get)
                self.scores = {self.active_tool: self.switch_score}
            return self.active_tool

        faded = {t: s * self.decay for t, s in self.scores.items() if s * self.decay > 0.05}
        self.scores = {t: min(self.cap, faded.get(t, 0.0) + best.get(t, 0.0)) for t in faded.keys() | best.keys()}

        ranked = sorted(self.scores.items(), key=lambda kv: kv[1], reverse=True)
        if best and ranked:
            tool, score = ranked[0]
            runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
            if tool in best and score >= self.switch_score and score >= self.lead * runner_up:
                self.active_tool = tool
        return self.active_tool


def load_fast_model(weights: Path, imgsz: int, allow_openvino: bool = True):
    """Load weights through OpenVINO (about 3x faster on CPU), or plain PyTorch if that isn't possible.

    The game's model ships already converted. Others are converted once and cached in models/.openvino.
    """
    from ultralytics import YOLO

    if allow_openvino and os.environ.get("YOLO26_BACKEND", "openvino") == "openvino":
        try:
            import openvino  # noqa: F401

            digest = hashlib.sha256(weights.read_bytes()).hexdigest()
            shipped = weights.with_name(f"{weights.stem}_openvino_model")
            marker = shipped / "source.sha256"
            if marker.exists() and marker.read_text().strip() == digest:
                return YOLO(str(shipped), task="detect")

            key = f"{digest[:12]}_{imgsz}"
            converted = OPENVINO_CACHE / f"{key}_openvino_model"
            if not (converted / "metadata.yaml").exists():
                OPENVINO_CACHE.mkdir(parents=True, exist_ok=True)
                source = OPENVINO_CACHE / f"{key}.pt"
                shutil.copyfile(weights, source)
                try:
                    YOLO(str(source)).export(format="openvino", imgsz=imgsz, dynamic=True, verbose=False)
                finally:
                    source.unlink(missing_ok=True)
            return YOLO(str(converted), task="detect")
        except Exception as exc:
            print(f"[YOLO26] OpenVINO unavailable, using PyTorch instead: {exc}")
    return YOLO(str(weights))


class StationeryDetector:
    """Thread-safe YOLO26 detector for pens, pencils, and erasers."""

    def __init__(self, conf_threshold: float = 0.35, imgsz: int = 416) -> None:
        self.conf_threshold = conf_threshold
        self.imgsz = imgsz
        self._lock = threading.Lock()
        self._model = None
        self._weights_path: Path | None = None
        self._weights_mtime: float = 0.0
        self._load_error: str | None = None
        self._warmup_started = False
        self._openvino_ok = True
        self._live_times: deque[float] = deque(maxlen=15)
        self._use_fast_views = False
        self._stabilizers: dict[str, ToolStabilizer] = {}

        # Optional backend OpenCV webcam state
        self._cam_thread: threading.Thread | None = None
        self._cam_running = False
        self._latest_jpeg: bytes | None = None
        self._latest_result: dict[str, Any] = {"ok": False, "detections": [], "active_tool": None}

    def _ensure_model(self) -> bool:
        weights = resolve_weights_path()
        if not weights.exists():
            self._load_error = f"Trained YOLO26 weights not found at {weights}. Run `python scripts/train_yolo26.py`."
            self._model = None
            return False

        mtime = weights.stat().st_mtime
        if self._model is not None and self._weights_path == weights and self._weights_mtime == mtime:
            return True

        try:
            self._model = load_fast_model(weights, self.imgsz, self._openvino_ok)
            self._weights_path = weights
            self._weights_mtime = mtime
            self._load_error = None
            return True
        except Exception as exc:
            self._load_error = f"Failed to load YOLO26 model: {exc}"
            self._model = None
            return False

    def warm_up(self) -> None:
        """Load the model in the background before the drawing round needs it."""
        if self._warmup_started:
            return
        self._warmup_started = True

        def _load() -> None:
            blank = np.zeros((312, 416, 3), np.uint8)
            self.detect_frame(blank, session_key="warm_up", single_shot=True)
            for _ in range(3):
                self.detect_frame(blank, session_key="warm_up")
            self._live_times.clear()   # the first runs are always slower

        threading.Thread(target=_load, daemon=True).start()

    def status(self) -> dict[str, Any]:
        with self._lock:
            ready = self._ensure_model()
            names = dict(self._model.names) if (ready and self._model is not None) else {}
            return {
                "ready": ready,
                "model": self._weights_path.name if self._weights_path else None,
                "classes": list(names.values()),
                "error": self._load_error,
                "opencv_stream_active": self._cam_running,
                "latest": self._latest_result if self._cam_running else None,
            }

    def _get_stabilizer(self, session_key: str) -> ToolStabilizer:
        if len(self._stabilizers) > 128:
            self._stabilizers.clear()
        if session_key not in self._stabilizers:
            self._stabilizers[session_key] = ToolStabilizer()
        return self._stabilizers[session_key]

    def _boxes(self, frame_bgr: np.ndarray, imgsz: int, conf: float) -> list[tuple[str, float, list[float]]]:
        """One model run: (class name, confidence, [x1, y1, x2, y2] in pixels) for each box."""
        res = self._model.predict(source=frame_bgr, conf=conf, imgsz=imgsz, verbose=False)[0]
        if res.boxes is None:
            return []
        rows = zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist(), res.boxes.cls.int().tolist())
        return [(str(res.names.get(c, c)).lower().strip(), float(score), xyxy) for xyxy, score, c in rows]

    def _live_boxes(self, frame_bgr: np.ndarray, conf: float) -> list[tuple[str, float, list[float]]]:
        """Best box per class, with its confidence averaged over several views of the same frame."""
        started = time.perf_counter()
        views = FAST_VIEWS if self._use_fast_views else LIVE_VIEWS
        corrected = correct_colors(frame_bgr)
        total: dict[str, float] = {}
        best: dict[str, tuple[float, list[float]]] = {}
        for use_corrected, size in views:
            seen: dict[str, tuple[float, list[float]]] = {}
            for name, score, xyxy in self._boxes(corrected if use_corrected else frame_bgr, size, conf / 2):
                if score > seen.get(name, (0.0, []))[0]:
                    seen[name] = (score, xyxy)
            for name, (score, xyxy) in seen.items():
                total[name] = total.get(name, 0.0) + score
                if score > best.get(name, (0.0, []))[0]:
                    best[name] = (score, xyxy)
        if views is LIVE_VIEWS:       # a laptop that is slow for 15 frames stays on the fast setting
            self._live_times.append((time.perf_counter() - started) * 1000.0)
            if len(self._live_times) == 15 and float(np.median(self._live_times)) > SLOW_FRAME_MS:
                self._use_fast_views = True
                print("[YOLO26] This computer is slow at detection: switching to one check per frame.")
        return [(n, t / len(views), best[n][1]) for n, t in total.items() if t / len(views) >= conf]

    def detect_frame(
        self,
        frame_bgr: np.ndarray,
        session_key: str = "default",
        single_shot: bool = False,
        conf: float | None = None,
    ) -> dict[str, Any]:
        """Run YOLO26 detection on a BGR image and return normalized boxes + stabilized tool."""
        t0 = time.perf_counter()
        h, w = frame_bgr.shape[:2]
        default_conf = self.conf_threshold if single_shot else min(LIVE_CONF, self.conf_threshold)
        use_conf = conf if conf is not None else default_conf

        def failed(message: str) -> dict[str, Any]:
            return {
                "ok": False,
                "error": message,
                "detections": [],
                "top_detection": None,
                "active_tool": None,
                "inference_ms": 0.0,
            }

        # Don't let live frames pile up behind a busy or loading model; the page just sends a newer one.
        if not self._lock.acquire(timeout=1.0 if not single_shot else 60.0):
            return failed("Detector is starting…")
        try:
            if not self._ensure_model() or self._model is None:
                return failed(self._load_error or "Model unavailable")
            try:
                if single_shot:
                    found = self._boxes(frame_bgr, self.imgsz, use_conf)
                else:
                    found = self._live_boxes(frame_bgr, use_conf)
            except Exception as exc:
                print(f"[YOLO26] Detection failed, reloading the model with PyTorch: {exc}")
                self._openvino_ok = False
                self._model = None
                return failed("Restarting the detector…")
        finally:
            self._lock.release()

        detections: list[dict[str, Any]] = []
        for raw_label, score, (x1, y1, x2, y2) in found:
            tool = CLASS_TO_TOOL.get(raw_label)
            if not tool:
                continue
            detections.append(
                {
                    "label": raw_label,
                    "tool": tool,
                    "confidence": round(score, 4),
                    "box": [
                        round(max(0.0, min(1.0, x1 / w)), 4),
                        round(max(0.0, min(1.0, y1 / h)), 4),
                        round(max(0.0, min(1.0, x2 / w)), 4),
                        round(max(0.0, min(1.0, y2 / h)), 4),
                    ],
                }
            )

        detections.sort(key=lambda d: d["confidence"], reverse=True)
        stabilizer = self._get_stabilizer(session_key)
        active_tool = stabilizer.update(detections, require_streak=not single_shot)

        # Live view: one steady box, labelled with the class that leads over recent frames
        if not single_shot and detections:
            leader = stabilizer.leading_tool()
            box_src = next((d for d in detections if d["tool"] == leader), detections[0])
            detections = [{**box_src, "label": leader or box_src["label"], "tool": leader or box_src["tool"]}]
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        return {
            "ok": True,
            "model": self._weights_path.name if self._weights_path else "yolo26",
            "detections": detections,
            "top_detection": detections[0] if detections else None,
            "active_tool": active_tool,
            "inference_ms": elapsed_ms,
        }

    def annotate_frame(self, frame_bgr: np.ndarray, detections: list[dict[str, Any]]) -> np.ndarray:
        """Draw forward-readable bounding boxes and confidence badges on a BGR frame."""
        out = frame_bgr.copy()
        h, w = out.shape[:2]
        for det in detections:
            x1 = int(det["box"][0] * w)
            y1 = int(det["box"][1] * h)
            x2 = int(det["box"][2] * w)
            y2 = int(det["box"][3] * h)
            label = det["label"]
            color = CLASS_COLORS_BGR.get(label, (140, 100, 210))
            cv2.rectangle(out, (x1, y1), (x2, y2), color, 2)

            caption = f"{label.capitalize()} {int(round(det['confidence'] * 100))}%"
            (tw, th), _ = cv2.getTextSize(caption, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
            ty = max(y1 - 6, th + 10)
            cv2.rectangle(out, (x1, ty - th - 8), (x1 + tw + 12, ty + 4), color, -1)
            cv2.putText(
                out,
                caption,
                (x1 + 6, ty - 2),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )
        return out

    @staticmethod
    def decode_image_bytes(raw: bytes) -> np.ndarray | None:
        arr = np.frombuffer(raw, dtype=np.uint8)
        if arr.size == 0:
            return None
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)

    @classmethod
    def decode_data_url(cls, data_url: str) -> np.ndarray | None:
        if "," in data_url:
            data_url = data_url.split(",", 1)[1]
        try:
            raw = base64.b64decode(data_url)
        except Exception:
            return None
        return cls.decode_image_bytes(raw)

    # ---- Optional local OpenCV webcam background streamer --------------------
    def start_opencv_camera(self, camera_index: int = 0) -> bool:
        if self._cam_running:
            return True
        cap = cv2.VideoCapture(camera_index)
        if not cap.isOpened():
            cap.release()
            return False

        self._cam_running = True

        def _loop() -> None:
            try:
                while self._cam_running:
                    ok, frame = cap.read()
                    if not ok:
                        time.sleep(0.05)
                        continue
                    # Mirror before annotating so text labels render left-to-right
                    frame = cv2.flip(frame, 1)
                    result = self.detect_frame(frame, session_key="opencv_local")
                    annotated = self.annotate_frame(frame, result["detections"])
                    ok_jpg, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 82])
                    if ok_jpg:
                        self._latest_jpeg = buf.tobytes()
                    self._latest_result = result
                    time.sleep(0.04)
            finally:
                cap.release()
                self._cam_running = False

        self._cam_thread = threading.Thread(target=_loop, daemon=True)
        self._cam_thread.start()
        return True

    def stop_opencv_camera(self) -> None:
        self._cam_running = False

    def mjpeg_generator(self, camera_index: int = 0):
        if not self.start_opencv_camera(camera_index=camera_index):
            return
        try:
            while self._cam_running:
                if self._latest_jpeg:
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n" + self._latest_jpeg + b"\r\n"
                    )
                time.sleep(0.06)
        finally:
            self.stop_opencv_camera()   # the viewer left: release the webcam for the browser


detector = StationeryDetector()
