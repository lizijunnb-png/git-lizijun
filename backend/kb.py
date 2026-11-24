"""知识库模块：教材/讲义 RAG（向量检索）。

存储分工：
- 原始文件   -> backend/data/kb_files/（本地磁盘）
- 文档元数据 -> MySQL kb_docs（可删除重建）
- 语义切片   -> Qdrant 集合 hw_kb（192.168.2.44:6333，docker 持久化）
- 向量化     -> bge-m3（192.168.2.44:8004，vLLM --runner pooling --convert embed）

环境变量：HW_QDRANT_URL / HW_EMBED_URL / HW_EMBED_MODEL / HW_EMBED_DIM
"""
import logging
import os
import re
import uuid
from pathlib import Path

import httpx

from db import available as _db_available
from db import execute, query

logger = logging.getLogger("homework-grader.kb")

QDRANT_URL = os.environ.get("HW_QDRANT_URL", "http://192.168.2.44:6333")
EMBED_URL = os.environ.get("HW_EMBED_URL", "http://192.168.2.44:8004")
EMBED_MODEL = os.environ.get("HW_EMBED_MODEL", "BAAI/bge-m3")
EMBED_DIM = int(os.environ.get("HW_EMBED_DIM", "1024"))
COLLECTION = "hw_kb"

KB_DIR = Path(__file__).resolve().parent / "data" / "kb_files"
CHUNK_SIZE = 420       # 每片目标长度（字符）
CHUNK_OVERLAP = 60     # 相邻片重叠，防止语义被切断
TOP_K = 4

_SENT_SPLIT = re.compile(r"(?<=[。！？；!?;\n])")
# 控制字符 / 替换符 / 私有区（CID 字体提取常产生这三类垃圾）
_CTRL_RE = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f\ufffd\ue000-\uf8ff]")
# 方正/华光 CID 字体映射码：/G21 /G2E 这类（文字层坏字体的典型特征）
_CID_RE = re.compile(r"/G[0-9A-Fa-f]{2}")
# 汉字夹在全角数字/字母/数学符号中间（坏字体映射错字形态，如 犪－犫犪＋犫）
_SANDWICH_RE = re.compile(
    r"(?<=[０-９Ａ-Ｚａ-ｚ＋－－×÷．，])[\u4e00-\u9fff](?=[０-９Ａ-Ｚａ-ｚ＋－－×÷．])")
_FW_TABLE = {ord(c) + 0xFEE0: c for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"}
# 正常内容字符（常用汉字、ASCII、常用中英文标点）
_GOOD_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9，。！？；：、“”‘’（）《》【】,.:;!?(){}<>=+\-*/×÷±√πΔ°\s]")
# 孤立单字：两侧都不是汉字的单个汉字（OCR 公式乱码的典型形态）
_ISOLATED_RE = re.compile(r"(?<![\u4e00-\u9fff])[\u4e00-\u9fff](?![\u4e00-\u9fff])")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _sanitize(text: str) -> str:
    """去控制字符/替换符/私有区；CID 映射码转为垃圾占位；全角字母数字转半角。"""
    text = _CTRL_RE.sub("", text)
    text = _CID_RE.sub("\ue000", text)  # /Gxx -> PUA 占位，让 _garbage_ratio 计为垃圾
    return text.translate(_FW_TABLE)


def _is_bad_textlayer(text: str) -> bool:
    """页面文字层是否为坏字体（CID 码/映射错字），需要整页转 OCR。"""
    if len(_CID_RE.findall(text)) >= 3:
        return True
    return len(_SANDWICH_RE.findall(text)) >= 5


def _garbage_ratio(text: str) -> float:
    """非空白字符中『非常规内容字符』的占比。"""
    chars = [c for c in _sanitize(text) if not c.isspace()]
    if not chars:
        return 1.0
    return sum(1 for c in chars if not _GOOD_RE.match(c)) / len(chars)


def _ocr_noise_ratio(line: str) -> float:
    """一行文本中『孤立单字』占汉字总数的比例（公式乱码行通常 >0.5）。"""
    line = _sanitize(line)
    han = _CJK_RE.findall(line)
    if len(han) < 4:
        return 0.0
    return len(_ISOLATED_RE.findall(line)) / len(han)


def _clean_ocr_line(line: str) -> str:
    """清洗 OCR 单行：去掉怪字符；公式乱码行（孤立单字多/垃圾率高）整行丢弃。"""
    line = _sanitize(line).strip()
    if not line:
        return ""
    if _ocr_noise_ratio(line) > 0.5 or _garbage_ratio(line) > 0.5:
        return ""
    return line


def status() -> dict:
    """检查 Qdrant 与 Embedding 服务是否可达。"""
    qdrant, embed, err = False, False, ""
    try:
        r = httpx.get(f"{QDRANT_URL}/collections", timeout=5)
        qdrant = r.status_code == 200
    except Exception as e:  # noqa: BLE001
        err = f"Qdrant({QDRANT_URL}): {e}"
    try:
        r = httpx.post(f"{EMBED_URL.rstrip('/')}/v1/embeddings",
                       json={"model": EMBED_MODEL, "input": ["测试"]}, timeout=15)
        embed = r.status_code == 200
    except Exception as e:  # noqa: BLE001
        err += f"  Embedding({EMBED_URL}): {e}"
    return {"qdrant": qdrant, "embed": embed, "qdrant_url": QDRANT_URL,
            "embed_url": EMBED_URL, "model": EMBED_MODEL, "error": err}


def _embed(texts: list[str]) -> list[list[float]]:
    r = httpx.post(f"{EMBED_URL.rstrip('/')}/v1/embeddings",
                   json={"model": EMBED_MODEL, "input": texts}, timeout=120)
    r.raise_for_status()
    data = sorted(r.json()["data"], key=lambda d: d["index"])
    return [d["embedding"] for d in data]


def _ensure_collection():
    r = httpx.get(f"{QDRANT_URL}/collections/{COLLECTION}", timeout=10)
    if r.status_code == 200:
        return
    r = httpx.put(f"{QDRANT_URL}/collections/{COLLECTION}", timeout=30, json={
        "vectors": {"size": EMBED_DIM, "distance": "Cosine"}})
    r.raise_for_status()
    logger.info("已创建 Qdrant 集合 %s（%d 维）", COLLECTION, EMBED_DIM)


def _parse_pdf(path: Path) -> str:
    """PDF 解析：逐页提取文字层并检测质量；坏页（扫描/坏 CID 字体）逐页 OCR 兜底。

    注意不能只看总字数：有些 PDF 文字层是坏字体，提取出大量 \\u0000 / 私有区
    字符，长度够但全是乱码，必须按页检测『有效字符率』。
    """
    import pymupdf

    good, bad_idx = [], []
    with pymupdf.open(str(path)) as doc:
        n_pages = len(doc)
        for i in range(n_pages):
            raw = doc[i].get_text() or ""
            text = _sanitize(raw)
            chars = [c for c in text if not c.isspace()]
            valid = sum(1 for c in chars if _GOOD_RE.match(c))
            # 有效字符充足且占比高、且无 CID 映射特征 -> 文字层可用
            if (len(chars) >= 30 and valid / len(chars) >= 0.85
                    and not _is_bad_textlayer(raw)):
                good.append(text)
            else:
                bad_idx.append(i)
        if len(bad_idx) <= n_pages * 0.2:  # 少数坏页 -> 坏页 OCR 补齐
            for i in bad_idx:
                t = _ocr_page(doc, i)
                if t:
                    good.append(t)
            logger.info("PDF %s: %d/%d 页文字层可用，%d 页走 OCR",
                        path.name, n_pages - len(bad_idx), n_pages, len(bad_idx))
            return "\n".join(good)
    # 坏页过多 -> 整本 OCR（文字层基本不可信）
    logger.info("PDF %s 文字层过薄（坏页 %d/%d），整本 OCR", path.name, len(bad_idx), n_pages)
    return _ocr_pdf(path)


def _ocr_page(doc, i: int) -> str:
    """OCR 单页：渲染 200 DPI 灰度 -> RapidOCR -> 乱码行清洗。"""
    import pymupdf
    from PIL import Image

    from ocr import ocr_image

    zoom = 200 / 72
    pix = doc[i].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom),
                            colorspace=pymupdf.csGRAY)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    blocks = ocr_image(img)
    lines = [_clean_ocr_line(b.get("text") or "") for b in blocks]
    return "\n".join(ln for ln in lines if ln)


def _ocr_pdf(path: Path, max_pages: int = 200) -> str:
    """扫描版 PDF：逐页 OCR（200 DPI），带公式乱码行过滤。"""
    import pymupdf

    parts = []
    with pymupdf.open(str(path)) as doc:
        n = min(len(doc), max_pages)
        for i in range(n):
            text = _ocr_page(doc, i)
            if text:
                parts.append(text)
        if len(doc) > max_pages:
            parts.append(f"（文档超过 {max_pages} 页，仅 OCR 前 {max_pages} 页）")
    return "\n".join(parts)


def _parse_docx(path: Path) -> str:
    import docx
    d = docx.Document(str(path))
    return "\n".join(p.text for p in d.paragraphs if p.text.strip())


def _parse_file(path: Path, suffix: str) -> str:
    if suffix == ".pdf":
        return _parse_pdf(path)
    if suffix == ".docx":
        return _parse_docx(path)
    return path.read_text(encoding="utf-8", errors="ignore")


def _chunk(text: str) -> list[str]:
    """按句子边界切片，每片约 CHUNK_SIZE 字，相邻片带重叠；乱码片直接丢弃。"""
    sents = [s.strip() for s in _SENT_SPLIT.split(_sanitize(text)) if s.strip()]
    # 句子级过滤：OCR 公式乱码句（无标点的孤立单字+数字串）在合并前丢弃
    sents = [s for s in sents
             if _ocr_noise_ratio(s) <= 0.5 and _garbage_ratio(s) <= 0.5]
    chunks, cur = [], ""
    for s in sents:
        if len(cur) + len(s) > CHUNK_SIZE and cur:
            chunks.append(cur.strip())
            cur = cur[-CHUNK_OVERLAP:] if CHUNK_OVERLAP else ""
        cur += s
        while len(cur) > CHUNK_SIZE * 2:  # 超长句子硬切
            chunks.append(cur[:CHUNK_SIZE].strip())
            cur = cur[CHUNK_SIZE - CHUNK_OVERLAP:]
    if cur.strip():
        chunks.append(cur.strip())
    out = []
    for c in chunks:
        if len(c) < 20:
            continue
        if (_garbage_ratio(c) > 0.15 or _ocr_noise_ratio(c) > 0.45
                or len(_SANDWICH_RE.findall(c)) >= 3):
            logger.debug("丢弃乱码切片: %s...", c[:30])
            continue
        out.append(c)
    return out


def add_doc(title: str, subject: str, grade: str, filename: str,
            content: bytes) -> dict:
    """上传文档：存盘 -> 解析 -> 切片 -> 向量化 -> 入库。"""
    # 浏览器可能传 C:\fakepath\xxx.pdf 这类带路径的名字，统一取纯文件名
    filename = Path((filename or "").replace("\\", "/")).name or "doc.txt"
    suffix = Path(filename).suffix.lower()
    if suffix not in (".pdf", ".docx", ".txt", ".md"):
        return {"error": "仅支持 PDF / DOCX / TXT / MD 文件"}
    if len(content) > 50 * 1024 * 1024:
        return {"error": "文件超过 50MB"}
    # 未给标题（或纯空白）时统一用文件名做标题
    title = (title or "").strip() or Path(filename).stem or "未命名文档"

    KB_DIR.mkdir(parents=True, exist_ok=True)
    doc_id = execute(
        "INSERT INTO kb_docs(title, subject, grade, filename, status)"
        " VALUES(%s,%s,%s,%s,'processing')",
        (title[:128], subject or "", grade or "", filename[:255]))

    path = KB_DIR / f"doc{doc_id}_{re.sub(r'[\\\\/:*?\"<>|]', '_', filename)[:80]}"
    path.write_bytes(content)
    try:
        text = _parse_file(path, suffix)
        chunks = _chunk(text)
        if not chunks:
            raise ValueError("文档解析后没有可用文本（文字层提取与 OCR 均无结果，请检查文件是否损坏）")
        _ensure_collection()
        vectors = _embed(chunks)
        points = [{"id": str(uuid.uuid4()),
                   "vector": vec,
                   "payload": {"doc_id": doc_id, "title": title[:128],
                               "subject": subject or "", "grade": grade or "",
                               "chunk_idx": i, "text": c[:800]}}
                  for i, (c, vec) in enumerate(zip(chunks, vectors))]
        r = httpx.put(f"{QDRANT_URL}/collections/{COLLECTION}/points?wait=true",
                      json={"points": points}, timeout=120)
        r.raise_for_status()
        execute("UPDATE kb_docs SET chunk_cnt=%s, status='ok' WHERE id=%s",
                (len(chunks), doc_id))
        return {"id": doc_id, "chunks": len(chunks)}
    except Exception as e:  # noqa: BLE001
        logger.warning("知识库入库失败 doc%d: %s", doc_id, e)
        execute("UPDATE kb_docs SET status='failed' WHERE id=%s", (doc_id,))
        path.unlink(missing_ok=True)
        return {"error": f"入库失败：{e}"}


def reingest(doc_id: int) -> dict:
    """用最新解析逻辑原地重建已入库文档的向量（无需重新上传）。
    依赖原始文件仍保存在 KB_DIR。"""
    rows = query("SELECT id, title, subject, grade, filename, status"
                 " FROM kb_docs WHERE id=%s", (doc_id,))
    if not rows:
        return {"error": f"文档不存在: {doc_id}"}
    row = rows[0]
    files = list(KB_DIR.glob(f"doc{doc_id}_*"))
    if not files:
        return {"error": f"原始文件已删除，无法重建: doc{doc_id}"}
    path = files[0]
    suffix = path.suffix.lower()
    try:
        # 先删旧切片
        try:
            httpx.post(f"{QDRANT_URL}/collections/{COLLECTION}/points/delete",
                       json={"filter": {"must": [
                           {"key": "doc_id", "match": {"value": doc_id}}]}},
                       timeout=60).raise_for_status()
        except Exception as e:  # noqa: BLE001
            logger.warning("重建时删除旧切片失败 doc%d: %s", doc_id, e)
        text = _parse_file(path, suffix)
        chunks = _chunk(text)
        if not chunks:
            raise ValueError("重建后没有可用文本")
        _ensure_collection()
        vectors = _embed(chunks)
        points = [{"id": str(uuid.uuid4()),
                   "vector": vec,
                   "payload": {"doc_id": doc_id, "title": row["title"],
                               "subject": row["subject"], "grade": row["grade"],
                               "chunk_idx": i, "text": c[:800]}}
                  for i, (c, vec) in enumerate(zip(chunks, vectors))]
        r = httpx.put(f"{QDRANT_URL}/collections/{COLLECTION}/points?wait=true",
                      json={"points": points}, timeout=120)
        r.raise_for_status()
        execute("UPDATE kb_docs SET chunk_cnt=%s, status='ok' WHERE id=%s",
                (len(chunks), doc_id))
        return {"id": doc_id, "chunks": len(chunks)}
    except Exception as e:  # noqa: BLE001
        logger.warning("知识库重建失败 doc%d: %s", doc_id, e)
        execute("UPDATE kb_docs SET status='failed' WHERE id=%s", (doc_id,))
        return {"error": f"重建失败：{e}"}


def list_docs() -> list:
    if not _db_available():
        return []
    try:
        return query("SELECT id, title, subject, grade, filename, chunk_cnt,"
                     " status, created_at FROM kb_docs ORDER BY id DESC")
    except Exception:  # noqa: BLE001
        return []


def clean_garbage_chunks(dry_run: bool = False) -> dict:
    """扫描 Qdrant 全部切片，删除乱码切片（历史脏数据清理）。"""
    from math import ceil

    scanned, bad_ids = 0, []
    offset = None
    while True:
        body = {"limit": 256, "with_payload": True}
        if offset:
            body["offset"] = offset
        r = httpx.post(f"{QDRANT_URL}/collections/{COLLECTION}/points/scroll",
                       json=body, timeout=60)
        r.raise_for_status()
        points = r.json().get("result", {}).get("points") or []
        if not points:
            break
        offset = r.json()["result"].get("next_page_offset")
        for p in points:
            scanned += 1
            text = (p.get("payload") or {}).get("text") or ""
            if (_garbage_ratio(text) > 0.15 or _ocr_noise_ratio(text) > 0.45
                    or len(_SANDWICH_RE.findall(text)) >= 3):
                bad_ids.append(p["id"])
        if not offset:
            break
    deleted = 0
    if not dry_run and bad_ids:
        for i in range(0, len(bad_ids), 200):
            batch = bad_ids[i:i + 200]
            httpx.post(f"{QDRANT_URL}/collections/{COLLECTION}/points/delete",
                       json={"points": batch}, timeout=60).raise_for_status()
            deleted += len(batch)
    return {"scanned": scanned, "garbage": len(bad_ids), "deleted": deleted}


def delete_doc(doc_id: int) -> dict:
    """删除文档：Qdrant 切片 + 磁盘文件 + MySQL 元数据。"""
    try:
        httpx.post(f"{QDRANT_URL}/collections/{COLLECTION}/points/delete",
                   json={"filter": {"must": [
                       {"key": "doc_id", "match": {"value": doc_id}}]}},
                   timeout=60).raise_for_status()
    except Exception as e:  # noqa: BLE001
        logger.warning("Qdrant 删除切片失败 doc%d: %s", doc_id, e)
    rows = query("SELECT filename FROM kb_docs WHERE id=%s", (doc_id,))
    execute("DELETE FROM kb_docs WHERE id=%s", (doc_id,))
    if rows:
        for f in KB_DIR.glob(f"doc{doc_id}_*"):
            f.unlink(missing_ok=True)
    return {"deleted": True}


def search(query_text: str, subject: str = "", top_k: int = TOP_K) -> list:
    """语义检索知识库片段。"""
    _ensure_collection()
    vec = _embed([query_text])[0]
    flt = None
    if subject:
        flt = {"must": [{"key": "subject", "match": {"value": subject}}]}
    body = {"vector": vec, "limit": top_k, "with_payload": True}
    if flt:
        body["filter"] = flt
    r = httpx.post(f"{QDRANT_URL}/collections/{COLLECTION}/points/search",
                   json=body, timeout=60)
    r.raise_for_status()
    out = []
    for p in r.json().get("result") or []:
        pay = p.get("payload") or {}
        out.append({"score": round(p.get("score", 0), 3),
                    "text": pay.get("text"), "title": pay.get("title"),
                    "subject": pay.get("subject"), "chunk_idx": pay.get("chunk_idx")})
    return out


def kb_context(query_text: str, subject: str = "", top_k: int = TOP_K) -> str:
    """供 AI 提示词注入的教材参考块；服务不可用时返回空串（不阻断生成）。"""
    try:
        hits = search(query_text, subject, top_k)
    except Exception as e:  # noqa: BLE001
        logger.warning("知识库检索失败（跳过教材参考）: %s", e)
        return ""
    if not hits:
        return ""
    lines = []
    for i, h in enumerate(hits, 1):
        lines.append(f"[片段{i}·{h['title']}]\n{h['text']}")
    return "以下是本校教材的相关内容摘录，生成内容须与其知识点口径一致：\n" + "\n\n".join(lines)
