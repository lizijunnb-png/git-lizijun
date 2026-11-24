"""验证 vLLM 部署的判错模型是否真的能"看到"图片。

用法：
    python tools/test_vlm_vision.py [--base http://192.168.2.121:8001] [--model <模型id>] [--key <api_key>]

实验：
  1. 纯图探针：生成一张写着大数字的图片，问模型"图中数字是什么"——
     答对 = 视觉链路通；答错/胡说 = 模型没在处理图片（或部署的是纯文本模型）。
  2. 真实裁剪图探针：取 data/raw 里一张真实试卷图的中央裁剪，
     让模型转述看到的内容，人工比对是否符合。
"""
import argparse
import base64
import glob
import io
import json
import sys
from pathlib import Path

import httpx
from PIL import Image, ImageDraw


def b64_of(im: Image.Image, quality: int = 85) -> str:
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


def chat(client: httpx.Client, base: str, model: str, key: str,
         prompt: str, b64: str | None) -> str:
    if b64:
        content = [{"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]
    else:
        content = prompt
    resp = client.post(
        f"{base.rstrip('/')}/v1/chat/completions",
        json={"model": model, "messages": [{"role": "user", "content": content}],
              "max_tokens": 200, "temperature": 0.0},
        headers={"Authorization": f"Bearer {key}"} if key else {},
        timeout=120,
    )
    if resp.status_code >= 400:
        return f"<HTTP {resp.status_code}> {resp.text[:300]}"
    return resp.json()["choices"][0]["message"]["content"].strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://192.168.2.121:8001")
    ap.add_argument("--model", default="")
    ap.add_argument("--key", default="")
    args = ap.parse_args()


    with httpx.Client() as c:
        # 0) 列出服务端模型，未指定时取第一个
        r = c.get(f"{args.base.rstrip('/')}/v1/models", timeout=15)
        ids = [m["id"] for m in r.json().get("data", [])]
        model = args.model or (ids[0] if ids else "")
        print(f"服务端模型列表: {ids}\n使用: {model}\n")

        # 1) 纯图探针：两张不同数字的图，两次提问
        for n in (42, 87):
            im = Image.new("RGB", (400, 200), (255, 255, 255))
            d = ImageDraw.Draw(im)
            d.text((120, 60), str(n), fill=(200, 0, 0), font_size=110)
            ans = chat(c, args.base, model, args.key,
                       "图片中手写的红色数字是什么？只回答数字本身。", b64_of(im))
            print(f"[探针1-{n}] 模型回答: {ans!r}  -> {'✓ 看得见' if str(n) in ans else '✗ 看不见'}")

        # 2) 真实试卷图裁剪：让模型转述，人工核对
        cands = sorted(glob.glob(str(Path(__file__).parent.parent / "data/raw/*.jpg")))
        if cands:
            im = Image.open(cands[0]).convert("RGB")
            W, H = im.size
            crop = im.crop((0, 0, W, H // 2)).resize((1280, round(H / 2 * 1280 / W)))
            ans = chat(c, args.base, model, args.key,
                       "请转述这张图片里的文字内容（前50字即可）。", b64_of(crop))
            print(f"\n[探针2] 真实图({Path(cands[0]).name} 上半页)转述:\n{ans[:300]}")


if __name__ == "__main__":
    sys.exit(main())
