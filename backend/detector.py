"""
题目检测模块（YOLO ONNX 推理，不依赖 torch）

用训练好的检测模型直接输出"每道题的区域框"，替代不稳定的 OCR 题号切分：
- 模型文件: models/problem_det.onnx（本目录或项目根目录）
- 后端只需 onnxruntime（RapidOCR 同款依赖），训练/导出在 GPU 服务器完成
- 检测框与 OCR 文本行做"中心点归属"匹配，组成题目（文字供大模型判错，
  框坐标供程序画圈）——大模型仍然不负责定位。

模型不存在时 get_detector() 返回 None，上层自动回退"大模型行分组/几何切题"。
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import numpy as np
from PIL import Image

logger = logging.getLogger("homework-grader.detector")

_ROOT = Path(__file__).resolve().parent.parent
_MODEL_CANDIDATES = [
    Path(__file__).resolve().parent / "models" / "problem_det.onnx",
    _ROOT / "models" / "problem_det.onnx",
]

_SESSION = None          # onnxruntime session；None=未探测，False=探测过但没有
_INPUT_SIZE = 960
# 可用环境变量覆盖：HW_DET_CONF=0.45  HW_DET_IOU=0.45  HW_DET_TTA=1
_CONF_THR = float(os.environ.get("HW_DET_CONF", "0.35"))
_IOU_THR = float(os.environ.get("HW_DET_IOU", "0.45"))
_TTA = os.environ.get("HW_DET_TTA", "0") == "1"
_OUT_LAYOUT = "cn"       # 输出布局: 'cn'=(4+类数, anchor数, YOLOv8 标准)；'nc'=(anchor数, 4+类数)

# 页眉/章节标题样式：第X章/单元/讲（含"28章"式省写），或练习/测试/专题类短标题
_HEADER_RE = re.compile(
    r"第\s*[0-9一二三四五六七八九十百]+\s*[章单元讲]"
    r"|[0-9一二三四五六七八九十百]+\s*章"
    r"|^(?:[同步经典专项基础提升强化]*\s*)?"
    r"(?:(?:练习|测试|测验|检测|专题|训练|复习|培优|周测|月考)\s*)+"
    r"[（(一二三四五六七八九十1-9０-９]*[)）]?$"
)


def get_detector():
    """返回可用的推理会话；无模型文件时返回 None（并缓存探测结果）。"""
    global _SESSION
    if _SESSION is False:
        return None
    if _SESSION is not None:
        return _SESSION

    path = next((p for p in _MODEL_CANDIDATES if p.exists()), None)
    if not path:
        logger.info("未找到题目检测模型（%s），切题回退到大模型行分组/几何切题",
                    " 或 ".join(str(p) for p in _MODEL_CANDIDATES))
        _SESSION = False
        return None
    try:
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.log_severity_level = 3
        sess = ort.InferenceSession(str(path), sess_options=so,
                                    providers=["CPUExecutionProvider"])
        inp = sess.get_inputs()[0]
        shape = inp.shape  # e.g. [1,3,960,960] 或动态
        global _INPUT_SIZE, _OUT_LAYOUT
        try:
            _INPUT_SIZE = int(shape[-1])
        except (TypeError, ValueError):
            _INPUT_SIZE = 960
        # 输出布局：YOLOv8 标准导出为 (batch, 4+nc, anchors)；
        # 若第二维是小常数而第三维不是，则按 (batch, anchors, 4+nc) 处理
        oshape = sess.get_outputs()[0].shape
        try:
            d1, d2 = int(oshape[1]), int(oshape[2])
            if d1 <= 32 and d2 > 32:
                _OUT_LAYOUT = "cn"
            elif d2 <= 32 and d1 > 32:
                _OUT_LAYOUT = "nc"
            else:
                _OUT_LAYOUT = "cn"  # 两维都小/动态：默认 YOLOv8 标准布局
        except (TypeError, ValueError, IndexError):
            _OUT_LAYOUT = "cn"  # 动态维度：默认 YOLOv8 标准布局
        logger.info("题目检测模型已加载: %s（输入 %sx%s，输出布局 %s）",
                    path, _INPUT_SIZE, _INPUT_SIZE, _OUT_LAYOUT)
        _SESSION = sess
        return sess
    except Exception as e:  # noqa: BLE001
        logger.warning("检测模型加载失败，回退传统切题: %s", e)
        _SESSION = False
        return None


# ---------------------------------------------------------------- 预处理 / 后处理
def _letterbox(arr: np.ndarray, sz: int):
    """等比缩放放到 sz x sz 画布，返回 (画布, 缩放比, x偏移, y偏移)。"""
    h, w = arr.shape[:2]
    r = min(sz / h, sz / w)
    nh, nw = max(1, round(h * r)), max(1, round(w * r))
    resized = np.array(Image.fromarray(arr).resize((nw, nh), Image.BILINEAR))
    canvas = np.full((sz, sz, 3), 114, dtype=np.uint8)
    top, left = (sz - nh) // 2, (sz - nw) // 2
    canvas[top:top + nh, left:left + nw] = resized
    return canvas, r, left, top


def _nms(xyxy: np.ndarray, scores: np.ndarray, iou_thr: float) -> list[int]:
    """纯 numpy NMS，返回保留索引（按分数降序）。"""
    x1, y1, x2, y2 = xyxy[:, 0], xyxy[:, 1], xyxy[:, 2], xyxy[:, 3]
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        union = areas[i] + areas[rest] - inter
        ovr = np.where(union > 0, inter / union, 0)
        order = rest[ovr <= iou_thr]
    return keep


def _containment_filter(xyxy: np.ndarray, confs: np.ndarray, keep: list[int]) -> list[int]:
    """包含度过滤：某框 70%+ 面积被更高分框包含则丢弃（碎片框去重，IoU 低但嵌套）。"""
    areas = (xyxy[:, 2] - xyxy[:, 0]) * (xyxy[:, 3] - xyxy[:, 1])
    out = []
    for i in keep:
        suppressed = False
        for j in keep:
            if j == i or confs[j] <= confs[i]:
                continue
            xx1, yy1 = max(xyxy[i, 0], xyxy[j, 0]), max(xyxy[i, 1], xyxy[j, 1])
            xx2, yy2 = min(xyxy[i, 2], xyxy[j, 2]), min(xyxy[i, 3], xyxy[j, 3])
            inter = max(0.0, xx2 - xx1) * max(0.0, yy2 - yy1)
            if areas[i] > 0 and inter / areas[i] >= 0.7:
                suppressed = True
                break
        if not suppressed:
            out.append(i)
    return out


def _forward(arr: np.ndarray, mode: str):
    """单个预处理变体推理，返回原图坐标 (xyxy, confs)。

    mode: 'letterbox' = 等比缩放+灰边填充（训练时的标准预处理）
          'stretch'   = 直接拉伸到正方形（TTA 变体，几何畸变带来互补检测）
    """
    sess = get_detector()
    H, W = arr.shape[:2]
    sz = _INPUT_SIZE
    if mode == "stretch":
        canvas = np.array(Image.fromarray(arr).resize((sz, sz), Image.BILINEAR))
    else:
        canvas, _, _, _ = _letterbox(arr, sz)
    blob = (canvas.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]

    out = sess.run(None, {sess.get_inputs()[0].name: blob})[0]
    pred = np.asarray(out)[0]          # (4+nc, N) 或 (N, 4+nc)
    if _OUT_LAYOUT == "cn":            # (4+nc, N) -> (N, 4+nc)
        pred = pred.T
    boxes = pred[:, :4]                 # cxcywh（输入空间像素）
    confs = pred[:, 4:].max(axis=1)
    if boxes.size == 0:
        return np.zeros((0, 4), dtype=np.float32), np.zeros((0,), dtype=np.float32)

    xyxy = np.stack([boxes[:, 0] - boxes[:, 2] / 2,
                     boxes[:, 1] - boxes[:, 3] / 2,
                     boxes[:, 0] + boxes[:, 2] / 2,
                     boxes[:, 1] + boxes[:, 3] / 2], axis=1)
    if mode == "stretch":
        xyxy[:, [0, 2]] *= W / sz
        xyxy[:, [1, 3]] *= H / sz
    else:
        r = min(sz / H, sz / W)
        dx, dy = (sz - W * r) / 2, (sz - H * r) / 2
        xyxy[:, [0, 2]] = (xyxy[:, [0, 2]] - dx) / r
        xyxy[:, [1, 3]] = (xyxy[:, [1, 3]] - dy) / r
    return xyxy, confs


def detect(image: Image.Image, conf_thr: float | None = None, tta: bool | None = None):
    """推理一张图，返回题目框列表 [[x1,y1,x2,y2,score], ...]（原图像素坐标，按阅读顺序）。

    tta=True 时用「letterbox + stretch」双变体推理后合并 NMS：
    两个视角的检测互补，对漏检/碎框有改善，推理耗时约 2 倍。
    """
    sess = get_detector()
    if not sess:
        return []
    conf_thr = _CONF_THR if conf_thr is None else conf_thr
    if tta is None:
        tta = _TTA

    arr = np.array(image.convert("RGB"))
    H, W = arr.shape[:2]
    modes = ["letterbox"] + (["stretch"] if tta else [])

    all_xyxy, all_confs = [], []
    for k, mode in enumerate(modes):
        xyxy, confs = _forward(arr, mode)
        # TTA 辅视角用稍低阈值保留更多候选，交给合并 NMS 统一裁决
        thr = conf_thr if (not tta or k == 0) else conf_thr * 0.75
        m = confs >= thr
        all_xyxy.append(xyxy[m])
        all_confs.append(confs[m])
    xyxy = np.concatenate(all_xyxy)
    confs = np.concatenate(all_confs)
    if xyxy.shape[0] == 0:
        return []

    xyxy[:, [0, 2]] = np.clip(xyxy[:, [0, 2]], 0, W)
    xyxy[:, [1, 3]] = np.clip(xyxy[:, [1, 3]], 0, H)

    keep = _nms(xyxy, confs, _IOU_THR)
    keep = _containment_filter(xyxy, confs, keep)

    min_area = 0.002 * W * H  # 过滤噪点小框
    result = []
    for i in keep:
        x1 = float(np.clip(xyxy[i, 0], 0, W))
        y1 = float(np.clip(xyxy[i, 1], 0, H))
        x2 = float(np.clip(xyxy[i, 2], 0, W))
        y2 = float(np.clip(xyxy[i, 3], 0, H))
        if (x2 - x1) * (y2 - y1) < min_area:
            continue
        result.append([x1, y1, x2, y2, float(confs[i])])

    return sort_reading_order(result)


def sort_reading_order(boxes):
    """题目框阅读顺序：先按 y 分"行带"（两栏同高算同一带），带内按 x。"""
    bs = sorted(boxes, key=lambda b: (b[1], b[0]))
    groups, cur = [], [bs[0]]
    for b in bs[1:]:
        prev = cur[-1]
        if b[1] < prev[3] - (prev[3] - prev[1]) * 0.2:  # 与前框垂直重叠 → 同一带
            cur.append(b)
        else:
            groups.append(cur)
            cur = [b]
    groups.append(cur)
    out = []
    for g in groups:
        g.sort(key=lambda b: b[0])
        out.extend(g)
    return out


# ---------------------------------------------------------------- 组装题目
def problems_from_boxes(page: int, boxes, blocks, page_size=None):
    """把检测框与 OCR 文本行组装成题目。

    - 文本行的中心点落在某框内 → 归属该题（一行的中心只会属于一个框）；
    - 题目文字按阅读顺序拼接（判错用）；box 用检测框（画圈用，贴合"一道题"区域）；
    - 未被任何框覆盖的行不参与批改（通常是页眉、误拍边缘）；
    - page_size=(W,H)：用于识别页顶的姓名/页眉/页码碎片（无题号的矮框）。
    """
    from ocr import _QNUM_RE, _extract_no

    problems, auto = [], 0
    for bx in boxes:
        x1, y1, x2, y2 = bx[:4]
        inner = []
        for blk in blocks:
            cx = (blk["box"][0] + blk["box"][2]) / 2
            cy = (blk["box"][1] + blk["box"][3]) / 2
            if x1 - 2 <= cx <= x2 + 2 and y1 - 2 <= cy <= y2 + 2:
                inner.append(blk)
        if not inner:
            continue
        inner.sort(key=lambda b: (round(b["box"][1] / 12), b["box"][0]))

        # 框内出现多个大题号 -> 按题号行拆成多题。
        # 否则一框跨两题时，OCR 行全部混进同一题，大模型判的是 B 题的错、
        # 圈却画在混合框上（A 题被冤枉）。
        segs: list[list] = []  # [(题号或None, [行])]
        for blk in inner:
            t = blk["text"]
            if _QNUM_RE.match(t):
                no_line = _extract_no(t)
                if segs and no_line == segs[-1][0]:
                    segs[-1][1].append(blk)
                else:
                    segs.append([no_line, [blk]])
            else:
                if not segs:
                    segs.append([None, [blk]])
                else:
                    segs[-1][1].append(blk)

        # 首个题号行之上的无题号行 = 页眉/章节标题/上一题残留，直接剔除。
        # 不能按"照片高度的百分比"判断页顶——拍照时试卷上方常有桌面背景，
        # 试卷标题实际落在照片 15~20% 高度处，条带规则抓不住；
        # 用"框内相对结构"判断则与拍摄方式无关。
        if len(segs) > 1 and segs[0][0] is None and any(s[0] for s in segs[1:]):
            segs = segs[1:]

        for seg_no, seg_lines in segs:
            text = "\n".join(b["text"] for b in seg_lines)
            txt_len = len(text.replace("\n", "").replace(" ", ""))
            # 无题号且文字极少的段是页眉/姓名栏等碎片，不作为题目
            if not seg_no and txt_len < 5:
                continue
            # 段框：横向、纵向都收紧到段内文字行的实际范围（圈更贴合）。
            # 底部放宽更多：手写解答常在印刷行下方且 OCR 未必识别，收太紧会裁出圈外
            ly1 = min(b["box"][1] for b in seg_lines)
            ly2 = max(b["box"][3] for b in seg_lines)
            seg_h = ly2 - ly1
            pad_t = 4
            pad_b = min(14, max(6, seg_h * 0.3))  # 矮段（填空单行）少放，高段多放
            by1 = max(y1, ly1 - pad_t)
            by2 = min(y2, ly2 + pad_b)
            # 横向：贴文字行范围（检测框常比内容宽一截），但保留 15% 检测框宽做余量，
            # 防止 OCR 漏识别的行外内容（如行末手写）被裁出圈外
            lx1 = min(b["box"][0] for b in seg_lines)
            lx2 = max(b["box"][2] for b in seg_lines)
            min_w = (x2 - x1) * 0.85
            if lx2 - lx1 < min_w:  # 文字行明显窄于检测框时，居中收拢而不是贴边
                cx = (x1 + x2) / 2
                lx1, lx2 = cx - min_w / 2, cx + min_w / 2
            pad_x = 8
            bx1 = max(x1, lx1 - pad_x)
            bx2 = min(x2, lx2 + pad_x)
            if bx2 - bx1 < 20:
                bx1, bx2 = x1, x2
            if by2 - by1 < 10:
                continue
            # 页顶条带里的无题号段 = 页眉/姓名/页码（可能含多行，故不能只看字数）。
            # 跨页续题段虽然也无题号，但会延伸到页面中部以下，不会被此规则误伤。
            if (not seg_no and page_size and page_size[1] > 0
                    and by1 < page_size[1] * 0.10
                    and by2 < page_size[1] * 0.16
                    and txt_len < 40):
                continue
            # 章节标题/练习标题样式的无题号短段（如"第5章 特殊平行四边形"），
            # 无论在页面哪个位置都剔除——照片带桌面背景时，标题可能在页面 15~20% 高度
            if (not seg_no and txt_len < 30
                    and _HEADER_RE.search(text.replace(" ", ""))
                    and len(seg_lines) <= 2):
                continue
            no = seg_no
            if not no:
                auto += 1
                no = f"未编号{auto}"
            problems.append({
                "page": page,
                "no": str(no),
                "text": text,
                "box": [bx1, by1, bx2, by2],
                "blocks": seg_lines,
            })

    # 同栏相邻框的垂直裁剪：当前框底边不超过下一框顶边，避免画圈重叠
    for i in range(len(problems) - 1):
        a, b = problems[i]["box"], problems[i + 1]["box"]
        overlap_x = min(a[2], b[2]) - max(a[0], b[0])
        width = max(1e-6, min(a[2] - a[0], b[2] - b[0]))
        if overlap_x / width > 0.6 and a[3] > b[1]:
            a[3] = max(a[1], b[1] - 2)
    return problems


def _absorb(q: dict, p: dict):
    """把 p 并入 q：框取并集，文字/行拼接（判错与画圈用并集框）。"""
    q["box"] = [min(q["box"][0], p["box"][0]), min(q["box"][1], p["box"][1]),
                max(q["box"][2], p["box"][2]), max(q["box"][3], p["box"][3])]
    if p["text"] and p["text"] not in q["text"]:
        q["text"] = (q["text"] + "\n" + p["text"]).strip()
    q["blocks"] = (q.get("blocks") or []) + (p.get("blocks") or [])
    for eb in p.get("extra_boxes", []):
        q.setdefault("extra_boxes", []).append(eb)


def _is_real_no(p: dict) -> bool:
    no = str(p.get("no") or "")
    return bool(no) and not no.startswith("未编号")


def dedupe_problems(problems):
    """消除重复题与碎片题（计算题解答常被拆成多个重叠/相邻的无题号框）。

    规则（按序）：
    0) 文字包含：某框的 OCR 文字（≥12字）完全包含于另一框 -> 重复检测。
       （同一题被框两次：一次罩题干+解答、一次只罩题干行，两框重叠不足、
       文字不完全相同，旧规则抓不住——短版缺解答，判错必冤枉）
    1) 同页同题号且纵向重叠 ≥50%（或文字完全相同）-> 保留文字更全的一份；
    2) 高重叠合并：任意两框纵向重叠 ≥60% 且横向重叠 ≥50%（至少一方无题号）
       -> 并入面积较大的一方（嵌套/重复框，如计算步骤被拆成两三个套着的框）；
    3) 碎片归并：无题号段与前一题同栏、纵向间隙小（计算解答的后续步骤）
       -> 并入前一题，圈覆盖完整解答、判错拿到完整上下文。
    """
    problems = sorted(problems, key=lambda p: (p["page"], p["box"][1], p["box"][0]))
    out: list[dict] = []
    for p in problems:
        no = str(p.get("no") or "")
        norm = "".join(p.get("text", "").split())
        target = None
        reason = ""
        # 规则 0：文字包含（纯内容判重，与几何位置无关）
        if len(norm) >= 12:
            for k in range(max(0, len(out) - 4), len(out)):
                q = out[k]
                if q["page"] != p["page"]:
                    continue
                qn = "".join(q.get("text", "").split())
                if not qn:
                    continue
                if norm in qn:
                    target, reason = q, "contain-skip"
                    break
                if qn in norm and len(qn) < len(norm):
                    target, reason = q, "contain-keep"
                    break
        # 规则 1：同题号重复
        if target is None and _is_real_no(p):
            for q in reversed(out):
                if q["page"] != p["page"] or str(q["no"]) != no:
                    continue
                y1 = max(q["box"][1], p["box"][1])
                y2 = min(q["box"][3], p["box"][3])
                inter = max(0.0, y2 - y1)
                hmin = max(1.0, min(q["box"][3] - q["box"][1], p["box"][3] - p["box"][1]))
                same_text = (len(norm) >= 10
                             and norm == "".join(q.get("text", "").split()))
                if inter / hmin >= 0.5 or same_text:
                    target, reason = q, "same-no"
                break  # out 按 y 排序，同题号只可能紧邻
        # 规则 2：高重叠（嵌套/重复框）——只对含无题号一方生效，防止误合并两道不同题
        if target is None:
            for q in reversed(out[-3:]):
                if q["page"] != p["page"] or q is p:
                    continue
                xov = min(q["box"][2], p["box"][2]) - max(q["box"][0], p["box"][0])
                wmin = max(1.0, min(q["box"][2] - q["box"][0], p["box"][2] - p["box"][0]))
                if xov / wmin < 0.5:
                    continue
                y1 = max(q["box"][1], p["box"][1])
                y2 = min(q["box"][3], p["box"][3])
                inter = max(0.0, y2 - y1)
                hmin = max(1.0, min(q["box"][3] - q["box"][1], p["box"][3] - p["box"][1]))
                if inter / hmin >= 0.6 and (not _is_real_no(p) or not _is_real_no(q)):
                    target, reason = q, "overlap"
                    break
        # 规则 3：无题号碎片归并到前一题（同栏、纵向间隙小）
        if target is None and not _is_real_no(p):
            for q in reversed(out[-2:]):
                if q["page"] != p["page"]:
                    continue
                xov = min(q["box"][2], p["box"][2]) - max(q["box"][0], p["box"][0])
                wmin = max(1.0, min(q["box"][2] - q["box"][0], p["box"][2] - p["box"][0]))
                gap = p["box"][1] - q["box"][3]
                qh = q["box"][3] - q["box"][1]
                # 题号段（题干）与解答之间常隔着几何图形（OCR 无文字行），
                # 允许一次较大的"跨图形"跳跃（≤160px）；该题吸收过一次碎片后，
                # 后续碎片上限钳制 100px，防止连锁吞并（框越并越大、一路吸到页底）。
                if _is_real_no(q) and not q.get("_xjump"):
                    gap_lim = 160
                else:
                    gap_lim = max(30, min(qh * 0.5, 100))
                if xov / wmin >= 0.5 and 0 <= gap <= gap_lim:
                    target, reason = q, "fragment"
                    # 间隙超过常规钳制 = 用掉了"跨图形大跳跃"机会
                    p["_used_jump"] = gap > max(30, min(qh * 0.5, 100))
                    break
        if target is None:
            out.append(p)
            continue
        if reason == "contain-skip":
            # p 的内容已被 target 完全覆盖（如只罩题干的重复细条框），直接丢弃
            continue
        if reason in ("same-no", "contain-keep"):
            # 重复框：保留文字更全的一份
            if len(p["text"]) > len(target["text"]):
                target["text"] = p["text"]
                target["blocks"] = p["blocks"]
                target["box"] = list(p["box"])
        else:
            _absorb(target, p)
            if p.pop("_used_jump", False):
                target["_xjump"] = True  # 大跳跃机会已用掉，后续碎片按钳制上限合并

    # 兜底再裁剪：合并（_absorb 取框并集）可能重新引入相邻框重叠——
    # 检测模型对相邻计算题的框偶尔互相侵入（题6的框底切进题8的框顶），
    # 重叠区的手写步骤会被两题同时圈/裁剪，批改意见互相污染。
    # 同栏相邻题的框底边不得超过下一题顶边。
    for i in range(len(out) - 1):
        a, b = out[i], out[i + 1]
        if a["page"] != b["page"]:
            continue
        ab, bb = a["box"], b["box"]
        overlap_x = min(ab[2], bb[2]) - max(ab[0], bb[0])
        width = max(1e-6, min(ab[2] - ab[0], bb[2] - bb[0]))
        if overlap_x / width > 0.6 and ab[3] > bb[1]:
            ab[3] = max(ab[1] + 10, bb[1] - 2)
    return out
