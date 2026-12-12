"""Automated tests: detection accuracy on the sample certificates, exact PDF output,
text placement, printer calibration and storage round trips.

Run:  python -m pytest -q tests
(The samples are generated automatically if missing.)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DOCFILL_DATA", tempfile.mkdtemp(prefix="docfill-test-"))

from docfill import render, storage  # noqa: E402
from docfill.imaging.analyze import analyze_file  # noqa: E402
from docfill.models import normalize_fields  # noqa: E402

CASES = [
    ("baptism_certificate.pdf", "baptism_certificate", 0.6, 1.0),
    ("baptism_certificate_scan.jpg", "baptism_certificate", 1.0, 0.95),
    ("baptism_certificate_photo.jpg", "baptism_certificate", 1.5, 0.9),
    ("marriage_certificate.pdf", "marriage_certificate", 0.6, 1.0),
    ("marriage_certificate_scan.jpg", "marriage_certificate", 1.0, 0.95),
]


@pytest.fixture(scope="session", autouse=True)
def samples() -> None:
    if not (SAMPLES / "baptism_certificate_photo.jpg").exists():
        subprocess.check_call([sys.executable, str(ROOT / "tests" / "make_samples.py")])


_cache: dict[str, object] = {}


def analysed(name: str):
    if name not in _cache:
        _cache[name] = analyze_file((SAMPLES / name).read_bytes(), name, {"ocr": "rapidocr"})
    return _cache[name]


def _matches(truth: dict, field: dict, tol: float) -> bool:
    """Same entry area: bottom edge within tol mm, horizontal overlap ≥ 80 %."""
    t_bottom = truth["y"] + truth["h"]
    f_bottom = field["y"] + field["h"]
    ov = min(truth["x"] + truth["w"], field["x"] + field["w"]) - max(truth["x"], field["x"])
    if truth["kind"] == "line":
        return abs(t_bottom - f_bottom) <= tol + 0.4 and ov >= 0.8 * min(truth["w"], field["w"])
    # boxes / cells: every edge close
    return (abs(truth["x"] - field["x"]) <= tol + 1 and abs(truth["y"] - field["y"]) <= tol + 1
            and abs(t_bottom - f_bottom) <= tol + 1 and ov >= 0.8 * truth["w"])


@pytest.mark.parametrize("name,truth_name,tol,min_recall", CASES)
def test_detection(name: str, truth_name: str, tol: float, min_recall: float) -> None:
    truth = json.loads((SAMPLES / f"{truth_name}.truth.json").read_text())
    res = analysed(name)
    page = res.pages[0]
    assert (round(page.width_mm), round(page.height_mm)) == tuple(truth["page_mm"]), "page size"
    fields = [f for f in res.fields if f["page"] == 0]
    found = sum(1 for t in truth["fields"] if any(_matches(t, f, tol) for f in fields))
    recall = found / len(truth["fields"])
    false_pos = sum(1 for f in fields if not any(_matches(t, f, tol + 1) for t in truth["fields"]))
    print(f"{name}: recall {recall:.0%} ({found}/{len(truth['fields'])}), extra fields {false_pos}")
    assert recall >= min_recall
    assert false_pos <= 2


def test_labels_named_from_text() -> None:
    res = analysed("marriage_certificate.pdf")
    names = {f["name"] for f in res.fields}
    assert "Full name (Groom)" in names and "Mother (Bride)" in names
    assert "Date of marriage" in names


def _export(template_name: str, sample: str, values_by_name: dict[str, str], mode: str = "full",
            transform: render.Transform | None = None) -> tuple[bytes, list[dict]]:
    res = analysed(sample)
    data = (SAMPLES / sample).read_bytes()
    tpl = storage.create_template(template_name, "Test", sample, data, res, {})
    fields = normalize_fields(tpl["fields"], len(tpl["pages"]))
    values = {f["id"]: values_by_name[f["name"]] for f in fields if f["name"] in values_by_name}
    pdf = render.render_pdf(storage.page_sources(tpl), fields, values, mode=mode, transform=transform)
    return pdf, fields


def test_pdf_exact_size_and_text_position() -> None:
    vals = {"Father": "Peter Muster", "Church": "St. Example", "Remarks": "Line one of a remark that is long enough to wrap " * 3}
    pdf, fields = _export("pos", "baptism_certificate.pdf", vals)
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    page = doc[0]
    assert abs(page.rect.width - 595.28) < 0.05 and abs(page.rect.height - 841.89) < 0.05  # A4 exactly
    spans = [s for b in page.get_text("dict")["blocks"] for ln in b.get("lines", []) for s in ln["spans"]]
    mm = 25.4 / 72
    for name in ("Father", "Church"):
        f = next(x for x in fields if x["name"] == name)
        sp = next(s for s in spans if s["text"] == vals[name])
        baseline = sp["origin"][1] * mm
        expected = f["y"] + f["h"] - f["baseline_offset"]
        assert abs(baseline - expected) < 0.15, (name, baseline, expected)
        assert abs(sp["origin"][0] * mm - (f["x"] + f["padding"])) < 0.15
    # multiline text stays inside its box
    f = next(x for x in fields if x["name"] == "Remarks")
    rem = [s for s in spans if "remark" in s["text"]]
    assert len(rem) >= 2
    for s in rem:
        x0, y0, x1, y1 = (v * mm for v in s["bbox"])
        assert f["x"] - 0.1 <= x0 and x1 <= f["x"] + f["w"] + 0.1 and f["y"] - 0.1 <= y0 and y1 <= f["y"] + f["h"] + 0.3


def test_text_only_mode_has_no_background() -> None:
    pdf, _ = _export("textonly", "baptism_certificate_scan.jpg", {"Father": "Peter Muster"}, mode="text_only")
    page = pymupdf.open(stream=pdf, filetype="pdf")[0]
    assert not page.get_images()
    assert "Peter Muster" in page.get_text()
    assert len(page.get_drawings()) == 0


def test_scan_background_is_300dpi() -> None:
    pdf, _ = _export("bg", "baptism_certificate_scan.jpg", {})
    page = pymupdf.open(stream=pdf, filetype="pdf")[0]
    xref = page.get_images()[0][0]
    info = page.parent.extract_image(xref)
    dpi = info["width"] / (page.rect.width / 72)
    assert abs(dpi - 300) < 1


def test_printer_calibration_roundtrip() -> None:
    # Simulated printer: shifts by +0.8 / -0.5 mm and scales by 99.8 % / 100.2 %.
    sx, sy, dx, dy = 0.998, 1.002, 0.8, -0.5
    w, h = 210.0, 297.0
    meas = dict(ax=20 * sx + dx, ay=20 * sy + dy, cx=(w - 20) * sx + dx, cy=(h - 20) * sy + dy)
    tf = render.transform_from_measurements(w, h, **meas)
    for x, y in ((30.0, 40.0), (180.0, 270.0)):
        px, py = tf.x(x) * sx + dx, tf.y(y) * sy + dy   # compensated position after the printer error
        assert abs(px - x) < 0.01 and abs(py - y) < 0.01


def test_calibration_rejects_nonsense() -> None:
    with pytest.raises(ValueError):
        render.transform_from_measurements(210, 297, 20, 20, 100, 150)


def test_png_export_dpi() -> None:
    pdf, _ = _export("png", "marriage_certificate.pdf", {"Church": "St. Example"})
    png = render.rasterize(pdf, 300, "png")[0]
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(png))
    assert abs(im.size[0] - 3508) <= 1 and abs(im.size[1] - 2480) <= 1  # A4 landscape at 300 dpi
    assert round(im.info["dpi"][0]) == 300


def test_register_roundtrip_and_reuse() -> None:
    from docfill import register
    bap = analysed("baptism_certificate.pdf")
    mar = analysed("marriage_certificate.pdf")
    t_b = storage.create_template("Baptism", "Baptism certificate", "b.pdf", (SAMPLES / "baptism_certificate.pdf").read_bytes(), bap, {})
    t_m = storage.create_template("Marriage", "Marriage certificate", "m.pdf", (SAMPLES / "marriage_certificate.pdf").read_bytes(), mar, {})
    by_name = {f["name"]: f["id"] for f in t_b["fields"]}
    rec = register.create(t_b, "", {by_name["Name of the child"]: "Lukas Beispiel", by_name["Date of birth"]: "01.01.1998",
                                    by_name["Place of birth"]: "Bern", by_name["Father"]: "Peter Beispiel"})
    assert rec["title"] == "Lukas Beispiel"
    assert register.search("beispiel bern")[0]["id"] == rec["id"]
    assert register.suggest("Father (Groom)", "pet")[0]["value"] == "Peter Beispiel"
    # copy the baptism record into the groom column of the marriage form
    mapped = register.map_values(register.get(rec["id"]), t_m, "Groom")
    names = {f["id"]: f["name"] for f in t_m["fields"]}
    got = {names[k]: v for k, v in mapped.items()}
    assert got == {"Full name (Groom)": "Lukas Beispiel", "Date of birth (Groom)": "01.01.1998",
                   "Place of birth (Groom)": "Bern", "Father (Groom)": "Peter Beispiel"}
    # duplicate, print tracking, CSV export
    copy = register.duplicate(rec["id"], t_b)
    assert copy["values"] == register.get(rec["id"])["values"] and copy["id"] != rec["id"]
    register.mark_printed(rec["id"])
    assert register.get(rec["id"])["print_count"] == 1
    csv_text = register.export_csv().decode("utf-8-sig")
    assert "Name of the child" in csv_text.splitlines()[0] and "Lukas Beispiel" in csv_text
    register.delete(copy["id"])
    with pytest.raises(register.NotFound):
        register.get(copy["id"])


# ------------------------------------------------------------- scanner (WIA) with a fake device
class _Prop:
    def __init__(self, value=0, maximum=None):
        self.Value, self.SubTypeMax = value, maximum


class _Props:
    def __init__(self, props):
        self.props = props

    def __call__(self, key):
        return self.props.setdefault(str(key), _Prop())


class _FakeItem:
    def __init__(self):
        self.Properties = _Props({"6151": _Prop(0, 2550), "6152": _Prop(0, 3507)})  # 216 x 297 mm glass
        self.formats = []

    def Transfer(self, fmt):  # noqa: N802 - WIA naming
        from docfill import scanner
        self.formats.append(fmt)
        if fmt == scanner.FMT_PNG:
            raise RuntimeError("format not supported")  # driver without PNG -> BMP fallback
        from PIL import Image as _I
        import io as _io
        w, h = self.Properties("6151").Value, self.Properties("6152").Value
        buf = _io.BytesIO()
        _I.new("RGB", (w, h), (250, 250, 250)).save(buf, "BMP")
        return type("Img", (), {"FileData": type("FD", (), {"BinaryData": buf.getvalue()})()})()


def _fake_manager(item):
    device = type("Dev", (), {"Items": type("Items", (), {"Item": staticmethod(lambda i: item)})()})()
    info = type("Info", (), {"Type": 1, "DeviceID": "dev-1", "Properties": _Props({"Name": _Prop("Office MFP")}),
                             "Connect": staticmethod(lambda: device)})()
    infos = type("Infos", (), {"Count": 1, "Item": staticmethod(lambda i: info)})()
    return lambda: type("DM", (), {"DeviceInfos": infos})()


def test_scanner_wia_flow_with_fake_device() -> None:
    import io as _io
    from PIL import Image as _I
    from docfill import scanner
    item = _FakeItem()
    assert scanner.list_scanners(factory=_fake_manager(item)) == [{"id": "dev-1", "name": "Office MFP"}]
    jpg = scanner.scan("dev-1", (210.0, 297.0), 300, True, factory=_fake_manager(item))
    im = _I.open(_io.BytesIO(jpg))
    assert im.size == (2480, 3507)            # A4 width; height clamped to the scanner's maximum
    assert round(im.info["dpi"][0]) == 300
    assert item.Properties("6146").Value == scanner.INTENT_COLOR
    assert item.Properties("6147").Value == 300 and item.Properties("6149").Value == 0
    assert item.formats == [scanner.FMT_PNG, scanner.FMT_BMP]
    with pytest.raises(scanner.ScanError):
        scanner.scan("other-device", factory=_fake_manager(item))


def test_updater_with_fake_github(tmp_path, monkeypatch):
    """Check → download (size + sha256) → install (silent setup + quit) → register backed up."""
    import hashlib, http.server, json as _json, threading
    from docfill import config, updater
    payload = b"MZ-fake-setup-" * 5000
    good = "sha256:" + hashlib.sha256(payload).hexdigest()
    digest = {"v": good}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path.endswith("/releases/latest"):
                body = _json.dumps({"tag_name": "v9.0.1", "body": "New: scanner", "html_url": "https://x",
                                    "assets": [{"name": "DocFill-9.0.1-Setup.exe", "size": len(payload), "digest": digest["v"],
                                                "browser_download_url": f"http://127.0.0.1:{srv.server_port}/dl"}]}).encode()
            elif self.path == "/dl":
                body = payload
            else:
                self.send_response(404); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(updater, "API", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setattr(updater, "_TEST_API", True)
    monkeypatch.setenv("DOCFILL_UPDATE_REPO", "someone/docfill-updates")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "register.db").write_bytes(b"db")

    assert updater.parse_version("v1.10.0") > updater.parse_version("1.9.9")
    info = updater.check()
    assert info["available"] and info["latest"] == "9.0.1" and info["notes"] == "New: scanner"

    def wait():
        for _ in range(100):
            if updater.STATE["phase"] != "downloading":
                return updater.STATE["phase"]
            time.sleep(0.05)
    digest["v"] = "sha256:" + "0" * 64            # damaged file must be refused
    updater.check(); updater.start_download(); assert wait() == "error" and "damaged" in updater.STATE["error"]
    digest["v"] = good
    updater.check(); updater.start_download(); assert wait() == "ready"
    assert Path(updater.STATE["file"]).read_bytes() == payload

    launched, quit_ = [], threading.Event()
    updater.install(launch=launched.append, quit_app=quit_.set)
    assert launched[0][0] == updater.STATE["file"] and "/SILENT" in launched[0]
    assert quit_.wait(3) and len(list((tmp_path / "backups").glob("register-before-update-*.db"))) == 1

    monkeypatch.delenv("DOCFILL_UPDATE_REPO"); monkeypatch.setattr(updater, "REPO_FILE", tmp_path / "none.txt")
    assert updater.check()["configured"] is False
    srv.shutdown()


def test_signature_and_stamp(tmp_path):
    """Ink is cut out of a scan (paper transparent, scanner edge dropped), placed per form and drawn
    only while ticked; the printer correction moves it like the text."""
    import io

    import cv2
    import numpy as np
    from fastapi.testclient import TestClient
    from PIL import Image

    from docfill import server, sigstamp

    page = np.full((3508, 2480, 3), (236, 240, 242), np.uint8)          # off-white paper
    page[:, :25] = (60, 60, 60)                                          # dark scanner edge
    cv2.putText(page, "D. Prenkaj", (900, 1500), cv2.FONT_HERSHEY_SCRIPT_COMPLEX, 6, (150, 60, 20), 12, cv2.LINE_AA)
    ok, jpg = cv2.imencode(".jpg", page, [cv2.IMWRITE_JPEG_QUALITY, 92])
    c = TestClient(server.app)
    st = c.post("/api/sigstamp/signature", files={"file": ("scan.jpg", jpg.tobytes(), "image/jpeg")}).json()
    assert st["signature"]["present"] and not st["stamp"]["present"]
    with Image.open(sigstamp.path("signature")) as im:
        assert im.mode == "RGBA"
        a = np.asarray(im)[..., 3]
        rgb = np.asarray(im)[..., :3][a > 200]
        assert im.width < 1500 and im.width > 3 * im.height          # cropped to the ink, edge dropped
        assert (a == 0).mean() > 0.4                                    # paper is transparent
        assert rgb[:, 2].mean() > rgb[:, 0].mean() + 40                 # blue ink stays blue (RGB)
    assert c.post("/api/sigstamp/stamp", files={"file": ("x.png", b"", "image/png")}).status_code == 400

    tpl = storage.list_templates()[0] if storage.list_templates() else None
    if tpl is None:
        pytest.skip("no template")
    tid = tpl["id"]
    cfg = {"on": True, "items": {"signature": {"page": 0, "x": 120, "y": 250, "w": 50, "h": 12}}}
    t = c.put(f"/api/templates/{tid}", json={"sigstamp": cfg}).json()
    assert t["sigstamp"]["on"] and t["sigstamp"]["items"]["signature"]["x"] == 120
    pdf = c.post("/api/export", json={"template_id": tid, "values": {}, "mode": "text_only", "format": "pdf"}).content
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    infos = doc[0].get_image_info()
    assert len(infos) == 1
    x0, y0, x1, y1 = infos[0]["bbox"]
    assert abs(x0 * 25.4 / 72 - 120) < 1 and abs(x1 * 25.4 / 72 - 170) < 1
    off = c.post("/api/export", json={"template_id": tid, "values": {}, "mode": "text_only", "format": "pdf",
                                      "sigstamp": {"on": False, "items": cfg["items"]}}).content
    assert len(pymupdf.open(stream=off, filetype="pdf")[0].get_image_info()) == 0
    c.put(f"/api/templates/{tid}", json={"sigstamp": {"on": False, "items": {}}})
    assert c.delete("/api/sigstamp/signature").json()["signature"]["present"] is False


def test_update_launch_command():
    """1.4.0 passed a list to Popen, so the Setup call reached cmd as start \\"\\" … and failed."""
    from docfill import updater
    line = updater._detached_command([r"C:\Users\Leo Test\AppData\Local\DocFill\updates\DocFill-1.4.2-Setup.exe", "/SILENT"])
    assert line == r'cmd /c ping -n 4 127.0.0.1 >nul & "C:\Users\Leo Test\AppData\Local\DocFill\updates\DocFill-1.4.2-Setup.exe" /SILENT'
    assert '\\"' not in line


def test_signature_rotation():
    """A turned stamp keeps its centre; the drawn box is the turned outline."""
    from docfill import sigstamp
    assert sigstamp.clean_config({"on": 1, "items": {"stamp": {"x": 10, "y": 10, "w": 40, "h": 20, "rot": 270}}}, 1)["items"]["stamp"]["rot"] == -90
    x, y, w, h = sigstamp.rotated_box(10, 10, 40, 20, 90)
    assert (round(x, 6), round(y, 6), round(w, 6), round(h, 6)) == (20, 0, 20, 40)
    import io
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGBA", (40, 20), (0, 0, 255, 255)).save(buf, "PNG")
    with Image.open(io.BytesIO(sigstamp._rotated(buf.getvalue(), 90))) as im:
        assert im.size == (20, 40)
