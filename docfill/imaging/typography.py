"""Typography analysis: text colour, font size and closest-font matching.

How font matching works
-----------------------
For a printed text line we know its OCR text and the exact pixels. Each
candidate font renders the same text, both images are normalised to the
same height and compared on (1) width ratio, (2) outline shape (symmetric
chamfer distance) and (3) stroke weight. The lowest combined distance wins.
The font size then follows from the measured ink height and the matched
font's real glyph metrics.
"""
from __future__ import annotations

import math
import re

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .. import config
from ..fonts import registry

NORM_H = 40

# Common Windows fonts worth checking during the automatic first pass.
COMMON_SYSTEM = re.compile(
    r"^(times|timesbd|arial|arialbd|calibri|cambria|georgia|garamond|gara|bookos|bkant|book antiqua|"
    r"cour|courbd|pala|palatino|verdana|tahoma|segoeui|century|gothic|constan|candara|corbel|"
    r"trebuc|framd|lucon|seguisb|aptos)",
    re.I,
)

ASC_CHARS = set("bdfhklt0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜÀÉÈ!?/()[]{}|%&$#@")
DESC_CHARS = set("gjpqyQ,;()[]{}|")


def _crop(img: np.ndarray, box: tuple[float, float, float, float], pad: int = 3) -> tuple[np.ndarray, int, int]:
    H, W = img.shape[:2]
    x, y, w, h = box
    x0, y0 = max(0, int(x) - pad), max(0, int(y) - pad)
    x1, y1 = min(W, int(math.ceil(x + w)) + pad), min(H, int(math.ceil(y + h)) + pad)
    return img[y0:y1, x0:x1], x0, y0


def ink_of(crop_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY) if crop_bgr.ndim == 3 else crop_bgr
    if gray.size == 0:
        return np.zeros((1, 1), np.uint8)
    t, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if gray.max() - gray.min() < 40:  # no contrast -> no text
        bw[:] = 0
    return bw


def tight(mask: np.ndarray) -> np.ndarray | None:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def estimate_color(img: np.ndarray, box: tuple[float, float, float, float]) -> str:
    crop, _, _ = _crop(img, box, pad=1)
    if crop.size == 0:
        return "#1a1a1a"
    mask = ink_of(crop) > 0
    if mask.sum() < 5:
        return "#1a1a1a"
    pix = crop[mask].astype(np.float32)
    lum = pix @ np.array([0.114, 0.587, 0.299], dtype=np.float32)
    core = pix[lum <= np.percentile(lum, 40)]  # stroke centres, not anti-aliased edges
    b, g, r = np.median(core, axis=0)
    return f"#{int(r):02x}{int(g):02x}{int(b):02x}"


def estimate_size_generic(text: str, ink_h_px: float, dpi: float) -> float:
    """Font size from ink height when the font is not known yet (typical Latin metrics)."""
    has_asc = any(c in ASC_CHARS for c in text)
    has_desc = any(c in DESC_CHARS for c in text)
    if has_asc and has_desc:
        frac = 0.93
    elif has_asc:
        frac = 0.71
    elif has_desc:
        frac = 0.70
    else:
        frac = 0.48
    em_px = ink_h_px / frac
    return round(em_px / dpi * config.PT_PER_INCH * 2) / 2


def label_style(img: np.ndarray, box: tuple[float, float, float, float], text: str, dpi: float) -> dict:
    crop, _, _ = _crop(img, box, pad=2)
    t = tight(ink_of(crop)) if crop.size else None
    ink_h = t.shape[0] if t is not None else box[3] * 0.7
    return {"size": float(min(72, max(5, estimate_size_generic(text, ink_h, dpi)))),
            "color": estimate_color(img, box)}


def _render_text(font_id: str, text: str, px: int = 64) -> np.ndarray | None:
    try:
        f = registry.pil_font(font_id, px)
    except Exception:
        return None
    l, t, r, b = f.getbbox(text)
    if r - l <= 0 or b - t <= 0:
        return None
    im = Image.new("L", (r - l + 8, b - t + 8), 0)
    ImageDraw.Draw(im).text((4 - l, 4 - t), text, font=f, fill=255)
    arr = np.asarray(im)
    return (arr > 110).astype(np.uint8) * 255


def _norm(mask: np.ndarray, width: int | None = None) -> np.ndarray:
    h, w = mask.shape
    nw = width if width else max(1, int(round(w * NORM_H / h)))
    return (cv2.resize(mask, (nw, NORM_H), interpolation=cv2.INTER_AREA) > 100).astype(np.uint8)


def _chamfer(a: np.ndarray, b: np.ndarray) -> float:
    if a.sum() == 0 or b.sum() == 0:
        return 99.0
    da = cv2.distanceTransform((1 - a).astype(np.uint8), cv2.DIST_L2, 3)
    db = cv2.distanceTransform((1 - b).astype(np.uint8), cv2.DIST_L2, 3)
    return float((db[a > 0].mean() + da[b > 0].mean()) / 2.0)


def _clean_for_match(text: str) -> str:
    t = re.sub(r"[._…]{2,}", "", text)
    return re.sub(r"\s+", " ", t).strip()


def match_font(img: np.ndarray, box: tuple[float, float, float, float], text: str, dpi: float,
               candidates: list[dict] | None = None, top: int = 8) -> dict:
    """Rank fonts by visual similarity to a printed text line."""
    text = _clean_for_match(text)
    crop, _, _ = _crop(img, box, pad=2)
    target = tight(ink_of(crop)) if crop.size else None
    if target is None or len(text) < 2 or target.shape[0] < 6:
        return {"ranking": [], "size": None, "color": estimate_color(img, box) if crop.size else "#1a1a1a"}
    tn = _norm(target)
    t_density = tn.mean()
    t_ratio = target.shape[1] / target.shape[0]
    cands = candidates or registry.candidates_for_matching()
    results = []
    for f in cands:
        r = _render_text(f["id"], text)
        if r is None:
            continue
        r = tight(r)
        if r is None:
            continue
        r_ratio = r.shape[1] / r.shape[0]
        wdiff = abs(math.log(r_ratio / t_ratio))
        if wdiff > 0.6:
            continue
        rn = _norm(r, width=tn.shape[1])
        ch = _chamfer(tn, rn)
        dens = abs(math.log(max(rn.mean(), 1e-3) / max(t_density, 1e-3)))
        # Scans and photos thicken strokes, so weight differences count less and
        # a regular cut is preferred over bold when both fit about equally.
        score = ch + 6.0 * wdiff + 1.0 * dens + (0.15 if f.get("bold") else 0.0)
        results.append((score, f, r.shape[0]))
    results.sort(key=lambda t: t[0])
    # The same font can be installed twice (bundled + system): list it once.
    seen: set[str] = set()
    unique = []
    for item in results:
        key = item[1]["label"].lower()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    ranking = []
    for score, f, ink_h_at64 in unique[:top]:
        # ink height at 64 px font size -> size that gives the measured ink height
        size_px = 64.0 * target.shape[0] / ink_h_at64
        size_pt = size_px / dpi * config.PT_PER_INCH
        ranking.append({"font": f["id"], "label": f["label"], "source": f["source"],
                        "similarity": round(max(0.0, 1.0 - score / 6.0), 3), "size": round(size_pt * 4) / 4})
    return {"ranking": ranking, "size": ranking[0]["size"] if ranking else
            estimate_size_generic(text, target.shape[0], dpi), "color": estimate_color(img, box)}


def quick_candidates() -> list[dict]:
    """Bundled + user fonts + the most common Windows document fonts."""
    out = []
    for f in registry.all():
        if f["source"] in ("bundled", "user"):
            out.append(f)
        elif COMMON_SYSTEM.match(re.sub(r"\.[a-z]+$", "", f["id"].split(":", 1)[1])):
            out.append(f)
    return out


def document_font(img: np.ndarray, lines: list, dpi: float, max_lines: int = 4) -> dict | None:
    """Suggest one font for the whole document from its longest label lines."""
    usable = [ln for ln in lines if len(_clean_for_match(ln.text)) >= 6 and ln.conf >= 0.6]
    usable.sort(key=lambda ln: -len(_clean_for_match(ln.text)))
    # Prefer body-sized text (titles are often decorative).
    usable = [ln for ln in usable if ln.h < config.mm_to_px(9, dpi)][:max_lines] or usable[:max_lines]
    if not usable:
        return None
    cands = quick_candidates()
    totals: dict[str, float] = {}
    labels: dict[str, str] = {}
    sizes: list[float] = []
    for ln in usable:
        res = match_font(img, (ln.x, ln.y, ln.w, ln.h), ln.text, dpi, cands, top=12)
        for rank, r in enumerate(res["ranking"]):
            totals[r["font"]] = totals.get(r["font"], 0.0) + (12 - rank) * r["similarity"]
            labels[r["font"]] = r["label"]
        if res["ranking"]:
            sizes.append(res["ranking"][0]["size"])
    if not totals:
        return None
    best = max(totals, key=totals.get)
    ranking = sorted(totals, key=totals.get, reverse=True)[:6]
    return {"font": best, "label": labels[best], "alternatives": [{"font": f, "label": labels[f]} for f in ranking],
            "size": float(np.median(sizes)) if sizes else None}
