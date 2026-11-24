"""作文批改：图片/文本 -> VLM 识别全文 -> 四维评分 + 佳句/病句点评 + 修改建议。

维度与权重（满分默认 100，可按 total_score 折算）：
- 立意与内容 30：切题、中心明确、材料充实
- 结构与条理 25：开头结尾、段落衔接、详略
- 语言表达 30：通顺、用词、修辞
- 书写与规范 15：错别字、标点、卷面（图片批改时评；纯文本时并入语言项）
结果入 essay_records，供历史回看与学情沉淀。
"""
import json
import logging

import httpx

import db
from grader import extract_json

logger = logging.getLogger("homework-grader.essay")

DIMS = [
    {"key": "content", "name": "立意与内容", "max": 30},
    {"key": "structure", "name": "结构与条理", "max": 25},
    {"key": "language", "name": "语言表达", "max": 30},
    {"key": "norms", "name": "书写与规范", "max": 15},
]


def available() -> bool:
    return db.available()


def _prompt(subject: str, total_score: float, grade_level: str, title: str,
            essay_text: str, has_images: bool) -> str:
    grade_hint = f"这是一名{grade_level}学生的作文。" if grade_level else ""
    title_hint = f"作文题目：{title}。" if title else "若图中可辨认出作文题目，请一并给出。"
    ocr_rule = ("请先仔细识别图片中的手写作文全文（以图片为准），" if has_images
                else "下面是老师粘贴的作文原文，")
    return f"""你是一位资深的{subject}老师，正在批改一篇学生作文。{grade_hint}{title_hint}
{ocr_rule}请完成批改并按要求输出。

评分维度（共 {total_score:.0f} 分）：
1. 立意与内容（30 分）：是否切题、中心是否明确、材料是否具体充实；
2. 结构与条理（25 分）：开头结尾、段落安排、过渡衔接、详略得当；
3. 语言表达（30 分）：语句通顺、用词准确、有无好词好句/修辞；
4. 书写与规范（15 分）：错别字、标点、卷面{'（依据图片书写情况）' if has_images else '（纯文本时按错别字与标点评，卷面给分说明写在 comment）'}。

点评要求：
- good：挑出 2~4 处亮点句（原文摘录 + 好在哪里）；
- bad：指出 3~6 处病句/问题句（原文摘录 + 问题类型 + 修改建议）；
- suggestions：给学生的 2~4 条具体可操作的改进建议；
- summary：面向家长/老师的总评 60~120 字，先肯定再建议，语气鼓励；
- 评分要拉开区分度：优秀 85+，良好 75~84，中等 60~74，待改进 <60，不要都给高分。

只输出一个 JSON 对象，不要任何其他文字：
{{"title": "<作文题目，识别不出给'未命名'>",
  "content": "<识别出的作文全文>",
  "dims": [{{"key": "content", "score": 24, "comment": "<该维度点评 40 字内>"}},
           {{"key": "structure", "score": 18, "comment": "..."}},
           {{"key": "language", "score": 22, "comment": "..."}},
           {{"key": "norms", "score": 12, "comment": "..."}}],
  "good": [{{"sentence": "<原文句子>", "why": "<好在哪里>"}}],
  "bad": [{{"sentence": "<原文句子>", "problem": "<问题类型>", "suggestion": "<修改建议>"}}],
  "suggestions": ["<建议1>", "<建议2>"],
  "summary": "<总评>"}}"""


def _norm(result: dict, total_score: float) -> dict:
    """归一化模型输出：维度对齐、分数兜底、截断长度。"""
    dims = []
    by_key = {}
    for d in (result.get("dims") or []):
        if isinstance(d, dict) and d.get("key"):
            by_key[str(d["key"])] = d
    total = 0.0
    for spec in DIMS:
        d = by_key.get(spec["key"], {})
        try:
            score = min(max(float(d.get("score") or 0), 0), spec["max"])
        except (TypeError, ValueError):
            score = round(spec["max"] * 0.6, 1)
        total += score
        dims.append({"key": spec["key"], "name": spec["name"], "max": spec["max"],
                     "score": round(score, 1),
                     "comment": str(d.get("comment") or "")[:120]})
    scale = total_score / 100.0 if total_score and total_score != 100 else 1.0
    good = [{"sentence": str(g.get("sentence") or "")[:200],
             "why": str(g.get("why") or "")[:120]}
            for g in (result.get("good") or [])[:4]]
    good = [g for g in good if g["sentence"]]
    bad = [{"sentence": str(b.get("sentence") or "")[:200],
            "problem": str(b.get("problem") or "")[:60],
            "suggestion": str(b.get("suggestion") or "")[:160]}
           for b in (result.get("bad") or [])[:6]]
    bad = [b for b in bad if b["sentence"]]
    return {
        "title": str(result.get("title") or "未命名")[:60],
        "content": str(result.get("content") or "")[:6000],
        "dims": dims,
        "score": round(total * scale, 1),
        "good": good, "bad": bad,
        "suggestions": [str(s).strip()[:120] for s in (result.get("suggestions") or [])[:4]
                        if str(s).strip()],
        "summary": str(result.get("summary") or "")[:300],
    }


async def grade_essay(images_b64: list[str], essay_text: str,
                      base_url: str, api_key: str, model: str,
                      subject: str = "语文", total_score: float = 100,
                      grade_level: str = "", title: str = "") -> dict:
    """批改一篇作文。images_b64 为 JPEG base64 列表（0 张时用 essay_text）。"""
    if not images_b64 and not (essay_text or "").strip():
        return {"error": "请上传作文照片或粘贴作文原文"}
    content: list = []
    for b64 in images_b64[:5]:
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    content.append({"type": "text", "text": _prompt(
        subject, total_score, grade_level, title, essay_text, bool(images_b64))})
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            json={"model": model, "messages": [{"role": "user", "content": content}],
                  "max_tokens": 3500, "temperature": 0.3},
            headers=headers, timeout=600)
    resp.raise_for_status()
    raw = str(resp.json()["choices"][0]["message"]["content"]).strip()
    return _norm(extract_json(raw), total_score)


# ---------------- 存储 ----------------

def save_essay(result: dict, student_id=None, class_id=None,
               subject: str = "语文", total_score: float = 100) -> int:
    return db.execute(
        "INSERT INTO essay_records(student_id, class_id, subject, title, total_score,"
        " score, dims, good, bad, suggestions, summary, content)"
        " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (student_id, class_id, subject, result["title"], total_score, result["score"],
         json.dumps(result["dims"], ensure_ascii=False),
         json.dumps(result["good"], ensure_ascii=False),
         json.dumps(result["bad"], ensure_ascii=False),
         json.dumps(result["suggestions"], ensure_ascii=False),
         result["summary"], result["content"]))


def list_essays(student_id: int | None = None, class_id: int | None = None,
                limit: int = 20) -> list[dict]:
    where, args = ["1=1"], []
    if student_id:
        where.append("e.student_id = %s")
        args.append(int(student_id))
    if class_id:
        where.append("e.class_id = %s")
        args.append(int(class_id))
    args.append(min(max(int(limit), 1), 100))
    return db.query(
        "SELECT e.id, e.subject, e.title, e.score, e.total_score, e.created_at,"
        " s.name AS student_name, c.name AS class_name"
        " FROM essay_records e"
        " LEFT JOIN students s ON s.id = e.student_id"
        " LEFT JOIN classes c ON c.id = e.class_id"
        f" WHERE {' AND '.join(where)}"
        " ORDER BY e.created_at DESC LIMIT %s", tuple(args))


def get_essay(essay_id: int) -> dict | None:
    rows = db.query(
        "SELECT e.*, s.name AS student_name, c.name AS class_name"
        " FROM essay_records e"
        " LEFT JOIN students s ON s.id = e.student_id"
        " LEFT JOIN classes c ON c.id = e.class_id"
        " WHERE e.id = %s", (essay_id,))
    if not rows:
        return None
    r = rows[0]
    for k in ("dims", "good", "bad", "suggestions"):
        try:
            r[k] = json.loads(r.pop(k) if isinstance(r[k], str) else "[]")
        except Exception:  # noqa: BLE001
            r[k] = []
    return r


def delete_essay(essay_id: int) -> None:
    db.execute("DELETE FROM essay_records WHERE id=%s", (essay_id,))
