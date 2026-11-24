"""整页直读批改：不做 OCR 切题/裁剪，整页交给 VLM 一次读完。

背景：OCR 切题管线在拍歪、排版复杂、图形题多的试卷上会切漏/切碎题目。
qwen2.5-VL 是多模态模型，整页读图转写每道题（题号、完整题干、学生作答），
题目文本天然完整，错题本直接用转写文本，无需依赖裁剪图。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re

import httpx

logger = logging.getLogger(__name__)

PAGE_PROMPT = """你是阅卷老师。请仔细阅读这张{subject}作业/试卷照片，找出上面的所有题目并批改。

要求：
1. 转写每道题：题干要完整（包括选择题的选项 A/B/C/D、填空题的下划线空位、图形题用文字描述图形要素），学生手写的作答内容转写为 answer。
2. 逐题批改：判断学生作答是否正确，错的给出错因分类（概念不清/计算错误/审题错误/步骤缺失/书写不规范/未作答）和一句话点评，并给出正确答案。
3. 跳过非题目内容（姓名、页眉、章节标题、"解："后的纯过程若无独立题号则并入所属题）。
4. 跨页的题目：本页只转写本页出现的部分，后续页会单独处理。
5. 只输出 JSON 数组，不要任何其他文字。格式：
[{{"no": "题号", "stem": "完整题干", "answer": "学生作答", "correct": true或false, "tag": "错因或空", "comment": "一句话点评", "correct_answer": "正确答案"}}]
若照片上没有任何题目，输出 []。{extra}"""

_PAGE_JSON_RE = re.compile(r"\[.*\]", re.S)


def parse_page_questions(text: str) -> list[dict]:
    """从模型回复中稳健解析题目 JSON 数组。"""
    if not text:
        return []
    s = text.strip()
    # 剥掉 ```json 围栏
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.S).strip()
    m = _PAGE_JSON_RE.search(s)
    if m:
        s = m.group(0)
    try:
        arr = json.loads(s)
    except json.JSONDecodeError:
        # 容错：截到最后一个完整对象
        s2 = s[: s.rfind("}") + 1] + "]"
        try:
            arr = json.loads(s2)
        except json.JSONDecodeError:
            logger.warning("整页直读：JSON 解析失败: %s", s[:120])
            return []
    if not isinstance(arr, list):
        return []
    out = []
    for it in arr:
        if not isinstance(it, dict) or not str(it.get("stem") or "").strip():
            continue
        out.append({
            "no": str(it.get("no") or "").strip()[:20],
            "stem": str(it.get("stem") or "").strip(),
            "answer": str(it.get("answer") or "").strip(),
            "correct": bool(it.get("correct", True)),
            "tag": str(it.get("tag") or "").strip()[:32],
            "comment": str(it.get("comment") or "").strip()[:255],
            "correct_answer": str(it.get("correct_answer") or "").strip()[:500],
        })
    return out


def _content(prompt: str, image_b64: str) -> list:
    return [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
        {"type": "text", "text": prompt},
    ]


async def grade_page(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    image_b64: str,
    subject: str = "",
    extra_req: str = "",
) -> list[dict]:
    """单页整读：返回该页的题目列表（含批改结果）。失败返回空列表。"""
    prompt = PAGE_PROMPT.format(subject=subject or "", extra=(f"\n6. 老师额外要求：{extra_req}" if extra_req else ""))
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": _content(prompt, image_b64)}],
        "max_tokens": int(os.environ.get("HW_FULLPAGE_MAX_TOKENS", "3000")),
        "temperature": 0.1,
    }
    resp = await client.post(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        json=payload, headers=headers,
        timeout=float(os.environ.get("HW_FULLPAGE_TIMEOUT", "1200")),
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    return parse_page_questions(content)


GROUP_PROMPT = """你是阅卷老师。请仔细阅读这张{subject}作业/试卷照片，只处理题号为 {nos} 的题目（共 {n} 道），其他题目忽略。

要求：
1. 转写每道题：题干要完整（包括选择题的选项 A/B/C/D、填空题的下划线空位、图形题用文字描述图形要素），学生手写的作答内容转写为 answer。
2. 逐题批改：判断学生作答是否正确，错的给出错因分类（概念不清/计算错误/审题错误/步骤缺失/书写不规范/未作答）和一句话点评（comment 控制在 30 字内），并给出正确答案（correct_answer 控制在 50 字内）。
3. 跳过非题目内容（姓名、页眉、章节标题）。
4. 找不到的题号直接跳过，不要编造。
5. 只输出 JSON 数组，不要任何其他文字。格式：
[{{"no": "题号", "stem": "完整题干", "answer": "学生作答", "correct": true或false, "tag": "错因或空", "comment": "一句话点评", "correct_answer": "正确答案"}}]
若这些题号在照片上都不存在，输出 []。{extra}"""

LIST_PROMPT = """请仔细阅读这张作业/试卷照片，列出上面所有题目的题号（按出现顺序，不含被划掉/批改痕迹单独算）。只输出 JSON 数组，如 ["1","2","3"]，不要任何其他文字。若照片上没有题目，输出 []。"""


async def list_page_nos(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    image_b64: str,
) -> list[str]:
    """第一阶段：快速列出本页题号（输出极短，几十秒）。失败返回空列表。"""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": _content(LIST_PROMPT, image_b64)}],
        "max_tokens": 300,
        "temperature": 0.0,
    }
    resp = await client.post(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        json=payload, headers=headers, timeout=300,
    )
    resp.raise_for_status()
    return _parse_nos(resp.json()["choices"][0]["message"]["content"])


def _parse_nos(text: str) -> list[str]:
    """解析题号列表 JSON。"""
    if not text:
        return []
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.S).strip()
    m = re.search(r"\[.*\]", s, re.S)
    if m:
        s = m.group(0)
    try:
        arr = json.loads(s)
    except json.JSONDecodeError:
        return []
    return [str(x).strip()[:20] for x in arr if str(x).strip()][:60]


async def grade_page_grouped(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    image_b64: str,
    subject: str = "",
    extra_req: str = "",
    group_size: int = 3,
    page: int = 1,
    on_event=None,
    cancel_event: asyncio.Event | None = None,
) -> tuple[list[dict], str]:
    """两阶段整读：先列题号，再按组并发转写批改。

    单次请求只转写 group_size 道题，输出短不会撞读超时；分组并发压总时长。
    on_event: 异步回调，流式推进度事件（nos/group/page_done），SSE 端点用。
    cancel_event: 置位后不再发起新的分组请求（已在生成的组自然跑完）。
    返回 (题目列表, 模式说明)；题号列表失败时回退整页单次读（返回 mode='whole'）。
    """
    cancelled = bool(cancel_event and cancel_event.is_set())
    if cancelled:
        return [], "cancelled"
    async def emit(ev: dict):
        if on_event:
            try:
                await on_event(ev)
            except Exception:  # noqa: BLE001
                pass

    try:
        nos = await list_page_nos(client, base_url, api_key, model, image_b64)
    except Exception as e:  # noqa: BLE001
        logger.warning("题号列表失败（%s: %s），回退整页单次读", type(e).__name__, e)
        nos = []
    if not nos:
        qs = await grade_page(client, base_url, api_key, model, image_b64,
                              subject=subject, extra_req=extra_req)
        await emit({"type": "page_group", "page": page, "questions": qs})
        await emit({"type": "page_done", "page": page, "count": len(qs), "mode": "whole"})
        return qs, "whole"
    await emit({"type": "page_nos", "page": page, "nos": nos})

    # 题号去重保序，按 group_size 分组
    seen, uniq = set(), []
    for n in nos:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    groups = [uniq[i:i + group_size] for i in range(0, len(uniq), group_size)]
    logger.info("整页直读：题号 %s -> %d 组", uniq, len(groups))

    prompt_extra = (f"\n6. 老师额外要求：{extra_req}" if extra_req else "")
    sem = asyncio.Semaphore(int(os.environ.get("HW_FULLPAGE_CONCURRENCY", "3")))

    async def one_group(gnos: list[str]) -> list[dict]:
        if cancel_event is not None and cancel_event.is_set():
            return []  # 已请求中断：排队中的组不再发起
        prompt = GROUP_PROMPT.format(subject=subject or "", nos="、".join(gnos),
                                     n=len(gnos), extra=prompt_extra)
        async with sem:
            try:
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": _content(prompt, image_b64)}],
                    "max_tokens": int(os.environ.get("HW_FULLPAGE_MAX_TOKENS", "2500")),
                    "temperature": 0.1,
                }
                resp = await client.post(
                    f"{base_url.rstrip('/')}/v1/chat/completions",
                    json=payload, headers=headers,
                    timeout=float(os.environ.get("HW_FULLPAGE_TIMEOUT", "1200")),
                )
                resp.raise_for_status()
                return parse_page_questions(resp.json()["choices"][0]["message"]["content"])
            except Exception as e:  # noqa: BLE001
                logger.warning("题号 %s 分组转写失败: %s: %s",
                               gnos, type(e).__name__, e)
                return []

    results = await asyncio.gather(*(one_group(g) for g in groups))
    # 组完成的先后顺序即到达顺序，逐组推事件（流式）
    qs_all = []
    for g, lst in zip(groups, results):
        for q in lst:
            q["page"] = page
        qs_all.extend(lst)
        if lst:
            await emit({"type": "page_group", "page": page, "questions": lst})
    await emit({"type": "page_done", "page": page, "count": len(qs_all), "mode": "grouped"})
    # 按题号列表顺序排列（读不出来的自然缺失）
    order = {n: i for i, n in enumerate(uniq)}
    qs_all.sort(key=lambda q: order.get(q["no"], 10_000))
    return qs_all, "grouped"


async def grade_all_pages(
    pages_b64: list[str],
    base_url: str,
    api_key: str,
    model: str,
    subject: str = "",
    extra_req: str = "",
    on_event=None,
    cancel_event: asyncio.Event | None = None,
) -> tuple[list[dict], int, bool]:
    """逐页两阶段整读（列题号 -> 分组并发转写），按页序合并。

    on_event: 异步回调，流式推进度事件（透传 page 字段）。
    cancel_event: 置位后剩余页/组不再发起。
    返回 (题目列表, 失败页数, 是否被中断)。题目结构：{page, no, stem, answer, correct, tag, comment, correct_answer}
    """
    client = httpx.AsyncClient()
    try:
        sem = asyncio.Semaphore(int(os.environ.get("HW_FULLPAGE_CONCURRENCY", "3")))

        async def one(idx: int, b64: str) -> list[dict]:
            if cancel_event is not None and cancel_event.is_set():
                return []  # 已请求中断：排队中的页不再发起
            async with sem:
                try:
                    qs, mode = await grade_page_grouped(
                        client, base_url, api_key, model, b64,
                        subject=subject, extra_req=extra_req,
                        group_size=int(os.environ.get("HW_FULLPAGE_GROUP_SIZE", "3")),
                        page=idx, on_event=on_event, cancel_event=cancel_event)
                    logger.info("整页直读 第%d页（%s）：%d 题", idx, mode, len(qs))
                    for q in qs:
                        q["page"] = idx
                    return qs
                except Exception as e:  # noqa: BLE001
                    logger.warning("整页直读 第%d页失败: %s: %s", idx, type(e).__name__, e)
                    return []

        page_lists = await asyncio.gather(*(one(i + 1, b) for i, b in enumerate(pages_b64)))
    finally:
        await client.aclose()

    questions = [q for lst in page_lists for q in lst]
    fail = sum(1 for lst in page_lists if not lst)
    interrupted = bool(cancel_event is not None and cancel_event.is_set())
    if interrupted:
        logger.info("整页直读被手动中断：已读出 %d 题保留", len(questions))
    return questions, fail, interrupted
