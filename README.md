# Skribble — HCI Project (with YOLO26 Tool Detection)

Couch co-op drawing & guessing game powered by **Flask** and **Ultralytics YOLO26** object detection.
On the Drawing screen, holding up a physical **pen**, **pencil**, or **eraser** to the camera automatically detects the item using a fine-tuned closed-set **YOLO26** model (`models/stationery_yolo26.pt`), displays live bounding boxes on the camera preview, and switches your active drawing tool (`Pen`, `Pencil`, or `Eraser`).

## Quick Start

```bash
pip install -r requirements.txt
python app.py
```

Then open `http://127.0.0.1:5000`:
1. Sign in via Bluetooth (or toggle a simulated nearby phone on `/login` in debug mode).
2. Choose **Casual** or **Professional** difficulty on `/setup` and start a round.
3. On `/game/draw`, allow webcam access (or click **Photo** on the **YOLO26 Tool Cam** card to test with a still photo) and hold up a **pen**, **pencil**, or **eraser** to switch tools automatically.

## Standalone YOLO26 CLI (`detect_tools.py`)

You can also test the fine-tuned YOLO26 model directly from the terminal on a webcam or image file:

```bash
# Live webcam window
python detect_tools.py --source 0

# Single image file
python detect_tools.py --source path/to/desk.jpg --save annotated.jpg --no-show
```

## Fine-Tuning on Your Own Pens, Pencils, and Erasers

A pre-trained closed-set `YOLO26n` checkpoint (`models/stationery_yolo26.pt`) is already bundled in `models/`.
If you want to rebuild the open-source dataset or add samples of your own specific stationery:

```bash
# 1. (Optional) Rebuild the base 3-class pen/pencil/eraser dataset
python scripts/build_dataset.py

# 2. (Optional) Capture 15-20 webcam boxes of your own pen, pencil, and eraser
python scripts/collect_custom_samples.py

# 3. Fine-tune yolo26n.pt (or yolo26s.pt) — saves to models/stationery_yolo26.pt
python scripts/train_yolo26.py --model yolo26n.pt --epochs 20 --imgsz 480
# Or fine-tune the larger YOLO26-Small model:
python scripts/train_yolo26.py --model yolo26s.pt --epochs 25 --imgsz 512
```