"""教师助手模块：面向「一位老师带一至多名学生」的小机构/一对一场景，
帮助新教师快速具备成熟教师的教学、沟通与自我成长能力。

设计参考企鹅教师助手的三模块结构，但每个场景尽量自动注入学习档案的
真实批改数据（薄弱知识点、成绩趋势、高频错因），而不是纯提示词生成。

模块与场景：
- 教学设计 design：创意教学设计 / 课堂提问链 / 分层教学方案(注入班级学情)
- 家校共育 home  ：个性化评语(注入学生学情) / 家校沟通话术 / 作业讲评稿(注入批改统计)
- 专业成长 growth：教学反思 / 公开课设计 / 新教师成长计划
"""
import json
import logging

from db import available as _db_available
from db import execute, query

logger = logging.getLogger("homework-grader.copilot")

# ---------------- 档案数据注入 ----------------

def _class_ctx(class_id: int, subject: str) -> str:
    """班级学情块：批改记录 + 薄弱知识点 + 集体问题 + 手动确认薄弱点。"""
    from archive import _fmt_records, _fmt_tags, class_report
    import mastery as mastery_mod
    rep = class_report(int(class_id), subject or "")
    if rep.get("error"):
        return ""
    parts = [f"【班级】{rep['class']['name']}（{subject or '全科'}）",
             f"【最近批改记录】\n{_fmt_records(rep['records'])}",
             f"【薄弱知识点（高频错因聚合）】\n{_fmt_tags(rep['weak_tags'])}"]
    manual = mastery_mod.class_weak_summary(int(class_id), subject or "")
    if manual:
        parts.append("【老师手动确认的班级薄弱点】\n" + manual)
    if rep.get("collective"):
        parts.append("【集体问题】\n" + "\n".join(
            f"- {t['tag']}：{t['stu_cnt']} 名学生共错 {t['wrong_cnt']} 处"
            for t in rep["collective"]))
    return "\n".join(parts)


def _student_ctx(student_id: int, subject: str) -> str:
    """学生学情块：批改记录 + 薄弱点 + 集体问题归属 + 手动确认薄弱点。"""
    from archive import _fmt_records, _fmt_tags, student_report
    import mastery as mastery_mod
    rep = student_report(int(student_id), subject or "")
    if rep.get("error"):
        return ""
    stu = rep["student"]
    parts = [f"【学生】{stu['name']}（{stu['class_name']} · {subject or '全科'}）",
             f"【批改记录（最近在前）】\n{_fmt_records(rep['records'])}",
             f"【薄弱知识点（高频错因聚合）】\n{_fmt_tags(rep['weak_tags'])}"]
    manual = mastery_mod.student_weak_summary(int(student_id), subject or "")
    if manual:
        parts.append("【老师手动确认的薄弱点】\n" + manual)
    if rep.get("collective"):
        parts.append("【班级集体出现的问题（该生可能同样受影响）】\n" + "\n".join(
            f"- {t['tag']}：{t['wrong_cnt']} 处"
            for t in rep["collective"]))
    return "\n".join(parts)


# ---------------- 场景定义 ----------------
# inputs: [{key,label,placeholder,required}]  data: 需要注入的档案数据类型

SCENARIOS = {
    # ===== 教学设计 =====
    "creative_design": {
        "module": "design", "name": "创意教学设计",
        "desc": "针对一个课题给出 3 套不同风格的导入与活动设计，摆脱套路化教案",
        "inputs": [
            {"key": "topic", "label": "课题/知识点", "ph": "如：二次函数的图像与性质", "required": True},
            {"key": "grade", "label": "年级", "ph": "如：九年级"},
            {"key": "subject", "label": "科目", "ph": "如：数学"},
            {"key": "duration", "label": "课时时长(分钟)", "ph": "40"},
            {"key": "constraint", "label": "限制条件(可选)", "ph": "如：没有多媒体设备 / 学生人数 3 人"},
        ],
        "prompt": """你是创意教学专家。请为「{topic}」（{grade} {subject}，{duration} 分钟，{constraint}）设计 3 套风格完全不同的教学设计思路：
1. 情境故事型：用一个真实/虚构情境贯穿全课；
2. 动手探究型：以实验、操作或游戏为核心；
3. 问题驱动型：由一个悖论或挑战性问题层层推进。

每套设计包含：创意名称、一句话概述、导入方式（具体到台词或活动规则）、
核心活动流程（3~4 步）、适合的学生类型、可能的坑及规避方法。
用 Markdown 分节，具体可直接照做，不要空话。""",
    },
    "question_chain": {
        "module": "design", "name": "课堂提问链",
        "desc": "按基础→进阶→挑战三档设计一串有梯度的提问与追问",
        "inputs": [
            {"key": "topic", "label": "课题/知识点", "ph": "如：浮力产生的原因", "required": True},
            {"key": "grade", "label": "年级", "ph": "如：八年级"},
            {"key": "subject", "label": "科目", "ph": "如：物理"},
            {"key": "weak", "label": "学生易错点(可选)", "ph": "如：认为沉底的物体不受浮力"},
        ],
        "prompt": """你是提问设计专家。围绕「{topic}」（{grade} {subject}）设计一条课堂提问链，
学生易错点：{weak}。

要求：
1. 分「基础唤醒 → 进阶搭桥 → 挑战应用」三档，共 8~10 个问题；
2. 每个问题后写【预期回答】和【如果答错，这样追问】（给出 1~2 种追问话术）；
3. 问题之间的思维台阶要明确：前一个问题为后一个铺路；
4. 挑战档至少有 1 个能区分「真理解」与「背结论」的问题。
用 Markdown 分节输出。""",
    },
    "layered_teaching": {
        "module": "design", "name": "分层教学方案",
        "desc": "基于班级真实学情（自动注入）设计 A/B/C 三层教学与作业",
        "inputs": [
            {"key": "topic", "label": "课题", "ph": "如：一元二次方程应用", "required": True},
            {"key": "grade", "label": "年级", "ph": "如：九年级"},
        ],
        "data": "class",
        "prompt": """你是一线名师。以下是该班级的真实学情数据：
{ctx}

请围绕课题「{topic}」（{grade}）设计分层教学方案：
1. 把学生分为 C（基础薄弱）/ B（基本掌握）/ A（学有余力）三层，说明各层当前典型状态；
2. 每层给出：本课学习目标（1 条）、课堂活动侧重、随堂练习侧重、课后作业（1~2 项）；
3. 设计 1 个三层能共同参与的融合环节（防止课堂割裂）；
4. 针对「薄弱知识点」给出 C 层的补前知识清单（课前 5 分钟怎么办）。
数据里没有提到的信息不要编造。用 Markdown 分节输出。""",
    },

    # ===== 家校共育 =====
    "student_comment": {
        "module": "home", "name": "个性化评语",
        "desc": "基于学生真实批改数据生成评语（自动注入学情，不空洞）",
        "inputs": [
            {"key": "tone", "label": "语气风格", "ph": "如：鼓励为主 / 严格但温暖"},
            {"key": "length", "label": "篇幅", "ph": "如：100 字 / 200 字"},
            {"key": "extra", "label": "补充信息(可选)", "ph": "如：近期孩子情绪波动较大"},
        ],
        "data": "student",
        "prompt": """你是班主任/任课老师。以下是该学生的真实学情数据：
{ctx}

请写一份个性化评语。要求：
1. 有具体事例或数据支撑（引用批改记录中的表现），绝不空泛；
2. 结构：先肯定具体进步 → 指出 1~2 个主要问题（结合薄弱知识点）→ 给出家长能配合的具体动作；
3. 语气：{tone}；篇幅约 {length}；补充信息：{extra}。
4. 输出两个版本：【评语版】（写给学生本人看）和【家长版】（写给家长看，称呼用"您"）。
数据里没有的信息不要编造。用 Markdown 分节输出。""",
    },
    "parent_talk": {
        "module": "home", "name": "家校沟通话术",
        "desc": "敏感问题沟通：微信文字版 + 面谈版两套话术",
        "inputs": [
            {"key": "situation", "label": "要沟通的事情", "ph": "如：孩子连续三次作业不交，想提醒家长但怕家长逆反", "required": True},
            {"key": "relation", "label": "沟通对象", "ph": "如：妈妈 / 爸爸 / 祖辈"},
            {"key": "extra", "label": "背景补充(可选)", "ph": "如：家长之前已经表达过不满"},
        ],
        "prompt": """你是家校沟通专家，特别擅长把「不好说的事」说得让家长愿意配合。沟通对象：{relation}。背景：{extra}。

事情：{situation}

请输出两套话术：
1.【微信文字版】：150~250 字，先认可孩子 → 描述事实（不评判）→ 给出 1 个家长立刻能做的小动作 → 留出继续沟通的口子；
2.【面谈版】：按「开场破冰 → 陈述事实 → 倾听家长 → 达成 1 个具体约定」的流程给要点和关键台词；
3. 附【雷区提示】：这次沟通中最容易让家长反感的 2 种说法及替换说法。
用 Markdown 分节输出，话术要口语化、能直接照着说。""",
    },
    "homework_review": {
        "module": "home", "name": "作业讲评稿",
        "desc": "基于最近一次/近期批改统计自动生成讲评要点（自动注入）",
        "inputs": [
            {"key": "style", "label": "讲评风格", "ph": "如：先表扬后纠错 / 学生互评讨论式"},
        ],
        "data": "class",
        "prompt": """你是该科任课老师。以下是班级近期作业批改的真实统计数据：
{ctx}

请生成一份 10 分钟的作业讲评稿：
1. 开场：整体肯定 + 用数据说明进步点（引用记录里的分数趋势）；
2. 重点讲评 2~3 个高频错因（引用数据里的薄弱知识点/集体问题），每个错因给出：
   典型错误还原（怎么错的）→ 错误根源 → 现场订正的正确思路（分步）→ 一道变式巩固题；
3. 点名表扬 2~3 类进步表现（不点名具体学生，用"有同学"表述）；
4. 结尾：下一次作业的具体要求。
讲评风格：{style}。数据里没有的学生姓名一律用「有同学」代替。用 Markdown 分节输出。""",
    },

    # ===== 专业成长 =====
    "reflection": {
        "module": "growth", "name": "教学反思助手",
        "desc": "把课堂流水账变成结构化反思：亮点/问题/归因/改进动作",
        "inputs": [
            {"key": "log", "label": "课堂实际情况（想到什么写什么）", "ph": "如：今天讲浮力，导入还行，但讲到阿基米德原理时一半学生跟不上，临时改了顺序，下课铃前没来得及小结", "required": True, "rows": 5},
            {"key": "topic", "label": "本节课课题", "ph": "如：浮力与阿基米德原理"},
        ],
        "prompt": """你是教学导师。一位新教师描述了ta的一节课：
课题：{topic}
课堂实录描述：{log}

请把这段流水账变成一次专业的教学反思：
1. 【亮点还原】从ta的描述里找出 2~3 个做得对的瞬间（哪怕ta自己没意识到），说明为什么对；
2. 【问题定位】把课堂卡壳的环节指出来，分析是「知识理解问题 / 教学设计问题 / 课堂节奏问题 / 师生互动问题」中的哪种；
3. 【归因】深挖一层：这个问题背后，通常是新教师的哪个习惯导致的；
4. 【改进动作】给 3 条下一节课就能执行的具体动作（不要"多备课"这种空话）；
5. 【一句话】给ta一句导师会说的、真诚的鼓励。
用 Markdown 分节输出，语气像面对面带教的师傅，不客套。""",
    },
    "open_class": {
        "module": "growth", "name": "公开课设计",
        "desc": "完整公开课方案：流程 + 亮点设计 + 评课预案",
        "inputs": [
            {"key": "topic", "label": "课题", "ph": "如：平面直角坐标系", "required": True},
            {"key": "grade", "label": "年级", "ph": "如：七年级"},
            {"key": "subject", "label": "科目", "ph": "如：数学"},
            {"key": "audience", "label": "听课对象(可选)", "ph": "如：全区教研员 + 本校教师约 20 人"},
        ],
        "prompt": """你是区级教研员，指导过大量公开课。请为「{topic}」（{grade} {subject}）设计一节公开课，听课对象：{audience}。

输出：
1. 【教学立意】这节课的核心立意（一个能让听课老师记住的设计主线）；
2. 【完整流程】按 40 分钟给出环节表（时间/活动/学生预设），重点环节写细；
3. 【3 个亮点设计】明确到"评课的时候你可以这么说"的程度；
4. 【学生预设与应对】4~6 个课堂上可能出现的真实回答，包括离谱的回答，各给应对话术；
5. 【评课预案】听课老师最可能提的 3 个问题 + 你的回应思路；
6. 【避坑】新教师上公开课最容易翻车的 2 个地方。
用 Markdown 分节输出。""",
    },
    "mentor_plan": {
        "module": "growth", "name": "新教师成长计划",
        "desc": "30/60/90 天带教计划：目标 + 行动 + 量化检验标准",
        "inputs": [
            {"key": "self_desc", "label": "目前的困难/困惑（尽量具体）", "ph": "如：备课要 3 小时还怕被问倒；学生不听话就只会提高音量；不知道作业讲评该讲什么", "required": True, "rows": 5},
            {"key": "stage", "label": "入职阶段", "ph": "如：入职第 2 个月 / 第 1 学期"},
            {"key": "subjects", "label": "所带科目与班级情况", "ph": "如：初中数学，一对一 2 名 + 小班 1 个（4 人）"},
        ],
        "prompt": """你是教学机构的师训负责人，负责让新教师 90 天内达到能独立带班的水平。

新教师自述：{self_desc}
阶段：{stage}；所带情况：{subjects}

请制定一份务实的成长计划：
1. 【诊断】从自述里提炼出 2~3 个最需要先解决的问题（按影响排序）；
2. 【30/60/90 天计划】每个阶段：3 个可执行动作（含怎么做、花多久）+ 1 个量化检验标准（做到什么程度算过关）；
3. 【每日最小习惯】1 个每天 10 分钟内完成、对成长复利最大的习惯；
4. 【求助信号】出现哪些情况说明该找师傅/负责人求助了，别自己硬扛；
5. 【机构侧建议】机构管理者应该为这位老师提供什么支持（听课安排、带教频率、资源）。
用 Markdown 分节输出，直接、具体、可执行，拒绝鸡汤。""",
    },
}


def list_scenarios() -> list:
    out = []
    for sid, sc in SCENARIOS.items():
        out.append({"id": sid, "module": sc["module"], "name": sc["name"],
                    "desc": sc["desc"], "data": sc.get("data", ""),
                    "inputs": [{k: i.get(k) for k in ("key", "label", "ph", "required", "rows")}
                               for i in sc["inputs"]]})
    return out


def _fill_prompt(sc: dict, inputs: dict, ctx: str) -> str:
    vals = {}
    for i in sc["inputs"]:
        vals[i["key"]] = str(inputs.get(i["key"]) or "").strip()
    fmt = {**vals, "ctx": ctx}
    for k, v in fmt.items():
        if not v:
            fmt[k] = "（未填写，请按常规情况处理）" if k in ("weak", "extra", "constraint", "audience") else ""
    prompt = sc["prompt"].format(**fmt)
    # 输出格式约束：前端按 Markdown + KaTeX 渲染
    prompt += ("\n\n【输出格式要求】使用 Markdown 排版：小标题用 ###，重点用 **加粗**，"
               "条目用列表；数学公式一律用 LaTeX 表示，行内公式写在 $...$ 中，"
               "独立公式写在 $$...$$ 中；不要输出任何客套话或与内容无关的说明。")
    return prompt


async def generate(scenario_id: str, inputs: dict, ctx: str,
                   base_url: str, api_key: str, model: str) -> dict:
    """生成文本。ctx 由调用方(main.py)按 scenario 的 data 字段预先构建。"""
    import httpx
    sc = SCENARIOS.get(scenario_id)
    if not sc:
        return {"error": f"未知场景：{scenario_id}"}
    # 教材参考（知识库 RAG）：有课题/情境输入时检索相关教材片段；失败不阻断
    try:
        import kb as kb_mod
        kb_q = str((inputs or {}).get("topic") or (inputs or {}).get("situation") or "").strip()
        if kb_q:
            kb_block = kb_mod.kb_context(kb_q)
            if kb_block:
                ctx = f"{ctx}\n\n{kb_block}" if ctx else kb_block
    except Exception as e:  # noqa: BLE001
        logger.warning("知识库模块不可用（跳过教材参考）: %s", e)
    prompt = _fill_prompt(sc, inputs or {}, ctx)
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
               "max_tokens": 3500, "temperature": 0.55}
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    async with httpx.AsyncClient() as client:
        resp = await client.post(f"{base_url.rstrip('/')}/v1/chat/completions",
                                 json=payload, headers=headers, timeout=600)
        resp.raise_for_status()
        text = str(resp.json()["choices"][0]["message"]["content"]).strip()

    title = (str((inputs or {}).get("topic") or (inputs or {}).get("situation")
              or (inputs or {}).get("log") or sc["name"]))[:60]
    hist_id = None
    if _db_available():
        try:
            hist_id = execute(
                "INSERT INTO copilot_history(scenario, title, inputs, output) VALUES(%s,%s,%s,%s)",
                (scenario_id, title, json.dumps(inputs or {}, ensure_ascii=False), text))
        except Exception as e:  # noqa: BLE001
            logger.warning("copilot 历史入库失败: %s", e)
    return {"id": hist_id, "scenario": scenario_id, "name": sc["name"],
            "title": title, "output": text}


def history(scenario_id: str = "", limit: int = 20) -> list:
    if not _db_available():
        return []
    where, args = "", ()
    if scenario_id:
        where, args = "WHERE scenario=%s", (scenario_id,)
    try:
        return query(
            f"SELECT id, scenario, title, LEFT(output, 300) preview, created_at"
            f" FROM copilot_history {where} ORDER BY created_at DESC LIMIT %s",
            (*args, min(limit, 100)))
    except Exception:  # noqa: BLE001
        return []


def get_history(hid: int) -> dict | None:
    if not _db_available():
        return None
    rows = query("SELECT id, scenario, title, inputs, output, created_at"
                 " FROM copilot_history WHERE id=%s", (hid,))
    return rows[0] if rows else None


def delete_history(hid: int) -> bool:
    execute("DELETE FROM copilot_history WHERE id=%s", (hid,))
    return True
