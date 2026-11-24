"""学生知识点掌握评估：手动录入为主（批改判错尚不可靠，AI 推断仅作参考）。

- level: 0 未掌握 / 1 薄弱 / 2 基本掌握 / 3 熟练
- source: manual（老师手动录入，准确） / ai（AI 批改推断，待确认）
- 学生维度：按科目分组展示掌握情况；班级维度：学生 × 知识点热力图
"""
import logging

from db import available as _db_available
from db import execute, query

logger = logging.getLogger("homework-grader.mastery")

LEVEL_NAMES = {0: "未掌握", 1: "薄弱", 2: "基本掌握", 3: "熟练"}


def save_mastery(student_id: int, class_id: int, subject: str,
                 kp_name: str, level: int, note: str = "",
                 source: str = "manual") -> int:
    """录入/更新一条掌握情况（同一学生+科目+知识点覆盖更新）。"""
    level = max(0, min(3, int(level)))
    return execute(
        "INSERT INTO student_mastery(student_id, class_id, subject, kp_name,"
        " level, source, note) VALUES(%s,%s,%s,%s,%s,%s,%s)"
        " ON DUPLICATE KEY UPDATE level=VALUES(level), source=VALUES(source),"
        " note=VALUES(note)",
        (student_id, class_id, subject or "", kp_name.strip()[:128],
         level, source, (note or "")[:255]))


def list_student(student_id: int, subject: str = "") -> list:
    """某学生的全部掌握情况（按科目分组、更新时间倒序）。"""
    where, args = "student_id=%s", (student_id,)
    if subject:
        where += " AND subject=%s"
        args = (student_id, subject)
    rows = query(
        f"SELECT id, subject, kp_name, level, source, note, updated_at"
        f" FROM student_mastery WHERE {where}"
        f" ORDER BY subject, level, updated_at DESC", args)
    for r in rows:
        r["level_name"] = LEVEL_NAMES.get(r["level"], "?")
    return rows


def delete_mastery(mid: int) -> bool:
    execute("DELETE FROM student_mastery WHERE id=%s", (mid,))
    return True


def confirm_ai(mid: int) -> bool:
    """确认 AI 推断 -> 转为手动数据（视为老师认可）。"""
    execute("UPDATE student_mastery SET source='manual' WHERE id=%s", (mid,))
    return True


def class_heatmap(class_id: int, subject: str = "") -> dict:
    """班级掌握矩阵：知识点 × 学生，格值为掌握程度（0~3，None=无记录）。"""
    where, args = "m.class_id=%s", (class_id,)
    params = list(args)
    if subject:
        where += " AND m.subject=%s"
        params.append(subject)
    rows = query(
        f"SELECT m.kp_name, m.student_id, s.name AS stu_name, m.level"
        f" FROM student_mastery m LEFT JOIN students s ON s.id=m.student_id"
        f" WHERE {where} ORDER BY m.kp_name, s.name", tuple(params))
    kps, stus, cells = [], [], {}
    for r in rows:
        if r["kp_name"] not in kps:
            kps.append(r["kp_name"])
        sid = r["student_id"]
        if sid not in stus:
            stus.append(sid)
        cells[f"{r['kp_name']}|{sid}"] = r["level"]
    # 学生按姓名稳定排序（保持与档案页一致）
    stu_rows = query("SELECT id, name FROM students WHERE class_id=%s ORDER BY name",
                     (class_id,)) if _db_available() else []
    order = [s["id"] for s in stu_rows if s["id"] in stus]
    return {"kps": kps,
            "students": [{"id": sid, "name": next(
                (r["stu_name"] for r in rows if r["student_id"] == sid), "")}
                for sid in order],
            "cells": cells,
            "level_names": LEVEL_NAMES}


def class_weak_summary(class_id: int, subject: str = "", max_items: int = 8) -> str:
    """班级薄弱点文本块（供 AI 提示词注入）：只取薄弱/未掌握的手动数据。"""
    if not _db_available():
        return ""
    where, params = "class_id=%s AND level<=1 AND source='manual'", [class_id]
    if subject:
        where += " AND subject=%s"
        params.append(subject)
    try:
        rows = query(
            f"SELECT kp_name, COUNT(*) cnt, MIN(level) lv"
            f" FROM student_mastery WHERE {where}"
            f" GROUP BY kp_name ORDER BY cnt DESC, lv LIMIT %s",
            (*params, max_items))
    except Exception as e:  # noqa: BLE001
        logger.warning("班级薄弱点汇总失败: %s", e)
        return ""
    if not rows:
        return ""
    return "\n".join(
        f"- {r['kp_name']}：{r['cnt']} 名学生{LEVEL_NAMES.get(r['lv'], '薄弱')}（老师确认）"
        for r in rows)


def student_weak_summary(student_id: int, subject: str = "", max_items: int = 8) -> str:
    """学生薄弱点文本块（供 AI 提示词注入），手动数据在前、AI 推断标注来源。"""
    if not _db_available():
        return ""
    where, params = "student_id=%s AND level<=1", [student_id]
    if subject:
        where += " AND subject=%s"
        params.append(subject)
    try:
        rows = query(
            f"SELECT kp_name, level, source FROM student_mastery WHERE {where}"
            f" ORDER BY source='manual' DESC, level, kp_name LIMIT %s",
            (*params, max_items))
    except Exception as e:  # noqa: BLE001
        logger.warning("学生薄弱点汇总失败: %s", e)
        return ""
    if not rows:
        return ""
    return "\n".join(
        f"- {r['kp_name']}：{LEVEL_NAMES.get(r['level'], '薄弱')}"
        f"{'' if r['source'] == 'manual' else '（AI 推断，待确认）'}"
        for r in rows)
