"""
大模型判错模块（多模态：OCR 文字 + 每题原图裁剪）
- 大模型（qwen2.5-32b-vl）同时接收 OCR 文字与题目区域裁剪图
- 学生手写解答以图片为准——手写 OCR 误差大，纯文本判错会冤枉学生
- 输出结构化 JSON：逐题 correct / comment，程序据此 + OCR 坐标完成画圈
"""
import json
import logging
import re

import httpx

logger = logging.getLogger("homework-grader.grader")


def build_judge_prompt(subject: str, total_score: float, extra_req: str, problems: list) -> str:
    """构造"逐题判断正误"提示词。problems 已含 (page, no, text)。"""
    lines = []
    for i, p in enumerate(problems, 1):
        lines.append(f"（{i}）【第{p['page']}页 · 题号：{p['no']}】\n{p['text']}")
    problem_block = "\n\n".join(lines)
    extra = extra_req.strip() or "无"

    return f"""你是一位严谨负责的{subject}老师，正在批改学生作业。下面是把作业照片用 OCR 识别出文字后，按系统编号 (1)(2)(3)... 整理出的各题内容（包含题目与学生的作答文字）。

你只负责"判断对错"，定位已由 OCR 完成，因此：
1. 逐题阅读学生作答并判断是否正确；
2. 判断准则：确认学生作答错误时才令 correct=false；正确或"文字识别不全、无法判断正误"都令 correct=true，并在 comment 中注明"识别不清，请老师复核"——千万不要在信息不足时武断判错；
3. 每题内容应以题号开头（如"3."）。若某题文字中混入了其它题的内容（OCR 切分误差），只判断与该题号对应的部分，忽略混入的其它题文字，更不要因混入内容而判错；
4. 题号为"未编号"的内容可能是姓名、页眉、页码或跨页续段：若是姓名/页眉/页码等非题目内容，令 correct=true 且 comment 写"非题目内容"；若明显是某题的解答续段，按其内容正常判断；
5. 对每题给一句面向家长的简短点评（指出错因或亮点），中文 25 字以内，语气鼓励、委婉；comment 必须针对该题自身内容，不要提及本题没有的知识点或图形；
6. 额外批改要求：{extra}。

各题内容如下：
{problem_block}

随本消息附有上述各题的原图裁剪图（按 (1)~({len(problems)}) 顺序一一对应）。
学生手写解答以图片为准，OCR 文字可能有识别错误（乱码/漏字），不要因文字乱码判错；
请以图片中的实际手写内容判断每题对错。

请只输出一个 JSON 对象，不要输出任何其他文字，格式如下（注意：下面文字仅为格式演示，禁止照抄，必须基于真实识别内容撰写）：
{{"comment": "<针对整份作业的总评，80-200字，指出整体情况、主要问题、改进建议，语气鼓励>",
  "problems": [
    {{"idx": 1, "correct": true, "comment": "步骤规范"}},
    {{"idx": 2, "correct": false, "comment": "计算错误，正确应为..."}}
  ]}}
要求：problems 数组必须覆盖上面全部 (1)~({len(problems)}) 题，idx 为系统编号（1-based，与上面顺序一致）。满分参考 {total_score} 分（仅用于总评语境，不需要你给分）。"""


def extract_json(text: str) -> dict:
    """从模型输出中鲁棒提取 JSON（可能带 markdown 代码块或多余文字）。

    两级容错：
    1) 常规清洗（剥 ```json 代码块 / 截取首尾大括号）后 json.loads；
    2) 失败时用 json_repair 修复——小模型输出教案/试题这类长 JSON 时，
       常见「字符串里的引号没转义」「输出被截断少右括号」「尾逗号」，
       json_repair 能修掉大部分，避免整次生成直接报废。
    """
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if m:
        text = m.group(1)
    else:
        s, e = text.find("{"), text.rfind("}")
        if s != -1 and e > s:
            text = text[s : e + 1]
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        try:
            from json_repair import repair_json
            fixed = repair_json(text, return_objects=True)
            if isinstance(fixed, dict) and fixed:
                return fixed
        except Exception:
            pass
        raise


def build_one_prompt(subject: str, extra_req: str, no: str, text: str) -> str:
    """构造单题判错提示词（图片为主依据，OCR 文字仅辅助）。"""
    extra = extra_req.strip() or "无"
    # 无题号段可能是某题的局部片段（子问/解答步骤/上题残留）——判错必须更保守，
    # 否则一个残段被当独立题，"解答不完整/逻辑错误"全是误报
    frag_rule = ""
    if str(no).startswith("未编号"):
        frag_rule = """
6. 题号缺失（未编号）：该区域很可能是某道题的局部片段（子问、解答步骤或上题残留）。
   只有当图片中能看出完整的题目条件与对应的完整解答、且确实做错时才判错；
   若内容只是片段、看不出完整题意，一律 correct=true，comment 写"题目片段，请老师复核"。"""
    return f"""你是一位严谨负责的{subject}老师，正在批改学生作业中的一道题（题号：{no}）。

本消息附有【该题区域的原图裁剪图】——这是你判断的唯一依据，请先仔细看清图片里学生的书写。
另附该题的 OCR 识别文字，仅供参考（OCR 常有错字、漏字、截断，不可作为判错依据）。

判断准则（按优先级）：
1. 以图片为最高依据：只按图片中学生真实书写的内容判断对错。OCR 文字与图片不一致时，一律以图片为准；
2. 正确或看不清都判对：若图片中能看出学生答对（含义正确即可，表述不同、简写都算对），correct=true；
   若图片模糊、裁剪不全、看不出学生写了什么，也 correct=true 并写"识别不清，请老师复核"——不要凭 OCR 文字猜错；
3. 必须图证才能判错：只有当你从图片中确实看出学生做错（答案错误/明显遗漏关键内容）时，才 correct=false；
4. 错别字不算错：OCR 文字里的错别字（如同音字、形近字，如"颜色"识别成"颜免"）是识别误差；
   学生手写中的个别错别字、字迹潦草也不作为判错理由，comment 中不要纠正文字；
5. 非题目内容：若该区域是姓名、页眉、页码、章节标题，correct=true 且 comment 写"非题目内容"；{frag_rule}
6. comment 为面向家长的简短点评（指出错因或亮点），中文 25 字以内，语气鼓励、委婉，只针对本题；
7. 额外批改要求：{extra}。

tag 字段说明（用于班级学习档案的错误归因统计）：答对或非题目内容时填"无"；
判错时从以下归类中选最贴切的一个（不要自创）：运算顺序、符号处理、概念混淆、
计算失误、步骤缺失、审题不清、单位换算、图形理解、书写不规范。

本题 OCR 文字（仅参考，可能有错字/截断）：
{text}

只输出一个 JSON 对象，不要任何其他文字：
{{"correct": true, "comment": "...", "tag": "错误归类"}}"""


def build_judge_messages(prompt: str, images_b64: list | None) -> list:
    """构造多模态消息：prompt 文本 + 各题裁剪图（OpenAI vision 格式）。"""
    if not images_b64:
        return [{"role": "user", "content": prompt}]
    content = [{"type": "text", "text": prompt}]
    for b64 in images_b64:
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
        })
    return [{"role": "user", "content": content}]


def _one_content(prompt: str, image_b64: str | None):
    """单题消息内容：图片放在最前面（先看原图，再看 OCR 文字），提高视觉权重。"""
    if not image_b64:
        return prompt
    return [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
        {"type": "text", "text": prompt},
    ]


async def judge_one(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    image_b64: str | None = None,
) -> dict:
    """单题判错：一次请求只判一道题（文字+该题裁剪图）。

    逐题请求让结果按调用顺序天然对应，不存在"大模型数错 idx"导致的圈注错位；
    同时单题上下文小，判断更专注。带图失败自动回退纯文本。
    返回 {"correct": bool, "comment": str}。
    """
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": _one_content(prompt, image_b64)}],
        "max_tokens": 160,
        "temperature": 0.1,
    }
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    resp = await client.post(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        json=payload, headers=headers, timeout=300,
    )
    if image_b64 and resp.status_code >= 400:
        logger.warning("带图判错被拒绝（HTTP %s），该题回退纯文本: %s",
                       resp.status_code, resp.text[:120])
        payload["messages"] = [{"role": "user", "content": prompt}]
        resp = await client.post(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            json=payload, headers=headers, timeout=300,
        )
    resp.raise_for_status()
    d = extract_json(resp.json()["choices"][0]["message"]["content"])
    return {"correct": bool(d.get("correct", True)),
            "comment": str(d.get("comment") or "")[:80],
            "tag": str(d.get("tag") or "")[:32]}


def build_overall_prompt(subject: str, lines: list[str]) -> str:
    """构造整份作业总评提示词（基于逐题判错结果汇总，纯文本）。"""
    return f"""你是一位严谨负责的{subject}老师。以下是某学生一份作业的逐题批改结果汇总：

{chr(10).join(lines)}

请写一份面向家长的总评（中文 80~200 字）：概括整体表现、主要失分点、改进建议，语气鼓励委婉。
只输出总评正文本身，注意：
- 不要 JSON、不要编号、不要其他内容；
- 这是老师给家长的简短反馈，不是书信：不要称呼（如"尊敬的家长"）、不要问候语、
  不要书信结尾格式（如"此致敬礼"、"祝……"）、不要落款签名（如"数学老师"、"班主任"）。"""


_OVERALL_CLOSING_RE = re.compile(
    r"^\s*(?:此致|敬礼|顺祝|即颂|顺颂|拜托了?|谢谢[您您们]?!?"
    r"|祝[^，。]{0,12}[!！。]?)[，。!！:：\s]*$"
)
_SIGN_RE = re.compile(r"^\s*.{0,6}(?:老师|班主任)\s*.{0,8}$")
_SALUTE_RE = re.compile(r"^\s*(?:尊敬的|亲爱的|敬爱的).{0,12}[:：]?\s*$")
_GREET_RE = re.compile(r"^\s*您好[!！。]?\s*$")
_SALUTE_INLINE_RE = re.compile(r"^\s*(?:尊敬的|亲爱的|敬爱的).{0,12}[:：]\s*")
_GREET_INLINE_RE = re.compile(r"^\s*您好[!！]?\s*[，,]?\s*")


def sanitize_overall(text: str) -> str:
    """剔除总评里的书信体客套：称呼/问候/此致敬礼/落款签名（提示词外的硬保险）。"""
    lines = []
    for ln in text.splitlines():
        if (_OVERALL_CLOSING_RE.match(ln) or _SIGN_RE.match(ln)
                or _SALUTE_RE.match(ln) or _GREET_RE.match(ln)):
            continue
        # 称呼/问候与正文写在同一行时，只剥前缀、保留正文
        ln = _SALUTE_INLINE_RE.sub("", ln, count=1)
        ln = _GREET_INLINE_RE.sub("", ln, count=1)
        if ln.strip():
            lines.append(ln)
    return "\n".join(lines).strip()


async def judge_overall(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
) -> str:
    """请求整份作业总评，返回纯文本（失败返回空串，由上层兜底）。"""
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 400,
        "temperature": 0.4,
    }
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    resp = await client.post(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        json=payload, headers=headers, timeout=300,
    )
    resp.raise_for_status()
    return sanitize_overall(str(resp.json()["choices"][0]["message"]["content"]).strip())


async def judge(
    client: httpx.AsyncClient,
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    images_b64: list | None = None,
) -> dict:
    """调用大模型判错，返回解析后的 JSON。带图失败（模型不支持 vision）自动回退纯文本。"""
    payload = {
        "model": model,
        "messages": build_judge_messages(prompt, images_b64),
        "max_tokens": 2048,
        "temperature": 0.2,
    }
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    resp = await client.post(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        json=payload,
        headers=headers,
        timeout=600,
    )
    if images_b64 and resp.status_code >= 400:
        logger.warning("带图判错被拒绝（HTTP %s），回退纯文本判错: %s",
                       resp.status_code, resp.text[:150])
        payload["messages"] = [{"role": "user", "content": prompt}]
        resp = await client.post(
            f"{base_url.rstrip('/')}/v1/chat/completions",
            json=payload, headers=headers, timeout=600,
        )
    resp.raise_for_status()
    return extract_json(resp.json()["choices"][0]["message"]["content"])
