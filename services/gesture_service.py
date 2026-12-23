import logging
import threading
import time
from collections import Counter, deque
from pathlib import Path

import cv2
import mediapipe as mp

from services.gesture_classifier import GestureClassifier
from services.gaze_service import gaze_service
from services.face_service import face_service
from services.tool_service import tool_service


logger = logging.getLogger(__name__)
DATASET_PATH = Path(__file__).resolve().parent.parent / "gesture_dataset.json"
CLIENT_TIMEOUT_SECONDS = 5
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
PREDICTION_INTERVAL_FRAMES = 3
SMOOTHING_WINDOW = 5
MIN_AGREEMENT = 3


class GestureService:
    def __init__(self, dataset_path=DATASET_PATH, camera_index=0):
        self._dataset_path = Path(dataset_path)
        self._camera_index = camera_index
        self._lock = threading.Condition()
        self._lifecycle_lock = threading.Lock()
        self._classifier = None
        self._thread = None
        self._stop_event = None
        self._frame = None
        self._video_clients = 0
        self._last_client_at = 0.0
        self._state = {
            "running": False,
            "hand_detected": False,
            "gesture": None,
            "x": None,
            "y": None,
            "score": None,
            "error": None,
            "sequence": 0,
        }

    def start(self):
        with self._lifecycle_lock:
            if self._classifier is None:
                self._classifier = GestureClassifier(self._dataset_path)

            thread = self._thread
            if thread and thread.is_alive():
                if not self._stop_event.is_set():
                    return self.snapshot()
                thread.join(timeout=2)
                if thread.is_alive():
                    raise RuntimeError("The camera is still shutting down. Try again shortly.")

            stop_event = threading.Event()
            with self._lock:
                self._stop_event = stop_event
                self._frame = None
                self._last_client_at = time.monotonic()
                self._state.update(
                    running=True,
                    hand_detected=False,
                    gesture=None,
                    x=None,
                    y=None,
                    score=None,
                    error=None,
                )
            self._thread = threading.Thread(
                target=self._capture_loop,
                args=(stop_event,),
                name="gesture-camera",
                daemon=True,
            )
            self._thread.start()
            return self.snapshot()

    def stop(self):
        with self._lock:
            if self._stop_event:
                self._stop_event.set()
            self._state.update(running=False, hand_detected=False, gesture=None)
            self._lock.notify_all()
            return dict(self._state)

    def snapshot(self):
        with self._lock:
            if self._state["running"]:
                self._last_client_at = time.monotonic()
            state = dict(self._state)
        state["gaze"] = gaze_service.snapshot()   # eyes travel with the hand state
        state["face"] = face_service.snapshot()   # who + mood travel with it too
        state["tool"] = tool_service.snapshot()   # and the pen/pencil/eraser being held up
        return state

    def video_stream(self):
        last_sequence = -1
        with self._lock:
            self._video_clients += 1
            self._lock.notify_all()
        try:
            while True:
                with self._lock:
                    self._lock.wait_for(
                        lambda: (
                            self._frame is not None
                            and self._state["sequence"] != last_sequence
                        )
                        or not self._state["running"],
                        timeout=1,
                    )
                    if not self._state["running"]:
                        return
                    frame, sequence = self._frame, self._state["sequence"]

                if frame is None or sequence == last_sequence:
                    continue
                last_sequence = sequence
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n"
                    + frame
                    + b"\r\n"
                )
        finally:
            with self._lock:
                self._video_clients = max(0, self._video_clients - 1)
                self._lock.notify_all()

    def _capture_loop(self, stop_event):
        camera = None
        try:
            camera = cv2.VideoCapture(self._camera_index)
            if not camera.isOpened():
                raise RuntimeError(
                    f"Could not open camera {self._camera_index}. "
                    "Check that it is connected and not in use by another app."
                )
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
            camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            hands_module = mp.solutions.hands
            drawing = mp.solutions.drawing_utils
            drawing_styles = mp.solutions.drawing_styles
            history = deque(maxlen=SMOOTHING_WINDOW)
            frame_count = 0

            with hands_module.Hands(
                max_num_hands=1,
                model_complexity=0,
                min_detection_confidence=0.6,
                min_tracking_confidence=0.5,
            ) as hands:
                while not stop_event.is_set():
                    with self._lock:
                        client_connected = (
                            time.monotonic() - self._last_client_at
                            <= CLIENT_TIMEOUT_SECONDS
                        )
                    if not client_connected:
                        stop_event.set()
                        break
                    ok, frame = camera.read()
                    if not ok:
                        raise RuntimeError("The camera stopped returning frames.")

                    frame = cv2.flip(frame, 1)
                    # Eye tracking shares this camera: hand it the frame (it runs in its own thread).
                    gaze_service.submit(frame.copy())
                    # Face ID + facial expression share it too (own thread as well).
                    face_service.submit(frame.copy())
                    # So does pen/pencil/eraser detection (only while drawing; it copies if needed).
                    tool_service.submit(frame)
                    result = hands.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    gesture = score = x = y = None
                    hand_detected = bool(result.multi_hand_landmarks)

                    if hand_detected:
                        landmarks = result.multi_hand_landmarks[0]
                        with self._lock:
                            show_preview = self._video_clients > 0
                        if show_preview:
                            drawing.draw_landmarks(
                                frame,
                                landmarks,
                                hands_module.HAND_CONNECTIONS,
                                drawing_styles.get_default_hand_landmarks_style(),
                                drawing_styles.get_default_hand_connections_style(),
                            )
                        frame_count += 1
                        palm = landmarks.landmark[9]
                        x, y = palm.x, palm.y

                        if frame_count % PREDICTION_INTERVAL_FRAMES == 0 or not history:
                            handedness = result.multi_handedness[0].classification[0].label
                            prediction, score = self._classifier.recognize(
                                [[point.x, point.y] for point in landmarks.landmark],
                                handedness,
                            )
                            history.append(prediction)

                        if history:
                            label, votes = Counter(history).most_common(1)[0]
                            if votes >= MIN_AGREEMENT:
                                gesture = label
                    else:
                        history.clear()

                    with self._lock:
                        show_preview = self._video_clients > 0

                    jpeg_frame = None
                    if show_preview:
                        tool = tool_service.snapshot()
                        if tool["box"]:
                            height, width = frame.shape[:2]
                            left, top, right, bottom = tool["box"]
                            cv2.rectangle(
                                frame,
                                (int(left * width), int(top * height)),
                                (int(right * width), int(bottom * height)),
                                (214, 96, 132),
                                3,
                            )
                        cv2.putText(
                            frame,
                            gesture.replace("_", " ").upper() if gesture else "SHOW YOUR HAND",
                            (10, 30),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.7,
                            (0, 255, 0),
                            2,
                        )
                        encoded, jpeg = cv2.imencode(
                            ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 70]
                        )
                        if not encoded:
                            raise RuntimeError("Could not encode the camera frame.")
                        jpeg_frame = jpeg.tobytes()

                    with self._lock:
                        self._state.update(
                            running=not stop_event.is_set(),
                            hand_detected=hand_detected,
                            gesture=gesture,
                            x=x,
                            y=y,
                            score=score,
                            error=None,
                            sequence=self._state["sequence"] + 1,
                        )
                        self._frame = jpeg_frame
                        self._lock.notify_all()
        except Exception as exc:
            logger.exception("Gesture camera service failed")
            with self._lock:
                self._state.update(
                    running=False,
                    hand_detected=False,
                    gesture=None,
                    error=str(exc),
                )
                self._lock.notify_all()
        finally:
            if camera is not None:
                camera.release()
            with self._lock:
                self._state["running"] = False
                if stop_event.is_set():
                    self._state.update(
                        hand_detected=False,
                        gesture=None,
                        x=None,
                        y=None,
                        score=None,
                    )
                self._lock.notify_all()


gesture_service = GestureService()
