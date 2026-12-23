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

Three fine-tuned checkpoints are bundled in `models/`. Choose another one with `YOLO26_WEIGHTS=models/<file>`.

- `stationery_yolo26.pt`: YOLO26-Nano, used by the game and trained on webcam clips of our own objects: a **blue-capped pen** (Pen), a **blue mechanical pencil** (Pencil), and a **dark-capped pen that stands in for the eraser** (Eraser). Other dark pens may therefore count as an eraser.
- `stationery_yolo26_general.pt`: YOLO26-Nano trained only on public photos. Try it with other pens, pencils, or erasers.
- `stationery_yolo26s.pt`: YOLO26-Small trained only on public photos. Slightly better on still photos, but slower.

Models run through OpenVINO, about 3x faster than PyTorch on a CPU. The first start converts the model (a few seconds) and caches it in `models/.openvino/`. Set `YOLO26_BACKEND=torch` to turn this off.

If you want to rebuild the open-source dataset or add samples of your own specific stationery:

```bash
# 1. (Optional) Rebuild the base 3-class pen/pencil/eraser dataset
python scripts/build_dataset.py

# 2. (Optional) Capture 15-20 webcam boxes of your own pen, pencil, and eraser
python scripts/collect_custom_samples.py

# 3. Fine-tune (uses an NVIDIA GPU if there is one); saves to models/stationery_yolo26.pt
python scripts/train_yolo26.py --model yolo26s.pt --freeze 0 --epochs 60 --imgsz 512 --patience 60
# Or the faster YOLO26-Nano model:
python scripts/train_yolo26.py --model yolo26n.pt --freeze 0 --epochs 40 --imgsz 416 --patience 40
```