#!/usr/bin/env python3
"""
题目框标注工具（本地运行，零第三方依赖）

用法:
    python tools/label.py                # 默认标注 data/raw，端口 8300
    python tools/label.py --port 8301
    python tools/label.py --images D:/作业图

打开浏览器访问 http://127.0.0.1:8300 即可：
- 空白处拖拽画一个"题目框"（一道题一个框）
- 拖框内移动、拖角点缩放、Delete 删除、Ctrl+D 复制、方向键微调
- 改动自动保存到 data/annotations/<图名>.json
- 点「OCR 预标注」用现有 OCR 结果生成初始框，你只做修正
- 点「导出数据集」生成 YOLO 格式训练集到 data/dataset

标注原则（决定模型学什么）：
    一道题的完整区域 = 题号 + 题干 + 学生解答，包含它占的全部行。
    不要把两道题圈进一个框，也不要把一题拆成多个框。
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(TOOLS))

IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("label-tool")

# 运行期配置（main 中覆盖）
CFG = {
    "images": ROOT / "data" / "raw",
    "ann": ROOT / "data" / "annotations",
    "out": ROOT / "data" / "dataset",
    "val_ratio": 0.15,
}

_SIZE_CACHE: dict[str, tuple[int, int]] = {}
_PRELABEL = {"running": False, "total": 0, "done": 0, "error": ""}
_OCR_LOCK = threading.Lock()


# ---------------------------------------------------------------- 工具函数
def _natural_key(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def list_images() -> list[Path]:
    d: Path = CFG["images"]
    if not d.exists():
        return []
    files = [p for p in d.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS]
    return sorted(files, key=_natural_key)


def ann_path(name: str) -> Path:
    return CFG["ann"] / (name + ".json")


def load_ann(name: str) -> dict:
    p = ann_path(name)
    if not p.exists():
        return {"boxes": []}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d.get("boxes"), list):
            d["boxes"] = []
        return d
    except Exception:  # noqa: BLE001
        logger.warning("标注文件损坏，忽略: %s", p)
        return {"boxes": []}


def save_ann(name: str, data: dict) -> None:
    CFG["ann"].mkdir(parents=True, exist_ok=True)
    payload = {
        "image": name,
        "w": data.get("w"),
        "h": data.get("h"),
        "boxes": [[float(v) for v in b[:4]] for b in data.get("boxes", []) if len(b) >= 4],
    }
    ann_path(name).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def image_size(p: Path) -> tuple[int, int]:
    if p.name in _SIZE_CACHE:
        return _SIZE_CACHE[p.name]
    try:
        from PIL import Image

        with Image.open(p) as im:
            size = im.size
    except Exception:  # noqa: BLE001
        size = (0, 0)
    _SIZE_CACHE[p.name] = size
    return size


def prelabel_one(p: Path) -> list[list[int]]:
    """用现有 OCR 流水线生成初始题目框（供人工修正）。"""
    from PIL import Image

    from ocr import ocr_image, segment_problems

    with _OCR_LOCK:
        with Image.open(p) as im:
            im = im.convert("RGB")
            blocks = ocr_image(im)
    probs = segment_problems(blocks, page=1)
    W, H = image_size(p)
    boxes = []
    for pr in probs:
        b = [int(round(v)) for v in pr["box"]]
        b[0] = max(0, b[0]); b[1] = max(0, b[1])
        b[2] = min(W, b[2]); b[3] = min(H, b[3])
        if b[2] - b[0] > 8 and b[3] - b[1] > 8:
            boxes.append(b)
    return boxes


def prelabel_model_one(p: Path) -> list[list[int]]:
    """用训练好的 YOLO 检测模型生成初始题目框（比 OCR 预标注更贴合题目区域）。"""
    from PIL import Image

    import detector

    if detector.get_detector() is None:
        raise RuntimeError("未找到 models/problem_det.onnx，模型预标注不可用")
    with _OCR_LOCK:
        with Image.open(p) as im:
            boxes = detector.detect(im.convert("RGB"), conf_thr=0.30)
    W, H = image_size(p)
    out = []
    for b in boxes:
        bx = [int(round(v)) for v in b[:4]]
        bx[0] = max(0, bx[0]); bx[1] = max(0, bx[1])
        bx[2] = min(W, bx[2]); bx[3] = min(H, bx[3])
        if bx[2] - bx[0] > 8 and bx[3] - bx[1] > 8:
            out.append(bx)
    return out


# ---------------------------------------------------------------- HTTP 服务
class Handler(BaseHTTPRequestHandler):
    server_version = "LabelTool/1.0"

    def log_message(self, fmt, *args):  # 静音默认访问日志
        logger.debug("%s - %s", self.address_string(), fmt % args)

    # ---------- 响应辅助 ----------
    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, ctype: str):
        try:
            data = path.read_bytes()
        except Exception:  # noqa: BLE001
            self._json({"error": "文件不存在"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _resolve_image(self, raw_name: str) -> Path | None:
        name = unquote(raw_name)
        p = CFG["images"] / name
        # 防目录穿越：必须真实位于图片目录下
        try:
            p = p.resolve()
            p.relative_to(CFG["images"].resolve())
        except Exception:  # noqa: BLE001
            return None
        return p if p.exists() and p.is_file() else None

    def _body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    # ---------- GET ----------
    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                self._file(TOOLS / "label_ui.html", "text/html; charset=utf-8")
                return

            if path == "/api/images":
                items = []
                for p in list_images():
                    ann = load_ann(p.name)
                    w, h = image_size(p)
                    items.append({
                        "name": p.name,
                        "w": w, "h": h,
                        "n_boxes": len(ann.get("boxes") or []),
                    })
                self._json(items)
                return

            if path.startswith("/api/img/"):
                p = self._resolve_image(path[len("/api/img/"):])
                if not p:
                    self._json({"error": "图片不存在"}, 404)
                    return
                ctype = "image/jpeg"
                if p.suffix.lower() == ".png":
                    ctype = "image/png"
                elif p.suffix.lower() == ".webp":
                    ctype = "image/webp"
                elif p.suffix.lower() == ".bmp":
                    ctype = "image/bmp"
                self._file(p, ctype)
                return

            if path.startswith("/api/ann/"):
                name = unquote(path[len("/api/ann/"):])
                self._json(load_ann(name))
                return

            if path == "/api/prelabel_status":
                self._json(dict(_PRELABEL))
                return

            if path == "/api/info":
                self._json({
                    "images_dir": str(CFG["images"]),
                    "ann_dir": str(CFG["ann"]),
                    "out_dir": str(CFG["out"]),
                })
                return

            self._json({"error": "未知接口"}, 404)
        except Exception as e:  # noqa: BLE001
            logger.error("GET %s 失败: %s\n%s", path, e, traceback.format_exc())
            self._json({"error": str(e)}, 500)

    # ---------- POST ----------
    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path.startswith("/api/ann/"):
                name = unquote(path[len("/api/ann/"):])
                data = self._body_json()
                save_ann(name, data)
                self._json({"ok": True, "n": len(data.get("boxes") or [])})
                return

            if path.startswith("/api/rotate/"):
                name = unquote(path[len("/api/rotate/"):])
                p = self._resolve_image(name)
                if not p:
                    self._json({"error": "图片不存在"}, 404)
                    return
                data = self._body_json()
                deg = 90 if int(data.get("deg") or 90) >= 0 else -90  # 默认顺时针90
                try:
                    from PIL import Image

                    with Image.open(p) as im:
                        W0, H0 = im.size
                        if deg == 90:
                            im2 = im.transpose(Image.Transpose.ROTATE_270)   # 顺时针90°
                        else:
                            im2 = im.transpose(Image.Transpose.ROTATE_90)    # 逆时针90°
                        fmt = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG",
                               "webp": "WEBP", "bmp": "BMP"}.get(p.suffix.lower().lstrip("."), "JPEG")
                        if fmt == "JPEG" and im2.mode != "RGB":
                            im2 = im2.convert("RGB")
                        im2.save(p, format=fmt, quality=92)
                    W1, H1 = im2.size
                except Exception as e:  # noqa: BLE001
                    logger.error("旋转失败 %s: %s", name, e)
                    self._json({"error": f"旋转失败: {e}"})
                    return

                # 已有标注框同步旋转到新坐标系
                ann = load_ann(name)
                boxes = ann.get("boxes") or []
                if deg == 90:      # (x,y) -> (H0-y, x)
                    nb = [[H0 - b[3], b[0], H0 - b[1], b[2]] for b in boxes]
                else:              # 逆时针: (x,y) -> (y, W0-x)
                    nb = [[b[1], W0 - b[2], b[3], W0 - b[0]] for b in boxes]
                save_ann(name, {"boxes": nb, "w": W1, "h": H1})
                _SIZE_CACHE.pop(name, None)
                self._json({"ok": True, "w": W1, "h": H1})
                return

            if path.startswith("/api/prelabel/"):
                name = unquote(path[len("/api/prelabel/"):])
                p = self._resolve_image(name)
                if not p:
                    self._json({"error": "图片不存在"}, 404)
                    return
                try:
                    boxes = prelabel_one(p)
                except Exception as e:  # noqa: BLE001
                    logger.error("预标注失败 %s: %s", name, e)
                    self._json({"error": f"OCR 预标注失败: {e}", "boxes": []})
                    return
                self._json({"boxes": boxes})
                return

            if path.startswith("/api/model_prelabel/"):
                name = unquote(path[len("/api/model_prelabel/"):])
                p = self._resolve_image(name)
                if not p:
                    self._json({"error": "图片不存在"}, 404)
                    return
                try:
                    boxes = prelabel_model_one(p)
                except Exception as e:  # noqa: BLE001
                    logger.error("模型预标注失败 %s: %s", name, e)
                    self._json({"error": f"模型预标注失败: {e}", "boxes": []})
                    return
                self._json({"boxes": boxes})
                return

            if path == "/api/prelabel_all":
                mode = (self._body_json().get("mode") or "ocr").lower()
                fn = prelabel_model_one if mode == "model" else prelabel_one
                if _PRELABEL["running"]:
                    self._json({"ok": False, "error": "批量预标注进行中"})
                    return
                targets = [p for p in list_images() if not (load_ann(p.name).get("boxes") or [])]
                _PRELABEL.update(running=True, total=len(targets), done=0, error="")
                threading.Thread(target=_prelabel_worker, args=(targets, fn), daemon=True).start()
                logger.info("开始批量预标注（%s），共 %d 张", mode, len(targets))
                self._json({"ok": True, "total": len(targets)})
                return

            if path == "/api/export":
                import export_dataset as exporter

                st = exporter.export_dataset(
                    CFG["images"], CFG["ann"], CFG["out"], val_ratio=CFG["val_ratio"]
                )
                if st.get("train", 0) + st.get("val", 0) == 0:
                    self._json({"error": "没有已标注的图片，先画几个框再导出"})
                    return
                self._json(st)
                return

            self._json({"error": "未知接口"}, 404)
        except Exception as e:  # noqa: BLE001
            logger.error("POST %s 失败: %s\n%s", path, e, traceback.format_exc())
            self._json({"error": str(e)}, 500)


def _prelabel_worker(targets: list[Path], fn=None):
    fn = fn or prelabel_one
    for p in targets:
        try:
            boxes = fn(p)
            if boxes:
                w, h = image_size(p)
                save_ann(p.name, {"boxes": boxes, "w": w, "h": h})
        except Exception as e:  # noqa: BLE001
            logger.warning("预标注失败 %s: %s", p.name, e)
            _PRELABEL["error"] = str(e)
        finally:
            _PRELABEL["done"] += 1
    _PRELABEL["running"] = False
    logger.info("批量预标注完成：%d 张", _PRELABEL["done"])


def main():
    ap = argparse.ArgumentParser(description="题目框标注工具")
    ap.add_argument("--images", default=str(ROOT / "data" / "raw"), help="原始图片目录")
    ap.add_argument("--ann", default=str(ROOT / "data" / "annotations"), help="标注 JSON 输出目录")
    ap.add_argument("--out", default=str(ROOT / "data" / "dataset"), help="YOLO 数据集输出目录")
    ap.add_argument("--val-ratio", type=float, default=0.15, help="验证集比例")
    ap.add_argument("--port", type=int, default=8300)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    CFG["images"] = Path(args.images).resolve()
    CFG["ann"] = Path(args.ann).resolve()
    CFG["out"] = Path(args.out).resolve()
    CFG["val_ratio"] = args.val_ratio

    CFG["images"].mkdir(parents=True, exist_ok=True)
    CFG["ann"].mkdir(parents=True, exist_ok=True)

    n = len(list_images())
    logger.info("图片目录: %s（%d 张）", CFG["images"], n)
    logger.info("标注目录: %s", CFG["ann"])
    logger.info("打开浏览器访问: http://%s:%d", "127.0.0.1" if args.host == "0.0.0.0" else args.host, args.port)

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("标注工具已停止")


if __name__ == "__main__":
    main()
