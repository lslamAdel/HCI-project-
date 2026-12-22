"""Fine-tune Ultralytics YOLO26 (yolo26n.pt or yolo26s.pt) on the pen/pencil/eraser dataset.

Usage:
  python scripts/train_yolo26.py                        # default: yolo26n.pt
  python scripts/train_yolo26.py --model yolo26s.pt     # small variant (higher capacity)
  python scripts/train_yolo26.py --epochs 35 --imgsz 512
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import torch
from ultralytics import YOLO, settings

ROOT = Path(__file__).resolve().parent.parent
DATA_YAML = ROOT / "datasets" / "stationery.yaml"
MODELS_DIR = ROOT / "models"


def detect_device() -> str:
    if torch.cuda.is_available():
        return "0"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fine-tune YOLO26 for pen, pencil, and eraser detection.")
    p.add_argument("--model", default="yolo26n.pt", help="Base YOLO26 checkpoint (yolo26n.pt or yolo26s.pt) or resume weights.")
    p.add_argument("--epochs", type=int, default=15, help="Number of fine-tuning epochs.")
    p.add_argument("--imgsz", type=int, default=384, help="Training image size (multiple of 32).")
    p.add_argument("--batch", type=int, default=16, help="Batch size.")
    p.add_argument("--freeze", type=int, default=10, help="Number of backbone layers to freeze (recommended: 10 for <1k images).")
    p.add_argument("--lr0", type=float, default=0.0015, help="Initial learning rate.")
    p.add_argument("--mosaic", type=float, default=0.4, help="Mosaic augmentation probability.")
    p.add_argument("--patience", type=int, default=15, help="Stop early after this many epochs without improvement.")
    p.add_argument("--device", default=None, help="Training device (0, mps, cpu). Auto-detected if omitted.")
    p.add_argument("--workers", type=int, default=4, help="Dataloader workers.")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if not (ROOT / "datasets" / "stationery" / "images" / "train").exists():
        raise SystemExit(
            "Dataset not found at datasets/stationery/. Run `python scripts/build_dataset.py` first."
        )

    # Ensure Ultralytics resolves relative `path: stationery` inside <repo>/datasets
    settings.update({"datasets_dir": str(ROOT / "datasets")})

    device = args.device or detect_device()
    print(f"[YOLO26] Fine-tuning {args.model} on {DATA_YAML} (device={device}, epochs={args.epochs}, imgsz={args.imgsz})")

    model = YOLO(args.model)
    results = model.train(
        data=str(DATA_YAML),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=device,
        workers=args.workers,
        cache="ram",
        freeze=args.freeze,
        optimizer="AdamW",
        lr0=args.lr0,
        cos_lr=True,
        warmup_epochs=min(1.0, args.epochs * 0.2),
        patience=args.patience,
        auto_augment=None,
        erasing=0.0,
        mosaic=args.mosaic,
        mixup=0.0,
        copy_paste=0.0,
        close_mosaic=min(4, max(0, args.epochs - 1)),
        degrees=10.0,
        fliplr=0.5,
        flipud=0.1,
        project=str(ROOT / "runs" / "detect"),
        name="stationery_yolo26",
        exist_ok=True,
    )

    save_dir = Path(results.save_dir)
    best_pt = save_dir / "weights" / "best.pt"
    if not best_pt.exists():
        best_pt = save_dir / "weights" / "last.pt"

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    stem = Path(args.model).stem  # e.g. yolo26n or yolo26s
    specific_out = MODELS_DIR / f"stationery_{stem}.pt"
    canonical_out = MODELS_DIR / "stationery_yolo26.pt"

    shutil.copy2(best_pt, specific_out)
    shutil.copy2(best_pt, canonical_out)
    print(f"\n[YOLO26] Saved fine-tuned checkpoint to:\n  - {canonical_out}\n  - {specific_out}")

    val_metrics = YOLO(str(canonical_out)).val(data=str(DATA_YAML), imgsz=args.imgsz, device=device)
    print(
        f"[YOLO26] Validation mAP50: {val_metrics.box.map50:.4f} | "
        f"mAP50-95: {val_metrics.box.map:.4f}"
    )


if __name__ == "__main__":
    main()
