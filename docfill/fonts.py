"""Font registry: bundled fonts, user-uploaded fonts and installed system fonts.

Every font gets a stable id:
  bundled:<file stem>   shipped with DocFill (SIL OFL licensed)
  user:<file stem>      uploaded by the user (stored in the data folder)
  system:<file stem>    installed on this computer (e.g. C:\\Windows\\Fonts)

The same font file is used by the editor (served to the browser), by the
font matcher (rendered with Pillow) and by the PDF writer (embedded with
PyMuPDF), so what you see is what is printed.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any

import pymupdf
from PIL import ImageFont

from . import config

FONT_EXTS = {".ttf", ".otf", ".ttc"}

# Fonts that cannot render normal text (icons, symbols, emoji).
_SYMBOL_PAT = re.compile(
    r"wingding|webding|symbol|marlett|mt extra|holomdl2|segmdl2|fluent icons|"
    r"emoji|bookshelf|opensymbol|dingbat|icons?$|math",
    re.I,
)

_CAT_RULES = [
    ("mono", re.compile(r"mono|courier|consol|typewriter|fixed|lucida console|prime", re.I)),
    ("script", re.compile(r"script|vibes|brush|hand|kalam|cursive|callig|pinyon|chancery|"
                          r"segoe print|comic|ink free|gabriola|edwardian|vivaldi|kunstler|"
                          r"french script|freestyle|palace|rage|magneto|mistral", re.I)),
    ("sans", re.compile(r"sans|arial|helvetica|calibri|verdana|segoe|tahoma|trebuchet|"
                        r"candara|corbel|franklin|gill|futura|roboto|open|aptos|carlito", re.I)),
    ("serif", re.compile(r"serif|times|garamond|georgia|cambria|book|baskerville|bodoni|"
                         r"palatino|constantia|caladea|crimson|cardo|minion|century", re.I)),
]


def _category(name: str) -> str:
    for cat, pat in _CAT_RULES:
        if pat.search(name):
            return cat
    return "other"


def _system_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    if sys.platform.startswith("win"):
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(Path(windir) / "Fonts")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    elif sys.platform == "darwin":
        dirs += [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"]
    else:
        dirs += [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".fonts"]
    return [d for d in dirs if d.is_dir()]


def _inspect(path: Path) -> dict[str, Any] | None:
    """Read names and metrics of a font file. Returns None for unusable fonts."""
    try:
        pf = ImageFont.truetype(str(path), 1000, index=0)
        family, style = pf.getname()
        family = family or path.stem
        style = style or "Regular"
        full = f"{family} {style}"
        if _SYMBOL_PAT.search(full) or _SYMBOL_PAT.search(path.stem):
            return None
        mf = pymupdf.Font(fontfile=str(path))
        for ch in "aAeHn":
            if not mf.has_glyph(ord(ch)):
                return None
        # Cap height and x-height measured on real glyph ink (font units / 1000).
        cap = pf.getbbox("H", anchor="ls")
        xh = pf.getbbox("x", anchor="ls")
        cap_h = -cap[1] / 1000.0
        x_h = -xh[1] / 1000.0
        if cap_h <= 0.05:
            return None
        return {
            "family": family,
            "style": style,
            "ascender": round(float(mf.ascender), 4),
            "descender": round(abs(float(mf.descender)), 4),
            "cap_height": round(cap_h, 4),
            "x_height": round(x_h, 4),
            "bold": "bold" in style.lower(),
            "italic": "italic" in style.lower() or "oblique" in style.lower(),
            "category": _category(full),
        }
    except Exception:
        return None


class FontRegistry:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._fonts: dict[str, dict[str, Any]] = {}
        self._loaded = False

    # ------------------------------------------------------------------ scan
    def _scan_dir(self, d: Path, source: str, cache: dict, recursive: bool) -> None:
        it = d.rglob("*") if recursive else d.glob("*")
        for p in it:
            if p.suffix.lower() not in FONT_EXTS or not p.is_file():
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            key = f"{p}|{int(st.st_mtime)}|{st.st_size}"
            info = cache.get(key)
            if info is None:
                info = _inspect(p) or {"unusable": True}
                cache[key] = info
            if info.get("unusable"):
                continue
            fid = f"{source}:{p.stem}"
            if fid in self._fonts:
                continue
            entry = dict(info)
            entry.update({"id": fid, "source": source, "path": str(p),
                          "label": f"{info['family']} {info['style']}".replace(" Regular", "")})
            self._fonts[fid] = entry

    def load(self, force: bool = False) -> None:
        with self._lock:
            if self._loaded and not force:
                return
            config.ensure_dirs()
            cache: dict = {}
            if config.FONT_CACHE_FILE.exists():
                try:
                    cache = json.loads(config.FONT_CACHE_FILE.read_text("utf-8"))
                except Exception:
                    cache = {}
            self._fonts = {}
            self._scan_dir(config.BUNDLED_FONTS_DIR, "bundled", cache, False)
            self._scan_dir(config.USER_FONTS_DIR, "user", cache, False)
            for d in _system_font_dirs():
                self._scan_dir(d, "system", cache, True)
            try:
                config.FONT_CACHE_FILE.write_text(json.dumps(cache), "utf-8")
            except OSError:
                pass
            self._loaded = True

    # ----------------------------------------------------------------- query
    def all(self) -> list[dict[str, Any]]:
        self.load()
        order = {"bundled": 0, "user": 1, "system": 2}
        return sorted(self._fonts.values(), key=lambda f: (order[f["source"]], f["label"].lower()))

    def public_list(self) -> list[dict[str, Any]]:
        return [{k: v for k, v in f.items() if k != "path"} for f in self.all()]

    def get(self, font_id: str) -> dict[str, Any]:
        self.load()
        f = self._fonts.get(font_id)
        if f is None:
            # Graceful fallback: same family from another source, then default.
            stem = font_id.split(":", 1)[-1]
            for src in ("user", "system", "bundled"):
                f = self._fonts.get(f"{src}:{stem}")
                if f:
                    break
        if f is None:
            from .models import DEFAULT_FONT
            f = self._fonts.get(DEFAULT_FONT) or next(iter(self._fonts.values()))
        return f

    def exists(self, font_id: str) -> bool:
        self.load()
        return font_id in self._fonts

    def candidates_for_matching(self, limit_system: int = 400) -> list[dict[str, Any]]:
        """Fonts considered by the automatic font matcher."""
        fonts = self.all()
        out = [f for f in fonts if f["source"] in ("bundled", "user")]
        sys_fonts = [f for f in fonts if f["source"] == "system"]
        out += sys_fonts[:limit_system]
        return out

    # ---------------------------------------------------------------- upload
    def add_user_font(self, filename: str, data: bytes) -> dict[str, Any]:
        config.ensure_dirs()
        stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filename).stem)[:80] or "font"
        ext = Path(filename).suffix.lower()
        if ext not in FONT_EXTS:
            raise ValueError("Only .ttf, .otf or .ttc font files are supported.")
        if len(data) > 40 * 1024 * 1024:
            raise ValueError("Font file is too large.")
        target = config.USER_FONTS_DIR / f"{stem}{ext}"
        target.write_bytes(data)
        info = _inspect(target)
        if info is None:
            target.unlink(missing_ok=True)
            raise ValueError("This font cannot be used (no Latin letters or unreadable file).")
        self.load(force=True)
        return self.get(f"user:{stem}")

    # --------------------------------------------------------------- helpers
    def pil_font(self, font_id: str, size_px: float) -> ImageFont.FreeTypeFont:
        f = self.get(font_id)
        return ImageFont.truetype(f["path"], max(1, int(round(size_px))), index=0)

    _mu_cache: dict[str, pymupdf.Font] = {}

    def mu_font(self, font_id: str) -> pymupdf.Font:
        f = self.get(font_id)
        mf = self._mu_cache.get(f["path"])
        if mf is None:
            mf = pymupdf.Font(fontfile=f["path"])
            self._mu_cache[f["path"]] = mf
        return mf


registry = FontRegistry()
