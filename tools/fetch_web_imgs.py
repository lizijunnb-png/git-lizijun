"""从 Bing 图片搜索抓取真实试卷/作业照片原图，存入 data/raw/web_*.jpg。

用法: python tools/fetch_web_imgs.py [每个关键词抓取数] (默认 12)
"""
import html as _html
import io
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "raw"

QUERIES = [
    "初中数学试卷 扫描件",
    "中考语文试卷 图片",
    "英语试卷 手写 答题",
    "物理试卷 期末 照片",
    "化学试卷 初三",
    "历史试卷 中考",
    "学生作业本 手写作业 照片",
    "答题卡 手写 填涂",
    "小学数学口算题 作业",
    "高中数学 试卷 拍照",
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
MURL_RE = re.compile(r'"murl":"(https?://[^"]+?\.(?:jpg|jpeg|png))"', re.I)


def search(query, want):
    q = urllib.parse.quote(query)
    url = f"https://cn.bing.com/images/search?q={q}&form=HDRSC2&first=1"
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept-Language": "zh-CN,zh;q=0.9"})
    html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    html = _html.unescape(html)  # Bing 页面内引号是 &quot; 转义，需先还原
    urls, seen = [], set()
    for m in MURL_RE.finditer(html):
        u = m.group(1)
        if u not in seen:
            seen.add(u)
            urls.append(u)
    return urls[:want * 2]


def download(u):
    req = urllib.request.Request(u, headers={"User-Agent": UA, "Referer": "https://cn.bing.com/"})
    resp = urllib.request.urlopen(req, timeout=15)
    clen = resp.headers.get("Content-Length")
    if clen and int(clen) > 8 * 1024 * 1024:   # 超大文件直接放弃
        return None
    data = resp.read(8 * 1024 * 1024)          # 读取上限，防慢速大文件卡死
    if len(data) < 25_000:      # 太小的是缩略图
        return None
    im = Image.open(io.BytesIO(data)).convert("RGB")
    w, h = im.size
    if w < 500 or h < 500 or h / w > 3 or w / h > 3:  # 过滤条状/超小图
        return None
    if max(w, h) > 2400:        # 限幅，避免超大图
        im.thumbnail((2400, 2400))
    return im


def main():
    want = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    saved = len(list(OUT.glob("web_*.jpg")))   # 续跑：从已有编号继续
    seen_hash = set()
    import hashlib

    for q in QUERIES:
        print(f"== {q} ==", flush=True)
        try:
            urls = search(q, want)
        except Exception as e:  # noqa: BLE001
            print("  搜索失败:", e, flush=True)
            continue
        ok = 0
        for u in urls:
            if ok >= want:
                break
            try:
                im = download(u)
            except Exception:  # noqa: BLE001
                continue
            if im is None:
                continue
            h = hashlib.md5(im.tobytes()).hexdigest()
            if h in seen_hash:
                continue
            seen_hash.add(h)
            name = f"web_{saved:04d}.jpg"
            im.save(OUT / name, quality=90)
            saved += 1
            ok += 1
            print(f"  [{saved}] {name} {im.size} <- {u[:60]}", flush=True)
        print(f"  本关键词保存 {ok} 张", flush=True)
    print(f"共保存 {saved} 张 -> {OUT}", flush=True)


if __name__ == "__main__":
    main()
