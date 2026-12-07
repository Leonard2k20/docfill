"""Offline OCR. Two engines are supported, both run 100 % locally:

* RapidOCR (ONNX models shipped inside the pip package) – always available.
* Tesseract – used when installed (better for German umlauts and accents).
  Windows: https://github.com/UB-Mannheim/tesseract/wiki (tick "German").
"""
from __future__ import annotations

import os
import shutil
import sys
import threading
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class TextLine:
    x: float
    y: float
    w: float
    h: float
    text: str
    conf: float


class OcrEngine:
    name = "none"

    def recognize(self, img: np.ndarray) -> list[TextLine]:  # pragma: no cover - interface
        return []


class _Rapid(OcrEngine):
    name = "RapidOCR"

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR  # noqa: WPS433
        self._engine = RapidOCR()
        self._lock = threading.Lock()

    def recognize(self, img: np.ndarray) -> list[TextLine]:
        h, w = img.shape[:2]
        # The detector works best around 2000 px on the long side.
        scale = min(1.0, 2400.0 / max(h, w))
        work = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else img
        with self._lock:
            result, _ = self._engine(work)
        lines = []
        for box, text, score in result or []:
            pts = np.array(box, dtype=np.float32) / scale
            x0, y0 = pts.min(axis=0)
            x1, y1 = pts.max(axis=0)
            t = str(text).strip()
            if not t:
                continue
            lines.append(TextLine(float(x0), float(y0), float(x1 - x0), float(y1 - y0), t, float(score)))
        return lines


def _find_tesseract() -> str | None:
    exe = shutil.which("tesseract")
    if exe:
        return exe
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            cand = os.path.join(base, "Tesseract-OCR", "tesseract.exe")
            if os.path.isfile(cand):
                return cand
    return None


class _Tesseract(OcrEngine):
    name = "Tesseract"

    def __init__(self, exe: str) -> None:
        import pytesseract  # noqa: WPS433
        pytesseract.pytesseract.tesseract_cmd = exe
        self._pt = pytesseract
        langs = set(pytesseract.get_languages(config=""))
        wanted = [lang for lang in ("deu", "eng", "fra", "ita") if lang in langs]
        self.lang = "+".join(wanted) or "eng"
        self.name = f"Tesseract ({self.lang})"

    def recognize(self, img: np.ndarray) -> list[TextLine]:
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        data = self._pt.image_to_data(rgb, lang=self.lang, config="--psm 11",
                                      output_type=self._pt.Output.DICT)
        # psm 11 = sparse text: good for forms. Group words into lines by proximity.
        words = []
        for i, t in enumerate(data["text"]):
            t = (t or "").strip()
            conf = float(data["conf"][i]) if str(data["conf"][i]) not in ("-1", "") else -1
            if not t or conf < 30:
                continue
            words.append((data["left"][i], data["top"][i], data["width"][i], data["height"][i], t, conf / 100))
        # Build lines left to right: a word joins a line when it overlaps it vertically
        # and starts shortly after the line's right end.
        words.sort(key=lambda w: w[0])
        lines: list[list] = []
        for wd in words:
            best = None
            for ln in lines:
                lx1 = ln[0] + ln[2]
                ov = min(ln[1] + ln[3], wd[1] + wd[3]) - max(ln[1], wd[1])
                gap = wd[0] - lx1
                hh = max(ln[3], wd[3])
                if ov >= 0.45 * min(ln[3], wd[3]) and -0.3 * hh < gap < 0.9 * hh:
                    if best is None or gap < best[1]:
                        best = (ln, gap)
            if best is None:
                lines.append(list(wd))
                continue
            ln = best[0]
            x0 = min(ln[0], wd[0]); y0 = min(ln[1], wd[1])
            x1 = max(ln[0] + ln[2], wd[0] + wd[2]); y1 = max(ln[1] + ln[3], wd[1] + wd[3])
            ln[0:4] = [x0, y0, x1 - x0, y1 - y0]
            ln[4] += " " + wd[4]
            ln[5] = min(ln[5], wd[5])
        return [TextLine(float(a), float(b), float(c), float(d), e, float(f)) for a, b, c, d, e, f in lines]


_engines: dict[str, OcrEngine] = {}
_lock = threading.Lock()


def available_engines() -> list[str]:
    out = []
    try:
        import rapidocr_onnxruntime  # noqa: F401
        out.append("rapidocr")
    except Exception:
        pass
    if _find_tesseract():
        out.append("tesseract")
    return out


def get_engine(preference: str = "auto") -> OcrEngine:
    """preference: "auto" | "rapidocr" | "tesseract" | "none"."""
    if preference == "none":
        return OcrEngine()
    with _lock:
        avail = available_engines()
        order = {"auto": ["tesseract", "rapidocr"], "tesseract": ["tesseract", "rapidocr"],
                 "rapidocr": ["rapidocr", "tesseract"]}.get(preference, ["rapidocr", "tesseract"])
        for name in order:
            if name not in avail:
                continue
            if name in _engines:
                return _engines[name]
            try:
                eng: OcrEngine = _Tesseract(_find_tesseract() or "") if name == "tesseract" else _Rapid()
                _engines[name] = eng
                return eng
            except Exception:
                continue
    return OcrEngine()
