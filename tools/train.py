#!/usr/bin/env python3
"""
题目检测模型训练脚本（在 GPU 服务器上运行）

用法:
    python tools/train.py --data data/dataset/data.yaml
    python tools/train.py --data data/dataset/data.yaml --model yolov8m.pt --imgsz 1024 --epochs 150
    python tools/train.py --data data/dataset/data.yaml --device cpu   # 无 GPU 时

流程: 训练 YOLO 检测"一道题"的区域 -> 自动把 best 权重导出为 ONNX
      -> 把 best.onnx 拷回本机 backend/models/problem_det.onnx 即可接入批改服务。
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def fix_yaml_path(data_yaml: Path) -> None:
    """把 data.yaml 的 path 改为该文件所在目录（消除本机/服务器路径差异）。

    用纯文本正则改写，不依赖 PyYAML（服务器精简环境可能未装）。
    """
    import re

    text = data_yaml.read_text(encoding="utf-8")
    new_path = data_yaml.parent.resolve().as_posix()
    if re.search(r"^path\s*:", text, re.M):
        text = re.sub(r"^path\s*:.*$", f"path: {new_path}", text, flags=re.M)
    else:
        text = f"path: {new_path}\n" + text
    data_yaml.write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="训练题目检测模型 (YOLO)")
    ap.add_argument("--data", default=str(ROOT / "data" / "dataset" / "data.yaml"),
                    help="data.yaml 路径")
    ap.add_argument("--model", default="yolov8s.pt",
                    help="基础模型: yolov8n.pt(最快) / yolov8s.pt(推荐) / yolov8m.pt(更准)")
    ap.add_argument("--epochs", type=int, default=120)
    ap.add_argument("--imgsz", type=int, default=960,
                    help="作业图文字较小，建议 960~1280；显存不够就降到 640")
    ap.add_argument("--batch", type=int, default=0, help="0=自动")
    ap.add_argument("--device", default="0", help="GPU id / cpu")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--no-export", action="store_true", help="跳过 ONNX 导出")
    args = ap.parse_args()

    try:
        from ultralytics import YOLO
    except ImportError:
        print("缺少 ultralytics，请先安装：")
        print("  pip install ultralytics    # 会自动带上 torch（CUDA 版需按官网命令安装）")
        raise SystemExit(1)

    data_yaml = Path(args.data).resolve()
    if not data_yaml.exists():
        print(f"找不到 {data_yaml}——请先在本机标注并导出数据集，把 data/dataset 整个目录上传到服务器。")
        raise SystemExit(1)

    fix_yaml_path(data_yaml)

    kw = dict(
        data=str(data_yaml),
        epochs=args.epochs,
        imgsz=args.imgsz,
        device=args.device,
        workers=args.workers,
        # 作业图片量小：较强数据增广有助泛化； mosaic 保持默认，关闭会导致小目标增广缺失的两项
        degrees=5.0,          # 轻微旋转（手机拍摄歪斜）
        perspective=0.0005,   # 轻微透视
        fliplr=0.0,           # 关闭水平翻转（题目有方向性，翻转会让模型困惑）
        patience=40,          # 早停
        seed=42,
        project=str(ROOT / "runs"),
        name="problem_det",
        exist_ok=True,
    )
    if args.batch:
        kw["batch"] = args.batch

    print(f"开始训练: model={args.model} imgsz={args.imgsz} epochs={args.epochs} device={args.device}")
    model = YOLO(args.model)
    model.train(**kw)

    best = Path(model.trainer.best)
    print(f"\n训练完成，最优权重: {best}")

    if not args.no_export:
        print("导出 ONNX ...")
        onnx_path = Path(model.export(format="onnx", imgsz=args.imgsz, opset=12, simplify=True))
        target = ROOT / "models" / "problem_det.onnx"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(onnx_path, target)
        print(f"已复制到: {target}")
        print("\n下一步：把该 best.onnx 拷回本机 E:/AI/homework-grader/models/problem_det.onnx，")
        print("重启批改服务(8100)后自动生效（后端只依赖 onnxruntime，无需 torch）。")


if __name__ == "__main__":
    main()

# 测试新建分支