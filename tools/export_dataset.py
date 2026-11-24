#!/usr/bin/env python3
"""
数据集导出：标注 JSON -> YOLO 检测格式

用法:
    python tools/export_dataset.py
    python tools/export_dataset.py --images data/raw --ann data/annotations --out data/dataset --val-ratio 0.15

输出结构（可直接打包上传到训练服务器）:
    data/dataset/
      images/train/*.jpg
      images/val/*.jpg
      labels/train/*.txt      # 每行: 0 cx cy w h（归一化 0~1）
      labels/val/*.txt
      data.yaml
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
CLASS_NAME = "problem"


def _collect(images_dir: Path, ann_dir: Path):
    """收集已标注样本：[(图片路径, [boxes])]。"""
    samples = []
    if not ann_dir.exists():
        return samples
    for jp in sorted(ann_dir.glob("*.json")):
        name = jp.stem  # 形如 "作业1.jpg"（标注文件是 <图名>.json）
        img = images_dir / name
        if not img.exists():
            img = None
            for ext in IMG_EXTS:
                cand = images_dir / (name + ext)
                if cand.exists():
                    img = cand
                    break
        if img is None:
            continue
        try:
            data = json.loads(jp.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        boxes = [b for b in (data.get("boxes") or []) if len(b) >= 4]
        if not boxes:
            continue
        samples.append((img, boxes, data))
    return samples


def _norm_boxes(boxes, W, H):
    """像素 xyxy -> YOLO 归一化 cx cy w h（带边界裁剪）。"""
    out = []
    if not W or not H:
        return out
    for b in boxes:
        x1, y1, x2, y2 = [float(v) for v in b[:4]]
        x1, x2 = min(x1, x2), max(x1, x2)
        y1, y2 = min(y1, y2), max(y1, y2)
        x1 = max(0.0, min(x1, W)); x2 = max(0.0, min(x2, W))
        y1 = max(0.0, min(y1, H)); y2 = max(0.0, min(y2, H))
        w, h = x2 - x1, y2 - y1
        if w < 4 or h < 4:  # 过小的框无意义
            continue
        out.append(((x1 + x2) / 2 / W, (y1 + y2) / 2 / H, w / W, h / H))
    return out


def _pil_size(p: Path):
    try:
        from PIL import Image

        with Image.open(p) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return (0, 0)


def export_dataset(images_dir: Path, ann_dir: Path, out_dir: Path,
                   val_ratio: float = 0.15, seed: int = 42,
                   clean: bool = True) -> dict:
    images_dir = Path(images_dir).resolve()
    ann_dir = Path(ann_dir).resolve()
    out_dir = Path(out_dir).resolve()

    samples = _collect(images_dir, ann_dir)
    if not samples:
        return {"train": 0, "val": 0, "boxes": 0, "dir": str(out_dir), "error": "没有已标注的图片"}

    # 固定随机种子，保证多次导出划分一致（避免训练/验证集泄漏）
    rng = random.Random(seed)
    rng.shuffle(samples)

    n = len(samples)
    n_val = max(1, round(n * val_ratio)) if n >= 3 else max(0, n - 1)
    n_val = min(n_val, n - 1) if n > 1 else 0
    val = samples[:n_val]
    train = samples[n_val:]

    if clean and out_dir.exists():
        for sub in ("images", "labels"):
            d = out_dir / sub
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)

    for split, items in (("train", train), ("val", val)):
        (out_dir / "images" / split).mkdir(parents=True, exist_ok=True)
        (out_dir / "labels" / split).mkdir(parents=True, exist_ok=True)
        for img, boxes, meta in items:
            W = meta.get("w") or _pil_size(img)[0]
            H = meta.get("h") or _pil_size(img)[1]
            norm = _norm_boxes(boxes, W, H)
            if not norm:
                continue
            shutil.copy2(img, out_dir / "images" / split / img.name)
            lines = [f"0 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}" for cx, cy, w, h in norm]
            (out_dir / "labels" / split / (img.stem + ".txt")).write_text(
                "\n".join(lines) + "\n", encoding="utf-8"
            )

    # data.yaml（path 用绝对路径；train.py 会自动纠正为实际目录）
    yaml = (
        f"path: {out_dir.as_posix()}\n"
        f"train: images/train\n"
        f"val: images/val\n"
        f"nc: 1\n"
        f"names:\n"
        f"  0: {CLASS_NAME}\n"
    )
    (out_dir / "data.yaml").write_text(yaml, encoding="utf-8")

    total_boxes = sum(len([b for b in _norm_boxes(bs, m.get("w") or _pil_size(i)[0],
                                                 m.get("h") or _pil_size(i)[1])])
                      for i, bs, m in samples)
    return {
        "train": len(train),
        "val": len(val),
        "boxes": total_boxes,
        "dir": str(out_dir),
    }


def main():
    ap = argparse.ArgumentParser(description="导出 YOLO 题目检测数据集")
    ap.add_argument("--images", default=str(ROOT / "data" / "raw"))
    ap.add_argument("--ann", default=str(ROOT / "data" / "annotations"))
    ap.add_argument("--out", default=str(ROOT / "data" / "dataset"))
    ap.add_argument("--val-ratio", type=float, default=0.15)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    st = export_dataset(Path(args.images), Path(args.ann), Path(args.out),
                        val_ratio=args.val_ratio, seed=args.seed)
    if st.get("error"):
        print("导出失败：", st["error"])
        return
    print(f"导出完成：训练 {st['train']} 张 / 验证 {st['val']} 张，共 {st['boxes']} 个框")
    print(f"输出目录：{st['dir']}")


if __name__ == "__main__":
    main()
