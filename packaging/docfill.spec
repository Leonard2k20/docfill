# PyInstaller recipe for the DocFill desktop app.  Build with:  build_app.bat  (Windows)
# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent

_repo_file = ROOT / "docfill" / "update_repo.txt"      # where the app looks for updates
datas = ([(str(_repo_file), "docfill")] if _repo_file.exists() else []) + [(str(ROOT / "docfill" / "static"), "docfill/static"),
         (str(ROOT / "docfill" / "fonts"), "docfill/fonts")]
binaries = []
hiddenimports = collect_submodules("uvicorn") + ["docfill.server", "pytesseract", "pillow_heif"]
import sys as _sys
if _sys.platform.startswith("win"):          # scanner access (WIA) through pywin32
    hiddenimports += ["win32com", "win32com.client", "pythoncom", "pywintypes"]

for pkg in ("rapidocr_onnxruntime",):          # OCR models + config files
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h
binaries += collect_dynamic_libs("onnxruntime")
try:
    binaries += collect_dynamic_libs("pillow_heif")
except Exception:
    pass

a = Analysis(
    [str(ROOT / "packaging" / "run_docfill.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pytest", "playwright", "reportlab", "IPython", "pymupdf4llm", "pymupdf.layout"],
    noarchive=False,
)
# Not needed by DocFill: the PDF library's AI layout models and developer headers (~50 MB).
_skip = ("pymupdf/layout", "pymupdf\\layout", "mupdf-devel", "pymupdf4llm", "pymupdf_layout")
a.datas = [d for d in a.datas if not any(x in d[0] for x in _skip)]
a.binaries = [b for b in a.binaries if not any(x in b[0] for x in _skip)]

pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="DocFill",
    console=False,
    icon=str(ROOT / "packaging" / "docfill.ico"),
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="DocFill")
