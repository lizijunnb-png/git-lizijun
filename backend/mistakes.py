"""错题本 + 举一反三。

数据来源：grade_items（批改时为错题落盘裁剪图 + OCR 文字，见 main._persist_mistake_assets）。
- 错题列表：按学生/班级/科目/错因筛选
- 题目还原：VLM 把错题裁剪图转写成干净的题目文本（缓存到 grade_items.q_clean）
- 举一反三：检索知识库教材片段 + LLM 生成变式题（存 mistake_variants，可追溯）
"""
import base64
import io
import json
import logging
from pathlib import Path

import httpx

import db
from grader import extract_json

logger = logging.getLogger("homework-grader.mistakes")

MISTAKE_DIR = Path(__file__).resolve().parent / "data" / "mistakes"


def available() -> bool:
    return db.available()


# ---------------- 错题列表 ----------------

def list_mistakes(student_id: int | None = None, class_id: int | None = None,
                  subject: str = "", tag: str = "", limit: int = 100) -> list[dict]:
    where, args = ["gi.correct = 0", "gi.hidden = 0"], []
    if student_id:
        where.append("r.student_id = %s")
        args.append(int(student_id))
    if class_id:
        where.append("r.class_id = %s")
        args.append(int(class_id))
    if subject:
        where.append("r.subject = %s")
        args.append(subject)
    if tag:
        where.append("gi.tag = %s")
        args.append(tag)
    args.append(min(max(int(limit), 1), 500))
    return db.query(
        "SELECT gi.id, gi.problem_no, gi.tag, gi.comment, gi.q_text, gi.q_clean, gi.img_path,"
        " r.id AS record_id, r.subject, r.batch_name, r.created_at,"
        " s.name AS student_name, c.name AS class_name"
        " FROM grade_items gi"
        " JOIN grade_records r ON r.id = gi.record_id"
        " LEFT JOIN students s ON s.id = r.student_id"
        " LEFT JOIN classes c ON c.id = r.class_id"
        f" WHERE {' AND '.join(where)}"
        " ORDER BY r.created_at DESC, gi.id DESC LIMIT %s", tuple(args))


def tags_summary(student_id: int | None = None, class_id: int | None = None,
                 subject: str = "") -> list[dict]:
    """错因分布（筛选项 + 概览用）。"""
    where, args = ["gi.correct = 0", "gi.hidden = 0", "gi.tag != ''", "gi.tag != '无'"], []
    if student_id:
        where.append("r.student_id = %s")
        args.append(int(student_id))
    if class_id:
        where.append("r.class_id = %s")
        args.append(int(class_id))
    if subject:
        where.append("r.subject = %s")
        args.append(subject)
    return db.query(
        "SELECT gi.tag, COUNT(*) AS cnt FROM grade_items gi"
        " JOIN grade_records r ON r.id = gi.record_id"
        f" WHERE {' AND '.join(where)}"
        " GROUP BY gi.tag ORDER BY cnt DESC LIMIT 20", tuple(args))


def get_item(item_id: int) -> dict | None:
    rows = db.query(
        "SELECT gi.*, r.subject, r.batch_name, r.created_at,"
        " s.name AS student_name, c.name AS class_name"
        " FROM grade_items gi"
        " JOIN grade_records r ON r.id = gi.record_id"
        " LEFT JOIN students s ON s.id = r.student_id"
        " LEFT JOIN classes c ON c.id = r.class_id"
        " WHERE gi.id = %s", (item_id,))
    return rows[0] if rows else None


def item_image(item_id: int) -> Path | None:
    """错题裁剪图路径（不存在返回 None）。"""
    rows = db.query("SELECT img_path FROM grade_items WHERE id=%s", (item_id,))
    if not rows or not rows[0].get("img_path"):
        return None
    p = MISTAKE_DIR / rows[0]["img_path"]
    return p if p.exists() else None


def delete_item(item_id: int) -> dict:
    """移出错题本（软删除：hidden=1）。

    不物理删除 grade_items 记录——它同时是批改报告的明细数据，物理删会
    影响学生报告的统计；隐藏后错题本/错因分布/变式题均不再显示。
    """
    rows = db.query("SELECT id FROM grade_items WHERE id=%s", (item_id,))
    if not rows:
        return {"error": "错题不存在"}
    db.execute("UPDATE grade_items SET hidden=1 WHERE id=%s", (item_id,))
    db.execute("DELETE FROM mistake_variants WHERE item_id=%s", (item_id,))
    return {"deleted": True}


def delete_items(ids: list[int]) -> dict:
    """批量移出错题本（软删除，同 delete_item）。"""
    ids = [int(i) for i in ids if str(i).strip().isdigit() or isinstance(i, int)]
    if not ids:
        return {"error": "未选择错题"}
    ph = ",".join(["%s"] * len(ids))
    db.execute(f"UPDATE grade_items SET hidden=1 WHERE id IN ({ph})", tuple(ids))
    db.execute(f"DELETE FROM mistake_variants WHERE item_id IN ({ph})", tuple(ids))
    return {"deleted": len(ids)}


def add_manual(subject: str, q_text: str, problem_no: str = "", tag: str = "",
               comment: str = "", student_id: int | None = None,
               class_id: int | None = None) -> dict:
    """手动录入错题（自动圈题覆盖不到的场景：整卷、口头讲评、外来试卷等）。

    落一条 grade_records(manual=1) + 一条 grade_items，报告统计会排除 manual 记录，
    因此不会污染平均分/批改次数等指标，但错题本、错因分布、举一反三照常可用。
    """
    q_text = (q_text or "").strip()
    if not q_text:
        return {"error": "题目内容不能为空"}
    subject = (subject or "").strip() or "通用"
    no = (problem_no or "").strip()[:32] or "手动"
    tag = (tag or "").strip()[:32]
    comment = (comment or "").strip()[:255]
    rid = db.execute(
        "INSERT INTO grade_records(student_id, class_id, subject, batch_name,"
        " total_problems, wrong_problems, score, overall, manual)"
        " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (int(student_id) if student_id else None, int(class_id) if class_id else None,
         subject, "手动录入", 1, 1, 0, "", 1))
    iid = db.execute(
        "INSERT INTO grade_items(record_id, problem_no, correct, tag, comment, q_text)"
        " VALUES(%s,%s,%s,%s,%s,%s)",
        (rid, no, 0, tag, comment, q_text))
    return {"id": iid, "record_id": rid, "problem_no": no, "subject": subject}


# ---------------- 题目还原（干净题目文本） ----------------

_RESTORE_PROMPT = """你是老师的助手。图片是一道学生作业题的裁剪图（含印刷题目与学生手写作答）。
请把图片中的题目转写成一段干净的纯文本：
1. 只保留题目本身（含条件、图形的文字描述），去掉学生手写的作答、演算笔迹、批改圈注；
2. 若图形无法用文字描述，用一句话概括图形要素（如"如图，三角形ABC中……"）；
3. 保留原题号；文字规范、通顺，不要解释，不要输出其他内容。"""


async def restore_question(item_id: int, base_url: str, api_key: str, model: str) -> dict:
    """VLM 把裁剪图转写成干净题目文本，缓存到 q_clean。"""
    item = get_item(item_id)
    if not item:
        return {"error": "错题不存在"}
    if (item.get("q_clean") or "").strip():
        return {"question": item["q_clean"], "cached": True}
    img_path = item_image(item_id)
    if not img_path:
        return {"error": "该错题没有保存原图（批改时生成的错题才有），无法还原"}
    b64 = base64.b64encode(img_path.read_bytes()).decode()
    content = [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        {"type": "text", "text": _RESTORE_PROMPT},
    ]
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            json={"model": model,
                  "messages": [{"role": "user", "content": content}],
                  "max_tokens": 500, "temperature": 0.1},
            headers=headers, timeout=300)
        resp.raise_for_status()
        text = str(resp.json()["choices"][0]["message"]["content"]).strip()
    text = text.strip("` \n")
    if text.startswith("题目："):
        text = text[3:].strip()
    if not text or len(text) < 4:
        return {"error": "题目还原失败（识别内容过短），请重试"}
    db.execute("UPDATE grade_items SET q_clean=%s WHERE id=%s", (text[:2000], item_id))
    return {"question": text, "cached": False}


# ---------------- 举一反三（变式题） ----------------

def _variants_prompt(item: dict, question: str, kb_block: str, count: int) -> str:
    return f"""你是一位经验丰富的{item.get('subject') or '通用'}老师。下面是一名学生做错的一道题：

【题目】{question}
【错因归类】{item.get('tag') or '未归类'}
【批改点评】{item.get('comment') or ''}
{f'{chr(10)}【教材相关内容摘录（出题口径以此为准）】{chr(10)}{kb_block}' if kb_block else ''}

请围绕同一知识点出 {count} 道"举一反三"变式题，要求：
1. 考查的核心知识点与原题一致，但情境/数据/问法要有变化（可包含一道逆向问法）；
2. 难度与原题相当或略低（学生刚做错，先建立信心），第一道最简单；
3. 每道题给出完整参考答案与简要解析（针对学生易错点点拨）；
4. 题目表述规范，与教材口径一致。

只输出一个 JSON 对象，不要任何其他文字：
{{"kp": "<本题考查的知识点名称，15字内>",
  "variants": [
    {{"question": "<题目>", "answer": "<参考答案>", "analysis": "<解析与点拨，60字内>"}}
  ]}}"""


def list_variants(item_id: int, limit: int = 10) -> list[dict]:
    if not available():
        return []
    rows = db.query(
        "SELECT id, content, model, created_at FROM mistake_variants"
        " WHERE item_id=%s ORDER BY id DESC LIMIT %s", (item_id, min(limit, 50)))
    for r in rows:
        try:
            r["data"] = json.loads(r.pop("content") or "{}")
        except Exception:  # noqa: BLE001
            r["data"] = {}
    return rows


async def generate_variants(item_id: int, base_url: str, api_key: str, model: str,
                            count: int = 3) -> dict:
    """举一反三：教材检索 + LLM 生成变式题，结果落库存溯。"""
    item = get_item(item_id)
    if not item:
        return {"error": "错题不存在"}
    count = min(max(int(count), 1), 6)

    # 题目文本：优先已还原的干净题目，其次 OCR 原文；都没有则先还原
    question = (item.get("q_clean") or "").strip() or (item.get("q_text") or "").strip()
    if not question:
        r = await restore_question(item_id, base_url, api_key, model)
        if r.get("error"):
            return r
        question = r["question"]
        item["q_clean"] = question

    # 教材 RAG：按题目文本检索相关片段
    kb_block = ""
    try:
        import kb
        kb_block = kb.kb_context(question[:80], item.get("subject") or "", top_k=3)
    except Exception as e:  # noqa: BLE001
        logger.info("教材检索跳过（知识库不可用）: %s", e)

    prompt = _variants_prompt(item, question, kb_block, count)
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            json={"model": model,
                  "messages": [{"role": "user", "content": prompt}],
                  "max_tokens": 3000, "temperature": 0.4},
            headers=headers, timeout=600)
        resp.raise_for_status()
        raw = str(resp.json()["choices"][0]["message"]["content"]).strip()
    data = extract_json(raw)
    variants = []
    for v in (data.get("variants") or [])[:count]:
        q = str(v.get("question") or "").strip()
        if not q:
            continue
        variants.append({"question": q,
                         "answer": str(v.get("answer") or "").strip(),
                         "analysis": str(v.get("analysis") or "").strip()})
    if not variants:
        return {"error": "生成的变式题为空，请重试"}

    payload = {"kp": str(data.get("kp") or item.get("tag") or ""),
               "question": question, "variants": variants}
    if available():
        db.execute("INSERT INTO mistake_variants(item_id, content, model) VALUES(%s,%s,%s)",
                   (item_id, json.dumps(payload, ensure_ascii=False), model[:64]))
    return payload
