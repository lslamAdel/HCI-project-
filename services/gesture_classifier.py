import json
import math
import random
from pathlib import Path
from typing import Sequence

from dollarpy import Point, Recognizer, Template


GESTURES = ("pinch", "open_palm", "fist")
GESTURE_LABELS = {"fist": "giza"}
FINGER_STROKES = {
    0: (0,),
    1: (1, 2, 3, 4),
    2: (5, 6, 7, 8),
    3: (9, 10, 11, 12),
    4: (13, 14, 15, 16),
    5: (17, 18, 19, 20),
}


class GestureClassifier:
    def __init__(self, dataset_path: Path) -> None:
        data = json.loads(dataset_path.read_text(encoding="utf-8"))
        templates = []
        randomizer = random.Random(42)

        for gesture in GESTURES:
            samples = data.get(gesture, [])[:]
            if not samples:
                raise ValueError(f"No training samples found for {gesture}.")
            randomizer.shuffle(samples)
            selected = samples[30:40] or samples[:10]
            templates.extend(
                Template(gesture, self._to_points(sample))
                for sample in selected
            )

        self._recognizer = Recognizer(templates)

    @staticmethod
    def _to_points(points: Sequence[Sequence[float]]) -> list[Point]:
        return [
            Point(float(points[index][0]), float(points[index][1]), stroke_id + 1)
            for stroke_id, indices in FINGER_STROKES.items()
            for index in indices
        ]

    @staticmethod
    def normalize_landmarks(
        landmarks: Sequence[Sequence[float]], handedness: str
    ) -> list[list[float]]:
        if len(landmarks) != 21:
            raise ValueError("Expected exactly 21 hand landmarks.")

        points = []
        for point in landmarks:
            if len(point) < 2:
                raise ValueError("Each landmark must contain x and y coordinates.")
            x, y = float(point[0]), float(point[1])
            if not math.isfinite(x) or not math.isfinite(y):
                raise ValueError("Landmark coordinates must be finite numbers.")
            points.append([x, y])

        wrist_x, wrist_y = points[0]
        points = [[x - wrist_x, y - wrist_y] for x, y in points]
        scale = math.hypot(*points[9])
        if scale <= 1e-6:
            raise ValueError("Hand landmarks have no measurable scale.")

        for point in points:
            point[0] /= scale
            point[1] /= scale
            if handedness == "Left":
                point[0] *= -1
        return points

    def recognize(
        self, landmarks: Sequence[Sequence[float]], handedness: str
    ) -> tuple[str, float]:
        points = self.normalize_landmarks(landmarks, handedness)
        gesture, score = self._recognizer.recognize(self._to_points(points))
        return GESTURE_LABELS.get(gesture, gesture), float(score)
