"""Paths and global settings for DocFill.

All user data stays on the local machine:
  Windows: %LOCALAPPDATA%\\DocFill
  other:   ~/.docfill
Override with the environment variable DOCFILL_DATA (e.g. for a portable install).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "DocFill"
VERSION = "1.4.3"

PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
BUNDLED_FONTS_DIR = PACKAGE_DIR / "fonts"

# Working resolution for all page rasters. 300 DPI is the print standard;
# detection and font matching run on this raster.
WORK_DPI = 300
# Safety cap for very large pages (e.g. A2 posters): longest side in pixels.
MAX_RASTER_SIDE = 9000

MM_PER_INCH = 25.4
PT_PER_INCH = 72.0
MM_PER_PT = MM_PER_INCH / PT_PER_INCH


def _default_data_dir() -> Path:
    env = os.environ.get("DOCFILL_DATA")
    if env:
        return Path(env).expanduser().resolve()
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else PACKAGE_DIR.parent
    portable = base / "data"
    if portable.is_dir():
        return portable
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    return Path.home() / ".docfill"


DATA_DIR = _default_data_dir()
TEMPLATES_DIR = DATA_DIR / "templates"
DOCUMENTS_DIR = DATA_DIR / "documents"
USER_FONTS_DIR = DATA_DIR / "fonts"
SIGSTAMP_DIR = DATA_DIR / "signature"
SETTINGS_FILE = DATA_DIR / "settings.json"
FONT_CACHE_FILE = DATA_DIR / "font_cache.json"


def ensure_dirs() -> None:
    for d in (DATA_DIR, TEMPLATES_DIR, DOCUMENTS_DIR, USER_FONTS_DIR, SIGSTAMP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def px_to_mm(px: float, dpi: float) -> float:
    return px * MM_PER_INCH / dpi


def mm_to_px(mm: float, dpi: float) -> float:
    return mm * dpi / MM_PER_INCH


# Standard paper sizes (portrait, mm). Used to snap scans/photos to their true size.
PAPER_SIZES = {
    "A3": (297.0, 420.0),
    "A4": (210.0, 297.0),
    "A5": (148.0, 210.0),
    "A6": (105.0, 148.0),
    "B5": (176.0, 250.0),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
    "Half Letter": (139.7, 215.9),
}
