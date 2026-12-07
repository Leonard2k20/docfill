"""Layout analysis: find lines, boxes, table cells, checkboxes and the empty
areas where a user is supposed to write.

All internal geometry is in pixels of the working raster; `px_per_mm`
converts thresholds that are defined physically (in mm)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from .ocr import TextLine


@dataclass
class Candidate:
    x: float
    y: float
    w: float
    h: float
    kind: str          # text | multiline | checkbox
    source: str        # line | box | cell | colon | checkbox
    valign: str = "baseline"
    name: str = ""
    score: float = 1.0
    label_ref: int | None = None   # index of the text line used as label


@dataclass
class LayoutResult:
    candidates: list[Candidate]
    h_lines: list[tuple[int, int, int, int]] = field(default_factory=list)   # x, y, w, h
    v_lines: list[tuple[int, int, int, int]] = field(default_factory=list)
    boxes: list[tuple[int, int, int, int]] = field(default_factory=list)
    ink: np.ndarray | None = None
    text_ink: np.ndarray | None = None


# ------------------------------------------------------------------ masks
def ink_masks(img: np.ndarray, px_per_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """(strong, weak) ink. Strong: printed text and lines, without paper texture or faint
    background pictures. Weak: also fainter marks – only used to find dotted lines.

    Ink is what is clearly darker than the paper right around it. "Clearly" is relative
    to the darkest text on the page, so light watermarks / background images (often
    printed behind certificate tables) and scanner noise do not count as ink."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    g = gray.astype(np.float32)
    k = int(px_per_mm * 4) | 1
    bg = cv2.morphologyEx(g, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    bg = cv2.GaussianBlur(bg, (0, 0), px_per_mm)
    diff = bg - g
    contrast = float(np.percentile(diff, 99.7))
    if contrast < 25:  # empty page
        z = np.zeros(gray.shape, np.uint8)
        return z, z
    strong = (diff >= min(110.0, max(45.0, 0.42 * contrast))).astype(np.uint8) * 255
    weak = (diff >= max(30.0, 0.22 * contrast)).astype(np.uint8) * 255
    min_area = max(3, int((0.15 * px_per_mm) ** 2))
    for mask in (strong, weak):  # remove speckle noise (scanner dust)
        n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        small = np.where(stats[:, cv2.CC_STAT_AREA] < min_area)[0]
        if len(small):
            mask[np.isin(lab, small)] = 0
    return strong, weak


def ink_mask(img: np.ndarray, px_per_mm: float) -> np.ndarray:
    return ink_masks(img, px_per_mm)[0]


def _line_masks(ink: np.ndarray, px_per_mm: float, weak: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    mm = px_per_mm
    hlen = max(20, int(8 * mm))
    vlen = max(20, int(6 * mm))
    # Solid rules: long straight runs in the raw ink. Tiny gaps (faint print, photo blur)
    # are bridged first – much smaller than the space between two lines of text.
    small_gap = max(2, int(0.5 * mm))
    h = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (hlen, 1)))
    # Vertical rules on photographed (slightly curved) paper drift sideways by a pixel now
    # and then: widen by one pixel and bridge tiny gaps before looking for long runs.
    vj = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 1)))
    vj = cv2.morphologyEx(vj, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, small_gap)))
    v = cv2.morphologyEx(vj, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, vlen)))
    v = cv2.bitwise_and(v, cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 1))))
    # Dotted / dashed rules: only small flat marks are joined, never letters. Faint dots
    # (blurred photos) come from the weak mask; a chain of them must run perfectly straight.
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink if weak is None else weak, connectivity=8)
    ws, hs = stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]
    small = (hs <= 0.7 * mm) & (ws <= 5 * mm)
    small[0] = False
    if small.any():
        dots = np.where(small[lab], 255, 0).astype(np.uint8)
        gap = max(3, int(1.6 * mm))
        joined = cv2.morphologyEx(dots, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (gap, 1)))
        dotted = cv2.morphologyEx(joined, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (hlen * 2, 1)))
        h = cv2.bitwise_or(h, dotted)
    return h, v


def _components(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    return [tuple(int(v) for v in stats[i, :5]) for i in range(1, n)]


# ------------------------------------------------------------ main entry
@dataclass
class Rules:
    ink: np.ndarray
    text_ink: np.ndarray
    rule_mask: np.ndarray
    h_lines: list[tuple[int, int, int, int]]
    v_lines: list[tuple[int, int, int, int]]
    clean_h: np.ndarray
    clean_v: np.ndarray
    checkboxes: list["Candidate"] = field(default_factory=list)


def find_rules(img: np.ndarray, px_per_mm: float) -> Rules:
    """Separate ruled lines (underlines, box edges, table grid) from printed text."""
    mm = px_per_mm
    ink, weak = ink_masks(img, mm)
    hmask, vmask = _line_masks(ink, mm, weak)
    max_thick = max(3, int(1.2 * mm))
    h_lines = []
    clean_h = np.zeros_like(hmask)
    for x, y, w, h, a in _components(hmask):
        if h <= max_thick and w >= 8 * mm and a >= 0.5 * w * min(h, 2):
            h_lines.append((x, y, w, h))
            clean_h[y:y + h, x:x + w] = hmask[y:y + h, x:x + w]
    v_lines = []
    clean_v = np.zeros_like(vmask)
    for x, y, w, h, a in _components(vmask):
        # thickness = area / length: a slightly slanted rule has a wide box but stays thin
        if a / max(h, 1) <= max_thick and w <= 4 * max_thick and h >= 6 * mm:
            v_lines.append((x, y, w, h))
            clean_v[y:y + h, x:x + w] = vmask[y:y + h, x:x + w]
    h_lines = _bridge_gaps(h_lines, clean_h, mm, horizontal=True)
    v_lines = _bridge_gaps(v_lines, clean_v, mm, horizontal=False)
    _close_table_sides(h_lines, v_lines, clean_v, mm)
    rules = cv2.dilate(clean_h | clean_v, cv2.getStructuringElement(cv2.MORPH_RECT, (3, max(3, int(0.5 * mm)))))
    text_ink = cv2.bitwise_and(ink, cv2.bitwise_not(rules))
    boxes = _find_checkboxes(ink, text_ink, mm)
    for b in boxes:  # checkbox outlines are not text either
        x0, y0, x1, y1 = int(b.x) - 2, int(b.y) - 2, int(b.x + b.w) + 2, int(b.y + b.h) + 2
        rules[max(0, y0):y1, max(0, x0):x1] = 255
        text_ink[max(0, y0):y1, max(0, x0):x1] = 0
    return Rules(ink, text_ink, rules, h_lines, v_lines, clean_h, clean_v, boxes)


def _bridge_gaps(lines: list, mask: np.ndarray, mm: float, horizontal: bool) -> list:
    """Join pieces of one ruled line that were broken by faint printing (gaps up to 6 mm)."""
    if not lines:
        return lines
    # normalise to (pos, start, end, thickness) along the line direction
    segs = sorted(((y + h / 2, x, x + w, h) if horizontal else (x + w / 2, y, y + h, w)) for x, y, w, h in lines)
    merged: list[list[float]] = []
    for pos, a, b, t in sorted(segs, key=lambda s_: (round(s_[0] / (0.8 * mm)), s_[1])):
        for m in merged:
            if abs(m[0] - pos) <= 0.8 * mm and a - m[2] <= 6 * mm and b >= m[1]:
                if a > m[2]:  # bridge the gap in the mask
                    p0 = int(round((m[0] + pos) / 2))
                    if horizontal:
                        cv2.line(mask, (int(m[2]), p0), (int(a), p0), 255, max(1, int(min(t, m[3]))))
                    else:
                        cv2.line(mask, (p0, int(m[2])), (p0, int(a)), 255, max(1, int(min(t, m[3]))))
                m[1], m[2], m[3] = min(m[1], a), max(m[2], b), max(m[3], t)
                break
        else:
            merged.append([pos, a, b, t])
    out = []
    for pos, a, b, t in merged:
        if horizontal:
            out.append((int(a), int(pos - t / 2), int(b - a), int(max(1, t))))
        else:
            out.append((int(pos - t / 2), int(a), int(max(1, t)), int(b - a)))
    return out


def _close_table_sides(h_lines: list, v_lines: list, clean_v: np.ndarray, mm: float) -> None:
    """Add a missing (faint or broken) left/right border to a table: when at least three
    stacked rules start AND end at the same x, they are joined by vertical lines there."""
    rows = sorted((l for l in h_lines if l[2] >= 30 * mm), key=lambda l: l[1])
    used: set[int] = set()
    for i, base in enumerate(rows):
        if i in used:
            continue
        group = [i]
        for j in range(i + 1, len(rows)):
            l = rows[j]
            if abs(l[0] - base[0]) <= 2 * mm and abs(l[0] + l[2] - base[0] - base[2]) <= 2 * mm:
                if l[1] - rows[group[-1]][1] > 25 * mm:
                    break
                group.append(j)
        if len(group) < 3:
            continue
        used.update(group)
        y0, y1 = int(rows[group[0]][1]), int(rows[group[-1]][1] + rows[group[-1]][3])
        x_lo, x_hi = rows[group[0]][0], rows[group[0]][0] + rows[group[0]][2]
        # Only a real table: an inner column divider runs through all of these rows.
        if not any(x_lo + 3 * mm < vx < x_hi - 3 * mm and vy <= y0 + 2 * mm and vy + vh >= y1 - 2 * mm
                   for vx, vy, vw, vh in v_lines):
            continue
        for side in (0, 1):
            xs = [rows[k][0] + (rows[k][2] - 1 if side else 0) for k in group]
            xv = int(round(float(np.median(xs))))
            if any(abs(vx + vw / 2 - xv) < 1.5 * mm and vy <= y0 + 2 * mm and vy + vh >= y1 - 2 * mm
                   for vx, vy, vw, vh in v_lines):
                continue  # border already there
            cv2.line(clean_v, (xv, y0), (xv, y1), 255, 2)
            v_lines.append((xv - 1, y0, 2, y1 - y0))


def image_for_ocr(img: np.ndarray, rules: Rules) -> np.ndarray:
    """Copy of the page with all ruled lines painted over in paper colour.
    Table grids otherwise get recognised as the letters I, l or 1."""
    out = img.copy()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    paper = np.median(img[gray > np.percentile(gray, 60)], axis=0) if gray.size else np.array([255, 255, 255])
    m = cv2.dilate(rules.rule_mask, np.ones((3, 3), np.uint8)) > 0
    out[m] = paper.astype(np.uint8)
    return out


def detect_fields(rules: Rules, text_lines: list[TextLine], px_per_mm: float) -> list[Candidate]:
    mm = px_per_mm
    H, W = rules.ink.shape[:2]
    text_ink = rules.text_ink
    cands: list[Candidate] = []

    cells = _find_cells(rules.clean_h, rules.clean_v, mm, W, H)
    cands.extend(_analyze_cells(text_ink, cells, text_lines, mm))
    cands.extend(Candidate(b.x, b.y, b.w, b.h, b.kind, b.source, b.valign) for b in rules.checkboxes)
    for (x, y, w, h) in rules.h_lines:
        if h > max(3, int(1.3 * mm)) or w < 15 * mm:
            continue
        if _is_box_edge(x, y, w, cells, mm) or _has_end_posts(x, y, w, h, rules.v_lines, mm):
            continue
        if y < 10 * mm or y > H - 10 * mm:
            continue  # nobody writes in the outer 1 cm (frames, scan edges)
        if w >= 0.85 * W or (w >= 0.6 * W and (y < 0.06 * H or y > 0.94 * H)):
            continue  # page-wide rule or rule in the outer margin: frame / separator
        cands.extend(_fields_above_line(text_ink, x, y, w, mm, W))
    cands.extend(_colon_fields(text_ink, text_lines, cands, mm, W, H))
    cands = _dedupe(cands)
    _assign_labels(cands, text_lines, mm)
    cands.sort(key=lambda c: (round(c.y / (3 * mm)), c.x))
    return cands


def analyze_layout(img: np.ndarray, px_per_mm: float, text_lines: list[TextLine]) -> LayoutResult:
    rules = find_rules(img, px_per_mm)
    cands = detect_fields(rules, text_lines, px_per_mm)
    return LayoutResult(candidates=cands, h_lines=rules.h_lines, v_lines=rules.v_lines,
                        ink=rules.ink, text_ink=rules.text_ink)


# ---------------------------------------------------------------- helpers
def _find_cells(h: np.ndarray, v: np.ndarray, mm: float, W: int, H: int) -> list[tuple[int, int, int, int]]:
    if not v.any():
        return []
    grid = cv2.dilate(h | v, cv2.getStructuringElement(cv2.MORPH_RECT, (max(3, int(0.6 * mm)),) * 2))
    inv = cv2.bitwise_not(grid)
    n, _, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    out = []
    page_area = W * H
    for i in range(1, n):
        x, y, w, hh, a = (int(t) for t in stats[i, :5])
        if x <= 1 or y <= 1 or x + w >= W - 1 or y + hh >= H - 1:
            continue  # touches the page border -> outside of every box
        if w < 6 * mm or hh < 3.5 * mm:
            continue
        if w * hh > 0.30 * page_area:
            continue
        if a / float(w * hh) < 0.88:
            continue  # not rectangular
        out.append((x, y, w, hh))
    return out


def _cell_text(cell: tuple[int, int, int, int], lines: list[TextLine]) -> str:
    x, y, w, h = cell
    parts = [t for t in lines if x <= t.x + t.w / 2 <= x + w and y <= t.y + t.h / 2 <= y + h]
    parts.sort(key=lambda t: (t.y, t.x))
    return clean_label(" ".join(t.text for t in parts))


def _analyze_cells(text_ink: np.ndarray, cells: list[tuple[int, int, int, int]], lines: list[TextLine],
                   mm: float) -> list[Candidate]:
    info = []
    for (x, y, w, h) in cells:
        inset = int(0.6 * mm)
        ix0, iy0, ix1, iy1 = x + inset, y + inset, x + w - inset, y + h - inset
        roi = text_ink[iy0:iy1, ix0:ix1] if ix1 - ix0 > 4 and iy1 - iy0 > 4 else None
        empty = roi is None or int(np.count_nonzero(roi)) <= max(30, int(0.3 * mm * mm))
        info.append({"cell": (x, y, w, h), "roi": roi, "inner": (ix0, iy0, ix1, iy1), "empty": empty,
                     "text": "" if empty else _cell_text((x, y, w, h), lines)})

    tol = 2.5 * mm

    def neighbour(i: int, direction: str) -> dict | None:
        x, y, w, h = info[i]["cell"]
        for j, o in enumerate(info):
            if j == i:
                continue
            ox, oy, ow, oh = o["cell"]
            if direction == "right" and abs(ox - (x + w)) < tol and min(y + h, oy + oh) - max(y, oy) > 0.7 * min(h, oh):
                return o
            if direction == "left" and abs(x - (ox + ow)) < tol and min(y + h, oy + oh) - max(y, oy) > 0.7 * min(h, oh):
                return o
            if direction == "below" and abs(oy - (y + h)) < tol and min(x + w, ox + ow) - max(x, ox) > 0.7 * min(w, ow):
                return o
        return None

    def column_header(i: int) -> str:
        x, y, w, h = info[i]["cell"]
        best = None
        for o in info:
            ox, oy, ow, oh = o["cell"]
            if oy < y and abs(ox - x) < tol and abs(ow - w) < tol and not o["empty"] and o["text"]:
                if best is None or oy < best["cell"][1]:
                    best = o
        return best["text"] if best else ""

    def row_label(i: int) -> str:
        x, y, w, h = info[i]["cell"]
        best = None
        for o in info:
            ox, oy, ow, oh = o["cell"]
            if ox < x and abs(oy - y) < tol and abs(oh - h) < tol and not o["empty"] and o["text"]:
                if best is None or ox < best["cell"][0]:
                    best = o
        return best["text"] if best else ""

    out: list[Candidate] = []
    for i, c in enumerate(info):
        x, y, w, h = c["cell"]
        multiline = h > 16 * mm
        if c["empty"]:
            right, below = neighbour(i, "right"), neighbour(i, "below")
            if right and below and not right["empty"] and not below["empty"] and not neighbour(i, "left"):
                continue  # empty top-left corner of a table
            cand = Candidate(x, y, w, h, "multiline" if multiline else "text", "box",
                             valign="top" if multiline else "middle")
            rl, ch = row_label(i), column_header(i)
            if rl and ch and rl != ch:
                cand.name = f"{rl} ({ch})"
            elif rl and neighbour(i, "left"):
                cand.name = rl
            out.append(cand)
            continue
        # Cell with printed text: is there room to write next to / below it?
        right_n = neighbour(i, "right")
        if right_n is not None and right_n["empty"]:
            continue  # label column of a table: the entry goes into the next cell
        roi = c["roi"]
        ix0, iy0, ix1, iy1 = c["inner"]
        cols = np.where(roi.any(axis=0))[0]
        rows = np.where(roi.any(axis=1))[0]
        inner_h, inner_w = iy1 - iy0, ix1 - ix0
        below_free = inner_h - (rows.max() + 1)
        right_free = inner_w - (cols.max() + 1)
        label_on_top = rows.max() < 0.5 * inner_h
        left_aligned = cols.min() < 0.25 * inner_w
        can_below = below_free >= max(6 * mm, 0.4 * h)
        can_right = (left_aligned and right_free >= max(15 * mm, 0.35 * w)
                     and (rows.max() - rows.min()) < 0.8 * h + 1)
        cand = None
        if label_on_top and can_below:
            fy = iy0 + rows.max() + 1 + int(0.8 * mm)
            fh = y + h - fy
            ml = fh > 16 * mm
            cand = Candidate(x, fy, w, fh, "multiline" if ml else "text", "cell", valign="top" if ml else "middle")
        elif can_right:
            fx = ix0 + cols.max() + 1 + int(1.5 * mm)
            cand = Candidate(fx, y, x + w - fx, h, "multiline" if multiline else "text", "cell",
                             valign="top" if multiline else "middle")
        if cand is not None:
            cand.name = c["text"]
            out.append(cand)
    return out


def _find_checkboxes(ink: np.ndarray, text_ink: np.ndarray, mm: float) -> list[Candidate]:
    cnts, hier = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    if hier is None:
        return out
    for i, c in enumerate(cnts):
        if hier[0][i][3] != -1:
            continue  # only outer contours
        x, y, w, h = cv2.boundingRect(c)
        if not (2.5 * mm <= w <= 9 * mm and 2.5 * mm <= h <= 9 * mm):
            continue
        if not (0.75 <= w / float(h) <= 1.33):
            continue
        if cv2.contourArea(c) < 0.88 * w * h:
            continue  # round shapes such as the letter O
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.04 * peri, True)
        if len(approx) != 4:
            continue
        child = hier[0][i][2]
        if child == -1:
            continue
        hole = cv2.contourArea(cnts[child])
        if hole < 0.45 * w * h:
            continue
        hx, hy, hw, hh = cv2.boundingRect(cnts[child])
        if hole < 0.85 * hw * hh:
            continue  # inner contour must be square too
        inner = ink[y + int(w * 0.2):y + h - int(h * 0.2), x + int(w * 0.2):x + w - int(w * 0.2)]
        if inner.size and np.count_nonzero(inner) > 0.05 * inner.size:
            continue  # already ticked / contains a letter
        out.append(Candidate(x, y, w, h, "checkbox", "checkbox", valign="middle"))
    return out


def _is_box_edge(x: int, y: int, w: int, boxes: list[tuple[int, int, int, int]], mm: float) -> bool:
    tol = 1.8 * mm
    covered = 0
    for bx, by, bw, bh in boxes:
        if abs(by - y) <= tol or abs(by + bh - y) <= tol:
            ov = min(x + w, bx + bw) - max(x, bx)
            if ov > 0:
                covered += ov
    return covered >= 0.6 * w


def _has_end_posts(x: int, y: int, w: int, h: int, v_lines: list[tuple[int, int, int, int]], mm: float) -> bool:
    """A rule with vertical rules at both ends is the edge of a box or page frame."""
    tol = 2.0 * mm

    def post_at(px: float) -> bool:
        for vx, vy, vw, vh in v_lines:
            if abs(vx + vw / 2 - px) <= tol and vy - tol <= y + h / 2 <= vy + vh + tol:
                return True
        return False

    return post_at(x) and post_at(x + w)


def _fields_above_line(text_ink: np.ndarray, x: int, y: int, w: int, mm: float, W: int) -> list[Candidate]:
    look = int(5.5 * mm)
    y0 = max(0, y - look)
    band = text_ink[y0:max(y0 + 1, y - int(0.25 * mm)), x:x + w]
    if band.size == 0:
        return []
    colhas = band.any(axis=0)
    # Close tiny gaps inside words so letters count as one block.
    k = max(1, int(1.5 * mm))
    colhas = np.convolve(colhas.astype(np.int32), np.ones(k, dtype=np.int32), mode="same") > 0
    ink_frac = colhas.mean()
    if ink_frac > 0.75:
        return []  # this rule underlines printed text
    out = []
    min_len = 12 * mm
    start = None
    for i in range(len(colhas) + 1):
        empty = i < len(colhas) and not colhas[i]
        if empty and start is None:
            start = i
        elif not empty and start is not None:
            if i - start >= min_len:
                sx = x + start + (int(0.8 * mm) if start > 0 else 0)
                ex = x + i - (int(0.8 * mm) if i < len(colhas) else 0)
                h = _free_height_above(text_ink, sx, ex, y, mm)
                out.append(Candidate(sx, y - h, ex - sx, h, "text", "line", valign="baseline"))
            start = None
    return out


def _free_height_above(text_ink: np.ndarray, x0: int, x1: int, y: int, mm: float) -> int:
    max_h = int(9 * mm)
    top = max(0, y - max_h)
    region = text_ink[top:y, x0:x1]
    rows = np.where(region.any(axis=1))[0]
    if len(rows) == 0:
        h = max_h
    else:
        h = (y - top) - (rows.max() + 1) - int(0.4 * mm)
    return int(max(4 * mm, min(max_h, h)))


_COLON_RE = re.compile(r"[:：]\s*$")


def _colon_fields(text_ink: np.ndarray, lines: list[TextLine], existing: list[Candidate], mm: float,
                  W: int, H: int) -> list[Candidate]:
    out = []
    for t in lines:
        if not _COLON_RE.search(t.text):
            continue
        sx = int(t.x + t.w + 2 * mm)
        cy0, cy1 = int(t.y), int(t.y + t.h)
        if sx >= W - 20 * mm:
            continue
        # Skip if another field already starts right of this label or right below it.
        if any(abs((c.y + c.h) - cy1) < 4 * mm and sx - 3 * mm <= c.x <= sx + 30 * mm for c in existing):
            continue
        if any(-1 * mm <= c.y - cy1 <= 7 * mm and c.x <= t.x + t.w and c.x + c.w >= t.x for c in existing):
            continue
        band = text_ink[max(0, cy0 - int(mm)):min(H, cy1 + int(mm)), sx:W - int(10 * mm)]
        cols = np.where(band.any(axis=0))[0]
        free = (cols.min() if len(cols) else band.shape[1]) - int(2 * mm)
        if free < 30 * mm:
            continue
        fh = max(5 * mm, t.h * 1.4)
        base = cy1 + 0.15 * t.h
        out.append(Candidate(sx, base - fh, min(free, 120 * mm), fh, "text", "colon", valign="baseline", score=0.6))
    return out


def _overlap(a: Candidate, b: Candidate) -> float:
    ix = max(0.0, min(a.x + a.w, b.x + b.w) - max(a.x, b.x))
    iy = max(0.0, min(a.y + a.h, b.y + b.h) - max(a.y, b.y))
    inter = ix * iy
    small = min(a.w * a.h, b.w * b.h)
    return inter / small if small > 0 else 0.0


def _dedupe(cands: list[Candidate]) -> list[Candidate]:
    prio = {"pdf-form": 0, "box": 1, "cell": 2, "checkbox": 1, "line": 3, "colon": 5}
    cands = sorted(cands, key=lambda c: (prio.get(c.source, 9), -c.w * c.h))
    kept: list[Candidate] = []
    for c in cands:
        if all(_overlap(c, k) < 0.4 for k in kept):
            kept.append(c)
    return kept


def clean_label(text: str) -> str:
    t = re.sub(r"[._…\-–—]{2,}", " ", text)
    t = re.sub(r"^[^\w(]+", "", t)           # OCR noise such as "= " or "| " in front
    t = re.sub(r"\s+", " ", t).strip(" :：.,;_-–—=|*'\"”“")
    if t.count("(") > t.count(")"):
        t += ")"
    return t[:60]


def _label_options(c: Candidate, lines: list[TextLine], mm: float) -> list[tuple[float, int]]:
    """(distance, line index) pairs for every plausible label of a field."""
    opts = []
    for i, t in enumerate(lines):
        label = clean_label(t.text)
        if not label or not re.search(r"[A-Za-zÀ-ÿ]", label):
            continue
        tcy = t.y + t.h / 2
        if c.kind == "checkbox":
            # Checkbox captions are usually right of the box.
            if abs(tcy - (c.y + c.h / 2)) < max(c.h, 3 * mm):
                d = t.x - (c.x + c.w)
                if t.x + t.w > c.x + c.w + 3 * mm and d <= 8 * mm and t.x >= c.x - 1 * mm:
                    opts.append((max(d, 0.0), i))
                    continue
                d = c.x - (t.x + t.w)
                if 0 <= d <= 8 * mm:
                    opts.append((d + 10 * mm, i))
            continue
        # Same row, left of the field.
        if t.x < c.x + 2 * mm and abs(tcy - (c.y + c.h * 0.6)) < max(c.h * 0.6, 4 * mm):
            d = max(0.0, c.x - (t.x + t.w))
            if d < 90 * mm:
                opts.append((d, i))
                continue
        # Caption directly above or below.
        hov = min(c.x + c.w, t.x + t.w) - max(c.x, t.x)
        if hov <= 0:
            continue
        for d in (c.y - (t.y + t.h), t.y - (c.y + c.h)):
            if -1 * mm <= d <= 7 * mm:
                opts.append((max(d, 0.0) + 10 * mm, i))
    return opts


def _assign_labels(cands: list[Candidate], lines: list[TextLine], mm: float) -> None:
    cands.sort(key=lambda c: (round(c.y / (3 * mm)), c.x))
    options = [[] if c.name else _label_options(c, lines, mm) for c in cands]
    pairs = sorted((d, ci, li) for ci, opts in enumerate(options) for d, li in opts)
    taken_lines: set[int] = set()
    for d, ci, li in pairs:
        if cands[ci].label_ref is None and li not in taken_lines:
            cands[ci].label_ref = li
            taken_lines.add(li)
    for ci, c in enumerate(cands):  # fields without own label share the nearest one
        if c.label_ref is None and options[ci]:
            c.label_ref = min(options[ci])[1]
    used: dict[str, int] = {}
    for c in cands:
        if c.name:
            name = c.name  # already named from the table structure
        elif c.label_ref is not None:
            name = clean_label(lines[c.label_ref].text)
        else:
            name = "Checkbox" if c.kind == "checkbox" else "Field"
        n = used.get(name, 0) + 1
        used[name] = n
        c.name = name if n == 1 else f"{name} {n}"
