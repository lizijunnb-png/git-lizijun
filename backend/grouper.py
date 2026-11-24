"""
大模型「行分组」切题模块
- OCR 只负责"出行"（每行文本 + 绝对坐标），它擅长这个
- 大模型只负责把这些行"归组成题"（纯文本任务，不涉及定位），它擅长这个
- 程序按组取 OCR 行坐标合并成题目框 —— 定位始终 100% 来自 OCR

这样彻底绕开"手写题号识别不可靠 → 无法切题"的死结：
即便 OCR 没认对题号，模型也能从文字内容（算式模式、题号残影、解答结构）判断哪几行属于同一题。
"""
import logging

import httpx

from grader import extract_json

logger = logging.getLogger("homework-grader.grouper")

MAX_LINES = 260  # 行数过多时跳过（提示词过长、收益低），由调用方回退几何切题


def build_lines(pages_lines):
    """[(page, [[blocks...], ...]), ...] -> [{id, page, col, block}, ...]"""
    lines = []
    for page, cols in pages_lines:
        for ci, col in enumerate(cols, 1):
            for b in col:
                lines.append({"id": len(lines) + 1, "page": page, "col": ci, "block": b})
    return lines


def build_group_prompt(pages_lines, lines, subject="作业"):
    """构造"把文本行归组成题"的提示词。"""
    sections = []
    by_pos = {}
    for item in lines:
        by_pos.setdefault((item["page"], item["col"]), []).append(item)
    for (page, col), items in by_pos.items():
        body = "\n".join(f'{it["id"]}| {it["block"]["text"]}' for it in items)
        sections.append(f"【第{page}页 · 第{col}栏】\n{body}")
    content = "\n\n".join(sections)

    return f"""你是作业批改系统的「题目切分器」，只负责把 OCR 文本行归组成题，不判断对错、不评分。

下面是学生{subject}作业照片经 OCR 得到的文本行，按"页 → 栏 → 从上到下"排列，每行格式为「行号| 文本」：

{content}

请把这些行按"题"分组：同一道题的题干、解答过程、答案、各小问（(1)(2)…）都归为同一组。
只输出一个 JSON，不要解释、不要代码块标记：
{{"groups": [[1,2,3],[4,5],[6]]}}

硬性规则：
1. 只能使用上面出现过的行号，不得编造；
2. 同一组内的行必须来自同一页、同一栏；
3. 每行最多属于一组；页眉、姓名、班级、页码等与题目无关的行可以不放进任何组；
4. 不同题目绝不能合并；同一题的多行必须合并；
5. 拿不准是否换题时，宁可拆成两组，也不要强行合并（宁拆勿并）。"""


async def _chat(client: httpx.AsyncClient, base_url, api_key, model, prompt):
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 2048,
        "temperature": 0.0,
    }
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    resp = await client.post(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        json=payload,
        headers=headers,
        timeout=180,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def parse_groups(text, lines):
    """解析模型输出为 [(page, [blocks])]；不可靠时返回 None。

    校验：行号必须存在且不重复；按 (页, 栏) 拆桶（防跨栏混组）；
    覆盖率过低（<40%，说明模型大量丢行）视为不可靠，回退几何切题。
    """
    try:
        data = extract_json(text)
    except Exception as e:  # noqa: BLE001
        logger.warning("行分组结果 JSON 解析失败: %s", e)
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("groups")
    if not isinstance(raw, list) or not raw:
        return None

    idmap = {l["id"]: l for l in lines}
    used, buckets = set(), {}
    for gi, group in enumerate(raw):
        if not isinstance(group, list):
            continue
        for x in group:
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if i not in idmap or i in used:
                continue
            used.add(i)
            item = idmap[i]
            # 以「模型组序号 + 页 + 栏」为键：同一组若跨栏会被拆成两题，
            # 但同栏的多个不同组不会被错误合并
            buckets.setdefault((gi, item["page"], item["col"]), []).append(i)

    if not used:
        return None
    covered = len(used) / len(lines)
    if covered < 0.4:
        logger.warning("行分组覆盖率过低（%.0f%%），回退几何切题", covered * 100)
        return None

    groups = []
    for (_gi, page, _col), ids in buckets.items():
        ids.sort()
        blocks = [idmap[i]["block"] for i in ids]
        # 组内按阅读顺序排（先 y 后 x），保证文本与框一致
        blocks.sort(key=lambda b: (round(b["box"][1] / 12), b["box"][0]))
        groups.append((page, blocks))
    return groups


async def group_problems(client, base_url, api_key, model, pages_lines, subject="作业"):
    """调用大模型做行分组。返回 [(page, [blocks])]；失败/不可靠时返回 None。"""
    lines = build_lines(pages_lines)
    if len(lines) < 2:
        return None
    if len(lines) > MAX_LINES:
        logger.info("文本行 %d 条超过上限 %d，跳过行分组改用几何切题", len(lines), MAX_LINES)
        return None

    prompt = build_group_prompt(pages_lines, lines, subject)
    try:
        text = await _chat(client, base_url, api_key, model, prompt)
    except Exception as e:  # noqa: BLE001
        logger.warning("行分组请求失败，回退几何切题: %s", e)
        return None

    groups = parse_groups(text, lines)
    if groups:
        logger.info("大模型行分组成功：%d 行 -> %d 题", len(lines), len(groups))
    else:
        logger.warning("大模型行分组结果不可用，回退几何切题")
    return groups
