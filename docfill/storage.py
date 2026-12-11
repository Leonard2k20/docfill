"""Local storage for templates, documents, presets and settings (JSON files)."""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from . import config
from .models import new_id, normalize_fields, now_iso  # noqa: F401
from .render import PageSource

_lock = threading.RLock()


class NotFound(KeyError):
    pass


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text("utf-8"))


def _safe_id(i: str) -> str:
    if not i or not all(c.isalnum() or c in "_-" for c in i):
        raise NotFound(i)
    return i


# ================================================================ templates
def template_dir(tid: str) -> Path:
    return config.TEMPLATES_DIR / _safe_id(tid)


def create_template(name: str, doc_type: str, source_name: str, source_bytes: bytes, analysis: Any,
                    options: dict[str, Any]) -> dict[str, Any]:
    config.ensure_dirs()
    tid = new_id("t_")
    d = template_dir(tid)
    d.mkdir(parents=True)
    ext = Path(source_name).suffix.lower() or ".bin"
    (d / f"source{ext}").write_bytes(source_bytes)
    tpl = {
        "id": tid, "name": name, "doc_type": doc_type, "created": now_iso(), "updated": now_iso(),
        "source": {"filename": source_name, "file": f"source{ext}", "kind": analysis.source_kind},
        "options": options,
    }
    _store_analysis(tpl, d, analysis)
    _write_json(d / "template.json", tpl)
    return tpl


def _store_analysis(tpl: dict[str, Any], d: Path, analysis: Any) -> None:
    for old in d.glob("page_*.png"):
        old.unlink()
    for old in d.glob("display_*.jpg"):
        old.unlink()
    pages = []
    for i, p in enumerate(analysis.pages):
        cv2.imwrite(str(d / f"page_{i}.png"), p.image, [cv2.IMWRITE_PNG_COMPRESSION, 6])
        pages.append({
            "index": i, "width_mm": round(p.width_mm, 3), "height_mm": round(p.height_mm, 3),
            "size_name": p.size_name, "size_confident": p.size_confident, "pdf_page": p.pdf_page,
            "vector": p.vector_background, "notes": p.notes,
            "px_w": int(p.image.shape[1]), "px_h": int(p.image.shape[0]),
        })
    tpl["pages"] = pages
    tpl["fields"] = analysis.fields
    tpl["labels"] = analysis.labels
    tpl["font_suggestion"] = analysis.font_suggestion
    tpl["analysis"] = {"ocr_engine": analysis.ocr_engine, "seconds": analysis.seconds,
                       "field_count": len(analysis.fields)}
    _make_thumb(d)


def replace_analysis(tid: str, analysis: Any, options: dict[str, Any], keep_manual: bool = True) -> dict[str, Any]:
    with _lock:
        tpl = get_template(tid)
        d = template_dir(tid)
        manual = [f for f in tpl.get("fields", []) if f.get("source") == "manual"] if keep_manual else []
        _store_analysis(tpl, d, analysis)
        tpl["fields"] = normalize_fields(tpl["fields"] + manual, len(tpl["pages"]))
        tpl["options"] = options
        tpl["updated"] = now_iso()
        _write_json(d / "template.json", tpl)
        return tpl


def _make_thumb(d: Path) -> None:
    p = d / "page_0.png"
    if not p.exists():
        return
    img = cv2.imread(str(p))
    s = 360.0 / max(img.shape[:2])
    th = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(d / "thumb.jpg"), th, [cv2.IMWRITE_JPEG_QUALITY, 85])


def display_image(tid: str, page: int) -> Path:
    """JPEG copy of a page for the editor (fast to load, full working resolution)."""
    d = template_dir(tid)
    src = d / f"page_{int(page)}.png"
    if not src.exists():
        raise NotFound(f"{tid}/{page}")
    out = d / f"display_{int(page)}.jpg"
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        img = cv2.imread(str(src))
        cv2.imwrite(str(out), img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return out


def page_image(tid: str, page: int) -> np.ndarray:
    p = template_dir(tid) / f"page_{int(page)}.png"
    if not p.exists():
        raise NotFound(f"{tid}/{page}")
    return cv2.imread(str(p))


def get_template(tid: str) -> dict[str, Any]:
    p = template_dir(tid) / "template.json"
    if not p.exists():
        raise NotFound(tid)
    return _read_json(p)


def list_templates() -> list[dict[str, Any]]:
    config.ensure_dirs()
    out = []
    for d in config.TEMPLATES_DIR.iterdir():
        p = d / "template.json"
        if p.exists():
            try:
                t = _read_json(p)
            except Exception:  # noqa: BLE001
                continue
            out.append({k: t.get(k) for k in ("id", "name", "doc_type", "created", "updated")} |
                       {"pages": len(t.get("pages", [])), "fields": len(t.get("fields", [])),
                        "size": (t.get("pages") or [{}])[0].get("size_name", "")})
    out.sort(key=lambda t: t.get("updated") or "", reverse=True)
    return out


def update_template(tid: str, patch: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        tpl = get_template(tid)
        for key in ("name", "doc_type"):
            if key in patch and isinstance(patch[key], str):
                tpl[key] = patch[key].strip()[:120] or tpl[key]
        if "fields" in patch:
            tpl["fields"] = normalize_fields(patch["fields"], len(tpl["pages"]))
        if "sigstamp" in patch:
            from . import sigstamp
            tpl["sigstamp"] = sigstamp.clean_config(patch["sigstamp"], len(tpl["pages"]))
        if "pages" in patch:
            # Only the physical page size may be changed by the user.
            for p_new in patch["pages"]:
                i = int(p_new.get("index", -1))
                if 0 <= i < len(tpl["pages"]):
                    for k in ("width_mm", "height_mm", "size_name"):
                        if k in p_new:
                            tpl["pages"][i][k] = p_new[k]
                    tpl["pages"][i]["size_confident"] = True
        tpl["updated"] = now_iso()
        _write_json(template_dir(tid) / "template.json", tpl)
        return tpl


def duplicate_template(tid: str, name: str | None = None) -> dict[str, Any]:
    with _lock:
        tpl = get_template(tid)
        nid = new_id("t_")
        shutil.copytree(template_dir(tid), template_dir(nid))
        tpl["id"] = nid
        tpl["name"] = name or f"{tpl['name']} (copy)"
        tpl["created"] = tpl["updated"] = now_iso()
        _write_json(template_dir(nid) / "template.json", tpl)
        return tpl


def delete_template(tid: str) -> None:
    with _lock:
        d = template_dir(tid)
        if not d.exists():
            raise NotFound(tid)
        shutil.rmtree(d)


def page_sources(tpl: dict[str, Any]) -> list[PageSource]:
    d = template_dir(tpl["id"])
    src = d / tpl["source"]["file"]
    out = []
    for p in tpl["pages"]:
        out.append(PageSource(width_mm=float(p["width_mm"]), height_mm=float(p["height_mm"]),
                              image_path=d / f"page_{p['index']}.png",
                              pdf_path=src if src.suffix == ".pdf" else None,
                              pdf_page=p.get("pdf_page"), vector=bool(p.get("vector"))))
    return out


def source_bytes(tpl: dict[str, Any]) -> bytes:
    return (template_dir(tpl["id"]) / tpl["source"]["file"]).read_bytes()


# ============================================================ settings etc.
DEFAULT_SETTINGS: dict[str, Any] = {
    "printer_profiles": [],      # [{id, name, dx, dy, sx, sy}]
    "default_profile": "",
    "export_dpi": 300,
    "background_quality": "high",
    "ocr_engine": "auto",
    "style_presets": [],
    "auto_update_check": True,   # ask GitHub for a newer DocFill at start         # [{id, name, font, size, color, align, valign, letter_spacing, ...}]
}


def get_settings() -> dict[str, Any]:
    config.ensure_dirs()
    s = dict(DEFAULT_SETTINGS)
    if config.SETTINGS_FILE.exists():
        try:
            s.update(_read_json(config.SETTINGS_FILE))
        except Exception:  # noqa: BLE001
            pass
    return s


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        s = get_settings()
        for k in DEFAULT_SETTINGS:
            if k in patch:
                s[k] = patch[k]
        _write_json(config.SETTINGS_FILE, s)
        return s


def get_profile(profile_id: str | None) -> dict[str, Any] | None:
    if not profile_id:
        return None
    for p in get_settings()["printer_profiles"]:
        if p.get("id") == profile_id:
            return p
    return None
