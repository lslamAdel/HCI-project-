"""YOLO26 pen, pencil, and eraser detection service for Skribble.

Uses a closed-set fine-tuned Ultralytics YOLO26 model (`models/stationery_yolo26.pt`)
trained on `pen`, `pencil`, and `eraser` bounding boxes (no zero-shot).
"""
from __future__ import annotations

import base64
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"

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


class ToolStabilizer:
    """Temporal debounce so 1-frame noise does not flicker the active drawing tool."""

    def __init__(self, window: int = 3, min_hits: int = 2, switch_conf: float = 0.42) -> None:
        self.window = window
        self.min_hits = min_hits
        self.switch_conf = switch_conf
        self._history: deque[str | None] = deque(maxlen=window)
        self.active_tool: str | None = None

    def update(self, detections: list[dict[str, Any]], require_streak: bool = True) -> str | None:
        strong = [d for d in detections if d["confidence"] >= self.switch_conf and d["tool"] in CLASS_TO_TOOL.values()]
        if not strong:
            self._history.append(None)
            return self.active_tool

        top_tool = max(strong, key=lambda d: d["confidence"])["tool"]
        if not require_streak:
            self._history.clear()
            self._history.append(top_tool)
            self.active_tool = top_tool
            return self.active_tool

        self._history.append(top_tool)
        hits = sum(1 for item in self._history if item == top_tool)
        if hits >= self.min_hits:
            self.active_tool = top_tool
        return self.active_tool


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
            from ultralytics import YOLO

            self._model = YOLO(str(weights))
            self._weights_path = weights
            self._weights_mtime = mtime
            self._load_error = None
            return True
        except Exception as exc:
            self._load_error = f"Failed to load YOLO26 model: {exc}"
            self._model = None
            return False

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
        use_conf = conf if conf is not None else self.conf_threshold

        with self._lock:
            if not self._ensure_model() or self._model is None:
                return {
                    "ok": False,
                    "error": self._load_error or "Model unavailable",
                    "detections": [],
                    "top_detection": None,
                    "active_tool": None,
                    "inference_ms": 0.0,
                }

            results = self._model.predict(
                source=frame_bgr,
                conf=use_conf,
                imgsz=self.imgsz,
                verbose=False,
            )

        res = results[0]
        names = res.names
        detections: list[dict[str, Any]] = []

        if res.boxes is not None and len(res.boxes) > 0:
            xyxy_list = res.boxes.xyxy.cpu().numpy().tolist()
            conf_list = res.boxes.conf.cpu().numpy().tolist()
            cls_list = res.boxes.cls.int().cpu().numpy().tolist()

            for xyxy, score, cls_idx in zip(xyxy_list, conf_list, cls_list):
                raw_label = str(names.get(cls_idx, cls_idx)).lower().strip()
                tool = CLASS_TO_TOOL.get(raw_label)
                if not tool:
                    continue
                x1, y1, x2, y2 = xyxy
                detections.append(
                    {
                        "label": raw_label,
                        "tool": tool,
                        "confidence": round(float(score), 4),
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
        while self._cam_running:
            if self._latest_jpeg:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n" + self._latest_jpeg + b"\r\n"
                )
            time.sleep(0.06)


detector = StationeryDetector()
