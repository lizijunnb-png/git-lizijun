"""
作业智能批改服务 v3（OCR 定位 + 大模型判错 + 程序画圈）
- OCR（RapidOCR）负责"定位"：识别每题文字与坐标
- 大模型（qwen2.5-32b-vl，纯文本）负责"判错"：只判断每题对错
- 程序负责"画圈"：用 OCR 给出的坐标生成批改圈注（kind/box/label）
- 前端按"批次"上传：一批 = 一名同学的一科作业（可多张照片），每批单独批改
"""
import asyncio
import base64
import io
import json
import logging
import os
import uuid
from pathlib import Path

import httpx
from urllib.parse import quote
from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image

import archive
import db
import detector as det_mod
from detector import get_detector, problems_from_boxes
from grader import build_one_prompt, build_overall_prompt, judge_one, judge_overall, sanitize_overall
from grouper import group_problems
from ocr import deskew, deskew_ex, lines_by_column, merge_cross_page, ocr_image, problems_from_groups, segment_problems

# 进行中的批改任务（切题批改/整页直读）：job_id -> cancel_event（/api/grade/cancel 置位实现中断）
_GRADE_JOBS: dict[str, asyncio.Event] = {}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("homework-grader")

# 本服务只访问内网（vLLM/Qdrant/bge-m3）和本机数据库，绝不走系统代理：
# 若继承到 HTTP_PROXY 等变量，httpx 会把内网请求发给代理导致 404/超时
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "ALL_PROXY", "all_proxy"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")

app = FastAPI(title="作业智能批改服务", version="3.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/bmp"}
MAX_IMAGE_MB = 15

MISTAKE_DIR = Path(__file__).resolve().parent / "data" / "mistakes"


def _persist_mistake_assets(record_id: int, pages: list, pairs: list) -> None:
    """错题本素材：为每道错题保存裁剪图（JPEG）并回写 OCR 文字（供举一反三/重练卷用）。"""
    try:
        rows = db.query(
            "SELECT id FROM grade_items WHERE record_id=%s ORDER BY id", (record_id,))
        if len(rows) != len(pairs):
            logger.warning("grade_items 条数(%d)与判回(%d)不一致，跳过错题素材",
                           len(rows), len(pairs))
            return
        MISTAKE_DIR.mkdir(parents=True, exist_ok=True)
        for (prob, _r), row in zip(pairs, rows):
            pg = pages[prob["page"] - 1] if 0 < prob["page"] <= len(pages) else pages[0]
            x1 = max(0, int(prob["box"][0]) - 12)
            y1 = max(0, int(prob["box"][1]) - 12)
            x2 = min(pg.size[0], int(prob["box"][2]) + 12)
            y2 = min(pg.size[1], int(prob["box"][3]) + 12)
            if x2 - x1 < 10 or y2 - y1 < 10:
                x1, y1, x2, y2 = 0, 0, *pg.size
            crop = pg.crop((x1, y1, x2, y2))
            if max(crop.size) > 1280:
                s = 1280 / max(crop.size)
                crop = crop.resize((max(1, round(crop.size[0] * s)),
                                    max(1, round(crop.size[1] * s))), Image.LANCZOS)
            rel = f"r{record_id}_i{row['id']}.jpg"
            crop.convert("RGB").save(MISTAKE_DIR / rel, "JPEG", quality=88)
            db.execute("UPDATE grade_items SET q_text=%s, img_path=%s WHERE id=%s",
                       ((prob.get("text") or "")[:2000], rel, row["id"]))
        logger.info("错题素材已落盘 record=%s", record_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("错题素材落盘失败（不影响批改）: %s", e)


DEBUG_CROPS = os.environ.get("HW_DEBUG_CROPS", "0") == "1"
DEBUG_DIR = Path(__file__).resolve().parent.parent / "data" / "debug_crops"


def _crop_b64(page_im: Image.Image, box, margin: int = 12,
              max_side: int = 1280, min_side: int = 768, quality: int = 88,
              tag: str = "") -> str:
    """按题目框从原图裁剪（四周留 margin），JPEG base64 编码供 VLM 判错。

    单行小框（填空/选择题）在整页图上只有几十像素高，直接送模型会被压缩成
    极少的图像 patch，手写笔画全糊——这里把小框放大到 min_side，
    让小字在视觉编码器里占够 patch 数。
    """
    W, H = page_im.size
    x1 = max(0, int(box[0]) - margin)
    y1 = max(0, int(box[1]) - margin)
    x2 = min(W, int(box[2]) + margin)
    y2 = min(H, int(box[3]) + margin)
    if x2 - x1 < 10 or y2 - y1 < 10:
        x1, y1, x2, y2 = 0, 0, W, H
    crop = page_im.crop((x1, y1, x2, y2))
    w, h = crop.size
    scale = min(1.0, max_side / max(w, h))
    if max(w, h) < min_side:
        scale = min(3.0, min_side / max(w, h))  # 小框放大（最多 3 倍）
    if abs(scale - 1.0) > 0.01:
        crop = crop.resize((max(1, round(w * scale)), max(1, round(h * scale))),
                           Image.LANCZOS)
    if DEBUG_CROPS:
        try:
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            crop.convert("RGB").save(DEBUG_DIR / f"{tag or 'crop'}.jpg", "JPEG", quality=quality)
        except Exception as e:  # noqa: BLE001
            logger.warning("保存裁剪图失败: %s", e)
    buf = io.BytesIO()
    crop.convert("RGB").save(buf, "JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
BUILD_DIR = FRONTEND_DIR / "dist"  # 生产构建产物


@app.get("/api/health")
async def health():
    has_det = get_detector() is not None
    mode = ("yolo-detect + ocr-text + llm-judge" if has_det
            else "ocr-lines + llm-group + llm-judge")
    return {"status": "ok", "mode": mode, "detector": has_det}


@app.get("/api/ocr-status")
async def ocr_status():
    """检查 OCR 引擎是否可用（不触发模型下载，仅检测依赖）。"""
    try:
        import importlib.util

        ok = importlib.util.find_spec("rapidocr_onnxruntime") is not None
        return {"available": bool(ok), "engine": "RapidOCR"}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "engine": "RapidOCR", "error": str(e)}


def _archive_call(fn, fallback: dict, *args, **kwargs) -> dict:
    """档案接口容错：MySQL 不可用时返回空结构 + error，不让整页 500。"""
    if not archive.available():
        return {**fallback, "error": "MySQL 未连接，学习档案暂不可用"}
    try:
        return fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001
        logger.warning("档案查询失败 %s: %s", getattr(fn, "__name__", fn), e)
        return {**fallback, "error": str(e)}


@app.get("/api/archive/classes")
def archive_classes():
    return _archive_call(lambda: {"classes": archive.list_classes()},
                         {"classes": []})


@app.get("/api/archive/students")
def archive_students(class_id: int):
    return _archive_call(lambda: {"students": archive.list_students(class_id)},
                         {"students": []})


@app.delete("/api/archive/class/{class_id}")
def archive_delete_class(class_id: int):
    """删除班级（连带其学生）；已有批改记录保留，学生/班级字段置空。"""
    if not archive.available():
        return {"error": "MySQL 未连接，学习档案暂不可用"}
    try:
        return {"deleted_students": archive.delete_class(class_id)}
    except Exception as e:  # noqa: BLE001
        logger.warning("删除班级失败 %s: %s", class_id, e)
        return {"error": f"删除失败：{e}"}


@app.delete("/api/archive/student/{student_id}")
def archive_delete_student(student_id: int):
    """删除学生；其批改记录保留（学生字段置空）。"""
    if not archive.available():
        return {"error": "MySQL 未连接，学习档案暂不可用"}
    try:
        return {"deleted": archive.delete_student(student_id)}
    except Exception as e:  # noqa: BLE001
        logger.warning("删除学生失败 %s: %s", student_id, e)
        return {"error": f"删除失败：{e}"}


@app.get("/api/archive/subjects")
def archive_subjects():
    return _archive_call(lambda: {"subjects": archive.list_subjects()},
                         {"subjects": []})


@app.get("/api/archive/student/{student_id}")
def archive_student(student_id: int, subject: str = ""):
    return _archive_call(archive.student_report, {"error": ""}, student_id, subject)


@app.get("/api/archive/class/{class_id}")
def archive_class(class_id: int, subject: str = ""):
    return _archive_call(archive.class_report, {"error": ""}, class_id, subject)


@app.get("/api/archive/overview")
def archive_overview():
    return _archive_call(archive.overview,
                         {"total_records": 0, "by_class_subject": [], "recent": []})


# ---------------- 教案生成 ----------------

@app.post("/api/lesson/generate")
async def lesson_generate(req: dict):
    """生成教案+配套练习题。mode: prompt / weak_class / weak_student。

    生成耗时约 20~60 秒（两次 LLM 请求），前端需显示 loading。
    """
    try:
        import lesson
    except ImportError as e:
        return {"error": f"教案模块不可用：{e}"}
    mode = req.get("mode") or "prompt"
    if mode not in ("prompt", "weak_class", "weak_student"):
        return {"error": "mode 必须是 prompt / weak_class / weak_student"}
    subject = str(req.get("subject") or "").strip() or "通用"
    topic = str(req.get("topic") or "").strip()
    if mode == "prompt" and not topic:
        return {"error": "请填写课题或知识点"}
    base_url = str(req.get("base_url") or "").strip()
    model = str(req.get("model") or "").strip()
    if not base_url or not model:
        return {"error": "缺少大模型服务配置（base_url/model）"}

    def _save(content: dict) -> int:
        return db.execute(
            "INSERT INTO lesson_plans(mode, subject, grade, topic, duration,"
            " ref_class_id, ref_student_id, extra_req, content)"
            " VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (mode, subject, str(req.get("grade") or ""), topic,
             int(req.get("duration") or 40),
             req.get("ref_id") if mode == "weak_class" else None,
             req.get("ref_id") if mode == "weak_student" else None,
             str(req.get("extra_req") or "")[:255], json.dumps(content, ensure_ascii=False)))

    try:
        result = await lesson.generate_lesson(
            mode, subject, str(req.get("grade") or ""), topic,
            int(req.get("duration") or 40), str(req.get("extra_req") or ""),
            base_url, str(req.get("api_key") or ""), model,
            ref_id=req.get("ref_id"), save_fn=_save if db.available() else None)
        meta = {"topic": topic or (result.get("plan") and "") or "", "subject": subject,
                "grade": req.get("grade") or "", "duration": req.get("duration") or 40,
                "mode": mode}
        if mode.startswith("weak") and db.available():
            try:
                rows = db.query("SELECT name FROM classes WHERE id=%s", (req.get("ref_id"),)
                                ) if mode == "weak_class" else db.query(
                    "SELECT name FROM students WHERE id=%s", (req.get("ref_id"),))
                meta["name"] = rows[0]["name"] if rows else ""
                if mode == "weak_class":
                    meta["topic"] = topic or f"{meta.get('name', '')}薄弱点专项"
            except Exception:  # noqa: BLE001
                pass
        result["meta"] = meta
        result["text"] = lesson.plan_to_text(result, meta)
        return result
    except ValueError as e:
        return {"error": str(e)}
    except Exception as e:  # noqa: BLE001
        logger.warning("教案生成失败: %s", e)
        return {"error": f"教案生成失败：{e}"}


@app.get("/api/lesson/list")
def lesson_list(limit: int = 30):
    if not db.available():
        return {"lessons": []}
    try:
        return {"lessons": db.query(
            "SELECT id, mode, subject, grade, topic, duration, created_at"
            " FROM lesson_plans ORDER BY created_at DESC LIMIT %s", (min(limit, 100),))}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.get("/api/lesson/{lesson_id}")
def lesson_detail(lesson_id: int):
    if not db.available():
        return {"error": "MySQL 未连接"}
    try:
        rows = db.query("SELECT * FROM lesson_plans WHERE id=%s", (lesson_id,))
        if not rows:
            return {"error": "教案不存在"}
        r = rows[0]
        import lesson as lesson_mod
        content = json.loads(r["content"] or "{}")
        meta = {"topic": r["topic"], "subject": r["subject"], "grade": r["grade"],
                "duration": r["duration"], "mode": r["mode"], "created_at": str(r["created_at"])}
        if content.get("weak_tags"):
            meta["name"] = meta["topic"]
        return {"id": r["id"], **content, "meta": meta,
                "text": lesson_mod.plan_to_text(content, meta)}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.delete("/api/lesson/{lesson_id}")
def lesson_delete(lesson_id: int):
    if not db.available():
        return {"error": "MySQL 未连接"}
    try:
        db.execute("DELETE FROM lesson_plans WHERE id=%s", (lesson_id,))
        return {"deleted": True}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.post("/api/lesson/pptx")
async def lesson_pptx(req: dict):
    """教案内容 → 可编辑 pptx 文件流。入参：{content, topic, subject, grade, duration}。

    也可传 {lesson_id}：从库里取已保存教案生成。
    """
    try:
        import pptx_export
    except ImportError as e:
        return {"error": f"PPT 导出模块不可用：{e}（请 pip install python-pptx）"}

    content = req.get("content") or {}
    meta = {k: req.get(k) for k in ("topic", "subject", "grade", "duration", "name")}
    if not content.get("plan") and req.get("lesson_id"):
        if not db.available():
            return {"error": "MySQL 未连接"}
        rows = db.query("SELECT * FROM lesson_plans WHERE id=%s", (int(req["lesson_id"]),))
        if not rows:
            return {"error": "教案不存在"}
        r = rows[0]
        content = json.loads(r["content"] or "{}")
        meta = {"topic": r["topic"], "subject": r["subject"], "grade": r["grade"],
                "duration": r["duration"]}
    if not content.get("plan"):
        return {"error": "缺少教案内容"}

    try:
        data = pptx_export.build_pptx(content, meta)
    except Exception as e:  # noqa: BLE001
        logger.exception("PPT 生成失败")
        return {"error": f"PPT 生成失败：{e}"}

    name = str(meta.get("topic") or meta.get("name") or "教案").replace("/", "_")[:40]
    fname = quote(f"{name}.pptx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})


@app.get("/api/copilot/scenarios")
def copilot_scenarios():
    import copilot
    return {"scenarios": copilot.list_scenarios()}


@app.post("/api/copilot/generate")
async def copilot_generate(req: dict):
    """教师助手生成。req: {scenario, inputs, data:{class_id,student_id,subject}, base_url, api_key, model}"""
    try:
        import copilot
    except ImportError as e:
        return {"error": f"教师助手模块不可用：{e}"}
    sid = str(req.get("scenario") or "")
    sc = copilot.SCENARIOS.get(sid)
    if not sc:
        return {"error": f"未知场景：{sid}"}
    base_url = str(req.get("base_url") or "").strip()
    model = str(req.get("model") or "").strip()
    if not base_url or not model:
        return {"error": "缺少大模型服务配置（base_url/model）"}

    ctx = ""
    data = req.get("data") or {}
    kind = sc.get("data")
    if kind == "class":
        if not data.get("class_id"):
            return {"error": "该场景需要先选择班级（自动注入班级学情）"}
        ctx = copilot._class_ctx(int(data["class_id"]), str(data.get("subject") or ""))
    elif kind == "student":
        if not data.get("student_id"):
            return {"error": "该场景需要先选择学生（自动注入学生学情）"}
        ctx = copilot._student_ctx(int(data["student_id"]), str(data.get("subject") or ""))
    if kind and not ctx:
        return {"error": "学情数据拉取失败（MySQL 未连接或档案不存在）"}

    try:
        return await copilot.generate(sid, req.get("inputs") or {}, ctx,
                                      base_url, req.get("api_key") or "", model)
    except httpx.HTTPStatusError as e:
        return {"error": f"大模型返回 {e.response.status_code}：{e.response.text[:150]}"}
    except (httpx.ConnectError, httpx.TimeoutException) as e:
        return {"error": f"大模型连接失败/超时：{type(e).__name__}"}


@app.get("/api/copilot/history")
def copilot_history(scenario: str = "", limit: int = 20):
    import copilot
    return {"history": copilot.history(scenario, limit)}


@app.get("/api/copilot/history/{hid}")
def copilot_history_detail(hid: int):
    import copilot
    r = copilot.get_history(hid)
    return r or {"error": "记录不存在"}


@app.delete("/api/copilot/history/{hid}")
def copilot_history_delete(hid: int):
    import copilot
    try:
        copilot.delete_history(hid)
        return {"deleted": True}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.get("/api/archive/ai-analysis")
async def archive_ai_analysis(
    scope: str,
    id: int,
    subject: str = "",
    base_url: str = Query(""),
    api_key: str = Query(""),
    model: str = Query(""),
    refresh: str = "",
):
    """大模型基于多次批改数据生成教学方案侧重/学习侧重点（带缓存，数据更新自动重算）。

    base_url/model 用批改页同一套 vLLM 配置；参数缺失或 LLM 不可用时返回 error，
    前端仍显示规则模板建议。
    """
    if scope not in ("class", "student"):
        return {"error": "scope 必须是 class 或 student"}
    if not base_url or not model:
        return {"error": "缺少大模型服务配置（base_url/model）"}
    try:
        return await archive.ai_analysis(scope, id, subject, base_url, api_key, model,
                                         force=refresh == "1")
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 教学分析生成失败 [%s %s]: %s", scope, id, e)
        return {"error": f"AI 分析生成失败：{e}"}


# ---------------- 学生知识点掌握评估 ----------------

@app.post("/api/mastery")
def mastery_save(req: dict):
    """手动录入/更新掌握情况。req: {student_id, subject, kp_name, level, note}"""
    if not archive.available():
        return {"error": "MySQL 未连接，掌握评估暂不可用"}
    try:
        import mastery
        sid = req.get("student_id")
        kp = str(req.get("kp_name") or "").strip()
        if not sid or not kp:
            return {"error": "请选择学生并填写知识点名称"}
        rows = db.query("SELECT class_id FROM students WHERE id=%s", (int(sid),))
        if not rows:
            return {"error": "学生不存在"}
        mid = mastery.save_mastery(int(sid), rows[0]["class_id"],
                                   str(req.get("subject") or ""), kp,
                                   int(req.get("level") or 1),
                                   str(req.get("note") or ""))
        return {"id": mid}
    except Exception as e:  # noqa: BLE001
        logger.warning("掌握情况录入失败: %s", e)
        return {"error": f"录入失败：{e}"}


@app.get("/api/mastery/student/{student_id}")
def mastery_student(student_id: int, subject: str = ""):
    if not archive.available():
        return {"error": "MySQL 未连接，掌握评估暂不可用", "items": []}
    try:
        import mastery
        return {"items": mastery.list_student(student_id, subject)}
    except Exception as e:  # noqa: BLE001
        logger.warning("掌握情况查询失败: %s", e)
        return {"items": [], "error": str(e)}


@app.delete("/api/mastery/{mid}")
def mastery_delete(mid: int):
    try:
        import mastery
        mastery.delete_mastery(mid)
        return {"deleted": True}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.post("/api/mastery/{mid}/confirm")
def mastery_confirm(mid: int):
    """老师确认 AI 推断 -> 转为手动数据。"""
    try:
        import mastery
        mastery.confirm_ai(mid)
        return {"confirmed": True}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.get("/api/mastery/class/{class_id}")
def mastery_class(class_id: int, subject: str = ""):
    """班级掌握热力图：知识点 × 学生矩阵。"""
    if not archive.available():
        return {"error": "MySQL 未连接，掌握评估暂不可用"}
    try:
        import mastery
        return mastery.class_heatmap(class_id, subject)
    except Exception as e:  # noqa: BLE001
        logger.warning("班级热力图查询失败: %s", e)
        return {"kps": [], "students": [], "cells": {}, "error": str(e)}


# ---------------- 错题本 + 举一反三 ----------------

@app.get("/api/mistakes")
def mistakes_list(student_id: int = 0, class_id: int = 0, subject: str = "",
                  tag: str = "", limit: int = 100):
    if not archive.available():
        return {"items": [], "tags": [], "error": "MySQL 未连接，错题本暂不可用"}
    try:
        import mistakes
        kw = {"student_id": student_id or None, "class_id": class_id or None,
              "subject": subject, "tag": tag}
        return {"items": mistakes.list_mistakes(limit=limit, **kw),
                "tags": mistakes.tags_summary(student_id=student_id or None,
                                              class_id=class_id or None, subject=subject)}
    except Exception as e:  # noqa: BLE001
        logger.warning("错题列表查询失败: %s", e)
        return {"items": [], "tags": [], "error": str(e)}


@app.get("/api/mistakes/img/{item_id}")
def mistakes_img(item_id: int):
    import mistakes
    from fastapi.responses import FileResponse
    p = mistakes.item_image(item_id)
    if not p:
        raise HTTPException(404, "该错题没有保存原图（批改时产生的错题才有）")
    return FileResponse(p, media_type="image/jpeg")


@app.post("/api/mistakes/{item_id}/restore")
async def mistakes_restore(item_id: int, req: dict):
    """题目还原：VLM 把错题裁剪图转写成干净题目文本（缓存）。"""
    import mistakes
    base_url = str(req.get("base_url") or "").strip()
    model = str(req.get("model") or "").strip()
    if not base_url or not model:
        return {"error": "缺少大模型服务配置（base_url/model）"}
    try:
        return await mistakes.restore_question(item_id, base_url, req.get("api_key") or "", model)
    except Exception as e:  # noqa: BLE001
        logger.warning("题目还原失败 item=%s: %s", item_id, e)
        return {"error": f"题目还原失败：{e}"}


@app.post("/api/mistakes/{item_id}/variants")
async def mistakes_variants(item_id: int, req: dict):
    """举一反三：检索教材 + LLM 生成变式题（含答案解析），结果落库存溯。"""
    import mistakes
    base_url = str(req.get("base_url") or "").strip()
    model = str(req.get("model") or "").strip()
    if not base_url or not model:
        return {"error": "缺少大模型服务配置（base_url/model）"}
    try:
        return await mistakes.generate_variants(
            item_id, base_url, req.get("api_key") or "", model,
            count=int(req.get("count") or 3))
    except httpx.HTTPStatusError as e:
        return {"error": f"大模型返回 {e.response.status_code}：{e.response.text[:150]}"}
    except (httpx.ConnectError, httpx.TimeoutException) as e:
        return {"error": f"大模型连接失败/超时：{type(e).__name__}"}
    except Exception as e:  # noqa: BLE001
        logger.warning("举一反三生成失败 item=%s: %s", item_id, e)
        return {"error": f"生成失败：{e}"}


@app.get("/api/mistakes/{item_id}/variants")
def mistakes_variants_list(item_id: int):
    import mistakes
    return {"variants": mistakes.list_variants(item_id)}


@app.delete("/api/mistakes/{item_id}")
def mistakes_delete(item_id: int):
    """移出错题本（软删除，不影响批改报告统计）。"""
    import mistakes
    if not mistakes.available():
        return {"error": "MySQL 未连接"}
    return mistakes.delete_item(item_id)


@app.post("/api/mistakes/batch_delete")
def mistakes_batch_delete(req: dict):
    """批量移出错题本。入参：{ids: [item_id, ...]}（软删除）。"""
    import mistakes
    if not mistakes.available():
        return {"error": "MySQL 未连接"}
    return mistakes.delete_items(req.get("ids") or [])


@app.post("/api/mistakes/manual")
def mistakes_manual(req: dict):
    """手动录入错题。入参：{subject, q_text, problem_no, tag, comment, class_id, student_id}。"""
    import mistakes
    if not mistakes.available():
        return {"error": "MySQL 未连接"}
    return mistakes.add_manual(
        subject=req.get("subject") or "", q_text=req.get("q_text") or "",
        problem_no=req.get("problem_no") or "", tag=req.get("tag") or "",
        comment=req.get("comment") or "",
        student_id=req.get("student_id") or None, class_id=req.get("class_id") or None)


# ---------------- 作文批改 ----------------

def _img_to_b64(raw: bytes, max_side: int = 1600) -> str:
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    if max(im.size) > max_side:
        s = max_side / max(im.size)
        im = im.resize((max(1, round(im.size[0] * s)), max(1, round(im.size[1] * s))),
                       Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode()


@app.post("/api/essay/grade")
async def essay_grade(
    files: list[UploadFile] = File([]),
    text: str = Form(""),
    base_url: str = Form(...),
    api_key: str = Form(""),
    model: str = Form(...),
    subject: str = Form("语文"),
    total_score: float = Form(100),
    grade_level: str = Form(""),
    title: str = Form(""),
    class_name: str = Form(""),
    student_name: str = Form(""),
):
    """作文批改：多张照片或粘贴原文 -> 四维评分 + 佳句/病句 + 建议。"""
    try:
        import essay as essay_mod
    except ImportError as e:
        return {"error": f"作文批改模块不可用：{e}"}

    images_b64 = []
    for f in files or []:
        if f.content_type not in ALLOWED_TYPES:
            return {"error": f"不支持的文件类型: {f.filename} ({f.content_type})"}
        raw = await f.read()
        if len(raw) > MAX_IMAGE_MB * 1024 * 1024:
            return {"error": f"文件过大（>{MAX_IMAGE_MB}MB）: {f.filename}"}
        images_b64.append(_img_to_b64(raw))

    try:
        result = await essay_mod.grade_essay(
            images_b64, text, base_url, api_key, model,
            subject=subject, total_score=total_score,
            grade_level=grade_level, title=title)
    except httpx.HTTPStatusError as e:
        return {"error": f"大模型返回 {e.response.status_code}：{e.response.text[:150]}"}
    except (httpx.ConnectError, httpx.TimeoutException) as e:
        return {"error": f"大模型连接失败/超时：{type(e).__name__}"}
    except Exception as e:  # noqa: BLE001
        logger.warning("作文批改失败: %s", e)
        return {"error": f"作文批改失败：{e}"}

    essay_id = None
    if archive.available():
        try:
            class_id = archive.ensure_class(class_name) if class_name.strip() else None
            student_id = None
            if student_name.strip():
                if class_id is None:
                    class_id = archive.ensure_class("未分班")
                student_id = archive.ensure_student(class_id, student_name.strip())
            essay_id = essay_mod.save_essay(result, student_id, class_id,
                                            subject, total_score)
        except Exception as e:  # noqa: BLE001
            logger.warning("作文批改入库失败（不影响返回）: %s", e)
    return {**result, "essay_id": essay_id}


@app.get("/api/essay/list")
def essay_list(student_id: int = 0, class_id: int = 0, limit: int = 20):
    if not archive.available():
        return {"essays": [], "error": "MySQL 未连接"}
    try:
        import essay as essay_mod
        return {"essays": essay_mod.list_essays(student_id or None, class_id or None, limit)}
    except Exception as e:  # noqa: BLE001
        return {"essays": [], "error": str(e)}


@app.get("/api/essay/{essay_id}")
def essay_detail(essay_id: int):
    if not archive.available():
        return {"error": "MySQL 未连接"}
    try:
        import essay as essay_mod
        r = essay_mod.get_essay(essay_id)
        return r or {"error": "记录不存在"}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.delete("/api/essay/{essay_id}")
def essay_delete(essay_id: int):
    try:
        import essay as essay_mod
        essay_mod.delete_essay(essay_id)
        return {"deleted": True}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


# ---------------- 知识库（教材 RAG） ----------------

@app.post("/api/kb/upload")
def kb_upload(
    file: UploadFile = File(...),
    title: str = Form(""),
    subject: str = Form(""),
    grade: str = Form(""),
):
    # 同步端点（线程池执行）：扫描版 PDF 要走 OCR，可能耗时几分钟，
    # 不能放在 async 端点里阻塞事件循环
    try:
        import kb
        content = file.file.read()
        raw_name = Path(file.filename or "").name
        # 标题统一取文件名（不含扩展名）；前端不再单独填标题，手工传空也走同一规则
        doc_title = (title or "").strip() or Path(raw_name).stem or "未命名文档"
        r = kb.add_doc(doc_title, subject, grade,
                       raw_name or "doc.txt", content)
        if r.get("error"):
            return r
        return {**r, "title": doc_title}
    except Exception as e:  # noqa: BLE001
        logger.warning("知识库上传失败: %s", e)
        return {"error": f"上传失败：{e}"}


@app.get("/api/kb/docs")
def kb_docs():
    import kb
    return {"docs": kb.list_docs(), "status": kb.status()}


@app.delete("/api/kb/{doc_id}")
def kb_delete(doc_id: int):
    try:
        import kb
        return kb.delete_doc(doc_id)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


@app.post("/api/kb/reingest/{doc_id}")
def kb_reingest(doc_id: int):
    """用最新解析逻辑原地重建文档向量（含坏文字层页 OCR 兜底）。"""
    import kb
    return kb.reingest(doc_id)


@app.get("/api/kb/search")
def kb_search(q: str, subject: str = "", top_k: int = 4):
    try:
        import kb
        return {"hits": kb.search(q, subject, top_k)}
    except Exception as e:  # noqa: BLE001
        logger.warning("知识库检索失败: %s", e)
        return {"hits": [], "error": str(e)}


@app.post("/api/check")
async def check_connection(
    base_url: str = Form(...),
    api_key: str = Form(""),
    model: str = Form(...),
):
    """测试与 vLLM 服务的连通性，并列出可用模型。"""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{base_url.rstrip('/')}/v1/models", headers=headers)
            resp.raise_for_status()
            models = [m["id"] for m in resp.json().get("data", [])]
            hint = ""
            if model not in models:
                hint = f"注意：填写的模型 {model} 不在服务列表中，可用模型：{models}"
    except Exception as e:  # noqa: BLE001
        return {"reachable": False, "models": [], "hint": f"无法连接 vLLM 服务：{e}"}
    return {"reachable": True, "models": models, "hint": hint}


async def _fullpage_finalize(
    questions: list, fail_cnt: int, page_count: int,
    base_url: str, api_key: str, model: str,
    subject: str, total_score: float,
    batch_name: str, class_name: str, student_name: str,
    interrupted: bool = False,
) -> dict:
    """整页直读收尾：算分 -> 总评 -> 入库 -> 组装返回（普通/流式两条路共用）。

    interrupted=True（手动中断）时跳过总评大模型调用，用已读题目的错因拼兜底评语，
    分数按已读出的题目折算并在返回里打 interrupted 标记。
    """
    total = len(questions)
    correct_cnt = sum(1 for q in questions if q["correct"])
    score = round(correct_cnt / total * total_score, 1) if total else None

    # 总评：把逐题情况汇总给模型写一段总评（纯文本），失败用错因拼接兜底
    lines = [f"题{i}（题号{q['no']}）：{'正确' if q['correct'] else '有误'}——{q['comment']}"
             for i, q in enumerate(questions, 1)]
    overall = ""
    if interrupted:
        wrong = [q["comment"] for q in questions if not q["correct"]]
        overall = sanitize_overall(
            f"批改已手动中断，以下评语仅基于已读出的 {total} 道题："
            + ("；".join(wrong[:5]) or "已读出的题目整体完成不错"))
        logger.info("整页直读被中断 [%s]，跳过总评大模型调用", batch_name or "未命名批次")
    else:
        async with httpx.AsyncClient() as client:
            try:
                overall = await judge_overall(
                    client, base_url, api_key, model, build_overall_prompt(subject, lines))
            except Exception as e:  # noqa: BLE001
                logger.warning("整页直读总评失败，用错因兜底: %s", e)
        if not overall:
            wrong = [q["comment"] for q in questions if not q["correct"]]
            overall = sanitize_overall("；".join(wrong[:5]) or "整体完成不错，继续保持")

    recognized = (f"整页直读 {page_count} 页（失败 {fail_cnt} 页），读出 {total} 道题，"
                  f"判对 {correct_cnt} 道")
    if interrupted:
        recognized += "（已手动中断，剩余题目未批改）"
    logger.info("整页直读完成 [%s]：%s", batch_name or "未命名批次", recognized)

    # 入库：题干用模型转写文本（天然完整干净），q_clean 直接预填，无需再"还原题目"
    record_id = None
    if archive.available() and questions:
        try:
            items = [{"problem_no": q["no"], "correct": q["correct"],
                      "tag": q["tag"], "comment": q["comment"]} for q in questions]
            record_id = archive.save_grade(
                subject, batch_name, items, overall,
                class_name=class_name, student_name=student_name, score=score)
            if record_id:
                rows = db.query(
                    "SELECT id FROM grade_items WHERE record_id=%s ORDER BY id",
                    (record_id,))
                for q, row in zip(questions, rows):
                    full = q["stem"]
                    if q["answer"]:
                        full += f"\n【学生作答】{q['answer']}"
                    if q["correct_answer"]:
                        full += f"\n【正确答案】{q['correct_answer']}"
                    db.execute(
                        "UPDATE grade_items SET q_text=%s, q_clean=%s WHERE id=%s",
                        (full[:4000], q["stem"][:2000], row["id"]))
        except Exception as e:  # noqa: BLE001
            logger.warning("整页直读入库失败（不影响返回）: %s", e)

    return {
        "batch_name": batch_name or "未命名批次",
        "subject": subject,
        "photo_count": page_count,
        "score": score,
        "comment": overall,
        "recognized": recognized,
        "marks": [],          # 整页直读不画圈，前端隐藏标注视图
        "interrupted": interrupted,
        "mode": "fullpage",   # 前端据此切换展示（逐题明细展开）
        "questions": questions,  # 每题单独说明：题干/作答/对错/错因/点评/正确答案
        "record_id": record_id,
        "error": "",
    }


async def _grade_fullpage(
    pages: list, base_url: str, api_key: str, model: str,
    subject: str, total_score: float, extra_req: str,
    batch_name: str, class_name: str, student_name: str,
) -> dict:
    """整页直读批改：整页图交给多模态模型转写并判错，不做 OCR/切题/裁剪。"""
    import fullpage as fp

    pages_b64 = [_img_to_b64(_page_to_bytes(im), max_side=1800) for im in pages]
    try:
        questions, fail_cnt, _interrupted = await fp.grade_all_pages(
            pages_b64, base_url, api_key, model, subject=subject, extra_req=extra_req)
    except Exception as e:  # noqa: BLE001
        logger.error("整页直读失败 [%s]: %s", batch_name, e)
        return _empty_result(batch_name, subject, len(pages), total_score,
                             f"整页直读失败：{type(e).__name__}: {e}")
    if not questions:
        return _empty_result(
            batch_name, subject, len(pages), total_score,
            "大模型未能从照片中读出任何题目——请检查照片清晰度或模型是否支持视觉",
            recognized=f"整页直读 {len(pages)} 页全部失败，请稍后重试")

    return await _fullpage_finalize(
        questions, fail_cnt, len(pages),
        base_url, api_key, model, subject, total_score,
        batch_name, class_name, student_name)


@app.post("/api/grade/stream")
async def grade_stream(
    files: list[UploadFile] = File(...),
    base_url: str = Form(...),
    api_key: str = Form(""),
    model: str = Form(...),
    subject: str = Form("数学"),
    total_score: float = Form(100),
    extra_req: str = Form(""),
    batch_name: str = Form(""),
    class_name: str = Form(""),
    student_name: str = Form(""),
):
    """整页直读流式批改（SSE）：题号列表、每组转写完成即推送，前端题目逐个出现。

    事件：progress / page_nos / page_group（部分题目，随到随推）/
          overall / done（最终结果，含 score/record_id/questions）。
    """
    if not files:
        raise HTTPException(400, "该批次未上传任何照片")
    pages: list[Image.Image] = []
    for f in files:
        if f.content_type not in ALLOWED_TYPES:
            raise HTTPException(400, f"不支持的文件类型: {f.filename} ({f.content_type})")
        raw = await f.read()
        if len(raw) > MAX_IMAGE_MB * 1024 * 1024:
            raise HTTPException(400, f"文件过大（>{MAX_IMAGE_MB}MB）: {f.filename}")
        pages.append(deskew_ex(Image.open(io.BytesIO(raw)).convert("RGB"))[0])

    import fullpage as fp
    pages_b64 = [_img_to_b64(_page_to_bytes(im), max_side=1800) for im in pages]
    queue: asyncio.Queue = asyncio.Queue()
    job_id = uuid.uuid4().hex[:12]
    cancel_event = asyncio.Event()
    _GRADE_JOBS[job_id] = cancel_event

    async def on_event(ev: dict):
        await queue.put(ev)

    async def sse(obj: dict) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    async def gen():
        yield await sse({"type": "start", "job_id": job_id})
        task = asyncio.create_task(fp.grade_all_pages(
            pages_b64, base_url, api_key, model,
            subject=subject, extra_req=extra_req, on_event=on_event,
            cancel_event=cancel_event))
        try:
            questions: list[dict] = []
            while True:
                get_task = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({get_task, task},
                                             return_when=asyncio.FIRST_COMPLETED)
                if get_task in done:
                    ev = get_task.result()
                    if ev.get("type") == "page_group":
                        questions.extend(ev.get("questions") or [])
                    yield await sse(ev)
                    continue  # task 可能也已完成，下一轮再收尾
                get_task.cancel()
                break
            try:
                all_questions, fail_cnt, interrupted = task.result()
            except Exception as e:  # noqa: BLE001
                yield await sse({"type": "done",
                                 "result": _empty_result(batch_name, subject, len(pages),
                                                         total_score,
                                                         f"整页直读失败：{type(e).__name__}: {e}")})
                return
            # stream 中已累计的题目仅用于进度展示，最终以 task 返回为准（含排序）
            if not all_questions:
                yield await sse({"type": "done", "result": _empty_result(
                    batch_name, subject, len(pages), total_score,
                    ("已中断：本批尚未读出任何题目" if interrupted
                     else "大模型未能从照片中读出任何题目——请检查照片清晰度或模型是否支持视觉"),
                    recognized=f"整页直读 {len(pages)} 页全部失败，请稍后重试")})
                return
            result = await _fullpage_finalize(
                all_questions, fail_cnt, len(pages),
                base_url, api_key, model, subject, total_score,
                batch_name, class_name, student_name, interrupted=interrupted)
            yield await sse({"type": "overall", "comment": result["comment"]})
            yield await sse({"type": "done", "result": result})
        finally:
            # 收尾兜底：无论异常、中断还是客户端断开，都停掉后台批改任务，
            # 避免报错后剩余分组请求继续打 vLLM 白白烧算力
            if not task.done():
                task.cancel()
            _GRADE_JOBS.pop(job_id, None)

    from fastapi.responses import StreamingResponse
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@app.post("/api/grade/cancel")
async def grade_cancel(req: dict):
    """中断进行中的批改（切题批改/整页直读）：{job_id}。

    置位取消标记后：排队中的页/组不再发起，正在生成的组自然跑完；
    已读出的题目保留并正常算分入库（分数按已读题数折算）。
    """
    job_id = str(req.get("job_id") or "")
    ev = _GRADE_JOBS.get(job_id)
    if not ev:
        return {"error": "任务不存在或已结束"}
    ev.set()
    logger.info("收到批改中断请求 job=%s", job_id)
    return {"cancelled": True}


def _page_to_bytes(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()


@app.post("/api/grade")
async def grade(
    files: list[UploadFile] = File(...),
    base_url: str = Form(...),
    api_key: str = Form(""),
    model: str = Form(...),
    subject: str = Form("数学"),
    total_score: float = Form(100),
    extra_req: str = Form(""),
    batch_name: str = Form(""),
    class_name: str = Form(""),
    student_name: str = Form(""),
    mode: str = Form("smart"),
    job_id: str = Form(""),
):
    """对一批作业（可多张照片）进行批改。

    mode=smart（默认）：逐页 OCR -> 按题号切题 -> 逐题送大模型判错
          -> 按 idx 映射 -> 用 OCR 坐标生成圈注（程序画圈）-> 等权计算得分。
    mode=fullpage（整页直读）：不做 OCR 切题，整页交给多模态大模型，
          由模型转写每道题的完整题干+学生作答并判错——题目文本天然完整，
          解决拍歪/复杂排版下切题漏题、裁剪切字的问题（无圈注）。
    """
    if not files:
        raise HTTPException(400, "该批次未上传任何照片")

    # 1) 读图
    pages: list[Image.Image] = []
    page_rotated: list[float] = []  # 每页纠偏实际旋转的角度（0=未旋转）
    for f in files:
        if f.content_type not in ALLOWED_TYPES:
            raise HTTPException(400, f"不支持的文件类型: {f.filename} ({f.content_type})")
        raw = await f.read()
        if len(raw) > MAX_IMAGE_MB * 1024 * 1024:
            raise HTTPException(400, f"文件过大（>{MAX_IMAGE_MB}MB）: {f.filename}")
        # 自动纠偏：拍歪的试卷转正后再 OCR/切题/裁剪，避免裁剪图切字
        fixed, ang = deskew_ex(Image.open(io.BytesIO(raw)).convert("RGB"))
        pages.append(fixed)
        page_rotated.append(ang)

    # ---- 整页直读模式：跳过 OCR/切题/裁剪，整页交给多模态模型 ----
    if mode == "fullpage":
        return await _grade_fullpage(
            pages, base_url, api_key, model, subject, total_score,
            extra_req, batch_name, class_name, student_name)

    # ---- 切题批改模式：OCR 切题 + 逐题判错（支持 job_id 中断）----
    cancel_event = asyncio.Event()
    if job_id:
        _GRADE_JOBS[job_id] = cancel_event
    try:
        return await _grade_smart(
            pages, page_rotated, cancel_event,
            base_url, api_key, model, subject, total_score,
            extra_req, batch_name, class_name, student_name)
    finally:
        if job_id:
            _GRADE_JOBS.pop(job_id, None)


async def _grade_smart(
    pages: list, page_rotated: list, cancel_event: asyncio.Event,
    base_url: str, api_key: str, model: str,
    subject: str, total_score: float,
    extra_req: str, batch_name: str, class_name: str, student_name: str,
) -> dict:
    """切题批改主体（mode=smart）：OCR -> 切题 -> 逐题判错 -> 总评 -> 圈注 -> 入库。

    cancel_event 被 /api/grade/cancel 置位后：未发出的判错请求不再发送，
    已发出的（并发闸门内）自然跑完，已批改题目正常算分入库。
    """
    # 2) OCR 定位（逐页出行，不做切题：切题交给大模型，几何算法兜底）
    try:
        page_blocks = []  # [(page, blocks)] 供几何切题兜底
        pages_lines = []  # [(page, [按栏分组的行])] 供大模型行分组
        for i, im in enumerate(pages, 1):
            blocks = ocr_image(im)
            page_blocks.append((i, blocks))
            pages_lines.append((i, lines_by_column(blocks)))
    except Exception as e:  # noqa: BLE001
        err = f"OCR 定位失败（首次运行需联网下载模型）：{e}"
        logger.error("OCR 失败 [%s]: %s", batch_name, err)
        return _empty_result(batch_name, subject, len(pages), total_score, err)

    # 3) 切题 + 判错（同一个连接池：先分组再判错）
    # 切题优先级：YOLO 检测模型 > 大模型行分组 > 几何切题
    det = get_detector()
    async with httpx.AsyncClient() as client:
        if det:
            # 3.1a 检测模型直接输出题目框，OCR 行按中心点归属组题
            all_problems, grouping = [], "检测模型"
            for i, im in enumerate(pages, 1):
                try:
                    boxes = det_mod.detect(im)
                except Exception as e:  # noqa: BLE001
                    logger.warning("检测推理失败（回退行分组）: %s", e)
                    all_problems, grouping = [], ""
                    break
                all_problems.extend(
                    problems_from_boxes(i, boxes, page_blocks[i - 1][1], page_size=im.size)
                )
            if all_problems:
                all_problems.sort(key=lambda p: (p["page"], p["box"][1], p["box"][0]))

        if not det or not all_problems:
            # 3.1b 大模型"行分组"优先（纯文本、不定位）；失败/不可靠回退几何切题
            groups = await group_problems(client, base_url, api_key, model, pages_lines, subject)
            if groups:
                all_problems = problems_from_groups(groups)
                grouping = "大模型行分组"
                all_problems.sort(key=lambda p: (p["page"], p["box"][1], p["box"][0]))
            else:
                all_problems, grouping = [], "几何切题"
                for page, blocks in page_blocks:
                    all_problems.extend(segment_problems(blocks, page))

        if not all_problems:
            return _empty_result(
                batch_name, subject, len(pages), total_score, "",
                recognized="OCR 未识别到可批改的题目，请检查图片清晰度",
            )

        # 3.14 去重：同一题被检测出重叠框时只保留文字最全的一份
        n_before = len(all_problems)
        all_problems = det_mod.dedupe_problems(all_problems)
        if len(all_problems) != n_before:
            logger.info("重复题合并 %d 处 [%s]", n_before - len(all_problems), batch_name)

        # 3.15 跨页续题合并：上一页末题延伸到页底 + 下一页首段无题号 -> 拼回同一题
        page_sizes = {i: im.size for i, im in enumerate(pages, 1)}
        all_problems, xpage_cnt = merge_cross_page(all_problems, page_sizes)
        if xpage_cnt:
            logger.info("跨页续题合并 %d 处 [%s]", xpage_cnt, batch_name)

        # 3.2 逐题判错：每题独立请求（OCR 文字 + 该题裁剪图），结果按调用顺序对应。
        # 之前一次请求判全部题，大模型在 40+ 段文字/图里数错 idx，导致圈和批注错位。
        use_vl = os.environ.get("HW_JUDGE_WITH_IMAGES", "1") == "1"
        sem = asyncio.Semaphore(int(os.environ.get("HW_JUDGE_CONCURRENCY", "4")))
        fail_cnt = 0

        async def judge_at(i: int, p: dict) -> dict:
            nonlocal fail_cnt
            if cancel_event.is_set():  # 已中断：还没轮到的请求直接跳过，不再打 vLLM
                return {"idx": i, "correct": True, "comment": "", "_cancel": True}
            prompt = build_one_prompt(subject, extra_req, p["no"], p["text"])
            img = None
            if use_vl:
                pg = pages[p["page"] - 1] if 0 < p["page"] <= len(pages) else pages[0]
                img = _crop_b64(pg, p["box"], tag=f"{(batch_name or 'batch')}_{i:02d}")
            async with sem:
                try:
                    r = await judge_one(client, base_url, api_key, model, prompt, img)
                    r["idx"] = i
                    return r
                except Exception as e:  # noqa: BLE001
                    fail_cnt += 1
                    logger.warning("题%d（题号%s）判错失败: %s [%s]", i, p["no"], e, batch_name)
                    return {"idx": i, "correct": True,
                            "comment": "批改超时，请老师复核", "_fail": True}

        # 送审内容留档（INFO 日志）：出现"对题误判"时可对照大模型实际收到的文字
        for i, p in enumerate(all_problems, 1):
            head = p["text"][:80].replace("\n", " ⏎ ")
            logger.info("送审 [%s] 题%d 题号%s %d字: %s", batch_name, i, p["no"], len(p["text"]), head)

        results = await asyncio.gather(*(judge_at(i, p) for i, p in enumerate(all_problems, 1)))

        # 中断收尾：剔除"取消时还没轮到"的题目（_cancel 标记），已完成的保留算分入库
        interrupted = cancel_event.is_set()
        if interrupted:
            kept = [(p, r) for p, r in zip(all_problems, results) if not r.get("_cancel")]
            all_problems = [p for p, _ in kept]
            results = [r for _, r in kept]
        if interrupted and not results:
            return _empty_result(batch_name, subject, len(pages), total_score,
                                 "已中断：本批尚未批改出任何题目",
                                 recognized="切题完成，已手动中断，未批改任何题目")
        if fail_cnt and fail_cnt >= len(results):
            err = ("大模型判错全部失败——vLLM 服务可能不可用或正忙"
                   "（例如同一台 GPU 在跑 YOLO 训练），请稍后重试")
            logger.error("判错全部失败 [%s]", batch_name)
            return _empty_result(batch_name, subject, len(pages), total_score, err)

        # 整份总评：基于逐题结果汇总（纯文本一次请求）。
        # 先剔除"非题目内容"（姓名/页眉/章节标题）：不圈出、不进总评、不计入总分
        pairs = []
        nonproblem_cnt = 0
        for prob, r in zip(all_problems, results):
            if r.get("correct", True) and "非题目" in str(r.get("comment") or ""):
                nonproblem_cnt += 1
                continue
            pairs.append((prob, r))
        if nonproblem_cnt:
            logger.info("剔除非题目内容 %d 处（不圈出、不计分）[%s]", nonproblem_cnt, batch_name)

        lines = [f"题{i}（题号{p['no']}）：{'正确' if r['correct'] else '有误'}——{r['comment']}"
                 for i, (p, r) in enumerate(pairs, 1)]
        if interrupted:
            # 已中断：跳过总评大模型调用，用错因拼接兜底（与整页直读中断策略一致）
            wrong = [r["comment"] for _, r in pairs if not r["correct"]]
            overall = sanitize_overall(
                f"批改已手动中断，以下评语仅基于已批改的 {len(pairs)} 道题："
                + ("；".join(wrong[:5]) or "已批改的题目整体完成不错"))
            logger.info("切题批改被中断 [%s]，跳过总评大模型调用", batch_name or "未命名批次")
        else:
            try:
                overall = await judge_overall(
                    client, base_url, api_key, model,
                    build_overall_prompt(subject, lines))
            except Exception as e:  # noqa: BLE001
                logger.warning("总评请求失败，用逐题点评兜底: %s", e)
                overall = ""
        if not overall:
            wrong = [r["comment"] for _, r in pairs if not r["correct"]]
            overall = sanitize_overall("；".join(wrong[:5]) or "整体完成不错，继续保持")
        jr = {"comment": overall, "problems": [r for _, r in pairs]}
        logger.info("逐题判错完成 [%s]：%d 题（另剔除非题目 %d 处），%d 题请求失败",
                    batch_name, len(pairs), nonproblem_cnt, fail_cnt)

    # 4) 程序画圈：按 idx 映射判错结果 -> 用 OCR 坐标生成 marks
    judg_map = {}
    for p in jr.get("problems") or []:
        try:
            judg_map[int(p["idx"])] = p
        except (TypeError, ValueError):
            continue
    for i, j in sorted(judg_map.items()):
        logger.info("判回 [%s] 题%d correct=%s: %s",
                    batch_name, i, j.get("correct"), (j.get("comment") or "")[:60])

    marks, correct_cnt = [], 0
    for i, (prob, j) in enumerate(pairs, 1):
        correct = bool(j.get("correct", True))
        if correct:
            correct_cnt += 1
        base = {
            "page": prob["page"],
            "box": [round(v, 1) for v in prob["box"]],  # 来自 OCR（程序定位）
            "kind": "good" if correct else "error",
            "label": str(j.get("comment", "")).strip()[:80],
            "problem_no": prob["no"],
        }
        marks.append(base)
        # 跨页续题：其余页的框各画一个圈，标"接上张"（同一道题、同一份判错意见）
        for eb in prob.get("extra_boxes", []):
            marks.append({**base, "page": eb["page"],
                          "box": [round(v, 1) for v in eb["box"]], "cont": True})

    total = len(pairs)
    score = round(correct_cnt / total * total_score, 1) if total else None
    comment = (jr.get("comment") or "").strip()
    recognized = f"OCR 识别 {total} 道题（{len(pages)} 页·{grouping}），判对 {correct_cnt} 道"
    if interrupted:
        recognized += "（已手动中断，剩余题目未批改）"

    logger.info("批改完成 [%s] %d题 -> %s分（%d错）",
                batch_name or "未命名批次", total, score, total - correct_cnt)

    # 5) 学习档案入库（MySQL 不可用时跳过，不影响批改结果返回）
    record_id = None
    if archive.available():
        try:
            items = [{"problem_no": p["no"], "correct": bool(r.get("correct", True)),
                      "tag": r.get("tag") or "", "comment": r.get("comment") or ""}
                     for p, r in pairs]
            record_id = archive.save_grade(subject, batch_name, items, comment,
                                           class_name=class_name,
                                           student_name=student_name,
                                           score=score)
            if record_id:
                _persist_mistake_assets(record_id, pages, pairs)
        except Exception as e:  # noqa: BLE001
            logger.warning("档案入库失败（不影响批改）: %s", e)

    # 转正过的页面随结果返回展示图：前端标注底图必须与圈注同一坐标系，
    # 否则 90° 竖拍/斜拍页的圈注会整体错位（未旋转的页传 null，前端用原图）
    page_images = None
    if any(page_rotated):
        page_images = [
            f"data:image/jpeg;base64,{_img_to_b64(_page_to_bytes(im), max_side=1400)}"
            if ang else None
            for im, ang in zip(pages, page_rotated)
        ]

    return {
        "batch_name": batch_name or "未命名批次",
        "subject": subject,
        "photo_count": len(pages),
        "score": score,
        "comment": comment,
        "recognized": recognized,
        "marks": marks,
        "page_images": page_images,
        "record_id": record_id,
        "interrupted": interrupted,
        "mode": "smart",
        "error": "",
    }


def _empty_result(batch_name, subject, photo_count, total_score, error, recognized=""):
    return {
        "batch_name": batch_name or "未命名批次",
        "subject": subject,
        "photo_count": photo_count,
        "score": None,
        "comment": "",
        "recognized": recognized,
        "marks": [],
        "error": error,
    }


# 生产环境：若已构建前端，挂载 dist 静态资源；否则只提供 API（开发期由 Vite 代理）
if BUILD_DIR.exists():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=str(BUILD_DIR), html=True), name="frontend")
    logger.info("已挂载前端构建产物: %s", BUILD_DIR)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8100)
