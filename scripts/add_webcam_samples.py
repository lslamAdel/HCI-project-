"""Add webcam-style training images: hand-held, moving, blurry pens, pencils, and erasers.

Run after `scripts/build_dataset.py`. It only touches the train split. Objects are cut out of
plain-background training photos and pasted onto photos of people and rooms at random angles and
sizes, partly covered by a finger-like shape, then blurred, dimmed, and made noisy like a webcam frame.

Usage:
  python scripts/add_webcam_samples.py --per-class 500
"""
from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

import build_dataset as bd

PREFIX = "webcam_"
FRAME_W, FRAME_H = 640, 480


def read_labels(path: Path) -> list[tuple[int, float, float, float, float]]:
    rows = [ln.split() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [(int(r[0]), *map(float, r[1:5])) for r in rows]


def cut_outs(img_dir: Path, lbl_dir: Path) -> dict[int, list[np.ndarray]]:
    """BGRA crops of single objects from photos with a plain, light background."""
    crops: dict[int, list[np.ndarray]] = {0: [], 1: [], 2: []}
    for lbl in sorted(lbl_dir.glob("*.txt")):
        if lbl.stem.startswith((PREFIX, "lvis_")) or "roombg" in lbl.stem:
            continue
        labels = read_labels(lbl)
        img = cv2.imread(str(img_dir / f"{lbl.stem}.jpg")) if labels else None
        if img is None:
            continue
        h, w = img.shape[:2]
        border = np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]]).astype(np.float32)
        bg_color = np.median(border, axis=0)
        if bg_color.min() < 190 or border.std(axis=0).max() > 25:
            continue
        diff = np.abs(img.astype(np.float32) - bg_color).max(axis=2)
        mask = cv2.morphologyEx((diff > 22).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))

        boxes = [
            (c, int((x - bw / 2) * w), int((y - bh / 2) * h), int((x + bw / 2) * w), int((y + bh / 2) * h))
            for c, x, y, bw, bh in labels
        ]
        for i, (c, x1, y1, x2, y2) in enumerate(boxes):
            overlaps = any(
                min(x2, b[3]) > max(x1, b[1]) and min(y2, b[4]) > max(y1, b[2])
                for k, b in enumerate(boxes) if k != i
            )
            if overlaps or max(x2 - x1, y2 - y1) < 90:
                continue
            x1, y1 = max(0, x1), max(0, y1)
            alpha = mask[y1:y2, x1:x2]
            n, comps, stats, _ = cv2.connectedComponentsWithStats(alpha)
            if n < 2:
                continue
            main_part = 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax())
            alpha = (comps == main_part).astype(np.uint8)
            contours, _ = cv2.findContours(alpha, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            alpha = cv2.drawContours(np.zeros_like(alpha), contours, -1, 255, -1)   # fill holes
            if (alpha > 0).mean() < 0.08:
                continue
            crops[c].append(np.dstack([img[y1:y2, x1:x2], alpha]))
    return crops


def rotate(crop: np.ndarray, angle: float, scale: float) -> np.ndarray:
    h, w = crop.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
    nw = int(h * abs(m[0, 1]) + w * abs(m[0, 0])) + 2
    nh = int(h * abs(m[0, 0]) + w * abs(m[0, 1])) + 2
    m[:, 2] += (nw / 2 - w / 2, nh / 2 - h / 2)
    out = cv2.warpAffine(crop, m, (nw, nh), flags=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    ys, xs = np.where(out[..., 3] > 60)
    return out[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(xs) else out


def webcam_look(img: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Motion blur, soft focus, exposure and colour shifts, and sensor noise."""
    if rng.random() < 0.65:
        size = int(rng.integers(3, 16))
        kernel = np.zeros((size, size), np.float32)
        kernel[size // 2] = 1
        kernel = cv2.warpAffine(kernel, cv2.getRotationMatrix2D((size / 2 - 0.5,) * 2, rng.uniform(0, 180), 1), (size, size))
        img = cv2.filter2D(img, -1, kernel / max(kernel.sum(), 1e-6))
    if rng.random() < 0.4:
        img = cv2.GaussianBlur(img, (0, 0), rng.uniform(0.5, 1.6))
    out = img.astype(np.float32) * rng.uniform(0.5, 1.2) * rng.uniform(0.9, 1.1, 3)
    out += rng.normal(0, rng.uniform(2, 10), out.shape)
    return np.clip(out, 0, 255).astype(np.uint8)


def draw_finger(img: np.ndarray, x: float, y: float, thickness: float, rng: np.random.Generator) -> None:
    """A rounded skin-coloured shape covering part of the object."""
    base = np.array([[95, 130, 190], [70, 100, 155], [45, 65, 105], [130, 165, 215]][rng.integers(4)], np.float32)
    color = tuple(float(v) for v in np.clip(base + rng.normal(0, 12, 3), 0, 255))
    angle = rng.uniform(0, 2 * np.pi)
    reach = rng.uniform(90, 200)
    tip = (int(x - np.cos(angle) * thickness), int(y - np.sin(angle) * thickness))
    end = (int(x + np.cos(angle) * reach), int(y + np.sin(angle) * reach))
    cv2.line(img, tip, end, color, int(thickness), cv2.LINE_AA)


def main() -> None:
    p = argparse.ArgumentParser(description="Add webcam-style images to the train split.")
    p.add_argument("--per-class", type=int, default=500, help="Pasted images per class.")
    p.add_argument("--degraded", type=int, default=400, help="Webcam-look copies of real training photos.")
    p.add_argument("--negatives", type=int, default=250, help="Webcam-look images with no object.")
    args = p.parse_args()

    img_dir, lbl_dir = bd.OUT_DIR / "images" / "train", bd.OUT_DIR / "labels" / "train"
    if not img_dir.exists():
        raise SystemExit("Dataset not found. Run `python scripts/build_dataset.py` first.")
    for old in [*img_dir.glob(f"{PREFIX}*"), *lbl_dir.glob(f"{PREFIX}*")]:
        old.unlink()

    rng = np.random.default_rng(bd.RANDOM_SEED)
    crops = cut_outs(img_dir, lbl_dir)
    print("Cut-outs:", {bd_name: len(crops[c]) for c, bd_name in enumerate(("pen", "pencil", "eraser"))})
    _, backgrounds = bd.collect_lvis_samples("train", max_per_class={0: 0, 1: 0, 2: 0}, max_negatives=350)
    print("Background photos:", len(backgrounds))

    def background() -> np.ndarray:
        img = cv2.imread(str(backgrounds[rng.integers(len(backgrounds))]))
        img = cv2.resize(img, (FRAME_W, FRAME_H), interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(img, (0, 0), rng.uniform(0.6, 4)) if rng.random() < 0.7 else img

    def save(name: str, img: np.ndarray, lines: list[str]) -> None:
        cv2.imwrite(str(img_dir / f"{PREFIX}{name}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(65, 95))])
        (lbl_dir / f"{PREFIX}{name}.txt").write_text("".join(f"{ln}\n" for ln in lines), encoding="utf-8")

    for cls_id, pool in crops.items():
        for n in range(args.per_class if pool else 0):
            crop = pool[rng.integers(len(pool))]
            # Erasers are small; pens and pencils fill more of the frame
            target = rng.uniform(70, 230) if cls_id == 2 else rng.uniform(140, 430)
            obj = rotate(crop, rng.uniform(0, 360), target / max(crop.shape[:2]))
            h, w = obj.shape[:2]
            if h >= FRAME_H or w >= FRAME_W or min(h, w) < 6:
                continue
            frame = background()
            x, y = int(rng.integers(0, FRAME_W - w)), int(rng.integers(0, FRAME_H - h))
            alpha = cv2.GaussianBlur(obj[..., 3], (3, 3), 0)[..., None].astype(np.float32) / 255
            region = frame[y:y + h, x:x + w].astype(np.float32)
            frame[y:y + h, x:x + w] = (obj[..., :3] * alpha + region * (1 - alpha)).astype(np.uint8)
            if rng.random() < 0.7:
                ys, xs = np.where(obj[..., 3] > 128)
                k = rng.integers(len(xs))
                draw_finger(frame, x + xs[k], y + ys[k], rng.uniform(0.12, 0.28) * target + 8, rng)
            box = f"{cls_id} {(x + w / 2) / FRAME_W:.6f} {(y + h / 2) / FRAME_H:.6f} {w / FRAME_W:.6f} {h / FRAME_H:.6f}"
            save(f"paste_{cls_id}_{n:04d}", webcam_look(frame, rng), [box])

    real = [f for f in sorted(lbl_dir.glob("*.txt")) if not f.stem.startswith((PREFIX, "lvis_")) and read_labels(f)]
    for f in (real[i] for i in rng.permutation(len(real))[: args.degraded]):
        img = cv2.imread(str(img_dir / f"{f.stem}.jpg"))
        save(f"real_{f.stem}", webcam_look(img, rng), f.read_text(encoding="utf-8").split("\n")[:-1])

    for n in range(args.negatives):
        frame = background()
        for _ in range(int(rng.integers(0, 3))):   # bare fingers are not pens
            draw_finger(frame, rng.uniform(0, FRAME_W), rng.uniform(0, FRAME_H), rng.uniform(15, 70), rng)
        save(f"none_{n:04d}", webcam_look(frame, rng), [])

    print("Added", len(list(lbl_dir.glob(f"{PREFIX}*.txt"))), "webcam-style images to", img_dir)


if __name__ == "__main__":
    main()
