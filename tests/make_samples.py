"""Generate sample blank certificates for testing (fictional parish, sample data only).

Creates in samples/:
  baptism_certificate.pdf          digital (vector) A4 portrait
  baptism_certificate_scan.jpg     simulated flatbed scan, 300 dpi, slightly skewed
  baptism_certificate_photo.jpg    simulated phone photo: perspective, shadow, desk
  marriage_certificate.pdf         digital A4 landscape, cream paper, dark red print
  marriage_certificate_scan.jpg    simulated scan without DPI metadata
  *.truth.json                     the empty field areas that were drawn (mm)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / "docfill" / "fonts"
OUT = ROOT / "samples"

pdfmetrics.registerFont(TTFont("Serif", str(FONTS / "LiberationSerif-Regular.ttf")))
pdfmetrics.registerFont(TTFont("Serif-Bold", str(FONTS / "LiberationSerif-Bold.ttf")))
pdfmetrics.registerFont(TTFont("Serif-Italic", str(FONTS / "LiberationSerif-Italic.ttf")))
pdfmetrics.registerFont(TTFont("Script", str(FONTS / "PinyonScript-Regular.ttf")))


class Page:
    """Small helper: top-left origin in mm, records truth fields."""

    def __init__(self, c: canvas.Canvas, w_mm: float, h_mm: float):
        self.c, self.w, self.h = c, w_mm, h_mm
        self.truth: list[dict] = []

    def Y(self, y: float) -> float:
        return (self.h - y) * mm

    def text(self, x, y, s, font="Serif", size=11, color="#000000", anchor="left"):
        self.c.setFont(font, size)
        self.c.setFillColor(HexColor(color))
        if anchor == "center":
            self.c.drawCentredString(x * mm, self.Y(y), s)
        elif anchor == "right":
            self.c.drawRightString(x * mm, self.Y(y), s)
        else:
            self.c.drawString(x * mm, self.Y(y), s)
        return x + pdfmetrics.stringWidth(s, font, size) / mm

    def line(self, x0, y, x1, width=0.5, color="#000000", dotted=False, name=None, truth=True):
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(width)
        if dotted:
            self.c.setDash(0.6, 1.4)
        self.c.line(x0 * mm, self.Y(y), x1 * mm, self.Y(y))
        self.c.setDash()
        if truth and name:
            self.truth.append({"name": name, "kind": "line", "x": x0, "y": y - 6, "w": x1 - x0, "h": 6})

    def rect(self, x, y, w, h, width=0.6, color="#000000", fill=None, name=None):
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(width)
        if fill:
            self.c.setFillColor(HexColor(fill))
        self.c.rect(x * mm, self.Y(y + h), w * mm, h * mm, stroke=1, fill=1 if fill else 0)
        if name:
            self.truth.append({"name": name, "kind": "box", "x": x, "y": y, "w": w, "h": h})

    def labeled_line(self, x, y, label, x_end, size=11, color="#000000", dotted=False, font="Serif"):
        end = self.text(x, y, label, font=font, size=size, color=color)
        self.line(end + 2, y + 1.2, x_end, color=color, dotted=dotted, name=label.rstrip(":"))


def baptism(path: Path) -> list[dict]:
    w, h = 210, 297
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setTitle("Sample baptism certificate (blank)")
    p = Page(c, w, h)
    # decorative double frame
    p.rect(10, 10, 190, 277, width=1.6, color="#2b2b2b")
    p.rect(13, 13, 184, 271, width=0.4, color="#2b2b2b")
    p.text(105, 32, "Sample Parish of St. Example", font="Serif-Italic", size=13, anchor="center")
    p.text(105, 50, "Certificate of Baptism", font="Script", size=34, anchor="center")
    p.text(105, 60, "Taufschein", font="Serif", size=12, anchor="center", color="#444444")

    y = 80
    p.labeled_line(25, y, "Name of the child:", 185); y += 13
    end = p.text(25, y, "Date of birth:", size=11)
    p.line(end + 2, y + 1.2, 100, name="Date of birth")
    end = p.text(105, y, "Place of birth:", size=11)
    p.line(end + 2, y + 1.2, 185, name="Place of birth"); y += 13
    p.labeled_line(25, y, "Father:", 185); y += 13
    p.labeled_line(25, y, "Mother (maiden name):", 185); y += 13
    p.labeled_line(25, y, "Residence of the parents:", 185, dotted=True); y += 13
    end = p.text(25, y, "Date of baptism:", size=11)
    p.line(end + 2, y + 1.2, 100, name="Date of baptism")
    end = p.text(105, y, "Church:", size=11)
    p.line(end + 2, y + 1.2, 185, name="Church"); y += 13
    p.labeled_line(25, y, "Godparents:", 185); y += 10
    p.line(25, y + 1.2, 185, name="Godparents 2"); y += 13
    p.labeled_line(25, y, "Officiating minister:", 185); y += 14

    # checkboxes
    p.text(25, y, "Type of baptism:", size=11)
    p.rect(62, y - 3.8, 4.2, 4.2, width=0.5, name="Infant baptism")
    p.text(68, y, "Infant baptism", size=11)
    p.rect(105, y - 3.8, 4.2, 4.2, width=0.5, name="Adult baptism")
    p.text(111, y, "Adult baptism", size=11); y += 12

    # register table: label on top of each cell, empty below
    tx, ty, cw, th = 25, y, 160 / 3, 16
    for i, lab in enumerate(["Register volume", "Page", "Entry number"]):
        p.rect(tx + i * cw, ty, cw, th, width=0.6)
        p.text(tx + i * cw + 2, ty + 4.5, lab, size=8.5, color="#333333")
        p.truth.append({"name": lab, "kind": "cell", "x": tx + i * cw, "y": ty + 6, "w": cw, "h": th - 6})
    y = ty + th + 12

    # remarks box (multiline, empty)
    p.text(25, y, "Remarks:", size=11)
    p.rect(25, y + 2, 160, 20, width=0.5, name="Remarks")
    y += 31
    # place/date + signature
    p.labeled_line(25, y, "Place, date:", 95)
    p.line(115, y + 1.2, 185, name="Signature")
    p.text(150, y + 6, "Parish priest (signature)", size=8.5, anchor="center", color="#333333")
    c.showPage()
    c.save()
    return p.truth


def marriage(path: Path) -> list[dict]:
    w, h = 297, 210
    c = canvas.Canvas(str(path), pagesize=landscape(A4))
    c.setTitle("Sample marriage certificate (blank)")
    p = Page(c, w, h)
    red = "#7a1b1b"
    c.setFillColor(HexColor("#f6efdc"))
    c.rect(0, 0, w * mm, h * mm, stroke=0, fill=1)
    p.rect(8, 8, 281, 194, width=1.2, color=red)
    p.text(148.5, 30, "Marriage Certificate", font="Serif-Bold", size=26, anchor="center", color=red)
    p.text(148.5, 39, "Sample Parish of St. Example – Register of Marriages", font="Serif-Italic", size=11,
           anchor="center", color=red)
    # table: header row + 6 rows, 3 columns (label | groom | bride)
    x0, y0 = 20, 50
    cols = [70, 93.5, 93.5]
    rh = 11
    rows = ["Full name", "Date of birth", "Place of birth", "Residence", "Father", "Mother"]
    xs = [x0, x0 + cols[0], x0 + cols[0] + cols[1], x0 + sum(cols)]
    total_h = rh * (len(rows) + 1)
    c.setStrokeColor(HexColor(red))
    c.setLineWidth(0.7)
    for i in range(len(rows) + 2):
        yy = y0 + i * rh
        c.line(xs[0] * mm, p.Y(yy), xs[-1] * mm, p.Y(yy))
    for xx in xs:
        c.line(xx * mm, p.Y(y0), xx * mm, p.Y(y0 + total_h))
    p.text(xs[1] + cols[1] / 2, y0 + 7.5, "Groom", font="Serif-Bold", size=11, color=red, anchor="center")
    p.text(xs[2] + cols[2] / 2, y0 + 7.5, "Bride", font="Serif-Bold", size=11, color=red, anchor="center")
    for r, lab in enumerate(rows):
        yy = y0 + (r + 1) * rh
        p.text(xs[0] + 2.5, yy + 7.3, lab, size=10.5, color=red)
        for ci in (1, 2):
            p.truth.append({"name": f"{lab} ({'groom' if ci == 1 else 'bride'})", "kind": "cell",
                            "x": xs[ci], "y": yy, "w": cols[ci], "h": rh})
    y = y0 + total_h + 14
    end = p.text(20, y, "Date of marriage:", size=11, color=red)
    p.line(end + 2, y + 1.2, 140, color=red, name="Date of marriage")
    end = p.text(150, y, "Church:", size=11, color=red)
    p.line(end + 2, y + 1.2, 277, color=red, name="Church"); y += 13
    end = p.text(20, y, "Witnesses:", size=11, color=red)
    p.line(end + 2, y + 1.2, 140, color=red, name="Witness 1")
    p.line(150, y + 1.2, 277, color=red, name="Witness 2"); y += 13
    end = p.text(20, y, "Officiant:", size=11, color=red)
    p.line(end + 2, y + 1.2, 140, color=red, name="Officiant")
    end = p.text(150, y, "Place, date:", size=11, color=red)
    p.line(end + 2, y + 1.2, 277, color=red, name="Place, date")
    c.showPage()
    c.save()
    return p.truth


def raster(pdf: Path, dpi: int) -> np.ndarray:
    doc = pymupdf.open(pdf)
    pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1].copy()
    return img


def simulate_scan(img: np.ndarray, angle: float, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    out = cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=(250, 250, 250))
    out = cv2.GaussianBlur(out, (3, 3), 0.7)
    noise = rng.normal(0, 4, out.shape)
    out = np.clip(out.astype(np.float32) * 0.97 + 4 + noise, 0, 255).astype(np.uint8)
    return out


def simulate_photo(img: np.ndarray, seed: int = 2) -> np.ndarray:
    """Physically correct phone photo: pinhole camera looking at the page at an angle."""
    rng = np.random.default_rng(seed)
    h, w = img.shape[:2]
    W, H = 3000, 4000                      # 12 MP portrait photo
    f = 3200.0                             # focal length in pixels (~ 26 mm equivalent)
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    ax, ay, az = np.radians([24, -9, 4])   # camera tilt
    Rx = np.array([[1, 0, 0], [0, np.cos(ax), -np.sin(ax)], [0, np.sin(ax), np.cos(ax)]])
    Ry = np.array([[np.cos(ay), 0, np.sin(ay)], [0, 1, 0], [-np.sin(ay), 0, np.cos(ay)]])
    Rz = np.array([[np.cos(az), -np.sin(az), 0], [np.sin(az), np.cos(az), 0], [0, 0, 1]])
    R = Rz @ Ry @ Rx
    t = np.array([0.0, 10.0, 470.0])       # page centre 47 cm in front of the lens (mm)
    # page pixel -> page plane mm (centred)
    s_mm = 210.0 / w
    A = np.array([[s_mm, 0, -w * s_mm / 2], [0, s_mm, -h * s_mm / 2], [0, 0, 1]])
    Hm = K @ np.column_stack([R[:, 0], R[:, 1], t]) @ A
    desk = np.zeros((H, W, 3), np.uint8)
    desk[:] = (60, 85, 110)
    desk = np.clip(desk + rng.normal(0, 8, desk.shape), 0, 255).astype(np.uint8)
    warped = cv2.warpPerspective(img, Hm, (W, H), flags=cv2.INTER_CUBIC, borderValue=(0, 0, 0))
    mask = cv2.warpPerspective(np.full((h, w), 255, np.uint8), Hm, (W, H))
    out = np.where(mask[:, :, None] > 0, warped, desk)
    grad = np.linspace(1.05, 0.72, W, dtype=np.float32)[None, :, None]
    out = np.clip(out.astype(np.float32) * grad, 0, 255).astype(np.uint8)
    out = cv2.GaussianBlur(out, (3, 3), 0.8)
    return out


def main() -> None:
    OUT.mkdir(exist_ok=True)
    b_pdf = OUT / "baptism_certificate.pdf"
    m_pdf = OUT / "marriage_certificate.pdf"
    truth_b = baptism(b_pdf)
    truth_m = marriage(m_pdf)
    for name, truth, size in (("baptism_certificate", truth_b, [210, 297]),
                              ("marriage_certificate", truth_m, [297, 210])):
        (OUT / f"{name}.truth.json").write_text(json.dumps({"page_mm": size, "fields": truth}, indent=1))

    from PIL import Image
    scan = simulate_scan(raster(b_pdf, 300), angle=1.1)
    Image.fromarray(scan[:, :, ::-1]).save(OUT / "baptism_certificate_scan.jpg", dpi=(300, 300), quality=92)
    photo = simulate_photo(raster(b_pdf, 200))
    cv2.imwrite(str(OUT / "baptism_certificate_photo.jpg"), photo, [cv2.IMWRITE_JPEG_QUALITY, 90])
    mscan = simulate_scan(raster(m_pdf, 250), angle=-0.6, seed=5)
    cv2.imwrite(str(OUT / "marriage_certificate_scan.jpg"), mscan, [cv2.IMWRITE_JPEG_QUALITY, 92])
    print("Samples written to", OUT)


if __name__ == "__main__":
    sys.exit(main())
