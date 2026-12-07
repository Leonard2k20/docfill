"""Full analysis pipeline: file -> prepared pages -> OCR -> fields with styles."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .. import config
from ..fonts import registry
from ..models import DEFAULT_FONT, new_id, normalize_field
from . import layout, ocr, preprocess, typography
from .ingest import load_document


@dataclass
class AnalyzedPage:
    image: np.ndarray
    width_mm: float
    height_mm: float
    size_name: str
    size_confident: bool
    pdf_page: int | None
    vector_background: bool
    notes: list[str] = field(default_factory=list)


@dataclass
class AnalysisResult:
    pages: list[AnalyzedPage]
    fields: list[dict[str, Any]]
    labels: list[dict[str, Any]]
    font_suggestion: dict[str, Any] | None
    ocr_engine: str
    source_kind: str
    seconds: float


DEFAULT_OPTIONS = {
    "auto_perspective": True,
    "deskew": True,
    "clean_background": "auto",   # auto | on | off
    "rotation": 0,                # 0 | 90 | 180 | 270
    "ocr": "auto",                # auto | rapidocr | tesseract | none
    "detect_fields": True,
}


def _luminance(hex_color: str) -> float:
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.299 * r + 0.587 * g + 0.114 * b


def _font_from_pdf_name(name: str) -> str | None:
    """Map a PDF font name such as 'TimesNewRomanPS-BoldMT' to an available font."""
    if not name:
        return None
    base = re.sub(r"^[A-Z]{6}\+", "", name)          # subset prefix
    key = re.sub(r"(PS|MT|PSMT|-|,|\s)", "", base).lower()
    bold = "bold" in key
    italic = "italic" in key or "oblique" in key
    best, best_score = None, 0
    for f in registry.all():
        fam = re.sub(r"\s", "", f["family"]).lower()
        if not fam or fam not in key:
            continue
        score = len(fam) * 2 + (2 if f["bold"] == bold else 0) + (2 if f["italic"] == italic else 0)
        score += 1 if f["source"] == "bundled" else 0
        if score > best_score:
            best, best_score = f["id"], score
    if best:
        return best
    aliases = {"times": "bundled:LiberationSerif-Regular", "arial": "bundled:LiberationSans-Regular",
               "helvetica": "bundled:LiberationSans-Regular", "courier": "bundled:LiberationMono-Regular"}
    for k, v in aliases.items():
        if k in key:
            return v.replace("-Regular", "-Bold") if bold and "Mono" not in v else v
    return None


def analyze_file(data: bytes, filename: str, options: dict[str, Any] | None = None) -> AnalysisResult:
    t0 = time.time()
    opts = dict(DEFAULT_OPTIONS)
    opts.update({k: v for k, v in (options or {}).items() if k in DEFAULT_OPTIONS})
    rasters = load_document(data, filename)
    engine = ocr.get_engine(str(opts["ocr"]))
    rot = int(opts.get("rotation") or 0) % 360

    pages: list[AnalyzedPage] = []
    fields: list[dict] = []
    labels: list[dict] = []
    font_votes: dict[str, float] = {}
    font_info: dict[str, Any] | None = None

    for pidx, r in enumerate(rasters):
        use_vector = r.source_kind == "pdf" and r.digital and rot == 0
        prep = preprocess.prepare_page(
            r.image, r.dpi, r.width_mm, r.height_mm,
            auto_perspective=bool(opts["auto_perspective"]) and r.source_kind == "image",
            deskew=bool(opts["deskew"]) and not (r.source_kind == "pdf" and r.digital),
            clean_background="off" if use_vector else str(opts["clean_background"]),
            rotation=rot,
        )
        img = prep.image
        dpi = float(config.WORK_DPI)
        mm = dpi / config.MM_PER_INCH
        pages.append(AnalyzedPage(image=img, width_mm=prep.width_mm, height_mm=prep.height_mm,
                                  size_name=prep.size_name, size_confident=prep.size_confident,
                                  pdf_page=r.pdf_page, vector_background=use_vector, notes=prep.notes))

        rules = layout.find_rules(img, mm)

        # --------------------------------------------------- text lines
        text_lines: list[ocr.TextLine] = []
        span_meta: list[dict] = []
        if use_vector and r.pdf_text:
            s = img.shape[1] / r.image.shape[1]
            for sp in r.pdf_text:
                text_lines.append(ocr.TextLine(sp["x"] * s, sp["y"] * s, sp["w"] * s, sp["h"] * s, sp["text"], 1.0))
                span_meta.append(sp)
        elif engine.name != "none":
            try:
                text_lines = [t for t in engine.recognize(layout.image_for_ocr(img, rules))
                              if t.conf >= 0.3 and re.search(r"[A-Za-zÀ-ÿ0-9]{2,}", t.text)]
            except Exception as exc:  # noqa: BLE001
                pages[-1].notes.append(f"Text recognition failed: {exc}")

        page_labels = []
        for i, tl in enumerate(text_lines):
            if span_meta:
                style = {"size": round(span_meta[i]["size_pt"] * 2) / 2, "color": span_meta[i]["color"]}
            else:
                style = typography.label_style(img, (tl.x, tl.y, tl.w, tl.h), tl.text, dpi)
            lab = {"page": pidx, "x": round(tl.x / mm, 2), "y": round(tl.y / mm, 2), "w": round(tl.w / mm, 2),
                   "h": round(tl.h / mm, 2), "text": tl.text, "size": style["size"], "color": style["color"]}
            page_labels.append(lab)
        labels.extend(page_labels)

        # -------------------------------------------- document font
        if span_meta:
            for sp in span_meta:
                fid = _font_from_pdf_name(sp["font_name"])
                if fid:
                    font_votes[fid] = font_votes.get(fid, 0) + len(sp["text"])
        elif font_info is None and text_lines:
            try:
                font_info = typography.document_font(img, text_lines, dpi)
            except Exception:  # noqa: BLE001
                font_info = None

        if not opts["detect_fields"]:
            continue

        # ----------------------------------------------- fields
        cands = layout.detect_fields(rules, text_lines, mm)

        body_sizes = [lab["size"] for lab in page_labels if 6 <= lab["size"] <= 16]
        page_size = float(np.median(body_sizes)) if body_sizes else 11.0

        # Existing AcroForm fields in the PDF are authoritative.
        for wd in r.pdf_widgets:
            if wd["type"] in ("Text", "CheckBox", "ComboBox"):
                fields.append(normalize_field({
                    "page": pidx, "name": wd["name"] or "Field", "x": wd["x"], "y": wd["y"], "w": wd["w"],
                    "h": wd["h"], "kind": "checkbox" if wd["type"] == "CheckBox" else "text",
                    "valign": "middle", "size": wd["size"] or page_size, "source": "pdf-form",
                }, len(rasters)))
        widget_boxes = [(w["x"] * mm, w["y"] * mm, w["w"] * mm, w["h"] * mm) for w in r.pdf_widgets]

        for c in cands:
            if any(_ov((c.x, c.y, c.w, c.h), b) > 0.4 for b in widget_boxes):
                continue
            lab = page_labels[c.label_ref] if c.label_ref is not None else None
            # Small captions ("signature", cell headings) do not set the size of the entry text.
            size = lab["size"] if lab and 0.85 * page_size <= lab["size"] <= 18 else page_size
            color = lab["color"] if lab and _luminance(lab["color"]) < 90 else "#1a1a1a"
            h_mm = c.h / mm
            f = {
                "id": new_id("f_"), "page": pidx, "name": c.name, "kind": c.kind,
                "x": round(c.x / mm, 2), "y": round(c.y / mm, 2), "w": round(c.w / mm, 2), "h": round(h_mm, 2),
                "valign": c.valign, "source": c.source, "color": color, "auto_shrink": True,
                "baseline_offset": 1.0 if c.source in ("line", "colon") else 1.2,
                "padding": 1.0 if c.kind != "checkbox" else 0.0,
                "align": "center" if c.kind == "checkbox" else "left",
            }
            # Make sure the text fits the height of the field (cap height ≈ 0.7 em).
            usable = h_mm - (f["baseline_offset"] if c.valign == "baseline" else 1.0) - 0.6
            max_size = usable / (0.72 * config.MM_PER_PT)
            if c.kind == "checkbox":
                size = max(6.0, min(size, h_mm / config.MM_PER_PT * 0.8))
            f["size"] = round(max(6.0, min(size, max_size, 16.0)) * 2) / 2
            fields.append(f)

    # ------------------------------------------------ apply document font
    if font_votes:
        best = max(font_votes, key=font_votes.get)
        f = registry.get(best)
        font_info = {"font": best, "label": f["label"], "alternatives": [], "size": None}
    doc_font = font_info["font"] if font_info else DEFAULT_FONT
    for f in fields:
        f["font"] = doc_font
    fields = [normalize_field(f, len(pages)) for f in fields]

    return AnalysisResult(pages=pages, fields=fields, labels=labels, font_suggestion=font_info,
                          ocr_engine=engine.name, source_kind=rasters[0].source_kind,
                          seconds=round(time.time() - t0, 2))


def _ov(a: tuple, b: tuple) -> float:
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    small = min(a[2] * a[3], b[2] * b[3])
    return ix * iy / small if small > 0 else 0.0
