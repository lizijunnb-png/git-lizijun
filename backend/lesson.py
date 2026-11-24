"""教案生成模块：两种方式 ——
- prompt：提示词生成（老师输入课题/知识点/参数）
- weak_class / weak_student：弱项分析生成（基于学习档案的薄弱知识点统计，
  数据管道与「AI 教学分析」相同，不依赖试卷扫描质量）

生成策略：教案主体与配套练习题分两次请求（避免单次输出过长被截断），
结果合并为一条 lesson_plans 记录，支持历史回看。
"""
import json
import logging

import httpx

from archive import _fmt_records, _fmt_tags, class_report, student_report
from grader import extract_json

logger = logging.getLogger("homework-grader.lesson")

_WEAK_POINT_GUIDE = """教学侧重要求：
- 教学导入与例题选取优先围绕上述高频出错的知识点切入，体现「以错定教」；
- 教学过程里安排针对薄弱点的对比辨析/纠错环节；
- 练习题必须重点覆盖上述薄弱知识点，每个薄弱 tag 至少对应一道题。"""


def _weak_context(scope: str, ref_id: int, subject: str) -> dict:
    """弱项分析上下文：复用学习档案统计 + 老师手动录入的掌握情况。"""
    import mastery as mastery_mod
    if scope == "weak_class":
        rep = class_report(ref_id, subject)
        if rep.get("error"):
            raise ValueError(rep["error"])
        name = rep["class"]["name"]
        where, args = "r.class_id=%s", (ref_id,)
        if subject:
            where += " AND r.subject=%s"
            args = (ref_id, subject)
        manual = mastery_mod.class_weak_summary(ref_id, subject)
        body = (f"【班级】{name}（{subject or '全科'}）\n"
                f"【批改记录（最近在前）】\n{_fmt_records(rep['records'])}\n\n"
                f"【薄弱知识点（错误归因聚合）】\n{_fmt_tags(rep['weak_tags'])}\n\n"
                f"【老师手动确认的薄弱点】\n{manual or '- 暂无'}\n\n"
                f"【集体出现问题】\n" + ("\n".join(
                    f"- {t['tag']}：{t['stu_cnt']} 名学生共错 {t['wrong_cnt']} 处"
                    for t in rep["collective"]) or "- 暂无"))
        weak_tags = [t["tag"] for t in rep["weak_tags"][:6]]
        collective = [t["tag"] for t in rep["collective"][:4]]
    else:
        rep = student_report(ref_id, subject)
        if rep.get("error"):
            raise ValueError(rep["error"])
        stu = rep["student"]
        where, args = "r.student_id=%s", (ref_id,)
        if subject:
            where += " AND r.subject=%s"
            args = (ref_id, subject)
        manual = mastery_mod.student_weak_summary(ref_id, subject)
        name = stu["name"]
        body = (f"【学生】{stu['name']}（{stu['class_name']} · {subject or '全科'}）\n"
                f"【批改记录（最近在前）】\n{_fmt_records(rep['records'])}\n\n"
                f"【薄弱知识点（错误归因聚合）】\n{_fmt_tags(rep['weak_tags'])}\n\n"
                f"【老师手动确认的薄弱点】\n{manual or '- 暂无'}")
        weak_tags = [t["tag"] for t in rep["weak_tags"][:6]]
        collective = []
    return {"name": name, "body": body, "weak_tags": weak_tags,
            "collective": collective, "sig_where": where, "sig_args": args}


def _plan_prompt(subject: str, grade: str, topic: str, duration: int,
                 extra_req: str, weak: dict | None, kb_block: str = "") -> str:
    weak_block = ""
    focus = ""
    if weak:
        weak_block = f"\n以下是该班级/学生的作业批改统计数据：\n\n{weak['body']}\n\n{_WEAK_POINT_GUIDE}\n"
        focus = "，侧重点必须覆盖上述薄弱知识点"
    kb_text = ""
    if kb_block:
        kb_text = f"\n{kb_block}\n（教案的知识点表述、术语与例题选材以上述教材摘录为准）\n"
    return f"""你是一位经验丰富的{subject}教师，为{grade or '相应年级'}学生设计一份{duration}分钟的教案。
课题：{topic or '请依据统计数据中的薄弱知识点自拟最恰当的课题'}。{weak_block}{kb_text}

要求：
1. 教学目标从「知识与技能 / 过程与方法 / 情感态度与价值观」三个维度各写一条；
2. 教学过程分 4~6 个环节（如导入/新授/练习/小结），各环节时间合计约 {duration} 分钟，
   每个环节写明教师活动、学生活动、设计意图（各 1~2 句，具体可操作）；
3. 分层作业分基础/提高/挑战三层，各 1~2 项；{focus}
4. 额外要求：{extra_req or '无'}。

只输出一个 JSON 对象，不要任何其他文字：
{{"analysis": "教材内容分析，80字内",
  "goals": {{"knowledge": "...", "ability": "...", "emotion": "..."}},
  "key_points": ["教学重点1", "..."],
  "difficulties": ["教学难点1", "..."],
  "preparation": ["课前准备1", "..."],
  "process": [{{"stage": "环节名", "minutes": 5, "teacher": "...", "students": "...", "intent": "..."}}],
  "board": {{
    "title": "板书主标题（即课题，可带副标题）",
    "layout": "columns 或 tree 或 steps（分栏对照选 columns，知识点层层展开选 tree，流程推演选 steps）",
    "sections": [{{"heading": "板块小标题，如 一、定义", "points": ["该板块要写在黑板上的要点，一条一行，尽量短（20字内）"]}}],
    "notes": "板书使用说明（如用不同颜色标注重点、箭头连线怎么画），40字内"
  }},
  "homework": {{"basic": ["..."], "improve": ["..."], "challenge": ["..."]}}}}

板书要求：sections 控制在 2~4 个板块，每条 points 不超过 5 条，
要能在真实黑板上写下来（短句、符号、公式），不要写成长段落。"""


def _exercise_prompt(subject: str, grade: str, topic: str, plan: dict,
                     weak: dict | None) -> str:
    weak_block = ""
    if weak:
        weak_block = f"\n学生薄弱知识点：{'、'.join(weak['weak_tags']) or '无统计'}。" \
                     f"练习题必须重点覆盖这些薄弱知识点。\n"
    return f"""你是{subject}命题老师。刚完成{grade or '相应年级'}「{topic}」的教案，教学重点：
{'；'.join(plan.get('key_points', [])[:3])}
教学难点：{'；'.join(plan.get('difficulties', [])[:3])}
{weak_block}
请出配套练习题共 9 道：基础题 4 道、提高题 3 道、拓展题 2 道。要求：
1. 题目类型适合{subject}（如填空/选择/解答），题干完整、表述严谨无歧义；
2. 每题给出参考答案、解题思路解析（1~2 句）、考查知识点、难度（易/中/难）；
3. 基础题对应教学重点，提高题综合重点+难点，拓展题适当延伸。

只输出一个 JSON 对象：
{{"exercises": [{{"layer": "基础", "stem": "题干", "answer": "参考答案",
  "analysis": "解析", "point": "考查知识点", "difficulty": "易"}}]}}"""


async def _llm_json(base_url: str, api_key: str, model: str, prompt: str,
                    max_tokens: int = 3000) -> dict:
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
               "max_tokens": max_tokens, "temperature": 0.4}
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    messages = list(payload["messages"])
    async with httpx.AsyncClient() as client:
        for attempt in (1, 2):
            payload["messages"] = messages
            resp = await client.post(f"{base_url.rstrip('/')}/v1/chat/completions",
                                     json=payload, headers=headers, timeout=600)
            resp.raise_for_status()
            ch = resp.json()["choices"][0]
            raw = str((ch.get("message") or {}).get("content") or "").strip()
            if ch.get("finish_reason") == "length":
                raise ValueError(
                    f"输出被 max_tokens={max_tokens} 截断（JSON 没写完就停了）。"
                    "请调大 max_tokens、或精简生成要求后重试")
            try:
                return extract_json(raw)
            except (json.JSONDecodeError, ValueError) as e:
                if attempt == 1:
                    # 第一次失败：把原输出喂回去让模型自修一次（小模型写长 JSON
                    # 偶发引号未转义/格式漂移，自修成功率较高；修不了再抛）
                    logger.warning("教案 JSON 解析失败(%s)，发起自修重试；原文前120字: %s",
                                   e, raw[:120].replace("\n", " "))
                    messages.append({"role": "assistant", "content": raw})
                    messages.append({"role": "user", "content":
                                     "你上面的输出不是合法 JSON（常见原因：字符串中的双引号未转义、"
                                     "多了文字或代码块标记）。请重新输出修正后的完整 JSON——"
                                     "只输出 JSON 本身，不要任何解释文字、不要 markdown 代码块。"})
                    continue
                logger.error("教案 JSON 自修后仍解析失败: %s | 原文前300字: %s",
                             e, raw[:300].replace("\n", " "))
                raise


def _norm_board(raw) -> dict:
    """板书归一化：结构化 {title, layout, sections[{heading, points}], notes}。

    兼容旧数据：board 为纯字符串时按行拆成单板块。
    """
    if isinstance(raw, dict):
        layout = str(raw.get("layout") or "columns")[:10]
        if layout not in ("columns", "tree", "steps"):
            layout = "columns"
        sections = []
        for s in (raw.get("sections") or [])[:4]:
            if isinstance(s, str):
                s = {"heading": "", "points": [s]}
            if not isinstance(s, dict):
                continue
            pts = [str(x).strip()[:60] for x in (s.get("points") or []) if str(x).strip()][:6]
            heading = str(s.get("heading") or "")[:30]
            if pts or heading:
                sections.append({"heading": heading, "points": pts})
        title = str(raw.get("title") or "")[:80]
        notes = str(raw.get("notes") or "")[:80]
        if sections or title:
            return {"title": title, "layout": layout, "sections": sections, "notes": notes}
        raw = ""

    text = str(raw or "").strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return {"title": "", "layout": "columns", "sections": [], "notes": ""}
    title = lines[0][:80] if len(lines) > 1 else ""
    points = lines[1:] if title else lines
    return {"title": title, "layout": "columns",
            "sections": [{"heading": "", "points": [p[:60] for p in points[:8]]}],
            "notes": ""}


def _board_text(b) -> str:
    """板书转纯文本（复制/打印用）。兼容旧记录：b 可能是纯文本字符串。"""
    if isinstance(b, str):
        lines = [x.strip() for x in b.split("\n") if x.strip()]
        return "\n".join(lines) or "—"
    if not isinstance(b, dict):
        return "—"
    lines = []
    if b.get("title"):
        lines.append(b["title"])
    for s in b.get("sections") or []:
        if s.get("heading"):
            lines.append(s["heading"])
        lines += [f"  · {pt}" for pt in s.get("points") or []]
    if b.get("notes"):
        lines.append(f"（板书说明：{b['notes']}）")
    return "\n".join(lines) or "—"


def _norm_plan(d: dict) -> dict:
    return {
        "analysis": str(d.get("analysis") or "")[:500],
        "goals": {
            "knowledge": str((d.get("goals") or {}).get("knowledge") or "")[:200],
            "ability": str((d.get("goals") or {}).get("ability") or "")[:200],
            "emotion": str((d.get("goals") or {}).get("emotion") or "")[:200],
        },
        "key_points": [str(x) for x in (d.get("key_points") or [])][:6],
        "difficulties": [str(x) for x in (d.get("difficulties") or [])][:6],
        "preparation": [str(x) for x in (d.get("preparation") or [])][:8],
        "process": [{
            "stage": str(p.get("stage") or "环节")[:20],
            "minutes": int(p.get("minutes") or 0),
            "teacher": str(p.get("teacher") or "")[:300],
            "students": str(p.get("students") or "")[:300],
            "intent": str(p.get("intent") or "")[:200],
        } for p in (d.get("process") or [])][:8],
        "board": _norm_board(d.get("board")),
        "homework": {
            "basic": [str(x) for x in ((d.get("homework") or {}).get("basic") or [])][:4],
            "improve": [str(x) for x in ((d.get("homework") or {}).get("improve") or [])][:4],
            "challenge": [str(x) for x in ((d.get("homework") or {}).get("challenge") or [])][:4],
        },
    }


def _norm_exercises(d: dict) -> list:
    out = []
    for e in (d.get("exercises") or []):
        out.append({
            "layer": str(e.get("layer") or "基础")[:6],
            "stem": str(e.get("stem") or "")[:500],
            "answer": str(e.get("answer") or "")[:300],
            "analysis": str(e.get("analysis") or "")[:300],
            "point": str(e.get("point") or "")[:60],
            "difficulty": str(e.get("difficulty") or "中")[:4],
        })
    return out[:12]


async def generate_lesson(mode: str, subject: str, grade: str, topic: str,
                          duration: int, extra_req: str,
                          base_url: str, api_key: str, model: str,
                          ref_id: int | None = None,
                          save_fn=None) -> dict:
    """生成教案+习题。weak_* 模式时 ref_id 必填。save_fn(content dict) -> id 由调用方提供入库。"""
    weak = None
    if mode.startswith("weak"):
        if not ref_id:
            raise ValueError("弱项分析模式必须选择班级或学生")
        weak = _weak_context(mode, ref_id, subject)
        if not topic.strip():
            topic = ""
    # 教材参考（知识库 RAG）：检索失败/服务不可用时不阻断生成
    kb_block = ""
    try:
        import kb as kb_mod
        kb_block = kb_mod.kb_context(topic or (weak or {}).get("name", ""), subject)
    except Exception as e:  # noqa: BLE001
        logger.warning("知识库模块不可用（跳过教材参考）: %s", e)
    plan_d = await _llm_json(base_url, api_key, model,
                             _plan_prompt(subject, grade, topic, duration,
                                          extra_req, weak, kb_block))
    plan = _norm_plan(plan_d)
    ex_d = await _llm_json(base_url, api_key, model,
                           _exercise_prompt(subject, grade, topic or (weak or {}).get("name", ""),
                                            plan, weak), max_tokens=2500)
    exercises = _norm_exercises(ex_d)

    content = {"plan": plan, "exercises": exercises,
               "weak_tags": (weak or {}).get("weak_tags", []),
               "mode": mode}
    lesson_id = save_fn(content) if save_fn else None
    return {"id": lesson_id, **content}


def plan_to_text(content: dict, meta: dict) -> str:
    """把结构化教案转成纯文本（前端复制用）。兼容旧格式记录（字段缺失/类型不符时容错）。"""
    if not isinstance(content, dict):
        return str(content)
    p = content.get("plan") or {}
    if not isinstance(p, dict):
        return str(p)
    lines = [f"教案：{meta.get('topic') or meta.get('name', '')}（{meta.get('subject')} · {meta.get('grade')} · {meta.get('duration')}分钟）"]
    if content.get("weak_tags"):
        lines.append("【生成依据的薄弱知识点】" + "、".join(content["weak_tags"]))
    g = p.get("goals") or {}
    lines.append(f"一、教材分析\n{p.get('analysis', '')}")
    lines.append(f"二、教学目标\n1. 知识与技能：{g.get('knowledge', '')}\n2. 过程与方法：{g.get('ability', '')}\n3. 情感态度与价值观：{g.get('emotion', '')}")
    lines.append("三、教学重点\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(p.get("key_points") or [], 1)))
    lines.append("四、教学难点\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(p.get("difficulties") or [], 1)))
    if p.get("preparation"):
        lines.append("五、课前准备\n" + "；".join(p["preparation"]))
    lines.append("六、教学过程")
    total = 0
    for i, s in enumerate(p.get("process") or [], 1):
        if not isinstance(s, dict):
            continue
        total += s.get("minutes") or 0
        lines.append(f"（{i}）{s.get('stage', '环节')}（{s.get('minutes') or 0}分钟）\n  教师活动：{s.get('teacher', '')}\n  学生活动：{s.get('students', '')}\n  设计意图：{s.get('intent', '')}")
    lines.append(f"七、板书设计\n{_board_text(p.get('board'))}")
    h = p.get("homework") or {}
    if not isinstance(h, dict):
        h = {}
    lines.append("八、分层作业\n" + "\n".join(
        f"{name}：{'；'.join(items)}" for name, items in
        (("基础", h.get("basic") or []), ("提高", h.get("improve") or []), ("挑战", h.get("challenge") or [])) if items))
    lines.append(f"九、配套练习题（合计约 {total} 分钟课堂环节 + 课后练习）")
    for i, e in enumerate(content.get("exercises") or [], 1):
        if not isinstance(e, dict):
            continue
        lines.append(f"{i}.［{e.get('layer', '')}·{e.get('difficulty', '')}］{e.get('stem', '')}\n   答案：{e.get('answer', '')}\n   解析：{e.get('analysis', '')}（考查：{e.get('point', '')}）")
    return "\n".join(lines)
