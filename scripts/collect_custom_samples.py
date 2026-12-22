"""Interactive webcam sample collector for adding your own pens, pencils, and erasers.

Run locally with a webcam:
  python scripts/collect_custom_samples.py

Controls:
  1 / 2 / 3  -> Choose active class (1 = pen, 2 = pencil, 3 = eraser)
  SPACE      -> Freeze current frame, drag a box around your item, press ENTER/SPACE to save
  N          -> Save current frame as a negative/background sample (no items held up)
  Q / ESC    -> Quit

After collecting 10-20 samples of your own items, fine-tune quickly starting from the bundled weights:
  python scripts/train_yolo26.py --model models/stationery_yolo26.pt --epochs 15
"""
from __future__ import annotations

import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parent.parent
TRAIN_IMG_DIR = ROOT / "datasets" / "stationery" / "images" / "train"
TRAIN_LBL_DIR = ROOT / "datasets" / "stationery" / "labels" / "train"

CLASSES = {0: "pen", 1: "pencil", 2: "eraser"}


def main() -> None:
    TRAIN_IMG_DIR.mkdir(parents=True, exist_ok=True)
    TRAIN_LBL_DIR.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        raise SystemExit("Could not open webcam (index 0).")

    current_cls = 0
    saved = 0
    win = "Skribble YOLO26 Collector (1:pen 2:pencil 3:eraser | SPACE:box | N:bg | Q:quit)"

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frame = cv2.flip(frame, 1)
        preview = frame.copy()
        h, w = frame.shape[:2]

        banner = f"Class: [{current_cls + 1}] {CLASSES[current_cls].upper()} | Saved: {saved} | SPACE=freeze&box, N=neg, Q=quit"
        cv2.rectangle(preview, (0, 0), (w, 36), (35, 32, 58), -1)
        cv2.putText(preview, banner, (12, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.imshow(win, preview)

        key = cv2.waitKey(15) & 0xFF
        if key in (ord("q"), 27):
            break
        elif key in (ord("1"), ord("2"), ord("3")):
            current_cls = key - ord("1")
        elif key in (ord("n"), ord("N")):
            stem = f"custom_neg_{int(time.time() * 1000)}"
            cv2.imwrite(str(TRAIN_IMG_DIR / f"{stem}.jpg"), frame)
            (TRAIN_LBL_DIR / f"{stem}.txt").write_text("", encoding="utf-8")
            saved += 1
            print(f"Saved background negative: {stem}")
        elif key == ord(" "):
            rx, ry, rw, rh = cv2.selectROI(win, frame, fromCenter=False, showCrosshair=True)
            if rw > 8 and rh > 8:
                cx = (rx + rw / 2) / w
                cy = (ry + rh / 2) / h
                nw = rw / w
                nh = rh / h
                stem = f"custom_{CLASSES[current_cls]}_{int(time.time() * 1000)}"
                cv2.imwrite(str(TRAIN_IMG_DIR / f"{stem}.jpg"), frame)
                (TRAIN_LBL_DIR / f"{stem}.txt").write_text(
                    f"{current_cls} {cx:.6f} {cy:.6f} {nw:.6f} {nh:.6f}\n",
                    encoding="utf-8",
                )
                saved += 1
                print(f"Saved {CLASSES[current_cls]} sample: {stem}")

    cap.release()
    cv2.destroyAllWindows()
    print(f"Done. Collected {saved} custom samples in {TRAIN_IMG_DIR}")


if __name__ == "__main__":
    main()
