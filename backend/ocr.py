"""
OCR 定位模块
- 用 RapidOCR 把作业照片转成「文本块 + 绝对像素坐标（轴对齐包围盒）」
- 只负责"定位"，不负责判断——坐标全部来自 OCR，判错交给大模型
- 按题号把文本块切分成"题目"，并给出每题的合并包围盒（程序据此画圈）
"""
import logging
import re

import numpy as np
from PIL import Image

logger = logging.getLogger("homework-grader.ocr")

_ENGINE = None

# 大题号（顶层）：1.  1、 1)  一、 二、 第1题 等。
# 注意：括号小题 (1)（1）不算大题号——它们属于当前大题的内容，不应另起一题。
_QNUM_RE = re.compile(
    r"^\s*(?:"
    r"第\s*\d+\s*题|"                       # 第1题
    r"[一二三四五六七八九十百零]+\s*[、.．]|"  # 一、 二、
    r"[0-9]{1,3}\s*[.．、)）]"               # 1. 1、 1) 2）
    r")"
)

# 括号小题号：(1) （1） (2) 等——归入当前大题，绝不另起一题
_SUB_RE = re.compile(r"^\s*[（(]\s*\d+\s*[）)]")


def get_engine():
    """延迟初始化 OCR 引擎（首次调用会下载 ONNX 模型，需联网一次）。"""
    global _ENGINE
    if _ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        logger.info("正在初始化 RapidOCR 引擎（首次会下载模型）...")
        _ENGINE = RapidOCR()
        logger.info("RapidOCR 引擎初始化完成")
    return _ENGINE


def _flatten_illumination(arr: np.ndarray) -> np.ndarray:
    """背景光照归一化：估计低频背景亮度并归一到统一水平，消除阴影/暗角。

    手机拍作业常见半页阴影——暗部的小字 OCR 识别率骤降。此变换只改像素值、
    不改尺寸，坐标空间不变。白纸背景被拉到接近 200 灰度，字迹相对更突出。
    """
    try:
        import cv2

        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        bg = cv2.GaussianBlur(gray, (0, 0), 25)
        bg = np.maximum(bg, 30).astype(np.float32)
        norm = np.clip(arr.astype(np.float32) * (200.0 / bg[:, :, None]), 0, 255)
        return norm.astype(np.uint8)
    except ImportError:
        # 无 opencv 时退化为 PIL 高斯模糊
        from PIL import ImageFilter

        pil = Image.fromarray(arr)
        bg = np.array(pil.convert("L").filter(ImageFilter.GaussianBlur(25)), dtype=np.float32)
        bg = np.maximum(bg, 30)
        norm = np.clip(arr.astype(np.float32) * (200.0 / bg[:, :, None]), 0, 255)
        return norm.astype(np.uint8)


def ocr_image(image: Image.Image):
    """识别一张图，返回文本块列表（按阅读顺序）。

    每个块: {"text", "box": [x1,y1,x2,y2], "score"}
    box 为该文本行在「原始传入图片」像素空间中的轴对齐包围盒。
    """
    engine = get_engine()
    arr = _flatten_illumination(np.array(image.convert("RGB")))
    result, _ = engine(arr)  # RapidOCR: (results, elapsed)
    blocks = []
    if result:
        for item in result:
            polygon, text, score = item[0], item[1], item[2]
            if polygon is None or not str(text).strip():
                continue
            pts = np.array(polygon, dtype=float).reshape(-1, 2)
            xs, ys = pts[:, 0], pts[:, 1]
            box = [float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())]
            blocks.append({"text": str(text).strip(), "box": box, "score": float(score)})
    return _reading_order(blocks)


def _reading_order(blocks, line_tol=0.6):
    """按 y 行分组、组内按 x 排序，得到接近人工阅读的顺序。"""
    if not blocks:
        return blocks
    bs = sorted(blocks, key=lambda b: (b["box"][1], b["box"][0]))
    lines, cur = [], [bs[0]]
    for b in bs[1:]:
        prev = cur[-1]
        h = max(b["box"][3] - b["box"][1], 1)
        if b["box"][1] <= prev["box"][3] + h * line_tol:
            cur.append(b)
        else:
            lines.append(cur)
            cur = [b]
    lines.append(cur)
    out = []
    for line in lines:
        line.sort(key=lambda b: b["box"][0])
        out.extend(line)
    return out


# ---------------- 自动纠偏（deskew） ----------------

def _row_energy(binimg: np.ndarray) -> float:
    """行投影差分能量：文字行水平时最大（用于倾斜精扫）。"""
    proj = binimg.sum(axis=1)
    d = np.diff(proj)
    return float((d * d).sum())


def _count_line_peaks(binimg: np.ndarray) -> int:
    """行投影里的『文字行峰』个数：正立的页≈行数（十几~几十），转 90° 后≈栏数（个位数）。"""
    proj = binimg.sum(axis=1)
    if proj.max() <= 0:
        return 0
    k = max(1, len(proj) // 200)  # 平滑掉行内的细碎起伏
    sm = np.convolve(proj, np.ones(k) / k, mode="same")
    above = sm > sm.max() * 0.25
    return int(np.count_nonzero(np.diff(above.astype(np.int8)) == 1))


def _ocr_says_vertical(arr_small: np.ndarray) -> bool:
    """用降采样图跑一次轻量 OCR 检测（不做识别），判断文字行长轴是否竖直（页面被 90° 旋转）。"""
    try:
        import math

        engine = get_engine()
        img_in = _flatten_illumination(arr_small)
        try:  # 只跑检测+小边长限制，跳过识别，速度最快（~1.4s）
            res, _ = engine(img_in, use_det=True, use_cls=False, use_rec=False,
                            det_limit_side_len=320, det_limit_type="min")
        except TypeError:  # 旧版不支持参数
            try:
                res, _ = engine(img_in, use_det=True, use_cls=False, use_rec=False)
            except TypeError:
                res, _ = engine(img_in)
        if not res:
            return False
        angs = []
        for item in res:
            if item[0] is None:
                continue
            pts = np.array(item[0], dtype=float).reshape(-1, 2)
            edges = np.diff(np.vstack([pts, pts[:1]]), axis=0)
            v = edges[int(np.argmax(np.hypot(edges[:, 0], edges[:, 1])))]
            a = math.degrees(math.atan2(v[1], v[0]))
            if a <= -90:
                a += 180
            elif a > 90:
                a -= 180
            angs.append(a)
        if len(angs) < 3:
            return False
        return abs(float(np.median(angs))) > 45
    except Exception:  # noqa: BLE001
        return False


def _estimate_skew(arr: np.ndarray, max_deg: float = 8.0) -> float:
    """估计文本页面的纠偏角（度，逆时针为正，含 90° 方向修正）。

    投影剖面法：文字行转正后，二值图的行投影跳变最大（差分平方和最大）。
    先在 0/90/180/270 四个方向里选行投影能量最大的（处理横版卷竖着拍），
    再在降采样灰度图上粗扫 ±max_deg（0.5° 步长）、最优点附近 0.1° 精扫。
    注：180° 与 0° 行投影相同无法区分，交由 OCR 兜底。
    """
    import cv2

    # 先降采样再算光照归一化（12MP 原图全尺寸跑高斯会拖慢批改）
    h, w = arr.shape[:2]
    scale = min(1.0, 500.0 / max(w, 1))
    if scale < 1.0:
        arr = cv2.resize(arr, (max(1, round(w * scale)), max(1, round(h * scale))),
                         interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(_flatten_illumination(arr), cv2.COLOR_RGB2GRAY)
    arr_small = arr  # 降采样后的彩色图，供 90° 方向检测的轻量 OCR 用
    hh, ww = gray.shape[:2]
    # 先定位纸面（最大亮色连通域），排除深色桌面/背景纹理干扰估角
    mask = (gray > 175).astype(np.uint8)
    num, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if num > 1:
        idx = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, y, cw, ch = (int(stats[idx, k]) for k in range(4))
        if cw * ch >= 0.15 * ww * hh:  # 纸面占比够大才可信
            pad = 5
            gray = gray[max(0, y - pad):min(hh, y + ch + pad),
                        max(0, x - pad):min(ww, x + cw + pad)]
    binimg = (gray < 170).astype(np.float32)  # 文字/笔迹=1，纸面=0

    # 90° 方向检测：轻量 OCR 判文字行长轴方向（降采样图上跑，正立页判为否即零旋转）
    orient = 0
    if _ocr_says_vertical(arr_small):
        e1 = _row_energy(np.ascontiguousarray(np.rot90(binimg, 1)))
        e3 = _row_energy(np.ascontiguousarray(np.rot90(binimg, 3)))
        k = 1 if e1 > e3 else 3
        orient = 90 * (1 if k == 1 else -1)
        binimg = np.ascontiguousarray(np.rot90(binimg, k))
    hh, ww = binimg.shape

    def _score(angle: float) -> float:
        M = cv2.getRotationMatrix2D((ww / 2, hh / 2), angle, 1.0)
        rot = cv2.warpAffine(binimg, M, (ww, hh), flags=cv2.INTER_NEAREST,
                             borderValue=0)
        proj = rot.sum(axis=1)
        d = np.diff(proj)
        return float((d * d).sum())

    best = max(np.arange(-max_deg, max_deg + 0.01, 0.5), key=_score)
    fine = max(np.arange(best - 1.0, best + 1.01, 0.1), key=_score)
    total = orient + float(fine)
    return total if abs(fine) >= 0.4 or orient else 0.0


def deskew_ex(im: Image.Image) -> tuple[Image.Image, float]:
    """deskew 的带角度版本：返回 (转正后的图, 实际旋转的角度)。

    前端标注需要知道哪些页被转过——转正页的标注坐标基于转正图，
    底图也必须换成转正图，否则圈注整体错位。
    """
    try:
        arr = np.array(im.convert("RGB"))
        angle = _estimate_skew(arr)
        if abs(angle) < 0.4:
            return im, 0.0
        # 估计角与 PIL rotate 同号（逆时针为正），直接按估计角旋转转正
        fixed = im.convert("RGB").rotate(angle, expand=True,
                                         resample=Image.BICUBIC,
                                         fillcolor=(255, 255, 255))
        logger.info("页面纠偏：旋转 %.1f°", angle)
        return fixed, angle
    except Exception as e:  # noqa: BLE001
        logger.warning("纠偏失败（使用原图）: %s", e)
        return im, 0.0


def deskew(im: Image.Image) -> Image.Image:
    """deskew 的简版：只返回转正后的图（供不需要角度信息的调用方使用）。"""
    return deskew_ex(im)[0]


def _extract_no(text):
    """从题号行中提取干净的题目编号（用于展示与 Prompt）。"""
    s = text.strip()
    m = re.match(r"^第\s*(\d+)\s*题", s)
    if m:
        return m.group(1)
    m = re.match(r"^[（(]\s*(\d+)\s*[）)]", s)
    if m:
        return m.group(1)
    m = re.match(r"^([0-9]+|[一二三四五六七八九十百零]+)\s*[.．、)）]?", s)
    if m:
        return m.group(1)
    return s.split("\n")[0][:8]


def _split_columns(blocks):
    """按 x 方向的「竖直空白走廊」把文本块分成多栏（支持 2 栏 / 3 栏以上）。

    做法：对每个 x 位置统计横跨它的文本块数（sweep line），
    跨越数 <= tol 的连续 x 区间视为栏间空白走廊（允许页眉等极少数
    横向长块穿过）；沿走廊中线切分。返回 (栏列表, 横跨块列表)——
    横跨走廊的块（页标题等）不属于任何栏，不参与切题画圈。
    """
    if len(blocks) < 6:
        return [blocks], []
    W = max(b["box"][2] for b in blocks)
    tol = max(1, int(len(blocks) * 0.03))
    min_gap = max(6.0, W * 0.012)

    events = []
    for b in blocks:
        events.append((b["box"][0], 1))
        events.append((b["box"][2], -1))
    events.sort(key=lambda e: e[0])  # 同 x 先结束(-1)后开始(+1)

    corridors, active, prev_x = [], 0, None
    i, n = 0, len(events)
    while i < n:
        x = events[i][0]
        if prev_x is not None and active <= tol and x - prev_x >= min_gap:
            mid = (prev_x + x) / 2
            left = sum(1 for b in blocks if (b["box"][0] + b["box"][2]) / 2 < mid)
            right = len(blocks) - left
            if left >= 3 and right >= 1:  # 两侧都要有实际内容才算栏边界
                corridors.append(mid)
        while i < n and events[i][0] == x:
            active += events[i][1]
            i += 1
        prev_x = x

    if not corridors:
        return [blocks], []

    corridors.sort()
    segments = [[] for _ in range(len(corridors) + 1)]
    spanning = []
    for b in blocks:
        x1, x2 = b["box"][0], b["box"][2]
        if any(x1 < c < x2 for c in corridors):
            spanning.append(b)  # 页眉/页标题等横跨块
            continue
        idx = sum(1 for c in corridors if (b["box"][0] + b["box"][2]) / 2 > c)
        segments[idx].append(b)
    return [s for s in segments if s], spanning


def _segment_column(col_blocks, page, auto):
    """在单栏内做几何切题：题号锚点 + 行间空白带，再算包围盒并做栏内垂直裁剪。

    切分规则（优先级从高到低）：
    1) 命中 _QNUM_RE（大题号 1. / 一、 / 第1题 / 1)）→ 一定开启新题；
    2) 命中 _SUB_RE（括号小题 (1)）→ 一定并入当前题（不切）；
    3) 与上一行的垂直空白 gap 明显大于常规行距（手写卷常见）→ 切新题；
    4) 其余 → 并入当前题。

    返回该栏的题目列表。auto 为可变计数器（跨栏累计未编号题号）。
    """
    ordered = _reading_order(col_blocks)
    if not ordered:
        return []

    # 用中位数估计常规行高/行距，得到"题间空白带"阈值（自适应，避免写死像素）
    hs = sorted(b["box"][3] - b["box"][1] for b in ordered)
    med_h = hs[len(hs) // 2] if hs else 20.0
    gaps = [max(0.0, b["box"][1] - a["box"][3]) for a, b in zip(ordered, ordered[1:])]
    med_gap = sorted(gaps)[len(gaps) // 2] if gaps else 0.0
    gap_thr = max(med_gap * 1.8, med_h * 0.7)

    problems, cur = [], None
    for idx, b in enumerate(ordered):
        t = b["text"]
        gap = b["box"][1] - ordered[idx - 1]["box"][3] if idx else 0.0
        big_gap = idx > 0 and gap > gap_thr

        if _QNUM_RE.match(t):
            no = _extract_no(t)
            cur = {"page": page, "no": no, "blocks": [b], "text": t}
            problems.append(cur)
        elif _SUB_RE.match(t):
            # 括号小题：(1)(2) 等属于当前大题；若整页以小题开头则作为首题兜底
            if cur is None:
                auto[0] += 1
                cur = {"page": page, "no": f"未编号{auto[0]}", "blocks": [b], "text": t}
                problems.append(cur)
            else:
                cur["blocks"].append(b)
                cur["text"] += "\n" + t
        elif cur is None or big_gap:
            # 无题号但明显换行距（手写卷按空白带切题）
            auto[0] += 1
            cur = {"page": page, "no": f"未编号{auto[0]}", "blocks": [b], "text": t}
            problems.append(cur)
        else:
            cur["blocks"].append(b)
            cur["text"] += "\n" + t

    # 1) 计算每题原始包围盒（框始终落在所属栏内，不会跨栏）
    for p in problems:
        xs = [c for b in p["blocks"] for c in (b["box"][0], b["box"][2])]
        ys = [c for b in p["blocks"] for c in (b["box"][1], b["box"][3])]
        p["box"] = [min(xs), min(ys), max(xs), max(ys)]

    # 2) 栏内垂直裁剪：当前题底边不超过下一题顶边，避免画圈跨题/重叠
    for i in range(len(problems) - 1):
        cap = problems[i + 1]["box"][1] - 2
        if problems[i]["box"][3] > cap:
            problems[i]["box"][3] = max(problems[i]["box"][1], cap)
    return problems


def segment_problems(blocks, page):
    """把文本块切分为题目（先按栏切分，再栏内独立切题）。

    解决的问题：
    1) 左右两栏排版：按栏隔离后，某题的续写块不会再错挂到另一栏的题目上，
       包围盒也不会跨栏把两道题圈到一起；
    2) 误拍进来的邻页 / 边缘半页：贴图像边缘被截断的栏、以及零散碎片栏
       直接排除，不圈注、不送判错；
    3) 页眉 / 页标题等横跨栏边界的块不参与切题，避免把圈拉到别栏。

    返回: [{"page", "no", "text", "box": [x1,y1,x2,y2], "blocks":[...]}]
    box 为本题在所属栏内的轴对齐包围盒（程序画圈用）。
    """
    if not blocks:
        return []
    problems, auto = [], [0]
    for col in _clean_columns(blocks):
        problems.extend(_segment_column(col, page, auto))
    return problems


def _clean_columns(blocks):
    """分栏并剔除误拍栏（碎片栏 / 贴边截断的邻页窄条），返回保留的栏列表。

    解决的问题：
    1) 误拍进来的邻页 / 边缘半页：贴图像边缘被截断的窄条、零散碎片直接排除；
    2) 页眉 / 页标题等横跨栏边界的块不参与切题，避免把圈拉到别栏。
    """
    columns, spanning = _split_columns(blocks)
    if spanning:
        logger.debug("忽略 %d 个横跨栏边界的块（页眉/标题）", len(spanning))
    W = max(b["box"][2] for b in blocks)

    kept = []
    for col in columns:
        if len(col) < 3:  # 零散碎片栏（误拍半页/页脚）
            continue
        x1min = min(b["box"][0] for b in col)
        x2max = max(b["box"][2] for b in col)
        clip_r = sum(1 for b in col if b["box"][2] >= W - 4) / len(col)
        clip_l = sum(1 for b in col if b["box"][0] <= 4) / len(col)
        if clip_r >= 0.6 and x1min > 0.78 * W:
            logger.info("忽略右缘截断栏（%d 块，疑似误拍的邻页内容）", len(col))
            continue
        if clip_l >= 0.6 and x2max < 0.22 * W:
            logger.info("忽略左缘截断栏（%d 块，疑似误拍的邻页内容）", len(col))
            continue
        kept.append(col)
    if not kept and columns:
        kept = [max(columns, key=len)]  # 兜底：至少保留最大栏
    return kept


def lines_by_column(blocks):
    """清洗后的分栏文本行（每栏已按阅读顺序排序），供大模型行分组使用。"""
    if not blocks:
        return []
    return [_reading_order(col) for col in _clean_columns(blocks)]


def problems_from_groups(groups):
    """把大模型分好的组 [(page, [blocks])] 组装成题目（no/text/box）。

    box 仍完全来自 OCR 行坐标——大模型只决定"哪些行属于同一题"，不负责定位。
    """
    problems, auto = [], 0
    for page, blocks in groups:
        if not blocks:
            continue
        first = blocks[0]["text"]
        if _QNUM_RE.match(first):
            no = _extract_no(first)
        else:
            auto += 1
            no = f"未编号{auto}"
        xs = [v for b in blocks for v in (b["box"][0], b["box"][2])]
        ys = [v for b in blocks for v in (b["box"][1], b["box"][3])]
        problems.append({
            "page": page,
            "no": no,
            "blocks": blocks,
            "text": "\n".join(b["text"] for b in blocks),
            "box": [min(xs), min(ys), max(xs), max(ys)],
        })
    return problems


# ---------------------------------------------------------------- 跨页续题合并
def merge_cross_page(problems, page_sizes):
    """合并"跨页续题"：题目在上一页末尾放不下、续到下一页开头的情况。

    标注/检测约定：跨页题在每一页各画一个框（每页各是一个独立检测目标）。
    本函数在批改流水线里把两段拼回同一道题，避免"判错两次、评语矛盾"。

    判定条件（三者同时满足才合并，防止误伤）：
    1) 该题位于第 p 页（p>1）的**首位**；
    2) 其首行文字不带题号（题号正则不命中）；
    3) 上一页的最后一题框体延伸到页底（>=70% 页高）——确实是"放不下了"。

    合并后：文字并入上一页末题；下一页的框记入 extra_boxes（画圈时每页各一个圈）。

    page_sizes: {page: (W, H)}，由调用方从 PIL 图片尺寸构造。
    返回 (合并后的题目列表, 合并次数)。
    """
    probs = sorted(problems, key=lambda p: (p["page"], p["box"][1], p["box"][0]))
    by_page = {}
    for p in probs:
        by_page.setdefault(p["page"], []).append(p)

    out, merged = [], 0
    for page in sorted(by_page):
        page_probs = sorted(by_page[page], key=lambda p: (p["box"][1], p["box"][0]))
        if page > 1 and page_probs:
            first = page_probs[0]
            lines = [ln for ln in (first.get("text") or "").splitlines() if ln.strip()]
            first_line = lines[0].lstrip() if lines else ""
            has_no = bool(first_line and _QNUM_RE.match(first_line))
            # 上一页的最后一题：主框在本页，或续框（extra_boxes）延伸到本页
            prev = None
            prev_bottom = 0.0
            for cand in reversed(out):
                cand_pages = [cand["page"]] + [b["page"] for b in cand.get("extra_boxes", [])]
                if page - 1 in cand_pages:
                    prev = cand
                    if page - 1 == cand["page"]:
                        prev_bottom = cand["box"][3]
                    for b in reversed(cand.get("extra_boxes", [])):
                        if b["page"] == page - 1:
                            prev_bottom = max(prev_bottom, b["box"][3])
                    break
            W, H = page_sizes.get(page - 1, (0, 0))
            near_bottom = H > 0 and prev_bottom >= 0.70 * H
            if not has_no and prev and near_bottom and first.get("text", "").strip():
                prev["text"] += "\n" + first["text"]
                prev.setdefault("extra_boxes", []).append(
                    {"page": page, "box": list(first["box"])})
                merged += 1
                logger.info("跨页续题已合并：第%d页末题 <-> 第%d页首段（%s）",
                            page - 1, page, (first_line or "")[:20])
                page_probs = page_probs[1:]
        out.extend(page_probs)
    return out, merged
