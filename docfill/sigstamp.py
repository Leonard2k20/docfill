"""Signature and stamp: stored once as transparent images, placed per form, drawn on every
print and PDF while "Signature & stamp" is ticked for that form."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from . import config
from .imaging.ingest import load_document

KINDS = ("signature", "stamp")
LABELS = {"signature": "Signature", "stamp": "Stamp"}
MAX_SIDE = 1500


def path(kind: str) -> Path:
    if kind not in KINDS:
        raise ValueError("Unknown image – use signature or stamp.")
    return config.SIGSTAMP_DIR / f"{kind}.png"


def status() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in KINDS:
        p = path(k)
        if p.exists():
            with Image.open(p) as im:
                w, h = im.size
            out[k] = {"present": True, "aspect": round(w / h, 4), "v": int(p.stat().st_mtime)}
        else:
            out[k] = {"present": False}
    return out


def delete(kind: str) -> None:
    p = path(kind)
    if p.exists():
        p.unlink()


def save(kind: str, data: bytes, filename: str = "") -> dict[str, Any]:
    """Cut the ink out of a scan or photo: paper becomes transparent, ink keeps its colour."""
    p = path(kind)
    pages = load_document(data, filename or "image")
    png = extract(pages[0].image)
    config.SIGSTAMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(png)
    tmp.replace(p)
    return status()


def extract(bgr: np.ndarray) -> bytes:
    h, w = bgr.shape[:2]
    if max(h, w) > 4200:
        f = 4200 / max(h, w)
        bgr = cv2.resize(bgr, (round(w * f), round(h * f)), interpolation=cv2.INTER_AREA)
        h, w = bgr.shape[:2]
    img = bgr.astype(np.float32)
    # Paper colour per pixel (also copes with uneven light on photos): close away the ink, then smooth.
    small_f = 600 / max(h, w)
    small = cv2.resize(bgr, (max(1, round(w * small_f)), max(1, round(h * small_f))), interpolation=cv2.INTER_AREA)
    k = max(9, (min(small.shape[:2]) // 8) | 1)
    bg_small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    bg_small = cv2.medianBlur(bg_small, 5)
    bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    darkness = np.clip(bg - img, 0, None).max(axis=2)
    alpha = np.clip((darkness - 18.0) / 52.0, 0.0, 1.0)

    # Keep only real ink: drop specks and anything touching the image edge (scanner lid, shadows).
    mask = (alpha > 0.3).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    min_area = max(6, round(h * w * 0.000004))
    keep = np.zeros(n, dtype=bool)
    m = 3
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        touches = x <= m or y <= m or x + bw >= w - m or y + bh >= h - m
        keep[i] = area >= min_area and not (touches and (bw > w * 0.5 or bh > h * 0.5 or area < w * h * 0.002))
    kept = keep[labels].astype(np.uint8)
    if not kept.any():
        raise ValueError("No signature or stamp found on the image. Use dark ink on white paper and try again.")
    near = cv2.dilate(kept, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    alpha = alpha * near

    ys, xs = np.nonzero(kept)
    pad = max(4, round(0.02 * max(xs.max() - xs.min(), ys.max() - ys.min())))
    x0, x1 = max(0, xs.min() - pad), min(w, xs.max() + pad + 1)
    y0, y1 = max(0, ys.min() - pad), min(h, ys.max() + pad + 1)
    a = alpha[y0:y1, x0:x1]
    b = bg[y0:y1, x0:x1]
    c = img[y0:y1, x0:x1]
    # Ink colour without the paper mixed in.
    safe = np.maximum(a, 0.05)[..., None]
    ink = np.clip(b - (b - c) / safe, 0, 255)
    rgba = np.dstack([ink[..., 2], ink[..., 1], ink[..., 0], a * 255]).round().astype(np.uint8)
    out = Image.fromarray(rgba, "RGBA")
    if max(out.size) > MAX_SIDE:
        f = MAX_SIDE / max(out.size)
        out = out.resize((max(1, round(out.width * f)), max(1, round(out.height * f))), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def _rotated(png: bytes, deg: float) -> bytes:
    """Turn the image clockwise by deg (as on screen), growing the canvas so nothing is cut."""
    if not deg:
        return png
    with Image.open(io.BytesIO(png)) as im:
        out = im.convert("RGBA").rotate(-deg, resample=Image.BICUBIC, expand=True)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def rotated_box(x: float, y: float, w: float, h: float, deg: float) -> tuple[float, float, float, float]:
    """Bounding box (x, y, w, h) of the box turned about its centre."""
    import math
    r = math.radians(deg)
    c, s = abs(math.cos(r)), abs(math.sin(r))
    W, H = w * c + h * s, w * s + h * c
    cx, cy = x + w / 2, y + h / 2
    return cx - W / 2, cy - H / 2, W, H


def clean_config(cfg: Any, n_pages: int) -> dict[str, Any]:
    """Placement per form: {"on": bool, "items": {kind: {page, x, y, w, h}}} in mm."""
    cfg = cfg if isinstance(cfg, dict) else {}
    items: dict[str, Any] = {}
    for k in KINDS:
        it = (cfg.get("items") or {}).get(k)
        if not isinstance(it, dict):
            continue
        try:
            items[k] = {"page": min(max(int(it.get("page", 0)), 0), max(n_pages - 1, 0)),
                        "x": round(float(it["x"]), 2), "y": round(float(it["y"]), 2),
                        "w": round(min(max(float(it["w"]), 3.0), 600.0), 2),
                        "h": round(min(max(float(it["h"]), 3.0), 600.0), 2),
                        "rot": round(((float(it.get("rot", 0) or 0) + 180) % 360) - 180, 1)}
        except (KeyError, TypeError, ValueError):
            continue
    return {"on": bool(cfg.get("on")), "items": items}


def overlays(cfg: Any, n_pages: int) -> list[dict[str, Any]]:
    """Images to draw: only when ticked, and only those that exist and have a place."""
    c = clean_config(cfg, n_pages)
    if not c["on"]:
        return []
    out = []
    for k, it in c["items"].items():
        p = path(k)
        if p.exists():
            out.append(it | {"png": _rotated(p.read_bytes(), it["rot"])})
    return out
