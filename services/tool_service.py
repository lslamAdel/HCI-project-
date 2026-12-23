"""Pen / pencil / eraser detection (YOLO26) for the drawing screen.

How it fits in (same pattern as gaze_service):
  * The webcam is opened ONCE, by gesture_service (hand tracking).
  * Every frame it reads is handed to tool_service.submit(frame).
  * Detection runs in its OWN thread on the newest frame only, and only while a
    drawing page is asking for it, so other screens don't pay for it.
  * tool_service.snapshot() is added to /api/gestures/state as "tool".

The model runs directly on OpenVINO. PyTorch and Ultralytics are not needed.
It was trained on webcam clips of our own objects:
  pen = blue-capped pen, pencil = blue mechanical pencil,
  eraser = dark-capped pen (it stands in for an eraser).
"""
import logging
import threading
import time
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

try:
    import openvino as ov
    IMPORT_ERROR = None
except Exception as exc:  # library not installed: the rest of the game still works
    ov = None
    IMPORT_ERROR = f"Tool detection needs OpenVINO: pip install openvino ({exc})"

MODEL_FILE = Path(__file__).resolve().parent.parent / "models" / "tool_detector" / "stationery_yolo26.xml"
CLASSES = ("pen", "pencil", "eraser")
IMAGE_SIZE = 416        # the longest side the model sees
MIN_CONFIDENCE = 0.2    # low, because ToolStabilizer combines several frames
MAX_FPS = 10
WANTED_SECONDS = 2.0    # keep running this long after a drawing page last asked
RESULT_TIMEOUT = 1.0    # older results are not shown
HOLDING_SCORE = 0.6     # evidence that a tool is in the hand, even if one frame misses it


class YoloDetector:
    """Runs the converted YOLO26 model on one BGR frame."""

    def __init__(self, model_file=MODEL_FILE):
        self._model = ov.Core().compile_model(str(model_file), "CPU", {"PERFORMANCE_HINT": "LATENCY"})

    def __call__(self, frame):
        """Best box per class: {name: (confidence, [x1, y1, x2, y2])}, boxes as 0-1 fractions."""
        h, w = frame.shape[:2]
        scale = IMAGE_SIZE / max(h, w)
        new_w, new_h = round(w * scale), round(h * scale)
        pad_w, pad_h = -new_w % 32, -new_h % 32          # the model needs multiples of 32
        left, top = pad_w // 2, pad_h // 2
        image = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        image = cv2.copyMakeBorder(image, top, pad_h - top, left, pad_w - left,
                                   cv2.BORDER_CONSTANT, value=(114, 114, 114))
        blob = image[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0

        rows = self._model(blob)[0][0]                   # 4 box values + 1 score per class
        found = {}
        for i, name in enumerate(CLASSES):
            # One tool is held up at a time, so the best box per class is all we need
            best = int(rows[4 + i].argmax())
            confidence = float(rows[4 + i, best])
            if confidence < MIN_CONFIDENCE or int(rows[4:, best].argmax()) != i:
                continue
            cx, cy, bw, bh = (float(v) for v in rows[:4, best])
            box = [(cx - bw / 2 - left) / new_w, (cy - bh / 2 - top) / new_h,
                   (cx + bw / 2 - left) / new_w, (cy + bh / 2 - top) / new_h]
            found[name] = (confidence, [round(min(1.0, max(0.0, v)), 4) for v in box])
        return found


class ToolStabilizer:
    """Combines several frames, so one blurry or wrong frame doesn't change the tool.

    Each frame adds its confidence to the class it saw, and older evidence fades.
    """

    DECAY = 0.8          # how much evidence survives each frame
    SWITCH_SCORE = 1.0   # evidence needed to switch (more than one frame can give)
    LEAD = 1.4           # the winner must beat the runner-up by this factor
    CAP = 2.0            # keeps old evidence from delaying a real change

    def __init__(self):
        self.scores = {}
        self.active = None

    def update(self, confidences):
        faded = {t: s * self.DECAY for t, s in self.scores.items() if s * self.DECAY > 0.05}
        self.scores = {
            t: min(self.CAP, faded.get(t, 0.0) + confidences.get(t, 0.0))
            for t in faded.keys() | confidences.keys()
        }
        if not confidences:
            return self.active
        ranked = sorted(self.scores.items(), key=lambda item: item[1], reverse=True)
        tool, score = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
        if tool in confidences and score >= self.SWITCH_SCORE and score >= self.LEAD * runner_up:
            self.active = tool
        return self.active


class ToolService:
    def __init__(self, detector_factory=None):
        # detector_factory lets tests use a fake detector instead of the model
        self._factory = detector_factory or (YoloDetector if ov is not None else None)
        self._lock = threading.Lock()
        self._frame = None
        self._thread = None
        self._wanted_until = 0.0
        self._state = {
            "available": self._factory is not None,
            "error": None if self._factory is not None else IMPORT_ERROR,
            "active": None,       # the steady choice: pen | pencil | eraser
            "seen": None,         # what is in view right now
            "holding": False,     # a tool is in the hand, so its grip is not a hand gesture
            "confidence": None,
            "box": None,          # [x1, y1, x2, y2] as 0-1 fractions of the camera picture
            "updated": 0.0,
        }

    def want(self):
        """A drawing page is open and asking for tools."""
        with self._lock:
            self._wanted_until = time.monotonic() + WANTED_SECONDS

    # ---- called by gesture_service for every camera frame ----
    def submit(self, frame):
        with self._lock:
            if not self._state["available"] or time.monotonic() > self._wanted_until:
                self._frame = None
                return
            self._frame = frame.copy()       # only the newest frame is kept
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="tool-detector", daemon=True)
                self._thread.start()

    # ---- background thread ----
    def _loop(self):
        try:
            detector = self._factory()
        except Exception as exc:
            logger.exception("Could not start tool detection")
            with self._lock:
                self._state.update(available=False, error=f"Tool detection failed to start: {exc}")
            return

        stabilizer = ToolStabilizer()
        last = 0.0
        while True:
            with self._lock:
                frame, self._frame = self._frame, None
            if frame is None:
                time.sleep(0.01)
                continue

            started = time.monotonic()
            if started - last > WANTED_SECONDS:
                stabilizer = ToolStabilizer()   # a new drawing turn starts fresh
            last = started
            try:
                found = detector(frame)
            except Exception as exc:
                logger.warning("Tool frame failed: %s", exc)
                found = {}

            active = stabilizer.update({name: conf for name, (conf, _) in found.items()})
            seen = max(found, key=lambda name: stabilizer.scores.get(name, 0.0)) if found else None
            with self._lock:
                self._state.update(
                    active=active,
                    seen=seen,
                    holding=max(stabilizer.scores.values(), default=0.0) >= HOLDING_SCORE,
                    confidence=round(found[seen][0], 3) if seen else None,
                    box=found[seen][1] if seen else None,
                    updated=time.monotonic(),
                )

            spare = 1.0 / MAX_FPS - (time.monotonic() - started)   # don't burn the CPU
            if spare > 0:
                time.sleep(spare)

    # ---- read by /api/gestures/state ----
    def snapshot(self):
        with self._lock:
            state = dict(self._state)
        if time.monotonic() - state.pop("updated") > RESULT_TIMEOUT:
            state.update(active=None, seen=None, holding=False, confidence=None, box=None)
        return state


tool_service = ToolService()
