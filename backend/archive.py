"""学习档案业务层：批改结果入库 + 班级/科目/学生三维分析。

设计要点：
- 每次批改 = 一条 grade_records + N 条 grade_items（逐题结果含错误标签 tag）；
- 学生未填时 student_id/class_id 为 NULL，仍入科目维度的统计；
- 「集体出现问题」= 同班同科目同一 tag 的错误 ≥3 处且涉及 ≥2 名学生；
- 建议先用规则模板生成（确定性、零成本），后续可叠加 LLM 润色。
"""
import json
import logging

from db import available as _db_available
from db import execute, query, transaction

logger = logging.getLogger("homework-grader")


def available() -> bool:
    """MySQL 是否可用。批改主流程先用它判断，不可用则跳过入库。"""
    try:
        return _db_available()
    except Exception as e:  # noqa: BLE001  兜底：任何异常都不该影响批改
        logger.warning("学习档案不可用: %s", e)
        return False

# 集体问题判定阈值
COLLECTIVE_MIN_WRONG = 3   # 同一标签最少错误数
COLLECTIVE_MIN_STU = 2     # 最少涉及学生数
TREND_N = 5                # 趋势对比取最近批次数


def ensure_class(name: str) -> int:
    rows = query("SELECT id FROM classes WHERE name=%s", (name,))
    if rows:
        return rows[0]["id"]
    return execute("INSERT INTO classes(name) VALUES(%s)", (name,))


def ensure_student(class_id: int, name: str) -> int:
    rows = query("SELECT id FROM students WHERE class_id=%s AND name=%s",
                 (class_id, name))
    if rows:
        return rows[0]["id"]
    return execute("INSERT INTO students(class_id, name) VALUES(%s, %s)",
                   (class_id, name))


def save_grade(subject: str, batch_name: str, items: list[dict],
               overall: str = "", class_name: str = "", student_name: str = "",
               score: float | None = None) -> int:
    """批改完成入库。items: [{problem_no, correct, tag, comment}]。

    返回 record_id；class/student 未填时以 NULL 入库（仍参与科目统计）。
    score 传入界面上显示的分数（按满分折算），未传则用百分制折算。
    """
    class_id = ensure_class(class_name) if class_name.strip() else None
    student_id = None
    if student_name.strip():
        if class_id is None:
            class_id = ensure_class("未分班")
        student_id = ensure_student(class_id, student_name.strip())

    wrong = sum(1 for it in items if not it.get("correct", True))
    total = len(items)
    if score is None:
        score = round((total - wrong) / total * 100, 1) if total else 0.0

    rid = execute(
        "INSERT INTO grade_records(student_id, class_id, subject, batch_name,"
        " total_problems, wrong_problems, score, overall) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
        (student_id, class_id, subject, batch_name, total, wrong, score, overall))
    # 逐题明细与记录同事务写入，避免半条记录污染班级/学生统计
    with transaction() as cur:
        for it in items:
            cur.execute(
                "INSERT INTO grade_items(record_id, problem_no, correct, tag, comment)"
                " VALUES(%s,%s,%s,%s,%s)",
                (rid, str(it.get("problem_no") or ""), 1 if it.get("correct", True) else 0,
                 str(it.get("tag") or "")[:32], str(it.get("comment") or "")[:255]))
    logger.info("档案入库 record=%s 科目=%s 班级=%s 学生=%s 题=%d 错=%d",
                rid, subject, class_name or "-", student_name or "-", total, wrong)
    return rid


# ---------------- 维度查询 ----------------

def list_classes() -> list[dict]:
    return query(
        "SELECT c.id, c.name, COUNT(DISTINCT s.id) students FROM classes c"
        " LEFT JOIN students s ON s.class_id=c.id GROUP BY c.id, c.name ORDER BY c.name")


def list_students(class_id: int) -> list[dict]:
    return query(
        "SELECT s.id, s.name, c.name class_name FROM students s"
        " JOIN classes c ON c.id=s.class_id WHERE s.class_id=%s ORDER BY s.name",
        (class_id,))


def delete_student(student_id: int) -> bool:
    """删除学生。其批改记录保留（grade_records.student_id 外键 ON DELETE SET NULL），
    科目维度统计不受影响。"""
    n = query("SELECT COUNT(*) cnt FROM students WHERE id=%s", (student_id,))[0]["cnt"]
    if not n:
        return False
    execute("DELETE FROM students WHERE id=%s", (student_id,))
    return True


def delete_class(class_id: int) -> int:
    """删除班级及其学生（须先删学生，否则外键约束报错）。
    已有批改记录全部保留，student_id/class_id 置空。返回删除的学生数。"""
    n = query("SELECT COUNT(*) cnt FROM students WHERE class_id=%s", (class_id,))[0]["cnt"]
    with transaction() as cur:
        cur.execute("DELETE FROM students WHERE class_id=%s", (class_id,))
        cur.execute("DELETE FROM classes WHERE id=%s", (class_id,))
    return n


def list_subjects() -> list[dict]:
    return [r["subject"] for r in
            query("SELECT DISTINCT subject FROM grade_records ORDER BY subject")]


def _tag_stats(where: str, args: tuple) -> list[dict]:
    """错误标签聚合：各 tag 的出错次数/涉及记录/涉及学生。"""
    return query(
        "SELECT gi.tag, COUNT(*) wrong_cnt, COUNT(DISTINCT r.id) rec_cnt,"
        f" COUNT(DISTINCT r.student_id) stu_cnt FROM grade_items gi"
        f" JOIN grade_records r ON r.id=gi.record_id WHERE gi.correct=0 AND {where}"
        " GROUP BY gi.tag ORDER BY wrong_cnt DESC", args)


def _trend(where: str, args: tuple) -> list[dict]:
    return query(
        f"SELECT id, subject, batch_name, total_problems, wrong_problems, score, created_at"
        f" FROM grade_records r WHERE r.manual=0 AND {where} ORDER BY r.created_at DESC LIMIT 50", args)


def student_report(student_id: int, subject: str = "") -> dict:
    stu = query("SELECT s.id, s.name, s.class_id, c.name class_name FROM students s"
                " JOIN classes c ON c.id=s.class_id WHERE s.id=%s", (student_id,))
    if not stu:
        return {"error": "学生不存在"}
    stu = stu[0]
    w = "r.student_id=%s"
    args: list = [student_id]
    if subject:
        w += " AND r.subject=%s"
        args.append(subject)
    records = _trend(w, tuple(args))
    tags = [t for t in _tag_stats(w, tuple(args)) if t["tag"]]
    return {
        "student": stu,
        "records": records,
        "weak_tags": tags[:8],
        "advice": _student_advice(stu["name"], subject, records, tags),
    }


def class_report(class_id: int, subject: str = "") -> dict:
    cls = query("SELECT id, name FROM classes WHERE id=%s", (class_id,))
    if not cls:
        return {"error": "班级不存在"}
    cls = cls[0]
    w = "r.class_id=%s"
    args: list = [class_id]
    if subject:
        w += " AND r.subject=%s"
        args.append(subject)

    records = _trend(w, tuple(args))
    tags = [t for t in _tag_stats(w, tuple(args)) if t["tag"]]
    # 学生排名（按最近一次批次的正确率）
    per_stu = query(
        "SELECT s.id, s.name, COUNT(r.id) cnt, AVG(r.score) avg_score,"
        " SUM(r.wrong_problems) wrong_total, MAX(r.created_at) last_at"
        f" FROM grade_records r JOIN students s ON s.id=r.student_id WHERE r.manual=0 AND {w}"
        " GROUP BY s.id, s.name ORDER BY avg_score ASC", tuple(args))
    # 集体问题：同 tag 错误多且涉及多名学生
    collective = [t for t in tags
                  if t["wrong_cnt"] >= COLLECTIVE_MIN_WRONG
                  and t["stu_cnt"] >= COLLECTIVE_MIN_STU]
    return {
        "class": cls,
        "records": records,
        "students": per_stu,
        "weak_tags": tags[:8],
        "collective": collective[:6],
        "advice": _class_advice(cls["name"], subject, per_stu, collective, len(records)),
    }


def overview() -> dict:
    """全局总览：哪个班哪门科目平均分低（需要加强的方向）。"""
    by_class_subject = query(
        "SELECT COALESCE(c.name,'未填班级') class_name, r.subject,"
        " COUNT(*) cnt, AVG(r.score) avg_score, SUM(r.wrong_problems) wrong_total"
        " FROM grade_records r LEFT JOIN classes c ON c.id=r.class_id"
        " WHERE r.manual=0 GROUP BY c.name, r.subject ORDER BY avg_score ASC")
    total = query("SELECT COUNT(*) cnt FROM grade_records WHERE manual=0")[0]["cnt"]
    recent = query(
        "SELECT r.id, r.subject, r.batch_name, r.score, r.created_at,"
        " COALESCE(c.name,'') class_name, COALESCE(s.name,'') student_name"
        " FROM grade_records r LEFT JOIN classes c ON c.id=r.class_id"
        " LEFT JOIN students s ON s.id=r.student_id WHERE r.manual=0"
        " ORDER BY r.created_at DESC LIMIT 20")
    return {"total_records": total, "by_class_subject": by_class_subject, "recent": recent}


# ---------------- 建议生成（规则模板） ----------------

def _last_record_sig(where: str, args: tuple) -> str:
    """数据签名：最新记录 id + 记录数。有新批改时缓存自动失效。"""
    rows = query(f"SELECT COUNT(*) cnt, COALESCE(MAX(id),0) mx FROM grade_records r WHERE {where}",
                 args)
    return f"{rows[0]['mx']}:{rows[0]['cnt']}"


def _cache_get(key: str) -> str | None:
    rows = query("SELECT content FROM advice_cache WHERE cache_key=%s", (key,))
    return rows[0]["content"] if rows else None


def _cache_put(key: str, content: str) -> None:
    execute(
        "INSERT INTO advice_cache(cache_key, content, updated_at) VALUES(%s,%s,NOW())"
        " ON DUPLICATE KEY UPDATE content=VALUES(content), updated_at=NOW()", (key, content))


def _fmt_records(records: list) -> str:
    return "\n".join(
        f"- {str(r.get('created_at',''))[:10]} 批次「{r.get('batch_name','')}」"
        f" {r.get('total_problems',0)} 题错 {r.get('wrong_problems',0)} 题，得分率 {r.get('score',0)}%"
        for r in records[:15]) or "- 暂无记录"


def _fmt_tags(tags: list) -> str:
    return "\n".join(
        f"- {t['tag']}：错 {t['wrong_cnt']} 处，涉及 {t['stu_cnt']} 名学生 / {t['rec_cnt']} 次批改"
        for t in tags) or "- 暂无错误归类数据"


def _ai_request_prompt(scope: str, subject: str, name: str, body: str) -> str:
    if scope == "class":
        role = f"一位经验丰富的{subject}教研老师，正在为 {name} 制定教学侧重方案"
        ask = ("1. summary：80 字内总体判断（基于数据，不空话）；"
               "2. focus：3~5 条教学侧重方向（具体到知识点/题型，说明依据）；"
               "3. actions：3~5 条具体可执行的教学措施（讲评、分层作业、专项练习等）")
    else:
        role = f"一位负责的{subject}老师，正在为 {name} 制定个性化学习侧重点方案"
        ask = ("1. summary：80 字内学习状态总体判断（结合多次批改趋势）；"
               "2. focus：3~5 条学习侧重点（具体到薄弱知识点，说明依据）；"
               "3. actions：3~5 条给该学生的具体练习建议（可含题型、方法）")
    return f"""你是{role}。以下是系统从多次作业批改中统计出的数据：

{body}

请严格基于以上数据（多次批改的趋势、错误归因聚合），输出 JSON（不要任何其他文字）：
{{"summary": "...", "focus": ["..."], "actions": ["..."]}}
字段要求：{ask}。
语气专业、面向教师/家长，禁止书信格式（称呼/此致敬礼/落款）。focus 与 actions 必须引用数据里出现的知识点或错误归类，不要泛泛而谈。"""


async def ai_analysis(scope: str, ref_id: int, subject: str,
                      base_url: str, api_key: str, model: str,
                      force: bool = False) -> dict:
    """大模型基于多次批改数据生成教学方案侧重/学习侧重点，结果按数据签名缓存。"""
    import httpx
    from grader import extract_json

    if scope == "class":
        rep = class_report(ref_id, subject)
        if rep.get("error"):
            return rep
        name = f"{rep['class']['name']}（{subject or '全科'}）"
        where, args = "r.class_id=%s", (ref_id,)
        if subject:
            where += " AND r.subject=%s"
            args = (ref_id, subject)
        body = (f"【批改记录（最近在前）】\n{_fmt_records(rep['records'])}\n\n"
                f"【错误归因聚合】\n{_fmt_tags(rep['weak_tags'])}\n\n"
                f"【集体出现问题】\n" + ("\n".join(
                    f"- {t['tag']}：{t['stu_cnt']} 名学生共错 {t['wrong_cnt']} 处"
                    for t in rep["collective"]) or "- 暂无") + "\n\n"
                f"【学生平均分（升序）】\n" + ("\n".join(
                    f"- {s['name']}：均分 {s['avg_score']}，累计错 {s['wrong_total']} 题"
                    for s in rep["students"][:15]) or "- 暂无关联学生的记录"))
    else:
        rep = student_report(ref_id, subject)
        if rep.get("error"):
            return rep
        name = f"{rep['student']['name']}（{rep['student']['class_name']} · {subject or '全科'}）"
        where, args = "r.student_id=%s", (ref_id,)
        if subject:
            where += " AND r.subject=%s"
            args = (ref_id, subject)
        body = (f"【批改记录（最近在前）】\n{_fmt_records(rep['records'])}\n\n"
                f"【错误归因聚合】\n{_fmt_tags(rep['weak_tags'])}")

    cache_key = f"ai:{scope}:{ref_id}:{subject or 'all'}:{_last_record_sig(where, args)}"
    cached = None if force else _cache_get(cache_key)
    if cached:
        import json as _json
        try:
            return {**_json.loads(cached), "cached": True}
        except ValueError:
            pass

    prompt = _ai_request_prompt(scope, subject or "相关科目", name, body)
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
               "max_tokens": 900, "temperature": 0.4}
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient() as client:
        resp = await client.post(f"{base_url.rstrip('/')}/v1/chat/completions",
                                 json=payload, headers=headers, timeout=300)
        resp.raise_for_status()
        raw = str(resp.json()["choices"][0]["message"]["content"]).strip()
    d = extract_json(raw)
    out = {
        "summary": str(d.get("summary") or "")[:300],
        "focus": [str(x) for x in (d.get("focus") or [])][:6],
        "actions": [str(x) for x in (d.get("actions") or [])][:6],
    }
    _cache_put(cache_key, json.dumps(out, ensure_ascii=False))
    return {**out, "cached": False}

def _student_advice(name: str, subject: str, records: list, tags: list) -> list[str]:
    advice = []
    if not records:
        return ["暂无批改记录，先完成一次作业批改即可生成分析。"]
    sub = f"{subject}" if subject else "本科目"
    wrong_avg = sum(r["wrong_problems"] for r in records) / max(1, len(records))
    if wrong_avg <= 0.5:
        advice.append(f"{name}同学近期{sub}作业整体正确率高，保持当前练习节奏即可。")
    else:
        recent = records[:TREND_N]
        older = records[TREND_N:TREND_N * 2]
        if older:
            r1 = sum(x["score"] for x in recent) / len(recent)
            r2 = sum(x["score"] for x in older) / len(older)
            if r1 >= r2 + 3:
                advice.append(f"{name}同学近期成绩呈上升趋势（均分 {r1:.1f} → {r2:.1f}），进步明显，请继续保持。")
            elif r1 <= r2 - 3:
                advice.append(f"{name}同学近期成绩有所下滑（均分 {r2:.1f} → {r1:.1f}），建议关注近期学习状态。")
    if tags:
        tops = "、".join(f"《{t['tag']}》" for t in tags[:3])
        advice.append(f"薄弱点集中在 {tops}，建议针对这些知识点做专项练习，并整理错题本定期回顾。")
    else:
        advice.append("近期未发现明显薄弱知识点，可适当增加题目难度。")
    return advice


def _class_advice(class_name: str, subject: str, per_stu: list,
                  collective: list, rec_cnt: int) -> list[str]:
    advice = []
    if not per_stu:
        return ["该班级暂无关联学生的批改记录。"]
    if collective:
        for t in collective[:3]:
            advice.append(
                f"班级在《{t['tag']}》上出现集体性错误：{t['stu_cnt']} 名学生共错 "
                f"{t['wrong_cnt']} 处，建议安排一次讲评课集中讲解，并布置对应专项练习。")
    weak = [s for s in per_stu if s["avg_score"] is not None and s["avg_score"] < 70]
    if weak:
        names = "、".join(s["name"] for s in weak[:5])
        advice.append(f"{names} 等同学平均分偏低，建议课后单独辅导、跟踪作业订正情况。")
    if len(per_stu) >= 4:
        top = per_stu[-1]
        low = per_stu[0]
        gap = (top["avg_score"] or 0) - (low["avg_score"] or 0)
        if gap > 25:
            advice.append(
                f"班内两极分化明显（{low['name']} {low['avg_score']:.1f} 分 vs "
                f"{top['name']} {top['avg_score']:.1f} 分），可采用分层作业缩小差距。")
    if not advice:
        advice.append(f"{class_name}整体表现均衡，暂无需要特别干预的问题。")
    return advice
