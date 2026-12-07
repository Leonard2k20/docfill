"""The register: every completed certificate is saved here (local SQLite file).

A record stores
  * the entries by field id  -> used to print it again on its form
  * the entries by field name -> searchable, exportable, reusable in other forms
    (e.g. the parents from a baptism record can be copied into a marriage form)

File: <data folder>/register.db   (one file – easy to back up)
"""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from . import config
from .models import new_id, now_iso

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
_conn_path: Path | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id            TEXT PRIMARY KEY,
    template_id   TEXT NOT NULL,
    template_name TEXT NOT NULL DEFAULT '',
    doc_type      TEXT NOT NULL DEFAULT '',
    title         TEXT NOT NULL DEFAULT '',
    values_json   TEXT NOT NULL DEFAULT '{}',
    data_json     TEXT NOT NULL DEFAULT '{}',
    search_text   TEXT NOT NULL DEFAULT '',
    created       TEXT NOT NULL,
    updated       TEXT NOT NULL,
    printed_at    TEXT,
    print_count   INTEGER NOT NULL DEFAULT 0,
    file_saved    TEXT
);
CREATE INDEX IF NOT EXISTS ix_records_updated ON records(updated);
CREATE INDEX IF NOT EXISTS ix_records_template ON records(template_id);
"""


class NotFound(KeyError):
    pass


def db_path() -> Path:
    return config.DATA_DIR / "register.db"


def files_dir() -> Path:
    d = config.DATA_DIR / "records"
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_path(rid: str) -> Path:
    if not rid or not all(c.isalnum() or c in "_-" for c in rid):
        raise NotFound(rid)
    return files_dir() / f"{rid}.pdf"


def preview_path(rid: str) -> Path:
    return file_path(rid).with_suffix(".jpg")


def save_file(rid: str, pdf: bytes, preview_jpg: bytes) -> None:
    """Keep the finished certificate (form + entries) as it was saved/printed."""
    get(rid)  # must exist
    file_path(rid).write_bytes(pdf)
    preview_path(rid).write_bytes(preview_jpg)
    with _lock:
        _db().execute("UPDATE records SET file_saved=? WHERE id=?", (now_iso(), rid))
        _db().commit()


def _db() -> sqlite3.Connection:
    global _conn, _conn_path
    path = db_path()
    if _conn is None or _conn_path != path:
        config.ensure_dirs()
        _conn = sqlite3.connect(path, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
        cols = {r[1] for r in _conn.execute("PRAGMA table_info(records)")}
        if "file_saved" not in cols:  # register created by DocFill 1.1
            _conn.execute("ALTER TABLE records ADD COLUMN file_saved TEXT")
            _conn.commit()
        _conn_path = path
        _migrate_json_documents(_conn)
    return _conn


# ------------------------------------------------------------- helpers
_STOP = {"of", "the", "der", "die", "das", "des", "von", "vom", "and", "und", "de", "la", "le", "du", "di", "a", "am",
         "im", "in", "date", "datum"}


def norm_name(name: str) -> str:
    t = name.lower().replace("ß", "ss")
    t = re.sub(r"[^\w()]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _tokens(name: str) -> set[str]:
    return {w for w in re.findall(r"\w+", norm_name(name)) if w not in _STOP}


# Field meanings, so that "Name of the child" (baptism) fills "Full name (Groom)" (marriage).
_CONCEPTS: list[tuple[str, re.Pattern[str]]] = [
    # order matters: parent fields often say "(emri, mbiemri)" – they are parents, not names
    ("godparent", re.compile(r"godparent|godfather|godmother|\bpaten?\b|\bpatin\b|\bnuni|patrinus|matrina|padrin|madrin|parrain|marraine", re.I)),
    ("father", re.compile(r"\bfather|\bvater\b|\bp[èe]re\b|\bpadre\b|\bi ati\b|\bpater\b", re.I)),
    ("mother", re.compile(r"\bmother|\bmutter\b|\bm[èe]re\b|\bmadre\b|\be [eëé]ma\b|\bmater\b", re.I)),
    ("birth_date", re.compile(r"date of birth|birth ?date|\bborn\b|geburtsdatum|geboren am|date de naissance|n[ée]e? le|"
                              r"data di nascita|dat[eë] ?lind|dies nativ", re.I)),
    ("birth_place", re.compile(r"place of birth|birth ?place|geburtsort|geboren in|lieu de naissance|luogo di nascita|"
                               r"vendlind|locus nativ", re.I)),
    ("first_name", re.compile(r"first name|given name|forename|vorname(?! und)|pr[ée]nom|\bnome\b|^\s*emri\b|^\s*nomen\b", re.I)),
    ("surname", re.compile(r"surname|last name|family name|nachname|familienname|nom de famille|cognome|mbiemri|cognomen", re.I)),
    ("residence", re.compile(r"residence|address|wohnort|wohnhaft|adresse|domicile|domicilio|vendbanim|domicilium", re.I)),
    ("religion", re.compile(r"religion|confession|konfession|bekenntnis|\bfeja\b|relegio|religio", re.I)),
    ("full_name", re.compile(r"\bname\b|t[äa]ufling|\bchild\b|\bkind\b|\bnom\b|groom|bride|br[äa]utigam|\bbraut\b|dh[eë]ndr|nuse", re.I)),
]
# Details of the event itself (church, minister, register numbers …) – never copied to another form.
_EVENT_RE = re.compile(r"church|kirche|pfarr|parish|paroisse|officia|minister|priest|pfarrer|celebrant|remark|bemerk|"
                       r"register|volume|\bband\b|\bpage\b|\bseite\b|entry|eintrag|number|nummer|\bnr\b|witness|zeuge|"
                       r"signature|unterschrift|place, date|ort, datum|godparent|godfather|godmother|\bpaten?\b|\bpatin\b|\bnuni|patrin|matrin|seal|stempel|"
                       r"date of (baptism|marriage|confirmation|death|burial|communion)|taufdatum|tauftag|taufkirche|trauung|traudatum|firmung|firmdatum|"
                       r"type of|art der|famulli|paroec|bleni|tomus|\bfaqe|pagina|numerus|num[eë]r|prot\b|"
                       r"pag[eëé]zues|baptizant|data e pag|dies baptism|vendi i pag|locus baptism|sh[eë]nimet|observation|"
                       r"famullitar|parochus|^\s*n[eë]\b|^\s*in\s*$", re.I)
_ROLE_RE = re.compile(r"\(([^)]+)\)\s*$")


def split_role(name: str) -> tuple[str, str]:
    """'Father (Groom)' -> ('Father', 'groom')."""
    m = _ROLE_RE.search(name or "")
    if m and name[:m.start()].strip() and not re.search(r"maiden|ledig|signature|unterschrift|,", m.group(1), re.I):
        return name[:m.start()].strip(), norm_name(m.group(1))
    return (name or "").strip(), ""


def concept(name: str) -> str:
    base, _ = split_role(name)
    for key, pat in _CONCEPTS:
        if pat.search(base):
            return key
    return ""


def name_similarity(a: str, b: str) -> float:
    """1.0 = same field, 0 = unrelated. Roles in brackets must agree when both sides have one."""
    if norm_name(a) == norm_name(b):
        return 1.0
    (ba, ra), (bb, rb) = split_role(a), split_role(b)
    if ra and rb and ra != rb:
        return 0.0
    role_factor = 1.0 if ra == rb else 0.85
    ca, cb = concept(a), concept(b)
    if ca and ca == cb:
        return 0.95 * role_factor
    if ca and cb and ca != cb:
        return 0.0
    ta, tb = _tokens(ba), _tokens(bb)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb) * role_factor


def roles(template: dict[str, Any]) -> list[str]:
    """Roles such as Groom / Bride that appear on several fields of a form."""
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for f in template.get("fields", []):
        m = _ROLE_RE.search(f.get("name", ""))
        _, r = split_role(f.get("name", ""))
        if r and m:
            counts[r] = counts.get(r, 0) + 1
            labels[r] = m.group(1).strip()
    return [labels[r] for r, n in counts.items() if n >= 2]


def _data_from(template: dict[str, Any] | None, values: dict[str, str]) -> dict[str, str]:
    """Entries keyed by field name, in the order of the form."""
    data: dict[str, str] = {}
    if template:
        fields = sorted(template.get("fields", []), key=lambda f: (f["page"], round(f["y"] / 3), f["x"]))
        for f in fields:
            v = str(values.get(f["id"], "") or "").strip()
            if not v:
                continue
            name = f.get("name") or "Field"
            key, n = name, 2
            while key in data:
                key, n = f"{name} {n}", n + 1
            data[key] = v
    return data


_PERSON_EXCLUDE = re.compile(r"father|mother|vater|mutter|\bati\b|[eëé]ma\b|pater|mater|godparent|nuni|patrin|"
                             r"pate|witness|zeuge|minister|priest|pfarrer|pag[eëé]zues|baptizant|officia|famulli|"
                             r"paroec|parish|church|kirche", re.I)


def _auto_title(data: dict[str, str]) -> str:
    """Name of the person (or couple) the certificate is for."""
    first = surname = ""
    full: list[tuple[str, str]] = []
    for k, v in data.items():
        base, role = split_role(k)
        if _PERSON_EXCLUDE.search(base):
            continue
        c = concept(k)
        if c == "first_name" and not first and not role:
            first = v
        elif c == "surname" and not surname and not role:
            surname = v
        elif c == "full_name":
            full.append((role, v))
    if first or surname:
        return f"{first} {surname}".strip()[:120]
    if len(full) >= 2 and full[0][0] and full[1][0]:
        return f"{full[0][1]} & {full[1][1]}"[:120]
    if full:
        return full[0][1][:120]
    return next(iter(data.values()), "")[:120]


def _row(r: sqlite3.Row, full: bool = True) -> dict[str, Any]:
    d = {k: r[k] for k in ("id", "template_id", "template_name", "doc_type", "title", "created", "updated",
                           "printed_at", "print_count", "file_saved")}
    data = json.loads(r["data_json"])
    d["data"] = data
    d["filled"] = len(data)
    if full:
        d["values"] = json.loads(r["values_json"])
    d["summary"] = " · ".join(list(data.values())[:3])[:160]
    return d


# --------------------------------------------------------------- CRUD
def create(template: dict[str, Any], title: str = "", values: dict[str, str] | None = None) -> dict[str, Any]:
    values = {str(k): str(v) for k, v in (values or {}).items() if v is not None}
    data = _data_from(template, values)
    rid, ts = new_id("r_"), now_iso()
    title = title.strip() or _auto_title(data)
    with _lock:
        _db().execute(
            "INSERT INTO records (id, template_id, template_name, doc_type, title, values_json, data_json, search_text,"
            " created, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (rid, template["id"], template.get("name", ""), template.get("doc_type", ""), title,
             json.dumps(values, ensure_ascii=False), json.dumps(data, ensure_ascii=False),
             _search_text(title, template, data), ts, ts))
        _db().commit()
    return get(rid)


def _search_text(title: str, template: dict[str, Any] | None, data: dict[str, str]) -> str:
    parts = [title, (template or {}).get("name", ""), (template or {}).get("doc_type", "")] + list(data.values())
    return norm_name(" ".join(parts))


def get(rid: str) -> dict[str, Any]:
    r = _db().execute("SELECT * FROM records WHERE id=?", (rid,)).fetchone()
    if r is None:
        raise NotFound(rid)
    return _row(r)


def update(rid: str, template: dict[str, Any] | None, title: str | None = None,
           values: dict[str, str] | None = None) -> dict[str, Any]:
    with _lock:
        cur = get(rid)
        vals = cur["values"] if values is None else {str(k): str(v) for k, v in values.items() if v is not None}
        data = _data_from(template, vals) if template else cur["data"]
        auto_before = _auto_title(cur["data"])
        t = cur["title"] if title is None else title.strip()
        # An automatic title follows the entries; a title typed by the user is kept.
        new_title = (_auto_title(data) or t) if (not t or t == auto_before) else t
        _db().execute(
            "UPDATE records SET title=?, values_json=?, data_json=?, search_text=?, updated=?,"
            " template_name=COALESCE(?, template_name), doc_type=COALESCE(?, doc_type) WHERE id=?",
            (new_title[:160], json.dumps(vals, ensure_ascii=False), json.dumps(data, ensure_ascii=False),
             _search_text(new_title, template, data), now_iso(),
             template.get("name") if template else None, template.get("doc_type") if template else None, rid))
        _db().commit()
        return get(rid)


def delete(rid: str) -> None:
    with _lock:
        cur = _db().execute("DELETE FROM records WHERE id=?", (rid,))
        _db().commit()
        if cur.rowcount == 0:
            raise NotFound(rid)
        for f in (file_path(rid), preview_path(rid)):
            f.unlink(missing_ok=True)


def duplicate(rid: str, template: dict[str, Any], keep_values: bool = True) -> dict[str, Any]:
    cur = get(rid)
    rec = create(template, "", cur["values"] if keep_values else {})
    if keep_values:
        rec = update(rec["id"], template, f"{cur['title']} (copy)", cur["values"])
    return rec


def mark_printed(rid: str) -> None:
    with _lock:
        _db().execute("UPDATE records SET printed_at=?, print_count=print_count+1 WHERE id=?", (now_iso(), rid))
        _db().commit()


def search(q: str = "", template_id: str = "", limit: int = 300) -> list[dict[str, Any]]:
    sql = "SELECT * FROM records"
    where, args = [], []
    for word in norm_name(q).split():
        where.append("search_text LIKE ?")
        args.append(f"%{word}%")
    if template_id:
        where.append("template_id=?")
        args.append(template_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated DESC LIMIT ?"
    args.append(int(limit))
    return [_row(r, full=False) for r in _db().execute(sql, args).fetchall()]


def count_by_template() -> dict[str, int]:
    return {r[0]: r[1] for r in _db().execute("SELECT template_id, COUNT(*) FROM records GROUP BY template_id")}


# ------------------------------------------------------- reuse of data
def suggest(field_name: str, q: str, limit: int = 8) -> list[dict[str, Any]]:
    """Earlier entries for a field with the same (or a similar) name, matching what was typed."""
    qn = norm_name(q)
    if len(qn) < 1:
        return []
    out: dict[str, dict[str, Any]] = {}
    rows = _db().execute("SELECT id, title, data_json FROM records ORDER BY updated DESC LIMIT 5000").fetchall()
    for r in rows:
        for name, value in json.loads(r["data_json"]).items():
            if name_similarity(name, field_name) < 0.5:
                continue
            vn = norm_name(value)
            if not (vn.startswith(qn) or f" {qn}" in f" {vn}") or vn == qn:
                continue
            if value not in out:
                out[value] = {"value": value, "record_id": r["id"], "record_title": r["title"]}
            if len(out) >= limit:
                return list(out.values())
    return list(out.values())


def record_roles(rec: dict[str, Any]) -> list[str]:
    """People described by a record, e.g. ["Groom", "Bride"] for a marriage."""
    counts: dict[str, int] = {}
    label: dict[str, str] = {}
    for name in rec["data"]:
        m = _ROLE_RE.search(name)
        _, r = split_role(name)
        if r and m:
            counts[r] = counts.get(r, 0) + 1
            label[r] = m.group(1).strip()
    return [label[r] for r, n in counts.items() if n >= 1]


def map_values(source: dict[str, Any], template: dict[str, Any], role: str = "") -> dict[str, str]:
    """Copy the entries of a record into the fields of a form by matching field meanings.

    role: fill only the fields of this role (e.g. "Groom") – for forms that describe two people."""
    data = source["data"]
    if source["template_id"] == template["id"] and not role:
        ids = {f["id"] for f in template["fields"]}
        return {k: v for k, v in source["values"].items() if k in ids and v}
    want = norm_name(role)
    tgt_roles = {norm_name(r) for r in roles(template)}
    src_roles = {split_role(n)[1] for n in data} - {""}
    target_side = bool(want) and want in tgt_roles
    source_side = bool(want) and not target_side and want in src_roles
    if not want and src_roles and not tgt_roles:
        # A two-person record into a one-person form: default to the first person.
        source_side, want = True, sorted(src_roles)[0]
    result: dict[str, str] = {}
    used: set[str] = set()
    pairs = []
    for f in template["fields"]:
        f_base, f_role = split_role(f.get("name", ""))
        if target_side and f_role != want:
            continue  # filling one person: only that person's fields
        if _EVENT_RE.search(f_base):
            continue
        for name in data:
            if _EVENT_RE.search(split_role(name)[0]):
                continue
            n_base, n_role = split_role(name)
            if source_side and n_role and n_role != want:
                continue
            if target_side or source_side:
                sim = name_similarity(f_base, n_base)
            else:
                sim = name_similarity(f.get("name", ""), name)
            if sim >= 0.6:
                pairs.append((sim, f["id"], name))
    for sim, fid, name in sorted(pairs, reverse=True):
        if fid in result or name in used:
            continue
        result[fid] = data[name]
        used.add(name)

    # Name in one field here, first name + surname in two fields there (or the other way round).
    def src(c: str) -> str:
        for n, v in data.items():
            n_base, n_role = split_role(n)
            if concept(n) == c and not _PERSON_EXCLUDE.search(n_base) and (not source_side or n_role in ("", want)):
                return v
        return ""
    first, last, full = src("first_name"), src("surname"), src("full_name")
    for f in template["fields"]:
        if f["id"] in result:
            continue
        f_base, f_role = split_role(f.get("name", ""))
        if (target_side and f_role != want) or _PERSON_EXCLUDE.search(f_base) or _EVENT_RE.search(f_base):
            continue
        c = concept(f.get("name", ""))
        if c == "full_name" and (first or last):
            result[f["id"]] = f"{first} {last}".strip()
        elif c in ("first_name", "surname") and full and " " in full.strip() and not (first or last):
            parts = full.strip().rsplit(" ", 1)
            result[f["id"]] = parts[0] if c == "first_name" else parts[1]
    return result


# ------------------------------------------------------------ export
def export_csv(template_id: str = "", q: str = "", ids: list[str] | None = None) -> bytes:
    if ids is not None:
        rows = []
        for rid in ids:
            try:
                r = get(rid)
            except NotFound:
                continue
            rows.append(r)
    else:
        rows = search(q, template_id, limit=100000)
    columns: list[str] = []
    for r in rows:
        for k in r["data"]:
            if k not in columns:
                columns.append(k)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    w.writerow(["Title", "Form", "Document type", "Created", "Last change", "Printed", "Times printed"] + columns)
    for r in rows:
        w.writerow([r["title"], r["template_name"], r["doc_type"], r["created"][:10], r["updated"][:10],
                    (r["printed_at"] or "")[:10], r["print_count"]] + [r["data"].get(c, "") for c in columns])
    return "﻿".encode("utf-8") + buf.getvalue().encode("utf-8")  # BOM: Excel opens umlauts correctly


# ---------------------------------------------------- migration (v1.0)
def _migrate_json_documents(conn: sqlite3.Connection) -> None:
    """DocFill 1.0 kept documents as JSON files – move them into the register once."""
    d = config.DOCUMENTS_DIR
    if not d.is_dir():
        return
    for p in d.glob("*.json"):
        try:
            doc = json.loads(p.read_text("utf-8"))
            tpl_file = config.TEMPLATES_DIR / doc["template_id"] / "template.json"
            tpl = json.loads(tpl_file.read_text("utf-8")) if tpl_file.exists() else None
            values = doc.get("values", {})
            data = _data_from(tpl or {"fields": doc.get("fields", [])}, values)
            title = doc.get("name") or _auto_title(data)
            conn.execute(
                "INSERT OR IGNORE INTO records (id, template_id, template_name, doc_type, title, values_json, data_json,"
                " search_text, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("r_" + doc["id"].removeprefix("d_"), doc["template_id"], (tpl or {}).get("name", ""),
                 (tpl or {}).get("doc_type", ""), title, json.dumps(values, ensure_ascii=False),
                 json.dumps(data, ensure_ascii=False), _search_text(title, tpl, data),
                 doc.get("created") or now_iso(), doc.get("updated") or now_iso()))
            conn.commit()
            p.rename(p.with_suffix(".json.migrated"))
        except Exception:  # noqa: BLE001 - never block start-up because of an old file
            continue
