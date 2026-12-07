"""Load PDFs and images into page rasters at the working resolution."""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np
import pymupdf
from PIL import Image, ImageOps

from .. import config

Image.MAX_IMAGE_PIXELS = 300_000_000

try:  # iPhone photos (HEIC) – optional dependency
    from pillow_heif import register_heif_opener
    register_heif_opener()
except Exception:  # noqa: BLE001
    pass


class IngestError(ValueError):
    pass


@dataclass
class PageRaster:
    image: np.ndarray                 # BGR uint8
    dpi: float                        # pixels per inch of `image`
    width_mm: float | None = None     # known physical size (PDF), else None
    height_mm: float | None = None
    pdf_page: int | None = None       # index in the source PDF
    digital: bool = False             # PDF page with real text/vector content
    source_kind: str = "image"        # "pdf" | "image"
    pdf_text: list[dict] = field(default_factory=list)  # text spans from digital PDF (px)
    pdf_widgets: list[dict] = field(default_factory=list)  # existing AcroForm fields (mm)


def _pil_to_bgr(img: Image.Image) -> np.ndarray:
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.alpha_composite(img)
        img = bg
    img = img.convert("RGB")
    arr = np.asarray(img, dtype=np.uint8)
    return arr[:, :, ::-1].copy()


def _load_pdf(data: bytes) -> list[PageRaster]:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise IngestError(f"Could not open PDF: {exc}") from exc
    if doc.needs_pass:
        raise IngestError("This PDF is password protected. Please remove the password first.")
    if doc.page_count == 0:
        raise IngestError("The PDF has no pages.")
    pages: list[PageRaster] = []
    for pno in range(min(doc.page_count, 50)):
        page = doc[pno]
        rect = page.rect
        w_mm = rect.width * config.MM_PER_PT
        h_mm = rect.height * config.MM_PER_PT
        dpi = float(config.WORK_DPI)
        longest_in = max(rect.width, rect.height) / 72.0
        if longest_in * dpi > config.MAX_RASTER_SIDE:
            dpi = config.MAX_RASTER_SIDE / longest_in
        pix = page.get_pixmap(dpi=int(dpi), alpha=False, colorspace=pymupdf.csRGB)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1].copy()
        real_dpi = pix.width / (rect.width / 72.0)

        text_dict = page.get_text("dict")
        spans = []
        scale = real_dpi / 72.0
        for block in text_dict.get("blocks", []):
            for line in block.get("lines", []):
                for sp in line.get("spans", []):
                    t = sp.get("text", "").strip()
                    if not t:
                        continue
                    x0, y0, x1, y1 = sp["bbox"]
                    c = sp.get("color", 0)
                    spans.append({
                        "x": x0 * scale, "y": y0 * scale, "w": (x1 - x0) * scale, "h": (y1 - y0) * scale,
                        "text": t, "size_pt": float(sp.get("size", 0)), "font_name": sp.get("font", ""),
                        "color": f"#{(c >> 16) & 255:02x}{(c >> 8) & 255:02x}{c & 255:02x}",
                        "origin_y": sp.get("origin", (0, y1))[1] * scale,
                    })
        has_vector = bool(spans) or len(page.get_drawings()) > 0
        images = page.get_images(full=True)
        # A page that is one big image and nothing else is a scan inside a PDF.
        digital = has_vector or not images
        widgets = []
        for wdg in page.widgets() or []:
            r = wdg.rect
            widgets.append({
                "name": wdg.field_name or "", "x": r.x0 * config.MM_PER_PT, "y": r.y0 * config.MM_PER_PT,
                "w": r.width * config.MM_PER_PT, "h": r.height * config.MM_PER_PT,
                "type": wdg.field_type_string, "size": float(wdg.text_fontsize or 0),
                "value": wdg.field_value if isinstance(wdg.field_value, str) else "",
            })
        pages.append(PageRaster(image=img, dpi=real_dpi, width_mm=w_mm, height_mm=h_mm, pdf_page=pno,
                                digital=digital, source_kind="pdf", pdf_text=spans, pdf_widgets=widgets))
    return pages


def _load_image(data: bytes) -> list[PageRaster]:
    try:
        img = Image.open(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise IngestError("This file is not a readable image (use PDF, JPG, PNG, TIFF or HEIC).") from exc
    pages = []
    n = getattr(img, "n_frames", 1)
    for i in range(min(n, 50)):
        if n > 1:
            img.seek(i)
        frame = img.copy()
        dpi_info = frame.info.get("dpi") or img.info.get("dpi")
        dpi = None
        if dpi_info:
            try:
                d = float(dpi_info[0])
                if 70 <= d <= 2400 and abs(d - 72) > 0.5 and abs(d - 96) > 0.5:
                    dpi = d  # 72/96 are screen defaults, not real scan resolutions
            except (TypeError, ValueError, IndexError):
                dpi = None
        bgr = _pil_to_bgr(frame)
        if min(bgr.shape[:2]) < 200:
            raise IngestError("The image is too small to analyse (needs at least 200 pixels per side).")
        pages.append(PageRaster(image=bgr, dpi=dpi or 0.0, source_kind="image"))
    return pages


def combine_files(items: list[tuple[str, bytes]]) -> tuple[str, bytes]:
    """Several scanned pages (one file each) -> one multi-page file, pages in the given order.
    Images become a multi-page TIFF (each page keeps its photo/scan treatment), PDFs are merged."""
    items = [(n, d) for n, d in items if d]
    if not items:
        raise IngestError("No file received.")
    if len(items) == 1:
        return items[0]
    is_pdf = [d[:5].startswith(b"%PDF") or n.lower().endswith(".pdf") for n, d in items]
    if all(is_pdf):
        out = pymupdf.open()
        for n, d in items:
            try:
                out.insert_pdf(pymupdf.open(stream=d, filetype="pdf"))
            except Exception as exc:  # noqa: BLE001
                raise IngestError(f"Could not open {n}: {exc}") from exc
        return "pages.pdf", out.tobytes(garbage=3, deflate=True)
    if any(is_pdf):
        raise IngestError("Please choose either PDF files or image files for one form, not both.")
    frames, dpi = [], None
    for n, d in items:
        try:
            im = Image.open(io.BytesIO(d))
        except Exception as exc:  # noqa: BLE001
            raise IngestError(f"{n} is not a readable image.") from exc
        dpi = dpi or im.info.get("dpi")
        frames.append(ImageOps.exif_transpose(im).convert("RGB"))
    buf = io.BytesIO()
    extra = {"dpi": dpi} if dpi else {}
    frames[0].save(buf, "TIFF", save_all=True, append_images=frames[1:], compression="tiff_deflate", **extra)
    return "pages.tif", buf.getvalue()


def load_document(data: bytes, filename: str) -> list[PageRaster]:
    if not data:
        raise IngestError("The file is empty.")
    if len(data) > 200 * 1024 * 1024:
        raise IngestError("The file is larger than 200 MB.")
    head = data[:5]
    if head.startswith(b"%PDF") or filename.lower().endswith(".pdf"):
        return _load_pdf(data)
    return _load_image(data)
