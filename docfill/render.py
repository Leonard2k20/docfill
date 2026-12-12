"""PDF / PNG / JPEG output with exact physical dimensions.

* Page size = original page size, no margins, no scaling.
* Digital PDFs keep their original vector page as background (perfect fidelity);
  scans and photos use the 300 dpi page image.
* Entered text is real (selectable) text in the embedded font.
* "Text only" mode prints just the entries – for feeding the original blank form
  through the printer.
* A printer profile corrects the small offset / scale error every printer has.

The text layout rules here are mirrored in static/app.js (editor preview).
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import pymupdf

from . import config, sigstamp
from .fonts import registry
from .models import is_checked

MM = config.MM_PER_PT  # mm per point


@dataclass
class Run:
    text: str
    x: float        # mm, left edge of the run
    baseline: float # mm
    size: float     # pt


@dataclass
class Transform:
    """Pre-compensation for a printer: printed = intended * s + d (per axis)."""
    dx: float = 0.0
    dy: float = 0.0
    sx: float = 1.0
    sy: float = 1.0

    def x(self, v: float) -> float:
        return (v - self.dx) / self.sx

    def y(self, v: float) -> float:
        return (v - self.dy) / self.sy


# ------------------------------------------------------------------ layout
def text_width_mm(font: pymupdf.Font, text: str, size: float, letter_spacing_pt: float) -> float:
    if not text:
        return 0.0
    w = font.text_length(text, fontsize=size)
    return (w + letter_spacing_pt * (len(text) - 1)) * MM


def _wrap(font: pymupdf.Font, text: str, size: float, ls: float, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in text.replace("\r\n", "\n").split("\n"):
        words = para.split(" ")
        cur = ""
        for word in words:
            cand = word if not cur else cur + " " + word
            if text_width_mm(font, cand, size, ls) <= max_w or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = word
            # Break words that are longer than the whole line.
            while text_width_mm(font, cur, size, ls) > max_w and len(cur) > 1:
                cut = len(cur)
                while cut > 1 and text_width_mm(font, cur[:cut], size, ls) > max_w:
                    cut -= 1
                lines.append(cur[:cut])
                cur = cur[cut:]
        lines.append(cur)
    return lines


def layout_text(field: dict[str, Any], value: str, font: pymupdf.Font, metrics: dict[str, float]) -> list[Run]:
    """Position the text of one field. All results in mm / pt."""
    if not value:
        return []
    x, y, w, h = field["x"], field["y"], field["w"], field["h"]
    pad = field["padding"]
    ls = field["letter_spacing"]
    size = field["size"]
    asc, desc, cap = metrics["ascender"], metrics["descender"], metrics["cap_height"]
    avail_w = max(1.0, w - 2 * pad)

    if field["kind"] == "multiline":
        min_size = 4.0
        while True:
            lines = _wrap(font, value, size, ls, avail_w)
            adv = size * MM * field["line_height"]
            block = (asc + desc) * size * MM + (len(lines) - 1) * adv
            if not field["auto_shrink"] or block <= h - 2 * min(pad, 1.0) or size <= min_size:
                break
            size = max(min_size, size * 0.94)
        s_mm = size * MM
        adv = s_mm * field["line_height"]
        if field["valign"] == "top":
            first = y + pad + asc * s_mm
        elif field["valign"] == "middle":
            first = y + (h - block) / 2 + asc * s_mm
        else:
            first = y + h - field["baseline_offset"] - (len(lines) - 1) * adv
        runs = []
        for i, ln in enumerate(lines):
            tw = text_width_mm(font, ln, size, ls)
            runs.append(Run(ln, _align_x(field, tw), first + i * adv, size))
        return runs

    text = " ".join(value.replace("\r", "").split("\n"))
    tw = text_width_mm(font, text, size, ls)
    if field["auto_shrink"] and tw > avail_w and tw > 0:
        size = max(4.0, size * avail_w / tw)
        tw = text_width_mm(font, text, size, ls)
    s_mm = size * MM
    if field["valign"] == "middle":
        base = y + h / 2 + cap * s_mm / 2
    elif field["valign"] == "top":
        base = y + pad + asc * s_mm
    else:
        base = y + h - field["baseline_offset"]
    return [Run(text, _align_x(field, tw), base, size)]


def _align_x(field: dict[str, Any], tw: float) -> float:
    if field["align"] == "center":
        return field["x"] + (field["w"] - tw) / 2
    if field["align"] == "right":
        return field["x"] + field["w"] - field["padding"] - tw
    return field["x"] + field["padding"]


def _rgb(hex_color: str) -> tuple[float, float, float]:
    return tuple(int(hex_color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]


# ----------------------------------------------------------------- writing
def _draw_field(page: pymupdf.Page, field: dict[str, Any], value: str, tf: Transform,
                writers: dict[str, pymupdf.TextWriter]) -> None:
    color = _rgb(field["color"])
    if field["kind"] == "checkbox":
        if not is_checked(value):
            return
        inset = min(field["w"], field["h"]) * 0.22
        x0, y0 = field["x"] + inset, field["y"] + inset
        x1, y1 = field["x"] + field["w"] - inset, field["y"] + field["h"] - inset
        width = max(0.25, min(field["w"], field["h"]) * 0.09) / MM
        for a, b in (((x0, y0), (x1, y1)), ((x0, y1), (x1, y0))):
            page.draw_line(pymupdf.Point(tf.x(a[0]) / MM, tf.y(a[1]) / MM),
                           pymupdf.Point(tf.x(b[0]) / MM, tf.y(b[1]) / MM), color=color, width=width,
                           lineCap=1)
        return
    finfo = registry.get(field["font"])
    font = registry.mu_font(field["font"])
    runs = layout_text(field, value, font, finfo)
    if not runs:
        return
    tw = writers.get(field["color"])
    if tw is None:
        tw = writers[field["color"]] = pymupdf.TextWriter(page.rect, color=color)
    for run in runs:
        if field["letter_spacing"]:
            cx = run.x
            for ch in run.text:
                tw.append(pymupdf.Point(tf.x(cx) / MM, tf.y(run.baseline) / MM), ch, font=font, fontsize=run.size)
                cx += (font.text_length(ch, fontsize=run.size) + field["letter_spacing"]) * MM
        else:
            tw.append(pymupdf.Point(tf.x(run.x) / MM, tf.y(run.baseline) / MM), run.text, font=font,
                      fontsize=run.size)


@dataclass
class PageSource:
    width_mm: float
    height_mm: float
    image_path: Path | None
    pdf_path: Path | None
    pdf_page: int | None
    vector: bool


def render_pdf(pages: list[PageSource], fields: list[dict[str, Any]], values: dict[str, str], *,
               mode: str = "full", transform: Transform | None = None, background_quality: str = "high",
               only_page: int | None = None, title: str = "",
               images: list[dict[str, Any]] | None = None) -> bytes:
    """mode: "full" (background + entries) or "text_only" (entries for pre-printed paper).
    images: signature/stamp overlays {page, x, y, w, h, png} in mm, drawn on top."""
    tf = transform or Transform()
    out = pymupdf.open()
    src_cache: dict[str, pymupdf.Document] = {}
    img_cache: dict[str, bytes] = {}
    for pidx, ps in enumerate(pages):
        if only_page is not None and pidx != only_page:
            continue
        w_pt, h_pt = ps.width_mm / MM, ps.height_mm / MM
        page = out.new_page(width=w_pt, height=h_pt)
        if mode == "full":
            rect = pymupdf.Rect(tf.x(0) / MM, tf.y(0) / MM, tf.x(ps.width_mm) / MM, tf.y(ps.height_mm) / MM)
            if ps.vector and ps.pdf_path and ps.pdf_page is not None:
                key = str(ps.pdf_path)
                if key not in src_cache:
                    src_cache[key] = pymupdf.open(ps.pdf_path)
                page.show_pdf_page(rect, src_cache[key], ps.pdf_page, keep_proportion=False)
            elif ps.image_path and ps.image_path.exists():
                key = f"{ps.image_path}|{background_quality}"
                if key not in img_cache:
                    img_cache[key] = _background_bytes(ps.image_path, background_quality)
                page.insert_image(rect, stream=img_cache[key], keep_proportion=False)
        writers: dict[str, pymupdf.TextWriter] = {}
        for f in fields:
            if f["page"] != pidx:
                continue
            val = values.get(f["id"], f.get("default", ""))
            if val is None or val == "":
                continue
            _draw_field(page, f, str(val), tf, writers)
        for hex_color, tw in writers.items():
            tw.write_text(page, color=_rgb(hex_color))
        for im in images or []:
            if im["page"] != pidx:
                continue
            bx, by, bw, bh = sigstamp.rotated_box(im["x"], im["y"], im["w"], im["h"], im.get("rot", 0))
            r = pymupdf.Rect(tf.x(bx) / MM, tf.y(by) / MM, tf.x(bx + bw) / MM, tf.y(by + bh) / MM)
            page.insert_image(r, stream=im["png"], keep_proportion=True)
    if out.page_count == 0:
        out.new_page()
    out.set_metadata({"title": title or "DocFill document", "creator": f"{config.APP_NAME} {config.VERSION}",
                      "producer": f"{config.APP_NAME} {config.VERSION}"})
    try:
        out.subset_fonts()
    except Exception:  # noqa: BLE001 - subsetting is an optimisation only
        pass
    data = out.tobytes(garbage=3, deflate=True)
    for d in src_cache.values():
        d.close()
    out.close()
    return data


def _background_bytes(path: Path, quality: str) -> bytes:
    if quality == "lossless":
        return path.read_bytes()
    from PIL import Image
    with Image.open(path) as im:
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=95, subsampling=0, dpi=(config.WORK_DPI, config.WORK_DPI))
        return buf.getvalue()


def rasterize(pdf_bytes: bytes, dpi: int, fmt: str = "png", page: int | None = None) -> list[bytes]:
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    out = []
    for i, pg in enumerate(doc):
        if page is not None and i != page:
            continue
        pix = pg.get_pixmap(dpi=dpi, alpha=False)
        pix.set_dpi(dpi, dpi)
        if fmt == "png":
            out.append(pix.tobytes("png"))
        else:
            out.append(pix.tobytes("jpg", jpg_quality=95))
    doc.close()
    return out


def zip_files(files: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            z.writestr(name, data)
    return buf.getvalue()


# -------------------------------------------------------------- calibration
CAL_INSET = 20.0


def calibration_pdf(width_mm: float, height_mm: float) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=width_mm / MM, height=height_mm / MM)
    P: Callable[[float, float], pymupdf.Point] = lambda x, y: pymupdf.Point(x / MM, y / MM)  # noqa: E731
    font = registry.mu_font("bundled:LiberationSans-Regular")
    bold = registry.mu_font("bundled:LiberationSans-Bold")

    def label(x: float, y: float, text: str, size: float = 9, f: pymupdf.Font = font) -> None:
        tw = pymupdf.TextWriter(page.rect)
        tw.append(P(x, y), text, font=f, fontsize=size)
        tw.write_text(page)

    def cross(cx: float, cy: float, name: str) -> None:
        for d in (6,):
            page.draw_line(P(cx - d, cy), P(cx + d, cy), width=0.4)
            page.draw_line(P(cx, cy - d), P(cx, cy + d), width=0.4)
        page.draw_circle(P(cx, cy), 2.5 / MM, width=0.3)
        label(cx + 3, cy - 3, name, 10, bold)

    W, H, i = width_mm, height_mm, CAL_INSET
    cross(i, i, "A")
    cross(W - i, H - i, "C")
    cross(W - i, i, "B")
    cross(i, H - i, "D")
    # rulers along the top and left (start 5 mm in: printers cannot print at the very edge)
    for mm_v in range(5, int(W) - 4):
        t = 3 if mm_v % 10 == 0 else (2 if mm_v % 5 == 0 else 1.2)
        page.draw_line(P(mm_v, 5), P(mm_v, 5 + t), width=0.2)
        if mm_v % 10 == 0:
            label(mm_v - 2, 11.5, str(mm_v), 6)
    for mm_v in range(5, int(H) - 4):
        t = 3 if mm_v % 10 == 0 else (2 if mm_v % 5 == 0 else 1.2)
        page.draw_line(P(5, mm_v), P(5 + t, mm_v), width=0.2)
        if mm_v % 10 == 0 and mm_v > 15:
            label(9.5, mm_v + 1.2, str(mm_v), 6)
    y = H / 2 - 30
    x = 35
    lines = [
        ("DocFill printer calibration", 15, bold),
        (f"Page {W:.1f} × {H:.1f} mm. Print at 100 % / 'Actual size' – never 'Fit to page'.", 9.5, font),
        ("Measure with a ruler, from the paper edges to the centre of the crosses:", 9.5, font),
        (f"  A: from LEFT edge (expected {i:.1f} mm) and from TOP edge (expected {i:.1f} mm)", 9.5, font),
        (f"  C: from LEFT edge (expected {W - i:.1f} mm) and from TOP edge (expected {H - i:.1f} mm)", 9.5, font),
        ("Enter the four measurements in DocFill → Export & Print → Printer calibration.", 9.5, font),
        ("Tip: if the edges of this sheet are not exactly parallel to the crosses, the printer feeds", 8.5, font),
        ("the paper at an angle – that can only be fixed with the paper guides of the printer.", 8.5, font),
    ]
    for text, size, f in lines:
        label(x, y, text, size, f)
        y += size * 0.55 + 3.2
    data = doc.tobytes(deflate=True)
    doc.close()
    return data


def transform_from_measurements(width_mm: float, height_mm: float, ax: float, ay: float, cx: float,
                                cy: float) -> Transform:
    i = CAL_INSET
    sx = (cx - ax) / (width_mm - 2 * i)
    sy = (cy - ay) / (height_mm - 2 * i)
    if not (0.9 < sx < 1.1 and 0.9 < sy < 1.1):
        raise ValueError("The measurements differ too much from the expected values. "
                         "Check that the page was printed at 100 % (Actual size).")
    dx = ax - i * sx
    dy = ay - i * sy
    if abs(dx) > 15 or abs(dy) > 15:
        raise ValueError("Offset larger than 15 mm – please re-check the measurements.")
    return Transform(dx=round(dx, 3), dy=round(dy, 3), sx=round(sx, 5), sy=round(sy, 5))
