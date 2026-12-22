"""Standalone YOLO26 pen, pencil, and eraser detector CLI (webcam, video, or image).

Examples:
  python detect_tools.py --source 0                         # live webcam window
  python detect_tools.py --source sample.jpg --save out.jpg # single image
"""
from __future__ import annotations

import argparse
from pathlib import Path

import cv2

from services.tool_detector import detector


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Detect pens, pencils, and erasers with YOLO26.")
    p.add_argument("--source", default="0", help="Webcam index (e.g. 0) or path to an image/video file.")
    p.add_argument("--conf", type=float, default=0.35, help="Detection confidence threshold.")
    p.add_argument("--save", default=None, help="Optional output path to save annotated image.")
    p.add_argument("--no-show", action="store_true", help="Run headless without opening a GUI window.")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    detector.conf_threshold = args.conf

    # Image file path
    src_path = Path(args.source)
    if not args.source.isdigit() and src_path.exists() and src_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
        frame = cv2.imread(str(src_path))
        if frame is None:
            raise SystemExit(f"Could not read image: {src_path}")
        res = detector.detect_frame(frame, session_key="cli", single_shot=True, conf=args.conf)
        if not res["ok"]:
            raise SystemExit(res.get("error", "Detection failed"))
        print(f"Model: {res['model']} ({res['inference_ms']} ms) | Active tool: {res['active_tool']}")
        for d in res["detections"]:
            print(f"  - {d['label']:6s}  conf={d['confidence']:.3f}  tool={d['tool']}  box={d['box']}")
        annotated = detector.annotate_frame(frame, res["detections"])
        if args.save:
            Path(args.save).parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(args.save, annotated)
            print(f"Saved annotated output to {args.save}")
        if not args.no_show:
            cv2.imshow("Skribble YOLO26 Tool Detector", annotated)
            cv2.waitKey(0)
            cv2.destroyAllWindows()
        return

    # Webcam or video stream
    source = int(args.source) if args.source.isdigit() else args.source
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise SystemExit(f"Could not open video source: {args.source}")

    print("Running YOLO26 webcam detection. Press Q or ESC to quit.")
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if isinstance(source, int):
            frame = cv2.flip(frame, 1)
        res = detector.detect_frame(frame, session_key="cli_stream", conf=args.conf)
        annotated = detector.annotate_frame(frame, res["detections"])
        tool_text = f"Active tool: {(res['active_tool'] or 'none').upper()} ({res['inference_ms']} ms)"
        cv2.putText(annotated, tool_text, (14, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (47, 45, 74), 2, cv2.LINE_AA)
        if not args.no_show:
            cv2.imshow("Skribble YOLO26 Tool Detector", annotated)
            if (cv2.waitKey(1) & 0xFF) in (ord("q"), 27):
                break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
