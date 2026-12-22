"""Build a balanced YOLO26 object-detection dataset for pens, pencils, and erasers.

Classes:
  0: pen
  1: pencil
  2: eraser

Combines human-annotated bounding boxes from:
  1. SVeldman/pen_object_detection (CC-BY-4.0 close-up handheld/desk pens)
  2. Ehsaanalinagyal/stationery_dataset_Eraser_scale_pencil (close-up pencils & erasers + sharpener/ruler hard negatives)
  3. LVIS v1 train & val on COCO 2017 images (in-the-wild pens, pencils, erasers + verified person/desk background negatives)
  4. Open Images V7 validation & test subsets (Eraser /m/02fh7f and Pen /m/0k1tl)
  5. Train split only: Open Images V7 train pens/erasers + the remaining LVIS train pens/pencils/erasers
"""
from __future__ import annotations

import concurrent.futures
import io
import json
import random
import shutil
import urllib.request
import zipfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "datasets" / ".cache"
OUT_DIR = ROOT / "datasets" / "stationery"

RANDOM_SEED = 26


def parse_yolo_line_to_bbox(parts: list[str]) -> tuple[float, float, float, float] | None:
    """Handle both 5-token YOLO bbox and >5-token YOLO polygon labels."""
    vals = [float(x) for x in parts[1:]]
    if len(vals) == 4:
        cx, cy, w, h = vals
    elif len(vals) >= 6 and len(vals) % 2 == 0:
        xs = vals[0::2]
        ys = vals[1::2]
        x1, x2 = max(0.0, min(xs)), min(1.0, max(xs))
        y1, y2 = max(0.0, min(ys)), min(1.0, max(ys))
        cx, cy, w, h = (x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1
    else:
        return None
    if w <= 0.005 or h <= 0.005 or w > 1.0 or h > 1.0:
        return None
    cx = min(max(cx, w / 2), 1.0 - w / 2)
    cy = min(max(cy, h / 2), 1.0 - h / 2)
    return cx, cy, w, h


def download_url(url: str, dest: Path, timeout: int = 25) -> bool:
    if dest.exists() and dest.stat().st_size > 200:
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Skribble-YOLO26-DatasetBuilder/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        if len(data) < 200:
            return False
        dest.write_bytes(data)
        return True
    except Exception:
        return False


def download_hf_repo_files(repo_id: str, target_dir: Path) -> Path:
    """Download a Hugging Face dataset repo reliably via huggingface_hub."""
    marker = target_dir / ".done_v2"
    if marker.exists():
        return target_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=repo_id,
        repo_type="dataset",
        local_dir=str(target_dir),
        max_workers=4,
    )
    marker.write_text("ok", encoding="utf-8")
    return target_dir


def verify_and_resize_image(src_img: Path, dst_img: Path, max_side: int = 800) -> bool:
    img = cv2.imread(str(src_img), cv2.IMREAD_COLOR)
    if img is None or img.shape[0] < 32 or img.shape[1] < 32:
        return False
    h, w = img.shape[:2]
    if max(h, w) > max_side:
        scale = max_side / max(h, w)
        img = cv2.resize(img, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_AREA)
    dst_img.parent.mkdir(parents=True, exist_ok=True)
    return bool(cv2.imwrite(str(dst_img), img, [cv2.IMWRITE_JPEG_QUALITY, 92]))


def composite_on_real_background(fg_path: Path, bg_path: Path, dst_img: Path) -> bool:
    """Replace near-white studio background with a real room/desk background photo."""
    fg = cv2.imread(str(fg_path), cv2.IMREAD_COLOR)
    bg = cv2.imread(str(bg_path), cv2.IMREAD_COLOR)
    if fg is None or bg is None:
        return False
    h, w = fg.shape[:2]
    # Check if corners are mostly light/white or checkerboard-neutral
    gray = cv2.cvtColor(fg, cv2.COLOR_BGR2GRAY)
    sat = cv2.cvtColor(fg, cv2.COLOR_BGR2HSV)[:, :, 1]
    border = np.concatenate([gray[0, :], gray[-1, :], gray[:, 0], gray[:, -1]])
    if float(np.median(border)) < 200:
        return False
    bg_resized = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
    # Foreground mask: either dark enough or saturated enough
    bg_mask = (gray > 228) & (sat < 22)
    alpha = (~bg_mask).astype(np.float32)
    alpha = cv2.GaussianBlur(alpha, (5, 5), 0)[..., None]
    blended = (fg.astype(np.float32) * alpha + bg_resized.astype(np.float32) * (1.0 - alpha)).astype(np.uint8)
    dst_img.parent.mkdir(parents=True, exist_ok=True)
    return bool(cv2.imwrite(str(dst_img), blended, [cv2.IMWRITE_JPEG_QUALITY, 90]))


def load_lvis_json(split: str) -> dict:
    zip_path = CACHE_DIR / f"lvis_v1_{split}.json.zip"
    if not zip_path.exists():
        print(f"[LVIS] Downloading lvis_v1_{split}.json.zip ...")
        download_url(f"https://dl.fbaipublicfiles.com/LVIS/lvis_v1_{split}.json.zip", zip_path, timeout=180)
    with zipfile.ZipFile(zip_path) as zf:
        return json.loads(zf.read(zf.namelist()[0]))


def collect_lvis_samples(
    split: str,
    max_per_class: dict[int, int],
    max_negatives: int,
) -> tuple[list[tuple[str, Path, list[str]]], list[Path]]:
    """Extract real COCO photos for pen (0), pencil (1), eraser (2) + verified negatives."""
    data = load_lvis_json(split)
    cat_map = {}
    for c in data["categories"]:
        if c["name"] == "pen":
            cat_map[c["id"]] = 0
        elif c["name"] == "pencil":
            cat_map[c["id"]] = 1
        elif c["name"] == "eraser":
            cat_map[c["id"]] = 2

    stationery_cids = set(cat_map.keys())
    person_cids = {c["id"] for c in data["categories"] if c["name"] in ("person", "laptop_computer", "computer_keyboard")}

    imgs_by_id = {im["id"]: im for im in data["images"]}
    anns_by_img: dict[int, list[tuple[int, list[float]]]] = {}
    has_person: set[int] = set()
    has_any_stationery: set[int] = set()

    for ann in data["annotations"]:
        cid = ann["category_id"]
        iid = ann["image_id"]
        if cid in stationery_cids:
            has_any_stationery.add(iid)
            anns_by_img.setdefault(iid, []).append((cat_map[cid], ann["bbox"]))
        elif cid in person_cids:
            has_person.add(iid)

    # Convert boxes and filter out tiny distant specks (< 0.25% of image area and both dims < 3%)
    candidates_by_cls: dict[int, list[tuple[int, list[str]]]] = {0: [], 1: [], 2: []}
    for iid, items in anns_by_img.items():
        im = imgs_by_id.get(iid)
        if not im:
            continue
        iw, ih = im["width"], im["height"]
        lines = []
        present_classes = set()
        for cls_id, (x, y, bw, bh) in items:
            nw, nh = bw / iw, bh / ih
            if nw * nh < 0.0018 and max(nw, nh) < 0.045:
                continue
            cx = min(max((x + bw / 2) / iw, 0.0), 1.0)
            cy = min(max((y + bh / 2) / ih, 0.0), 1.0)
            nw = min(max(nw, 0.005), 1.0)
            nh = min(max(nh, 0.005), 1.0)
            lines.append(f"{cls_id} {cx:.6f} {cy:.6f} {nw:.6f} {nh:.6f}")
            present_classes.add(cls_id)
        if not lines:
            continue
        # Assign candidate priority to rarest present class first (eraser > pencil > pen)
        for pref in (2, 1, 0):
            if pref in present_classes:
                candidates_by_cls[pref].append((iid, lines))
                break

    rng = random.Random(RANDOM_SEED)
    selected: dict[int, list[str]] = {}
    for cls_id in (2, 1, 0):
        pool = candidates_by_cls[cls_id]
        rng.shuffle(pool)
        for iid, lines in pool[: max_per_class[cls_id]]:
            selected[iid] = lines

    # Negative images: verified NOT containing pen/pencil/eraser via LVIS neg_category_ids
    neg_ids = []
    for iid in has_person:
        if iid in has_any_stationery:
            continue
        im = imgs_by_id[iid]
        neg_set = set(im.get("neg_category_ids", []))
        not_exh = set(im.get("not_exhaustive_category_ids", []))
        if stationery_cids.issubset(neg_set) or (not (stationery_cids & not_exh) and len(neg_set & stationery_cids) >= 1):
            neg_ids.append(iid)
    rng.shuffle(neg_ids)
    neg_ids = neg_ids[:max_negatives]
    for iid in neg_ids:
        selected[iid] = []

    # Download selected COCO images concurrently
    lvis_img_dir = CACHE_DIR / f"lvis_{split}_imgs"

    def _dl(iid: int) -> tuple[int, Path | None]:
        im = imgs_by_id[iid]
        # Same official COCO bucket over HTTPS (the hostname itself has no valid certificate)
        url = im["coco_url"].replace("http://images.cocodataset.org/", "https://s3.amazonaws.com/images.cocodataset.org/")
        dest = lvis_img_dir / f"{iid:012d}.jpg"
        ok = download_url(url, dest)
        return iid, (dest if ok else None)

    samples: list[tuple[str, Path, list[str]]] = []
    bg_paths: list[Path] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
        for iid, path in pool.map(_dl, list(selected.keys())):
            if path is not None:
                lines = selected[iid]
                samples.append((f"lvis_{split}_{iid:012d}", path, lines))
                if not lines:
                    bg_paths.append(path)

    return samples, bg_paths


def collect_openimages_samples(max_pens: int = 45) -> list[tuple[str, Path, list[str]]]:
    """Fetch real Eraser (/m/02fh7f) and Pen (/m/0k1tl) images from Open Images V7 val/test."""
    samples: list[tuple[str, Path, list[str]]] = []
    rng = random.Random(RANDOM_SEED)
    oi_dir = CACHE_DIR / "openimages"

    for split, csv_url in [
        ("validation", "https://storage.googleapis.com/openimages/v5/validation-annotations-bbox.csv"),
        ("test", "https://storage.googleapis.com/openimages/v5/test-annotations-bbox.csv"),
    ]:
        csv_path = oi_dir / f"{split}.csv"
        if not download_url(csv_url, csv_path, timeout=30):
            continue
        boxes_by_img: dict[str, list[tuple[int, float, float, float, float]]] = {}
        for line in csv_path.read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.split(",")
            if len(parts) < 8:
                continue
            mid = parts[2]
            if mid not in ("/m/02fh7f", "/m/0k1tl"):
                continue
            cls_id = 2 if mid == "/m/02fh7f" else 0
            x1, x2, y1, y2 = float(parts[4]), float(parts[5]), float(parts[6]), float(parts[7])
            bw, bh = x2 - x1, y2 - y1
            if bw * bh < 0.008:
                continue
            boxes_by_img.setdefault(parts[0], []).append((cls_id, (x1 + x2) / 2, (y1 + y2) / 2, bw, bh))

        eraser_imgs = [k for k, v in boxes_by_img.items() if any(c == 2 for c, *_ in v)]
        pen_imgs = [k for k in boxes_by_img if k not in eraser_imgs]
        rng.shuffle(pen_imgs)
        chosen_ids = eraser_imgs + pen_imgs[: max_pens // 2]

        def _dl_oi(img_id: str) -> tuple[str, Path | None]:
            url = f"https://s3.amazonaws.com/open-images-dataset/{split}/{img_id}.jpg"
            dest = oi_dir / split / f"{img_id}.jpg"
            return img_id, (dest if download_url(url, dest) else None)

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            for img_id, path in pool.map(_dl_oi, chosen_ids):
                if path is not None:
                    lines = [
                        f"{c} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}"
                        for c, cx, cy, bw, bh in boxes_by_img[img_id]
                    ]
                    samples.append((f"oi_{split}_{img_id}", path, lines))

    return samples


def load_openimages_train_rows() -> list[str]:
    """Stream the 2 GB Open Images train box CSV, keeping (and caching) only pen/eraser rows."""
    cache = CACHE_DIR / "openimages" / "train_pen_eraser.csv"
    if not cache.exists():
        print("[Open Images] Scanning the train annotations (about 2 GB, a few minutes) ...")
        url = "https://storage.googleapis.com/openimages/v6/oidv6-train-annotations-bbox.csv"
        req = urllib.request.Request(url, headers={"User-Agent": "Skribble-YOLO26-DatasetBuilder/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            rows = [ln for ln in resp if b",/m/02fh7f," in ln or b",/m/0k1tl," in ln]
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(b"".join(rows))
    return cache.read_text(encoding="utf-8").splitlines()


def collect_openimages_train(max_pens: int = 500) -> list[tuple[str, Path, list[str]]]:
    """Clean pen/eraser photos from Open Images train (no group boxes, inside views, or tiny objects)."""
    boxes_by_img: dict[str, list[tuple[int, float, float, float, float]]] = {}
    rejected: set[str] = set()
    for line in load_openimages_train_rows():
        parts = line.split(",")
        x1, x2, y1, y2 = (float(v) for v in parts[4:8])
        is_group, is_inside = parts[10] == "1", parts[12] == "1"
        if is_group or is_inside or (x2 - x1) * (y2 - y1) < 0.008:
            rejected.add(parts[0])
            continue
        cls_id = 2 if parts[2] == "/m/02fh7f" else 0
        boxes_by_img.setdefault(parts[0], []).append((cls_id, (x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1))

    clean = sorted(k for k in boxes_by_img if k not in rejected)
    erasers = [k for k in clean if any(b[0] == 2 for b in boxes_by_img[k])]
    pens = [k for k in clean if all(b[0] == 0 for b in boxes_by_img[k])]
    random.Random(RANDOM_SEED).shuffle(pens)

    def _dl(img_id: str) -> tuple[str, Path | None]:
        dest = CACHE_DIR / "openimages" / "train" / f"{img_id}.jpg"
        ok = download_url(f"https://s3.amazonaws.com/open-images-dataset/train/{img_id}.jpg", dest)
        return img_id, (dest if ok else None)

    samples = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
        for img_id, path in pool.map(_dl, erasers + pens[:max_pens]):
            if path is not None:
                lines = [f"{c} {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}" for c, cx, cy, w, h in boxes_by_img[img_id]]
                samples.append((f"oi_train_{img_id}", path, lines))
    return samples


def add_extra_training_samples(
    train_set: list[tuple[str, Path, list[str]]],
    used_stems: set[str],
    backgrounds: list[Path],
    stats: dict,
) -> None:
    """Grow the train split only, after the split is made, so the validation set never changes."""
    lvis_extra, _ = collect_lvis_samples("train", max_per_class={0: 10_000, 1: 10_000, 2: 10_000}, max_negatives=0)
    extra = [s for s in lvis_extra if s[0] not in used_stems] + collect_openimages_train()

    def _add(stem: str, lines: list[str]) -> None:
        lbl = OUT_DIR / "labels" / "train" / f"{stem}.txt"
        lbl.write_text("\n".join(lines) + "\n", encoding="utf-8")
        stats["imgs"] += 1
        for ln in lines:
            stats[int(ln.split()[0])] += 1

    for stem, src_img, lines in extra:
        if verify_and_resize_image(src_img, OUT_DIR / "images" / "train" / f"{stem}.jpg"):
            _add(stem, lines)

    # Balance the added pens with more pencil/eraser studio shots on real backgrounds
    rng = random.Random(RANDOM_SEED + 1)
    img_dir = OUT_DIR / "images" / "train"
    for stem, _, lines in train_set:
        if not stem.startswith("stat_") or not lines:
            continue
        copies = 2 if any(ln.startswith("2 ") for ln in lines) else 1
        for n in range(copies):
            comp = f"{stem}_roombg_x{n}"
            if composite_on_real_background(img_dir / f"{stem}.jpg", rng.choice(backgrounds), img_dir / f"{comp}.jpg"):
                _add(comp, lines)


def collect_sveldman_pens() -> list[tuple[str, Path, list[str]]]:
    """Collect close-up handheld/desk pen images from SVeldman/pen_object_detection."""
    repo_dir = download_hf_repo_files("SVeldman/pen_object_detection", CACHE_DIR / "sveldman_pen")
    samples: list[tuple[str, Path, list[str]]] = []
    for split in ("train", "valid", "test"):
        img_dir = repo_dir / "Pen_Detection" / split / "images"
        lbl_dir = repo_dir / "Pen_Detection" / split / "labels"
        if not img_dir.exists():
            continue
        for img_path in sorted(img_dir.glob("*.*")):
            lbl_path = lbl_dir / f"{img_path.stem}.txt"
            if not lbl_path.exists():
                continue
            lines = []
            for raw in lbl_path.read_text(encoding="utf-8").splitlines():
                parts = raw.strip().split()
                if not parts:
                    continue
                bbox = parse_yolo_line_to_bbox(parts)
                if bbox:
                    cx, cy, w, h = bbox
                    lines.append(f"0 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}")
            if lines:
                samples.append((f"pen_hf_{split}_{img_path.stem[:32]}", img_path, lines))
    return samples


def collect_ehsaan_stationery() -> tuple[list[tuple[str, Path, list[str]]], list[tuple[str, Path, list[str]]]]:
    """Collect pencil (orig 0 -> 1) and eraser (orig 1 -> 2) samples + sharpener/ruler hard negatives."""
    repo_dir = download_hf_repo_files(
        "Ehsaanalinagyal/stationery_dataset_Eraser_scale_pencil",
        CACHE_DIR / "ehsaan_stationery",
    )
    base = repo_dir / "Stationery dataset" / "Stationery dataset"
    positives: list[tuple[str, Path, list[str]]] = []
    negatives: list[tuple[str, Path, list[str]]] = []

    for img_path in sorted(base.glob("*.*")):
        if img_path.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            continue
        lbl_path = base / f"{img_path.stem}.txt"
        if not lbl_path.exists():
            continue
        lines = []
        had_other = False
        for raw in lbl_path.read_text(encoding="utf-8").splitlines():
            parts = raw.strip().split()
            if not parts:
                continue
            orig_cls = int(float(parts[0]))
            bbox = parse_yolo_line_to_bbox(parts)
            if not bbox:
                continue
            cx, cy, w, h = bbox
            if orig_cls == 0:  # pencil -> 1
                lines.append(f"1 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}")
            elif orig_cls == 1:  # eraser -> 2
                lines.append(f"2 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}")
            else:
                had_other = True
        if lines:
            positives.append((f"stat_{img_path.stem}", img_path, lines))
        elif had_other:
            negatives.append((f"stat_neg_{img_path.stem}", img_path, []))

    return positives, negatives[:25]


def main() -> None:
    rng = random.Random(RANDOM_SEED)
    print("1/4 Downloading Hugging Face pen & stationery datasets...")
    pen_hf = collect_sveldman_pens()
    stat_pos, stat_neg = collect_ehsaan_stationery()
    print(f"    SVeldman pens: {len(pen_hf)} | Stationery pencil/eraser: {len(stat_pos)} (+{len(stat_neg)} negatives)")

    print("2/4 Downloading Open Images V7 pen & eraser samples...")
    oi_samples = collect_openimages_samples(max_pens=44)
    print(f"    Open Images samples: {len(oi_samples)}")

    print("3/4 Downloading LVIS v1 (COCO) pen, pencil, eraser & background samples...")
    lvis_val, bg_val = collect_lvis_samples("val", max_per_class={0: 45, 1: 27, 2: 10}, max_negatives=15)
    lvis_train, bg_train = collect_lvis_samples("train", max_per_class={0: 95, 1: 110, 2: 60}, max_negatives=35)
    print(f"    LVIS val: {len(lvis_val)} | LVIS train: {len(lvis_train)}")

    all_bgs = bg_train + bg_val
    all_samples = pen_hf + stat_pos + stat_neg + oi_samples + lvis_train + lvis_val
    rng.shuffle(all_samples)

    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)

    # Stratified split: 82% train, 18% val
    val_cut = max(1, int(round(len(all_samples) * 0.18)))
    val_set = all_samples[:val_cut]
    train_set = all_samples[val_cut:]

    print("4/4 Writing YOLO26 train/val images, labels, and real-background composites...")
    stats = {"train": {0: 0, 1: 0, 2: 0, "neg": 0, "imgs": 0}, "val": {0: 0, 1: 0, 2: 0, "neg": 0, "imgs": 0}}

    for split_name, split_items in [("train", train_set), ("val", val_set)]:
        for stem, src_img, lines in split_items:
            dst_img = OUT_DIR / "images" / split_name / f"{stem}.jpg"
            dst_lbl = OUT_DIR / "labels" / split_name / f"{stem}.txt"
            if not verify_and_resize_image(src_img, dst_img):
                continue
            dst_lbl.parent.mkdir(parents=True, exist_ok=True)
            dst_lbl.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            stats[split_name]["imgs"] += 1
            if not lines:
                stats[split_name]["neg"] += 1
            for ln in lines:
                stats[split_name][int(ln.split()[0])] += 1

            # For studio white-background stationery images in train, add a real-room background composite
            # (especially boosts eraser & pencil webcam generalization in real rooms!)
            if split_name == "train" and stem.startswith("stat_") and lines and all_bgs:
                has_eraser = any(ln.startswith("2 ") for ln in lines)
                if has_eraser or rng.random() < 0.45:
                    bg_choice = rng.choice(all_bgs)
                    comp_img = OUT_DIR / "images" / "train" / f"{stem}_roombg.jpg"
                    comp_lbl = OUT_DIR / "labels" / "train" / f"{stem}_roombg.txt"
                    if composite_on_real_background(dst_img, bg_choice, comp_img):
                        comp_lbl.write_text("\n".join(lines) + "\n", encoding="utf-8")
                        stats["train"]["imgs"] += 1
                        for ln in lines:
                            stats["train"][int(ln.split()[0])] += 1

    print("Adding extra train-only images (Open Images train + remaining LVIS) ...")
    add_extra_training_samples(train_set, {s[0] for s in all_samples}, all_bgs, stats["train"])

    print("\nDataset ready at:", OUT_DIR)
    for sp in ("train", "val"):
        s = stats[sp]
        print(
            f"  {sp:5s}: {s['imgs']:4d} images | "
            f"pen={s[0]:3d} boxes, pencil={s[1]:3d} boxes, eraser={s[2]:3d} boxes, negatives={s['neg']:2d}"
        )


if __name__ == "__main__":
    main()
