"""Data model helpers. Templates, documents and fields are stored as plain JSON.

Coordinates are always millimetres, origin = top-left corner of the page.

Field
-----
id, page, name, kind ("text" | "multiline" | "checkbox"),
x, y, w, h                      box in mm
font                            font id (see fonts.py)
size                            font size in pt
color                           "#rrggbb"
align                           "left" | "center" | "right"
valign                          "baseline" | "middle" | "top"
baseline_offset                 mm between box bottom and text baseline (valign=baseline)
padding                         horizontal inner padding in mm
letter_spacing                  extra space between characters, pt
line_height                     multiple of font size (multiline)
auto_shrink                     shrink font so the text fits the box
default                         pre-filled value
source                          "line" | "box" | "cell" | "manual" | "pdf-form"
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

DEFAULT_FONT = "bundled:LiberationSerif-Regular"

FIELD_DEFAULTS: dict[str, Any] = {
    "page": 0,
    "name": "",
    "kind": "text",
    "x": 0.0,
    "y": 0.0,
    "w": 40.0,
    "h": 7.0,
    "font": DEFAULT_FONT,
    "size": 11.0,
    "color": "#1a1a1a",
    "align": "left",
    "valign": "baseline",
    "baseline_offset": 1.2,
    "padding": 1.0,
    "letter_spacing": 0.0,
    "line_height": 1.25,
    "auto_shrink": True,
    "default": "",
    "source": "manual",
}

KINDS = {"text", "multiline", "checkbox"}
ALIGNS = {"left", "center", "right"}
VALIGNS = {"baseline", "middle", "top"}
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:12]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _num(v: Any, default: float, lo: float | None = None, hi: float | None = None) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f:  # NaN
        return default
    if lo is not None:
        f = max(lo, f)
    if hi is not None:
        f = min(hi, f)
    return f


def normalize_field(raw: dict[str, Any], page_count: int = 1) -> dict[str, Any]:
    """Return a validated copy of a field dict with every property present."""
    f = dict(FIELD_DEFAULTS)
    f.update({k: v for k, v in (raw or {}).items() if v is not None})
    f["id"] = str(f.get("id") or new_id("f_"))
    f["page"] = int(_num(f["page"], 0, 0, max(0, page_count - 1)))
    f["name"] = str(f["name"])[:200]
    if f["kind"] not in KINDS:
        f["kind"] = "text"
    f["x"] = round(_num(f["x"], 0.0, -50, 2000), 3)
    f["y"] = round(_num(f["y"], 0.0, -50, 2000), 3)
    f["w"] = round(_num(f["w"], 40.0, 1.0, 2000), 3)
    f["h"] = round(_num(f["h"], 7.0, 1.0, 2000), 3)
    f["size"] = round(_num(f["size"], 11.0, 2.0, 200.0), 2)
    if not isinstance(f["color"], str) or not HEX_RE.match(f["color"]):
        f["color"] = FIELD_DEFAULTS["color"]
    if f["align"] not in ALIGNS:
        f["align"] = "left"
    if f["valign"] not in VALIGNS:
        f["valign"] = "baseline"
    f["baseline_offset"] = round(_num(f["baseline_offset"], 1.2, -20, 50), 3)
    f["padding"] = round(_num(f["padding"], 1.0, 0, 50), 3)
    f["letter_spacing"] = round(_num(f["letter_spacing"], 0.0, -5, 50), 3)
    f["line_height"] = round(_num(f["line_height"], 1.25, 0.6, 4.0), 3)
    f["auto_shrink"] = bool(f["auto_shrink"])
    f["default"] = str(f["default"] or "")
    f["font"] = str(f["font"] or DEFAULT_FONT)
    f["source"] = str(f["source"] or "manual")
    return f


def normalize_fields(fields: list[dict[str, Any]] | None, page_count: int) -> list[dict[str, Any]]:
    out, seen = [], set()
    for raw in fields or []:
        f = normalize_field(raw, page_count)
        if f["id"] in seen:
            f["id"] = new_id("f_")
        seen.add(f["id"])
        out.append(f)
    return out


def is_checked(value: Any) -> bool:
    return str(value or "").strip().lower() in {"x", "1", "true", "yes", "ja", "oui", "si", "✓", "✔", "on"}
