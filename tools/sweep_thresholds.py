#!/usr/bin/env python3
"""
检测阈值扫描工具：同一张图在不同 conf 阈值 / TTA 开关下的检测框可视化对比。

用法:
    python tools/sweep_thresholds.py 图1.jpg 图2.jpg
    python tools/sweep_thresholds.py data/raw/*.jpg --confs 0.25,0.35,0.45,0.55
    python tools/sweep_thresholds.py 图1.jpg --tta            # 对比 TTA 开启效果

输出:
    data/sweep/<图名>_c<阈值>.jpg   画好检测框的标注图（红框+置信度）
    控制台打印每组配置的框数，方便选定 HW_DET_CONF / HW_DET_TTA 环境变量值。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from PIL import Image, ImageDraw  # noqa: E402

import detector  # noqa: E402


def draw_boxes(im: Image.Image, boxes, color=(230, 30, 30)) -> Image.Image:
    out = im.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    for b in boxes:
        x1, y1, x2, y2, c = b[:5]
        d.rectangle([x1, y1, x2, y2], outline=color, width=4)
        d.text((x1 + 4, max(y1 - 16, 2)), f"{c:.2f}", fill=color)
    return out


def main():
    ap = argparse.ArgumentParser(description="检测阈值扫描")
    ap.add_argument("images", nargs="+", help="待扫描的图片路径")
    ap.add_argument("--confs", default="0.25,0.35,0.45,0.55",
                    help="逗号分隔的置信度阈值列表")
    ap.add_argument("--tta", action="store_true", help="开启 TTA（letterbox+stretch 融合）")
    ap.add_argument("--out", default=str(ROOT / "data" / "sweep"), help="输出目录")
    args = ap.parse_args()

    confs = [float(v) for v in args.confs.split(",") if v.strip()]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if detector.get_detector() is None:
        print("未找到 models/problem_det.onnx，无法扫描")
        return
    print(f"模型已加载（TTA={'开' if args.tta else '关'}），输出目录: {out_dir}\n")

    for raw in args.images:
        p = Path(raw)
        if not p.exists():
            print(f"[跳过] 找不到 {p}")
            continue
        with Image.open(p) as im:
            im = im.convert("RGB")
            stem = p.stem[:40]
            print(f"== {p.name} ==")
            for cf in confs:
                boxes = detector.detect(im, conf_thr=cf, tta=args.tta)
                out = draw_boxes(im, boxes)
                name = f"{stem}_c{cf:g}{'_tta' if args.tta else ''}.jpg"
                out.save(out_dir / name, quality=88)
                print(f"  conf={cf:g}: {len(boxes)} 框 -> {name}")
            print()


if __name__ == "__main__":
    main()
