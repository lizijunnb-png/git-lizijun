"""教案 → PPT 课件导出（python-pptx，16:9，12 页左右模板）。

只消费教案生成的结构化 JSON（plan + exercises），不额外调用大模型：
- 封面 / 学习目标 / 重难点 / 教学过程逐环节 / 课堂练习 / 答案解析 /
  板书小结 / 分层作业 / 结束页
- 老师下载后可在 PowerPoint / WPS 里继续改（真 .pptx，非图片）
"""
import io

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt
from lxml import etree

FONT = "微软雅黑"
C_TITLE = RGBColor(0x1E, 0x3A, 0x8A)   # 深蓝标题条
C_ACCENT = RGBColor(0x1D, 0x4E, 0xD8)  # 强调蓝
C_TEXT = RGBColor(0x1F, 0x29, 0x37)    # 正文近黑
C_SUB = RGBColor(0x6B, 0x72, 0x80)     # 次要灰
C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
C_LIGHT = RGBColor(0xF1, 0xF5, 0xFE)   # 浅蓝底

W, H = Inches(13.333), Inches(7.5)


def _font(run, size: int, bold: bool = False, color=C_TEXT):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = FONT
    rpr = run._r.get_or_add_rPr()
    ea = rpr.find(qn("a:ea"))
    if ea is None:
        ea = etree.SubElement(rpr, qn("a:ea"))
    ea.set("typeface", FONT)


def _text(slide, left, top, width, height, text, size=18, bold=False,
          color=C_TEXT, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP,
          line_spacing=1.35, wrap=True):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = wrap
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    lines = str(text).split("\n")
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        r = p.add_run()
        r.text = line
        _font(r, size, bold, color)
    return box


def _rect(slide, left, top, width, height, color):
    from pptx.enum.shapes import MSO_SHAPE
    shp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    shp.fill.solid()
    shp.fill.fore_color.rgb = color
    shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def _page(prs, title: str, tag: str = ""):
    """内容页：顶部深蓝标题条 + 页码标签。"""
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(slide, Inches(0), Inches(0), W, Inches(1.15), C_TITLE)
    _text(slide, Inches(0.7), Inches(0.26), Inches(9.6), Inches(0.62),
          title, 28, True, C_WHITE, anchor=MSO_ANCHOR.MIDDLE)
    if tag:
        _text(slide, Inches(10.6), Inches(0.34), Inches(2.1), Inches(0.5),
              tag, 14, False, RGBColor(0xC7, 0xD2, 0xFE),
              align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE)
    _rect(slide, Inches(0.7), Inches(1.5), Inches(0.09), Inches(0.42), C_ACCENT)
    return slide


def _bullets(slide, items, top=Inches(1.55), size=18, height=None,
             left=Inches(0.95), width=Inches(11.4), gap=10):
    """条目列表：每条一个强调圆点 + 文本。返回结束 y 坐标（Emu）。"""
    y = top
    for it in items:
        txt = str(it).strip()
        if not txt:
            continue
        _text(slide, left, y, Inches(0.3), Inches(0.4), "•", size, True, C_ACCENT)
        n_lines = max(1, (len(txt) // 38) + txt.count("\n") + 1)
        h = Inches(0.36 * n_lines)
        _text(slide, left + Inches(0.32), y, width - Inches(0.32), h, txt, size)
        y = y + h + Emu(gap * 9525)
        if height and y > top + height:
            break
    return y


def build_pptx(content: dict, meta: dict) -> bytes:
    """content: {plan, exercises, weak_tags, mode}；meta: {topic, subject, grade, duration, name}"""
    plan = content.get("plan") or {}
    exercises = content.get("exercises") or []
    subject = meta.get("subject") or ""
    grade = meta.get("grade") or ""
    topic = meta.get("topic") or meta.get("name") or plan.get("analysis", "")[:12] or "课堂教案"
    duration = meta.get("duration") or 40

    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    tag = f"{subject} · {grade}" if subject or grade else ""

    # ---------- 1 封面 ----------
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(s, Inches(0), Inches(0), W, H, C_TITLE)
    _rect(s, Inches(0), Inches(4.05), W, Inches(0.06), C_ACCENT)
    _text(s, Inches(1.1), Inches(2.45), Inches(11.2), Inches(1.1),
          topic, 44, True, C_WHITE, align=PP_ALIGN.LEFT)
    sub = " · ".join(x for x in [subject, grade, f"{duration} 分钟"] if x)
    _text(s, Inches(1.15), Inches(3.55), Inches(11.0), Inches(0.45),
          sub, 20, False, RGBColor(0xC7, 0xD2, 0xFE))
    _text(s, Inches(1.15), Inches(4.45), Inches(11.0), Inches(0.8),
          "教学课件", 16, False, RGBColor(0x93, 0xA5, 0xFD))
    if content.get("weak_tags"):
        _text(s, Inches(1.15), Inches(5.3), Inches(11.0), Inches(0.5),
              "生成依据：" + "、".join(content["weak_tags"][:6]), 13, False,
              RGBColor(0x93, 0xA5, 0xFD))

    # ---------- 2 学习目标 ----------
    goals = plan.get("goals") or {}
    s = _page(prs, "学习目标", tag)
    rows = [("知识与技能", goals.get("knowledge", "")),
            ("过程与方法", goals.get("ability", "")),
            ("情感态度与价值观", goals.get("emotion", ""))]
    y = Inches(1.7)
    for name, body in rows:
        _rect(s, Inches(0.95), y, Inches(11.4), Inches(1.45), C_LIGHT)
        _text(s, Inches(1.25), y + Inches(0.18), Inches(2.3), Inches(0.4),
              name, 17, True, C_ACCENT)
        _text(s, Inches(1.25), y + Inches(0.62), Inches(10.8), Inches(0.75),
              body or "—", 15, False, C_TEXT)
        y += Inches(1.65)

    # ---------- 3 重点难点 ----------
    s = _page(prs, "教学重点与难点", tag)
    _text(s, Inches(0.95), Inches(1.5), Inches(5.3), Inches(0.42), "教学重点", 19, True, C_ACCENT)
    _bullets(s, plan.get("key_points") or ["—"], top=Inches(1.98), size=16,
             left=Inches(0.95), width=Inches(5.2))
    _text(s, Inches(6.9), Inches(1.5), Inches(5.4), Inches(0.42), "教学难点", 19, True, C_ACCENT)
    _bullets(s, plan.get("difficulties") or ["—"], top=Inches(1.98), size=16,
             left=Inches(6.9), width=Inches(5.2))

    # ---------- 4+ 教学过程（每环节一页） ----------
    for idx, st in enumerate(plan.get("process") or [], 1):
        stage = st.get("stage") or f"环节{idx}"
        mins = st.get("minutes") or 0
        s = _page(prs, f"{idx}. {stage}", f"{mins} 分钟" if mins else tag)
        blocks = [("教师活动", st.get("teacher", "")),
                  ("学生活动", st.get("students", "")),
                  ("设计意图", st.get("intent", ""))]
        y = Inches(1.6)
        for name, body in blocks:
            if not body:
                continue
            _text(s, Inches(0.95), y, Inches(1.7), Inches(0.4), name, 16, True, C_ACCENT)
            h = Inches(0.34 * max(1, (len(str(body)) // 40) + 1))
            _text(s, Inches(2.75), y, Inches(9.6), h, str(body), 16, False, C_TEXT)
            y = y + h + Inches(0.28)

    # ---------- 课堂练习（每页 3 题，只放题干） ----------
    stems = [e for e in exercises if e.get("stem")]
    if stems:
        per_page = 3
        for page_i in range(0, len(stems), per_page):
            chunk = stems[page_i:page_i + per_page]
            no = page_i // per_page + 1
            total_pages = (len(stems) + per_page - 1) // per_page
            s = _page(prs, "课堂练习" + (f"（{no}/{total_pages}）" if total_pages > 1 else ""), tag)
            y = Inches(1.55)
            for i, e in enumerate(chunk, page_i + 1):
                head = f"{i}. ［{e.get('layer', '')}·{e.get('difficulty', '')}］"
                _text(s, Inches(0.95), y, Inches(1.9), Inches(0.4), head, 14, True, C_SUB)
                body = str(e.get("stem") or "").replace("\n", "  ")
                h = Inches(0.34 * max(1, (len(body) // 40) + 1))
                _text(s, Inches(2.55), y, Inches(9.9), h, body, 15, False, C_TEXT)
                y = y + h + Inches(0.5)
                if y > Inches(6.7):
                    break

        # ---------- 答案与解析 ----------
        s = _page(prs, "参考答案与解析", tag)
        y = Inches(1.5)
        for i, e in enumerate(exercises, 1):
            if not e.get("stem"):
                continue
            line = f"{i}. 答案：{e.get('answer', '—')}"
            _text(s, Inches(0.95), y, Inches(11.4), Inches(0.34), line, 14, True, C_TEXT)
            y += Inches(0.36)
            ana = f"解析：{e.get('analysis', '')}（考查：{e.get('point', '')}）"
            h = Inches(0.3 * max(1, (len(ana) // 46) + 1))
            _text(s, Inches(1.15), y, Inches(11.0), h, ana, 13, False, C_SUB)
            y = y + h + Inches(0.16)
            if y > Inches(6.85):
                break

    # ---------- 板书设计 + 课堂小结 ----------
    board = plan.get("board") or {}
    if isinstance(board, str):  # 兼容旧数据：纯文本板书
        board = {"title": "", "notes": "",
                 "sections": [{"heading": "", "points": [x for x in board.splitlines() if x.strip()]}]}
    s = _page(prs, "板书设计与课堂小结", tag)
    _text(s, Inches(0.95), Inches(1.5), Inches(5.2), Inches(0.4), "板书设计", 18, True, C_ACCENT)
    _rect(s, Inches(0.95), Inches(1.98), Inches(5.4), Inches(4.4), C_LIGHT)

    secs = [sec for sec in (board.get("sections") or [])
            if (sec.get("heading") or sec.get("points"))][:4]

    def _sec_text(sec):
        out = []
        head = str(sec.get("heading") or "").strip()
        if head:
            out.append(head)
        out += [f"· {p}" for p in (sec.get("points") or []) if str(p).strip()]
        return "\n".join(out)

    _text(s, Inches(1.2), Inches(2.2), Inches(4.9), Inches(0.45),
          str(board.get("title") or "板书"), 16, True, C_TITLE, align=PP_ALIGN.CENTER)
    if secs:
        half = (len(secs) + 1) // 2
        groups = [secs] if len(secs) <= 1 else [secs[:half], secs[half:]]
        for ci, group in enumerate(groups):
            x = Inches(1.2) + (Inches(2.45) if ci else Inches(0))
            _text(s, x, Inches(2.85), Inches(2.3), Inches(2.9),
                  "\n\n".join(_sec_text(g) for g in group), 12, False, C_TEXT, line_spacing=1.3)
    if board.get("notes"):
        _text(s, Inches(1.2), Inches(5.95), Inches(4.9), Inches(0.35),
              f"板书说明：{board['notes']}", 10, False, C_ACCENT)
    _text(s, Inches(6.9), Inches(1.5), Inches(5.4), Inches(0.4), "课堂小结", 18, True, C_ACCENT)
    summary = []
    for st in (plan.get("process") or [])[-1:]:
        if st.get("teacher"):
            summary.append(st["teacher"])
    summary += [f"重点：{x}" for x in (plan.get("key_points") or [])[:3]]
    _bullets(s, summary or ["回顾本节课所学内容"], top=Inches(1.98), size=15,
             left=Inches(6.9), width=Inches(5.3))

    # ---------- 分层作业 ----------
    hw = plan.get("homework") or {}
    layers = [("基础题（必做）", hw.get("basic") or []),
              ("提高题（选做）", hw.get("improve") or []),
              ("挑战题（拓展）", hw.get("challenge") or [])]
    if any(items for _, items in layers):
        s = _page(prs, "分层作业", tag)
        y = Inches(1.55)
        for name, items in layers:
            if not items:
                continue
            _text(s, Inches(0.95), y, Inches(11.4), Inches(0.36), name, 16, True, C_ACCENT)
            y += Inches(0.42)
            y = _bullets(s, items, top=y, size=14, left=Inches(1.2), width=Inches(11.1))
            y += Inches(0.25)
            if y > Inches(6.6):
                break

    # ---------- 结束页 ----------
    s = prs.slides.add_slide(prs.slide_layouts[6])
    _rect(s, Inches(0), Inches(0), W, H, C_TITLE)
    _text(s, Inches(1.1), Inches(3.0), Inches(11.2), Inches(0.9),
          "谢谢！", 44, True, C_WHITE, align=PP_ALIGN.CENTER)
    _text(s, Inches(1.1), Inches(4.1), Inches(11.2), Inches(0.5),
          "本节课到此结束，请同学们完成分层作业", 18, False,
          RGBColor(0xC7, 0xD2, 0xFE), align=PP_ALIGN.CENTER)

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()
