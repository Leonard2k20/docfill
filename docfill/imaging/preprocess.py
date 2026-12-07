"""Geometry clean-up: perspective correction, deskew, page size detection,
normalisation to the working DPI and optional lighting correction."""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .. import config


@dataclass
class PreparedPage:
    image: np.ndarray        # BGR at config.WORK_DPI, exactly page-sized
    width_mm: float
    height_mm: float
    size_name: str           # "A4", "Letter", "Custom", ...
    size_confident: bool
    perspective_corrected: bool
    deskew_angle: float
    notes: list[str]


# ----------------------------------------------------------------- utilities
def _order_quad(pts: np.ndarray) -> np.ndarray:
    pts = pts.reshape(4, 2).astype(np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    tl, br = pts[np.argmin(s)], pts[np.argmax(s)]
    tr, bl = pts[np.argmin(d)], pts[np.argmax(d)]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def _paper_color(img: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    thr = np.percentile(gray, 60)
    mask = gray >= thr
    if mask.sum() < 100:
        return np.array([255, 255, 255], dtype=np.float32)
    return np.median(img[mask], axis=0).astype(np.float32)


# ------------------------------------------------------- document boundary
def find_document_quad(img: np.ndarray) -> np.ndarray | None:
    """Find the four corners of a sheet of paper in a photo.

    Returns corners (tl, tr, br, bl) in full-resolution pixels, or None when the
    page already fills the image (flatbed scan, digital file)."""
    h, w = img.shape[:2]
    scale = 1200.0 / max(h, w)
    small = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else img.copy()
    if scale >= 1:
        scale = 1.0
    sh, sw = small.shape[:2]
    area = sh * sw
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)

    candidates: list[np.ndarray] = []

    # A) edges
    edges = cv2.Canny(gray, 40, 130)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8), iterations=2)
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    # B) bright paper on darker background
    _, th = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    th = cv2.morphologyEx(th, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    cnts2, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    for c in sorted(list(cnts) + list(cnts2), key=cv2.contourArea, reverse=True)[:8]:
        a = cv2.contourArea(c)
        if a < 0.2 * area:
            continue
        hull = cv2.convexHull(c)
        peri = cv2.arcLength(hull, True)
        quad = None
        for eps in (0.01, 0.02, 0.03, 0.05, 0.08):
            approx = cv2.approxPolyDP(hull, eps * peri, True)
            if len(approx) == 4:
                quad = approx
                break
        if quad is None:
            continue
        if not cv2.isContourConvex(quad):
            continue
        candidates.append(quad.reshape(4, 2).astype(np.float32))

    hq = _hough_quad(gray)
    if hq is not None:
        candidates.append(hq)
    if not candidates:
        return None
    # The paper edge is where bright paper meets a darker background on every side:
    # pick the candidate whose outline has the strongest inside/outside contrast.
    scored = []
    for q in candidates:
        q = _order_quad(q)
        a = cv2.contourArea(q)
        if a < 0.2 * area:
            continue
        scored.append((_edge_contrast(gray, q) + 5.0 * a / area, q))
    if not scored:
        return None
    quad = max(scored, key=lambda t: t[0])[1]
    quad = _refine_quad(gray, quad)

    # Page already fills the frame -> nothing to correct.
    corners = np.array([[0, 0], [sw - 1, 0], [sw - 1, sh - 1], [0, sh - 1]], dtype=np.float32)
    max_dev = np.max(np.linalg.norm(quad - corners, axis=1))
    if max_dev < 0.03 * max(sw, sh):
        return None
    # Background must be visibly different from the page, otherwise it is a crop artefact.
    if cv2.contourArea(quad) > 0.985 * area:
        return None
    return quad / scale


def _side_samples(q: np.ndarray, n: int = 40):
    c = q.mean(axis=0)
    for i in range(4):
        a, b = q[i], q[(i + 1) % 4]
        for t in np.linspace(0.1, 0.9, n):
            pt = a + (b - a) * t
            nrm = c - pt
            nrm = nrm / (np.linalg.norm(nrm) + 1e-6)
            yield i, pt, nrm


def _edge_contrast(gray: np.ndarray, q: np.ndarray, off: float = 7.0) -> float:
    """Average of (inside – outside) brightness along the outline; the weakest side counts double."""
    h, w = gray.shape
    per_side = [[] for _ in range(4)]
    for i, pt, nrm in _side_samples(q):
        pin, pout = pt + nrm * off, pt - nrm * off
        if not (0 <= pout[0] < w and 0 <= pout[1] < h and 0 <= pin[0] < w and 0 <= pin[1] < h):
            per_side[i].append(0.0)  # outline at the image border: no evidence
            continue
        d = float(gray[int(pin[1]), int(pin[0])]) - float(gray[int(pout[1]), int(pout[0])])
        per_side[i].append(min(max(d, -60.0), 60.0))
    means = [float(np.median(v)) if v else 0.0 for v in per_side]
    return (sum(means) + min(means)) / 5.0


def _hough_quad(gray: np.ndarray) -> np.ndarray | None:
    """Paper outline from the outermost straight edges with bright paper on the inner side."""
    h, w = gray.shape
    edges = cv2.Canny(gray, 40, 130)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 360, 80, minLineLength=int(0.12 * min(h, w)), maxLineGap=15)
    if lines is None:
        return None
    best: dict[str, tuple[float, tuple]] = {}
    for x0, y0, x1, y1 in lines.reshape(-1, 4).astype(float):
        dx, dy = x1 - x0, y1 - y0
        length = np.hypot(dx, dy)
        horiz = abs(dy) < abs(dx) * 0.6
        if not horiz and abs(dx) > abs(dy) * 0.6:
            continue  # diagonal
        nx, ny = -dy / length, dx / length  # unit normal
        vals = []
        for t in np.linspace(0.1, 0.9, 15):
            px, py = x0 + dx * t, y0 + dy * t
            a = (int(py + ny * 7), int(px + nx * 7))
            b = (int(py - ny * 7), int(px - nx * 7))
            if not (0 <= a[0] < h and 0 <= a[1] < w and 0 <= b[0] < h and 0 <= b[1] < w):
                continue
            vals.append(float(gray[a]) - float(gray[b]))
        if len(vals) < 8:
            continue
        d = float(np.median(vals))  # brightness on the +normal side minus the –normal side
        if abs(d) < 25:
            continue  # table rules and text: same brightness on both sides
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        if horiz:
            bright_below = (ny > 0) == (d > 0)
            key, pos = ("top", my) if bright_below else ("bottom", -my)
        else:
            bright_right = (nx > 0) == (d > 0)
            key, pos = ("left", mx) if bright_right else ("right", -mx)
        cand = (pos - length * 0.05, (x0, y0, x1, y1))
        if key not in best or cand[0] < best[key][0]:
            best[key] = cand
    if len(best) < 4:
        return None

    def inter(l1, l2):
        x1, y1, x2, y2 = l1
        x3, y3, x4, y4 = l2
        den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(den) < 1e-6:
            return None
        px = ((x1 * y2 - y1 * x2) * (x3 - x4) - (x1 - x2) * (x3 * y4 - y3 * x4)) / den
        py = ((x1 * y2 - y1 * x2) * (y3 - y4) - (y1 - y2) * (x3 * y4 - y3 * x4)) / den
        return [px, py]

    T, B, L, R = (best[k][1] for k in ("top", "bottom", "left", "right"))
    pts = [inter(T, L), inter(T, R), inter(B, R), inter(B, L)]
    if any(p is None for p in pts):
        return None
    q = np.array(pts, dtype=np.float32)
    if not cv2.isContourConvex(q.reshape(-1, 1, 2)):
        return None
    if (q[:, 0] < -0.05 * w).any() or (q[:, 0] > 1.05 * w).any() or (q[:, 1] < -0.05 * h).any() or (q[:, 1] > 1.05 * h).any():
        return None
    return q


def _refine_quad(gray: np.ndarray, quad: np.ndarray) -> np.ndarray:
    """Snap each side of a rough quad onto the real paper edge (sub-pixel line fit).
    The rough quad comes from dilated edges and sits a few pixels outside the paper."""
    edges = cv2.Canny(gray, 30, 110)
    lines = []
    for i in range(4):
        a, b = quad[i], quad[(i + 1) % 4]
        mask = np.zeros_like(edges)
        a2 = a + (b - a) * 0.08
        b2 = a + (b - a) * 0.92
        cv2.line(mask, tuple(int(v) for v in a2), tuple(int(v) for v in b2), 255, 17)
        ys, xs = np.nonzero(cv2.bitwise_and(edges, mask))
        if len(xs) < 30:
            lines.append(None)
            continue
        pts = np.column_stack([xs, ys]).astype(np.float32)
        vx, vy, x0, y0 = cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        lines.append((float(vx), float(vy), float(x0), float(y0)))
    if any(ln is None for ln in lines):
        return quad
    out = []
    for i in range(4):
        l1, l2 = lines[(i - 1) % 4], lines[i]  # corner i lies on side i-1 and side i
        a = np.array([[l1[0], -l2[0]], [l1[1], -l2[1]]])
        if abs(np.linalg.det(a)) < 1e-6:
            return quad
        t = np.linalg.solve(a, np.array([l2[2] - l1[2], l2[3] - l1[3]]))
        out.append([l1[2] + t[0] * l1[0], l1[3] + t[0] * l1[1]])
    refined = np.array(out, dtype=np.float32)
    if np.max(np.linalg.norm(refined - quad, axis=1)) > 0.03 * max(gray.shape):
        return quad  # refinement jumped somewhere else – keep the rough result
    return refined


def _clean_edges(img: np.ndarray, max_frac: float = 0.025) -> np.ndarray:
    """Paint over thin strips of desk/background left at the page border after a photo
    was straightened (what a scanner lid would show: plain paper)."""
    out = img.copy()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    paper_level = float(np.percentile(gray, 70))
    color = _paper_color(img)
    lim_x, lim_y = max(2, int(w * max_frac)), max(2, int(h * max_frac))
    # columns / rows counted from each border inwards while they are clearly darker than paper
    dark = gray < 0.7 * paper_level

    def run(fractions: np.ndarray) -> int:
        # wedge-shaped slivers: a column/row counts while ≥ 4 % of it is background
        n = 0
        for f in fractions:
            if f >= 0.04:
                n += 1
            else:
                break
        return n
    left = run(dark[:, :lim_x].mean(axis=0))
    right = run(dark[:, ::-1][:, :lim_x].mean(axis=0))
    top = run(dark[:lim_y, :].mean(axis=1))
    bottom = run(dark[::-1][:lim_y, :].mean(axis=1))
    pad = 2
    if left:
        out[:, :left + pad] = color
    if right:
        out[:, w - right - pad:] = color
    if top:
        out[:top + pad, :] = color
    if bottom:
        out[h - bottom - pad:, :] = color
    return out


def quad_size_px(quad: np.ndarray) -> tuple[float, float]:
    tl, tr, br, bl = quad
    # Average of opposite sides: the near side looks longer, the far side shorter.
    w = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    h = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    return float(w), float(h)


def true_aspect(quad: np.ndarray, img_w: int, img_h: int) -> float | None:
    """Real width/height ratio of a rectangle seen in perspective (Zhang & He, 2007).

    Assumes square pixels and the principal point at the image centre, which
    holds for phone cameras. Returns None when the view is (almost) frontal and
    the plain side ratio is already accurate."""
    u0, v0 = img_w / 2.0, img_h / 2.0
    tl, tr, br, bl = quad.astype(np.float64)
    m1 = np.array([tl[0] - u0, tl[1] - v0, 1.0])
    m2 = np.array([tr[0] - u0, tr[1] - v0, 1.0])
    m3 = np.array([bl[0] - u0, bl[1] - v0, 1.0])
    m4 = np.array([br[0] - u0, br[1] - v0, 1.0])
    try:
        k2 = np.dot(np.cross(m1, m4), m3) / np.dot(np.cross(m2, m4), m3)
        k3 = np.dot(np.cross(m1, m4), m2) / np.dot(np.cross(m3, m4), m2)
    except ZeroDivisionError:
        return None
    n2 = k2 * m2 - m1
    n3 = k3 * m3 - m1
    if abs(n2[2] * n3[2]) < 1e-9:
        return None
    f2 = -(n2[0] * n3[0] + n2[1] * n3[1]) / (n2[2] * n3[2])
    if not np.isfinite(f2) or f2 <= 0:
        return None
    f = math.sqrt(f2)
    if not (0.3 * max(img_w, img_h) <= f <= 6 * max(img_w, img_h)):
        return None  # implausible focal length -> unreliable
    wv = math.sqrt((n2[0] ** 2 + n2[1] ** 2) / f2 + n2[2] ** 2)
    hv = math.sqrt((n3[0] ** 2 + n3[1] ** 2) / f2 + n3[2] ** 2)
    return wv / hv if hv > 0 else None


# ---------------------------------------------------------------- page size
def infer_page_size(px_w: float, px_h: float, dpi: float | None, tolerance: float) -> tuple[float, float, str, bool]:
    landscape = px_w > px_h
    aspect = max(px_w, px_h) / min(px_w, px_h)

    def orient(sz: tuple[float, float]) -> tuple[float, float]:
        return (sz[1], sz[0]) if landscape else sz

    if dpi and dpi > 0:
        w_mm = px_w / dpi * config.MM_PER_INCH
        h_mm = px_h / dpi * config.MM_PER_INCH
        for name, sz in config.PAPER_SIZES.items():
            sw, sh = orient(sz)
            if abs(w_mm - sw) / sw < 0.03 and abs(h_mm - sh) / sh < 0.03:
                return sw, sh, name, True
        return round(w_mm, 2), round(h_mm, 2), "Custom", True

    errs = []
    for name, sz in config.PAPER_SIZES.items():
        r = max(sz) / min(sz)
        errs.append((abs(aspect - r) / r, name, sz))
    best_err = min(e[0] for e in errs)
    if best_err <= tolerance:
        # A3/A4/A5/A6 share one aspect ratio: treat sizes within 1.2 % as equivalent
        # and prefer the most common formats.
        pref = {"A4": 0, "Letter": 1, "A5": 2, "Legal": 3}
        close = [e for e in errs if e[0] <= best_err + 0.012]
        err, name, sz = min(close, key=lambda e: (pref.get(e[1], 9), e[0]))
        sw, sh = orient(sz)
        return sw, sh, name, name not in ("A3", "A4", "A5", "A6") and err < 0.02
    # Unknown format: assume the narrow side is A4 width.
    short = 210.0
    long_ = short * aspect
    w_mm, h_mm = (long_, short) if landscape else (short, long_)
    return round(w_mm, 2), round(h_mm, 2), "Custom", False


# ------------------------------------------------------- scanner glass
def _anchor(gray: np.ndarray, keep: int, axis: int) -> int:
    """Where the paper lies along one axis of a scan that is larger than the paper:
    0 = at the start (left/top, the usual corner with the arrow), else at the end."""
    total = gray.shape[1] if axis == 1 else gray.shape[0]
    extra = total - keep
    if extra <= 3:
        return 0
    prof = np.median(gray, axis=0 if axis == 1 else 1).astype(np.float32)
    paper = float(np.percentile(prof, 70))
    dark = (gray < 0.55 * paper)
    ink = dark.mean(axis=0 if axis == 1 else 1)

    def evidence(start: int) -> float:
        end = start + keep
        lid = slice(end, total) if start == 0 else slice(0, start)
        margin = slice(max(0, end - extra), end) if start == 0 else slice(start, min(total, start + extra))
        boundary = end if start == 0 else start
        b0, b1 = max(0, boundary - 4), min(total, boundary + 4)
        shadow = max(0.0, paper - float(prof[b0:b1].min()))                 # thin shadow at the paper edge
        content = float(ink[margin].mean()) * 400 - float(ink[lid].mean()) * 400  # print only on paper
        tone = abs(float(prof[lid].mean()) - float(prof[margin].mean()))     # lid vs paper brightness
        return shadow + content + 0.5 * tone
    return 0 if evidence(0) >= evidence(extra) else extra


def crop_scanner_bed(img: np.ndarray, dpi: float) -> tuple[np.ndarray, str] | None:
    """Scanner apps often scan the whole glass (e.g. 216 × 297 mm) while the paper is A4.
    Stretching that to A4 would shift every position by millimetres, so cut out the paper
    at its real size instead. Returns None when the scan already has a standard size."""
    h, w = img.shape[:2]
    w_mm, h_mm = w / dpi * config.MM_PER_INCH, h / dpi * config.MM_PER_INCH
    best = None
    for name, (pw, ph) in config.PAPER_SIZES.items():
        for sw, sh, suffix in ((pw, ph, ""), (ph, pw, " landscape")):
            if abs(w_mm - sw) <= 1.2 and abs(h_mm - sh) <= 1.2:
                return None  # already the paper size
            ex_w, ex_h = w_mm - sw, h_mm - sh
            if -1.0 <= ex_w <= max(4.0, sw * 0.12) and -1.0 <= ex_h <= max(4.0, sh * 0.12) and max(ex_w, ex_h) > 1.5:
                excess = max(ex_w, 0) * sh + max(ex_h, 0) * sw
                if best is None or excess < best[0]:
                    best = (excess, name + suffix, sw, sh)
    if best is None:
        return None
    _, name, sw, sh = best
    cw = min(w, int(round(sw / config.MM_PER_INCH * dpi)))
    ch = min(h, int(round(sh / config.MM_PER_INCH * dpi)))
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    x0 = _anchor(gray, cw, axis=1)
    y0 = _anchor(gray, ch, axis=0)
    return img[y0:y0 + ch, x0:x0 + cw].copy(), name


# ------------------------------------------------------------------ deskew
def estimate_skew(img: np.ndarray) -> float:
    """Skew angle in degrees (positive = rotate counter-clockwise to fix)."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    scale = 1000.0 / max(gray.shape)
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    bw = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    h, w = bw.shape
    center = (w / 2, h / 2)

    def score(angle: float) -> float:
        m = cv2.getRotationMatrix2D(center, angle, 1.0)
        rot = cv2.warpAffine(bw, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        prof = rot.sum(axis=1, dtype=np.float64)
        return float(np.sum(np.diff(prof) ** 2))

    angles = np.arange(-5.0, 5.01, 0.25)
    scores = [score(a) for a in angles]
    best = float(angles[int(np.argmax(scores))])
    fine = np.arange(best - 0.25, best + 0.251, 0.05)
    fscores = [score(a) for a in fine]
    return float(fine[int(np.argmax(fscores))])


def rotate(img: np.ndarray, angle: float) -> np.ndarray:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    color = tuple(float(c) for c in _paper_color(img))
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=color)


def rotate90(img: np.ndarray, quarter_turns: int) -> np.ndarray:
    q = quarter_turns % 4
    if q == 1:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if q == 2:
        return cv2.rotate(img, cv2.ROTATE_180)
    if q == 3:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


# ---------------------------------------------------------- lighting fix
def flatten_lighting(img: np.ndarray) -> np.ndarray:
    """Remove shadows / uneven light from a photo while keeping the paper colour."""
    paper = _paper_color(img)
    h, w = img.shape[:2]
    k = max(15, int(min(h, w) / 25) | 1)
    small = cv2.resize(img, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
    bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k // 4 | 1, k // 4 | 1)))
    bg = cv2.medianBlur(bg, (k // 4) | 1)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    bg = np.maximum(bg, 1.0)
    out = img.astype(np.float32) / bg * paper[None, None, :]
    return np.clip(out, 0, 255).astype(np.uint8)


# -------------------------------------------------------------- main entry
def prepare_page(image: np.ndarray, dpi: float, known_w_mm: float | None, known_h_mm: float | None,
                 *, auto_perspective: bool = True, deskew: bool = True, clean_background: str = "auto",
                 rotation: int = 0) -> PreparedPage:
    notes: list[str] = []
    img = rotate90(image, rotation // 90) if rotation else image
    if rotation in (90, 270) and known_w_mm and known_h_mm:
        known_w_mm, known_h_mm = known_h_mm, known_w_mm
    corrected = False
    angle = 0.0
    is_photo = False

    if known_w_mm and known_h_mm:
        # Digital PDF or PDF scan: physical size is known.
        if deskew:
            angle = estimate_skew(img)
            if 0.15 <= abs(angle) <= 5:
                img = rotate(img, angle)
                notes.append(f"Straightened by {angle:.2f}°")
            else:
                angle = 0.0
        w_mm, h_mm, size_name, confident = known_w_mm, known_h_mm, _name_for(known_w_mm, known_h_mm), True
    else:
        quad = find_document_quad(img) if auto_perspective else None
        if quad is not None:
            qw, qh = quad_size_px(quad)
            # Crop a hair inside the paper edge, like a scanner does: no background slivers.
            centre = quad.mean(axis=0)
            quad = (centre + (quad - centre) * 0.998).astype(np.float32)
            ratio = true_aspect(quad, img.shape[1], img.shape[0])
            # The camera model is unstable for almost frontal photos; trust it only when it
            # stays close to the plain side ratio (it corrects foreshortening, not more).
            if ratio is not None and 0.3 < ratio < 3.5 and abs(ratio / (qw / qh) - 1) < 0.15:
                qw, qh = qh * ratio, qh
            w_mm, h_mm, size_name, confident = infer_page_size(qw, qh, None, tolerance=0.07)
            out_w = int(round(config.mm_to_px(w_mm, config.WORK_DPI)))
            out_h = int(round(config.mm_to_px(h_mm, config.WORK_DPI)))
            dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype=np.float32)
            m = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
            img = cv2.warpPerspective(img, m, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            corrected = True
            is_photo = True
            img = _clean_edges(img)
            notes.append("Document edges detected and perspective corrected")
        else:
            if deskew:
                angle = estimate_skew(img)
                if 0.15 <= abs(angle) <= 5:
                    img = rotate(img, angle)
                    notes.append(f"Straightened by {angle:.2f}°")
                else:
                    angle = 0.0
            if dpi:
                bed = crop_scanner_bed(img, dpi)
                if bed is not None:
                    img, bed_name = bed
                    notes.append(f"Scan of the whole scanner glass cropped to the paper ({bed_name})")
            h_px, w_px = img.shape[:2]
            w_mm, h_mm, size_name, confident = infer_page_size(w_px, h_px, dpi or None, tolerance=0.035)
            if not dpi:
                is_photo = True  # camera image without scan resolution
    if not confident:
        notes.append(f"Page size assumed as {size_name} ({w_mm:.0f} × {h_mm:.0f} mm) – please check")

    out_w = int(round(config.mm_to_px(w_mm, config.WORK_DPI)))
    out_h = int(round(config.mm_to_px(h_mm, config.WORK_DPI)))
    if (img.shape[1], img.shape[0]) != (out_w, out_h):
        interp = cv2.INTER_AREA if img.shape[1] > out_w else cv2.INTER_CUBIC
        img = cv2.resize(img, (out_w, out_h), interpolation=interp)

    do_clean = clean_background == "on" or (clean_background == "auto" and is_photo)
    if do_clean:
        img = flatten_lighting(img)
        notes.append("Lighting evened out")

    return PreparedPage(image=img, width_mm=float(w_mm), height_mm=float(h_mm), size_name=size_name,
                        size_confident=confident, perspective_corrected=corrected, deskew_angle=angle, notes=notes)


def _name_for(w_mm: float, h_mm: float) -> str:
    for name, (sw, sh) in config.PAPER_SIZES.items():
        if (abs(w_mm - sw) < 1.5 and abs(h_mm - sh) < 1.5) or (abs(w_mm - sh) < 1.5 and abs(h_mm - sw) < 1.5):
            return name
    return "Custom"


def resize_to_page(img: np.ndarray, w_mm: float, h_mm: float) -> np.ndarray:
    out_w = int(round(config.mm_to_px(w_mm, config.WORK_DPI)))
    out_h = int(round(config.mm_to_px(h_mm, config.WORK_DPI)))
    interp = cv2.INTER_AREA if img.shape[1] > out_w else cv2.INTER_CUBIC
    return cv2.resize(img, (out_w, out_h), interpolation=interp)

