"""Local web server (FastAPI). Listens on 127.0.0.1 only – nothing leaves the computer."""
from __future__ import annotations

import re
import threading
import traceback
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import config, register, render, scanner, sigstamp, storage, updater
from .fonts import registry
from .imaging import analyze as analyzer
from .imaging import ocr, typography
from .models import new_id, normalize_fields

app = FastAPI(title=config.APP_NAME, version=config.VERSION, docs_url=None, redoc_url=None)


# ------------------------------------------------------------------ guards
@app.middleware("http")
async def local_only(request: Request, call_next):
    # Block cross-site requests from other web pages open in the browser.
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        host = request.headers.get("host", "")
        if origin and not re.match(rf"^https?://{re.escape(host)}$", origin):
            return JSONResponse({"detail": "Cross-origin request blocked."}, status_code=403)
    return await call_next(request)


@app.exception_handler(storage.NotFound)
@app.exception_handler(register.NotFound)
async def _not_found(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse({"detail": "Not found."}, status_code=404)


@app.exception_handler(ValueError)
async def _bad_request(_: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(Exception)
async def _server_error(_: Request, exc: Exception) -> JSONResponse:
    traceback.print_exc()
    return JSONResponse({"detail": f"Unexpected error: {exc}"}, status_code=500)


def _safe_filename(name: str, ext: str) -> str:
    base = re.sub(r"[^\w\s.-]", "", name, flags=re.UNICODE).strip() or "document"
    return f"{base[:80]}.{ext}"


# ------------------------------------------------------------------- basics
@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"app": config.APP_NAME, "version": config.VERSION, "data_dir": str(config.DATA_DIR),
            "ocr_engines": ocr.available_engines()}


# The window pings while it is open; the desktop app quits a while after it was closed.
LAST_PING = {"t": 0.0, "bye": 0.0}


@app.post("/api/ping")
def ping(bye: int = 0) -> dict[str, Any]:
    import time
    if bye:
        LAST_PING["bye"] = time.time()
    else:
        LAST_PING["t"] = time.time()
        LAST_PING["bye"] = 0.0
    return {"ok": True}


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return storage.get_settings()


@app.put("/api/settings")
def put_settings(patch: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return storage.save_settings(patch)


# -------------------------------------------------------------------- fonts
@app.get("/api/fonts")
def list_fonts() -> list[dict[str, Any]]:
    return registry.public_list()


@app.get("/api/fonts/{font_id}/file")
def font_file(font_id: str) -> FileResponse:
    f = registry.get(font_id)
    ext = Path(f["path"]).suffix.lower()
    media = {".ttf": "font/ttf", ".otf": "font/otf", ".ttc": "font/collection"}.get(ext, "application/octet-stream")
    return FileResponse(f["path"], media_type=media, headers={"Cache-Control": "max-age=86400"})


@app.post("/api/fonts")
async def upload_font(file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    f = registry.add_user_font(file.filename or "font.ttf", data)
    return {k: v for k, v in f.items() if k != "path"}


# ------------------------------------------------------------------ scanner
_SCAN = {"busy": False, "last": None}
_SCAN_LOCK = threading.Lock()


@app.get("/api/scanners")
def scanners() -> dict[str, Any]:
    """Polled every few seconds by the window to notice a scanner being switched on or off.
    While a scan runs, the last answer is returned so the device is not disturbed."""
    if _SCAN["busy"] and _SCAN["last"] is not None:
        return _SCAN["last"]
    with _SCAN_LOCK:
        _SCAN["last"] = scanner.status()
    return _SCAN["last"]


@app.post("/api/scan")
def scan_page(body: dict[str, Any] = Body(default={})) -> Response:
    name = str(body.get("paper") or "A4")
    w, h = config.PAPER_SIZES.get(name, config.PAPER_SIZES["A4"])
    if body.get("orientation") == "l":
        w, h = h, w
    _SCAN["busy"] = True
    try:
        with _SCAN_LOCK:
            jpg = scanner.scan(str(body.get("scanner") or ""), (w, h), int(body.get("dpi") or 300),
                               bool(body.get("color", True)))
    except scanner.ScanError as exc:
        raise ValueError(str(exc)) from exc
    finally:
        _SCAN["busy"] = False
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------- signature and stamp
@app.get("/api/sigstamp")
def sigstamp_status() -> dict[str, Any]:
    return sigstamp.status()


@app.get("/api/sigstamp/{kind}/image")
def sigstamp_image(kind: str) -> FileResponse:
    p = sigstamp.path(kind)
    if not p.exists():
        raise storage.NotFound(kind)
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.post("/api/sigstamp/{kind}")
async def sigstamp_upload(kind: str, file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    return sigstamp.save(kind, data, file.filename or "")


@app.delete("/api/sigstamp/{kind}")
def sigstamp_delete(kind: str) -> dict[str, Any]:
    sigstamp.delete(kind)
    return sigstamp.status()


# ------------------------------------------------------------------ updates
@app.get("/api/update/check")
def update_check() -> dict[str, Any]:
    return updater.check()


@app.get("/api/update/status")
def update_status() -> dict[str, Any]:
    return updater.status()


@app.post("/api/update/download")
def update_download() -> dict[str, Any]:
    try:
        return updater.start_download()
    except updater.UpdateError as exc:
        raise ValueError(str(exc)) from exc


@app.post("/api/update/install")
def update_install() -> dict[str, Any]:
    try:
        return updater.install()
    except updater.UpdateError as exc:
        raise ValueError(str(exc)) from exc


# ----------------------------------------------------------------- analysis
@app.post("/api/analyze")
def analyze_upload(file: list[UploadFile] = File(...), name: str = Form(""), doc_type: str = Form("Other"),
                   options: str = Form("{}")) -> dict[str, Any]:
    """One form from one file – or from several files, one page each (e.g. two scans)."""
    import json
    from .imaging.ingest import combine_files
    first_name = file[0].filename or "upload"
    fname, data = combine_files([(f.filename or "upload", f.file.read()) for f in file])
    opts = json.loads(options or "{}")
    if not opts.get("ocr"):
        opts["ocr"] = storage.get_settings().get("ocr_engine", "auto")
    result = analyzer.analyze_file(data, fname, opts)
    tname = name.strip() or Path(first_name).stem.replace("_", " ")
    return storage.create_template(tname, doc_type or "Other", fname, data, result, opts)


@app.post("/api/templates/{tid}/reanalyze")
def reanalyze(tid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    tpl = storage.get_template(tid)
    opts = dict(tpl.get("options") or {})
    opts.update(body.get("options") or {})
    result = analyzer.analyze_file(storage.source_bytes(tpl), tpl["source"]["filename"], opts)
    return storage.replace_analysis(tid, result, opts, keep_manual=bool(body.get("keep_manual", True)))


# ---------------------------------------------------------------- templates
@app.get("/api/templates")
def templates() -> list[dict[str, Any]]:
    counts = register.count_by_template()
    return [t | {"records": counts.get(t["id"], 0)} for t in storage.list_templates()]


@app.get("/api/templates/{tid}")
def template(tid: str) -> dict[str, Any]:
    return storage.get_template(tid)


@app.put("/api/templates/{tid}")
def update_template(tid: str, patch: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return storage.update_template(tid, patch)


@app.post("/api/templates/{tid}/duplicate")
def duplicate_template(tid: str) -> dict[str, Any]:
    return storage.duplicate_template(tid)


@app.delete("/api/templates/{tid}")
def delete_template(tid: str) -> dict[str, Any]:
    storage.delete_template(tid)
    return {"ok": True}


@app.get("/api/templates/{tid}/pages/{page}/image")
def page_image(tid: str, page: int) -> FileResponse:
    return FileResponse(storage.display_image(tid, page), media_type="image/jpeg",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/templates/{tid}/thumb")
def thumb(tid: str) -> FileResponse:
    p = storage.template_dir(tid) / "thumb.jpg"
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg")


@app.post("/api/templates/{tid}/import-fields")
def import_fields(tid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Copy the field layout of another template (e.g. the same form scanned again)."""
    src = storage.get_template(str(body.get("from")))
    tpl = storage.get_template(tid)
    fields = []
    for f in src["fields"]:
        if f["page"] < len(tpl["pages"]):
            g = dict(f)
            g["id"] = new_id("f_")
            fields.append(g)
    mode = body.get("mode", "replace")
    merged = (tpl["fields"] + fields) if mode == "append" else fields
    return storage.update_template(tid, {"fields": merged})


@app.post("/api/templates/{tid}/match-font")
def match_font(tid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Find the closest font for printed text inside a rectangle (mm)."""
    tpl = storage.get_template(tid)
    page = int(body.get("page", 0))
    x, y, w, h = (float(body[k]) for k in ("x", "y", "w", "h"))
    img = storage.page_image(tid, page)
    px = config.WORK_DPI / config.MM_PER_INCH
    inside = [lab for lab in tpl.get("labels", []) if lab["page"] == page
              and lab["x"] >= x - 1 and lab["y"] >= y - 1 and lab["x"] + lab["w"] <= x + w + 1
              and lab["y"] + lab["h"] <= y + h + 1]
    if inside:
        # Use the longest single text line in the selection.
        lab = max(inside, key=lambda lb: len(lb["text"]))
        box, text = (lab["x"] * px, lab["y"] * px, lab["w"] * px, lab["h"] * px), lab["text"]
    else:
        crop = img[int(y * px):int((y + h) * px), int(x * px):int((x + w) * px)]
        lines = ocr.get_engine(storage.get_settings().get("ocr_engine", "auto")).recognize(crop) if crop.size else []
        if not lines:
            raise ValueError("No readable text found in the selected area. Select a printed label or word.")
        ln = max(lines, key=lambda t: len(t.text))
        box, text = (x * px + ln.x, y * px + ln.y, ln.w, ln.h), ln.text
    res = typography.match_font(img, box, text, config.WORK_DPI, registry.candidates_for_matching(), top=8)
    res["text"] = text
    return res


# ----------------------------------------------------------------- register
def _template_or_none(tid: str) -> dict[str, Any] | None:
    try:
        return storage.get_template(tid)
    except storage.NotFound:
        return None


def _sig_images(tpl: dict[str, Any], body: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Signature/stamp to draw: the editor's current state if sent, else what is saved with the form."""
    cfg = body.get("sigstamp") if body and isinstance(body.get("sigstamp"), dict) else tpl.get("sigstamp")
    return sigstamp.overlays(cfg, len(tpl["pages"]))


def _store_snapshot(rid: str) -> None:
    """Render the certificate as it is now (form + entries) and keep it in the register."""
    rec = register.get(rid)
    tpl = _template_or_none(rec["template_id"])
    if tpl is None:
        return
    fields = normalize_fields(tpl["fields"], len(tpl["pages"]))
    pdf = render.render_pdf(storage.page_sources(tpl), fields, rec["values"], mode="full",
                            title=rec["title"] or tpl["name"], images=_sig_images(tpl))
    preview = render.rasterize(pdf, 72, "jpg", page=0)[0]
    register.save_file(rid, pdf, preview)


@app.get("/api/records")
def records(q: str = "", template_id: str = "", limit: int = 300) -> list[dict[str, Any]]:
    return register.search(q, template_id, limit)


@app.post("/api/records")
def create_record(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    tpl = storage.get_template(str(body.get("template_id")))
    rec = register.create(tpl, str(body.get("title") or ""), body.get("values") or {})
    if body.get("snapshot"):
        _store_snapshot(rec["id"])
        rec = register.get(rec["id"])
    return rec


@app.get("/api/records/export.csv")
def export_records(q: str = "", template_id: str = "") -> Response:
    return Response(register.export_csv(template_id, q), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="DocFill register.csv"'})


@app.post("/api/records/export")
def export_records_selected(body: dict[str, Any] = Body(...)) -> Response:
    ids = [str(i) for i in (body.get("ids") or [])][:100000]
    return Response(register.export_csv(ids=ids), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="DocFill register.csv"'})


@app.get("/api/records/{rid}")
def record(rid: str) -> dict[str, Any]:
    rec = register.get(rid)
    rec["roles"] = register.record_roles(rec)
    return rec


@app.put("/api/records/{rid}")
def update_record(rid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    rec = register.get(rid)
    rec = register.update(rid, _template_or_none(rec["template_id"]), body.get("title"), body.get("values"))
    if body.get("snapshot"):
        _store_snapshot(rid)
        rec = register.get(rid)
    return rec


@app.get("/api/records/{rid}/file")
def record_file(rid: str, download: int = 0) -> FileResponse:
    p = register.file_path(rid)
    if not p.exists():
        _store_snapshot(rid)
    if not p.exists():
        raise storage.NotFound(rid)
    rec = register.get(rid)
    name = _safe_filename(rec["title"] or rec["template_name"] or "certificate", "pdf")
    return FileResponse(p, media_type="application/pdf", filename=name,
                        content_disposition_type="attachment" if download else "inline")


@app.get("/api/records/{rid}/preview")
def record_preview(rid: str) -> FileResponse:
    p = register.preview_path(rid)
    if not p.exists():
        _store_snapshot(rid)
    if not p.exists():
        raise storage.NotFound(rid)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.post("/api/records/{rid}/duplicate")
def duplicate_record(rid: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    rec = register.get(rid)
    return register.duplicate(rid, storage.get_template(rec["template_id"]), bool(body.get("keep_values", True)))


@app.delete("/api/records/{rid}")
def delete_record(rid: str) -> dict[str, Any]:
    register.delete(rid)
    return {"ok": True}


@app.get("/api/suggest")
def suggest(field: str, q: str) -> list[dict[str, Any]]:
    return register.suggest(field, q)


@app.post("/api/records/{rid}/map")
def map_record(rid: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Entries of an earlier record, matched to the fields of a form."""
    tpl = storage.get_template(str(body.get("template_id")))
    vals = register.map_values(register.get(rid), tpl, str(body.get("role") or ""))
    return {"values": vals, "count": len(vals)}


@app.get("/api/templates/{tid}/roles")
def template_roles(tid: str) -> list[str]:
    return register.roles(storage.get_template(tid))


# ----------------------------------------------------------- render/export
def _render_inputs(body: dict[str, Any]) -> tuple[dict, list, dict, render.Transform | None]:
    tpl = storage.get_template(str(body.get("template_id")))
    fields = normalize_fields(body.get("fields") if body.get("fields") is not None else tpl["fields"],
                              len(tpl["pages"]))
    values = {str(k): str(v) for k, v in (body.get("values") or {}).items() if v is not None}
    prof = storage.get_profile(body.get("profile_id"))
    tf = render.Transform(prof["dx"], prof["dy"], prof["sx"], prof["sy"]) if prof else None
    return tpl, fields, values, tf


@app.post("/api/preview")
def preview(body: dict[str, Any] = Body(...)) -> Response:
    tpl, fields, values, _ = _render_inputs(body)
    page = int(body.get("page", 0))
    dpi = int(min(220, max(50, int(body.get("dpi", 110)))))
    mode = "text_only" if body.get("mode") == "text_only" else "full"
    pdf = render.render_pdf(storage.page_sources(tpl), fields, values, mode=mode, only_page=page,
                            images=_sig_images(tpl, body))
    png = render.rasterize(pdf, dpi, "png")[0]
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/export")
def export(body: dict[str, Any] = Body(...)) -> Response:
    tpl, fields, values, tf = _render_inputs(body)
    fmt = str(body.get("format", "pdf")).lower()
    mode = "text_only" if body.get("mode") == "text_only" else "full"
    settings = storage.get_settings()
    dpi = int(body.get("dpi") or settings.get("export_dpi", 300))
    dpi = max(150, min(1200, dpi))
    name = str(body.get("name") or tpl["name"])
    if body.get("record_id") and body.get("mark_printed"):
        register.mark_printed(str(body["record_id"]))
        _store_snapshot(str(body["record_id"]))
    pdf = render.render_pdf(storage.page_sources(tpl), fields, values, mode=mode, transform=tf,
                            background_quality=str(body.get("background_quality")
                                                   or settings.get("background_quality", "high")),
                            title=name, images=_sig_images(tpl, body))
    if fmt == "pdf":
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{_safe_filename(name, "pdf")}"'})
    if fmt not in ("png", "jpeg", "jpg"):
        raise ValueError("Unknown format.")
    ext = "png" if fmt == "png" else "jpg"
    images = render.rasterize(pdf, dpi, "png" if ext == "png" else "jpg")
    if len(images) == 1:
        return Response(images[0], media_type="image/png" if ext == "png" else "image/jpeg",
                        headers={"Content-Disposition": f'attachment; filename="{_safe_filename(name, ext)}"'})
    files = [(_safe_filename(f"{name} - page {i + 1}", ext), b) for i, b in enumerate(images)]
    return Response(render.zip_files(files), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_filename(name, "zip")}"'})


@app.get("/api/calibration.pdf")
def calibration(w: float = 210.0, h: float = 297.0) -> Response:
    w = max(50.0, min(600.0, w))
    h = max(50.0, min(600.0, h))
    return Response(render.calibration_pdf(w, h), media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="DocFill calibration.pdf"'})


@app.post("/api/printer-profiles")
def save_profile(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    w, h = float(body.get("w", 210)), float(body.get("h", 297))
    tf = render.transform_from_measurements(w, h, float(body["ax"]), float(body["ay"]),
                                            float(body["cx"]), float(body["cy"]))
    s = storage.get_settings()
    profiles = [p for p in s["printer_profiles"] if p.get("id") != body.get("id")]
    prof = {"id": body.get("id") or new_id("p_"), "name": str(body.get("name") or "My printer")[:60],
            "dx": tf.dx, "dy": tf.dy, "sx": tf.sx, "sy": tf.sy,
            "measured": {k: float(body[k]) for k in ("ax", "ay", "cx", "cy")}, "page": [w, h]}
    profiles.append(prof)
    s = storage.save_settings({"printer_profiles": profiles, "default_profile": prof["id"]})
    return {"profile": prof, "settings": s}


@app.delete("/api/printer-profiles/{pid}")
def delete_profile(pid: str) -> dict[str, Any]:
    s = storage.get_settings()
    profiles = [p for p in s["printer_profiles"] if p.get("id") != pid]
    default = s["default_profile"] if s["default_profile"] != pid else ""
    return storage.save_settings({"printer_profiles": profiles, "default_profile": default})


# ------------------------------------------------------------------ static
@app.get("/")
def index() -> HTMLResponse:
    # Version in the file names, so the window never mixes a new page with an old cached style or script.
    html = (config.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for name in ("app.css", "app.js"):
        html = html.replace(f"/static/{name}\"", f"/static/{name}?v={config.VERSION}\"")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")

