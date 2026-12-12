/* DocFill – browser editor. Plain JavaScript, no build step.
 * Geometry in millimetres, font sizes in points. The text layout mirrors docfill/render.py,
 * so what you see while typing is what is printed. */
"use strict";

const MM_PER_PT = 25.4 / 72;
const PX_PER_MM = 96 / 25.4;
const PAPER = { "A4": [210, 297], "A5": [148, 210], "A3": [297, 420], "A6": [105, 148], "B5": [176, 250],
  "Letter": [215.9, 279.4], "Legal": [215.9, 355.6], "Half Letter": [139.7, 215.9] };
const FIELD_DEFAULTS = { kind: "text", font: "bundled:LiberationSerif-Regular", size: 11, color: "#1a1a1a", align: "left",
  valign: "baseline", baseline_offset: 1.2, padding: 1, letter_spacing: 0, line_height: 1.25, auto_shrink: true, default: "", source: "manual" };
const STYLE_KEYS = ["font", "size", "color", "letter_spacing", "line_height"];

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const round = (v, d = 2) => Math.round(v * 10 ** d) / 10 ** d;
const uid = () => "f_" + Math.random().toString(16).slice(2, 14);
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString("de-CH") : "");

const S = {
  view: "forms", template: null, record: null, fields: [], values: {}, selected: new Set(), page: 0, zoom: 1,
  adjust: false, fonts: [], fontMap: {}, settings: null, mode: "select", dirtyValues: false, dirtyFields: false,
  titleTouched: false, undo: [], redo: [], editing: null, uploadFile: null, propTargets: null,
  sig: { on: false, items: {} }, sigStatus: null, sigSaving: null,
};

// ------------------------------------------------------------------ helpers
async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.body = JSON.stringify(o.json);
    o.headers = { "Content-Type": "application/json", ...(o.headers || {}) };
    delete o.json;
  }
  const r = await fetch(path, o);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) { /* not json */ }
    throw new Error(msg);
  }
  return (r.headers.get("content-type") || "").includes("application/json") ? r.json() : r;
}
function toast(msg, kind = "", ms = 3200) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast " + kind;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), ms);
}
function modal(html, buttons, wide = false) {
  return new Promise((resolve) => {
    $("#modalBox").classList.toggle("wide", wide);
    $("#modalBody").innerHTML = html;
    const acts = $("#modalActions");
    acts.innerHTML = "";
    for (const b of buttons) {
      const el = document.createElement("button");
      el.className = "btn " + (b.cls || "");
      el.textContent = b.label;
      el.onclick = async () => {
        if (b.action) { if ((await b.action()) === false) return; }
        $("#modal").hidden = true; resolve(b.value);
      };
      acts.appendChild(el);
    }
    modal.close = (v) => { $("#modal").hidden = true; resolve(v); };
    $("#modal").hidden = false;
  });
}
const confirmBox = (msg, ok = "OK") => modal(`<p>${msg}</p>`, [{ label: "Cancel", value: false }, { label: ok, value: true, cls: "primary" }]);
async function promptBox(msg, value = "") {
  const res = await modal(`<label>${esc(msg)}<input id="promptInput" value="${esc(value)}"></label>`,
    [{ label: "Cancel", value: null }, { label: "OK", value: "ok", cls: "primary" }]);
  return res ? $("#promptInput").value : null;
}
function isDirty() { return S.dirtyValues || S.dirtyFields || S.titleTouched; }
function showSaveState() {
  const el = $("#saveState");
  if (S.view !== "editor") { el.textContent = ""; return; }
  el.textContent = isDirty() ? "Not saved yet" : (S.record ? "Saved in the register" : "");
  el.classList.toggle("dirty", isDirty());
}
function markValues() { S.dirtyValues = true; showSaveState(); }
function markFields() { S.dirtyFields = true; showSaveState(); }
window.addEventListener("beforeunload", (e) => { if (isDirty()) { e.preventDefault(); e.returnValue = ""; } });

// ------------------------------------------------------------------ fonts
const loadedFonts = {};
const fontAlias = (id) => "df_" + id.replace(/[^A-Za-z0-9]/g, "_");
const fontInfo = (id) => S.fontMap[id] || { ascender: 0.9, descender: 0.22, cap_height: 0.7, label: id + " (missing)" };
function ensureFont(id) {
  if (!loadedFonts[id]) {
    loadedFonts[id] = (async () => {
      try {
        const face = new FontFace(fontAlias(id), `url(/api/fonts/${encodeURIComponent(id)}/file)`);
        await face.load();
        document.fonts.add(face);
      } catch (e) { console.warn("font", id, e); }
    })();
  }
  return loadedFonts[id];
}
const ensureFieldFonts = (fields) => Promise.all([...new Set(fields.map((f) => f.font))].map(ensureFont));
const measureCtx = document.createElement("canvas").getContext("2d");
function textWidthMm(text, fontId, size, ls) {
  if (!text) return 0;
  measureCtx.font = `100px "${fontAlias(fontId)}"`;
  if ("fontKerning" in measureCtx) measureCtx.fontKerning = "none";
  return ((measureCtx.measureText(text).width / 100) * size + ls * (text.length - 1)) * MM_PER_PT;
}
async function loadFonts() {
  S.fonts = await api("/api/fonts");
  S.fontMap = Object.fromEntries(S.fonts.map((f) => [f.id, f]));
}

// ------------------------------------------------------------ text layout (mirrors render.py)
function wrapText(f, text, size, maxW) {
  const lines = [];
  for (const para of text.replace(/\r\n/g, "\n").split("\n")) {
    let cur = "";
    for (const word of para.split(" ")) {
      const cand = cur ? cur + " " + word : word;
      if (textWidthMm(cand, f.font, size, f.letter_spacing) <= maxW || !cur) cur = cand;
      else { lines.push(cur); cur = word; }
      while (textWidthMm(cur, f.font, size, f.letter_spacing) > maxW && cur.length > 1) {
        let cut = cur.length;
        while (cut > 1 && textWidthMm(cur.slice(0, cut), f.font, size, f.letter_spacing) > maxW) cut--;
        lines.push(cur.slice(0, cut));
        cur = cur.slice(cut);
      }
    }
    lines.push(cur);
  }
  return lines;
}
function alignX(f, tw) {
  if (f.align === "center") return f.x + (f.w - tw) / 2;
  if (f.align === "right") return f.x + f.w - f.padding - tw;
  return f.x + f.padding;
}
function layoutText(f, value) {
  if (!value) return [];
  const m = fontInfo(f.font);
  const pad = f.padding, availW = Math.max(1, f.w - 2 * pad);
  let size = f.size;
  if (f.kind === "multiline") {
    let lines, block;
    for (;;) {
      lines = wrapText(f, value, size, availW);
      const adv = size * MM_PER_PT * f.line_height;
      block = (m.ascender + m.descender) * size * MM_PER_PT + (lines.length - 1) * adv;
      if (!f.auto_shrink || block <= f.h - 2 * Math.min(pad, 1) || size <= 4) break;
      size = Math.max(4, size * 0.94);
    }
    const s = size * MM_PER_PT, adv = s * f.line_height;
    let first;
    if (f.valign === "top") first = f.y + pad + m.ascender * s;
    else if (f.valign === "middle") first = f.y + (f.h - block) / 2 + m.ascender * s;
    else first = f.y + f.h - f.baseline_offset - (lines.length - 1) * adv;
    return lines.map((ln, i) => ({ text: ln, x: alignX(f, textWidthMm(ln, f.font, size, f.letter_spacing)), baseline: first + i * adv, size }));
  }
  const text = value.replace(/\r/g, "").split("\n").join(" ");
  let tw = textWidthMm(text, f.font, size, f.letter_spacing);
  if (f.auto_shrink && tw > availW && tw > 0) {
    size = Math.max(4, size * availW / tw);
    tw = textWidthMm(text, f.font, size, f.letter_spacing);
  }
  const s = size * MM_PER_PT;
  let base;
  if (f.valign === "middle") base = f.y + f.h / 2 + m.cap_height * s / 2;
  else if (f.valign === "top") base = f.y + pad + m.ascender * s;
  else base = f.y + f.h - f.baseline_offset;
  return [{ text, x: alignX(f, tw), baseline: base, size }];
}
const isChecked = (v) => ["x", "1", "true", "yes", "ja", "oui", "si", "✓", "✔", "on"].includes(String(v || "").trim().toLowerCase());

// ================================================================== navigation
async function show(view) {
  if (S.view === "editor" && view !== "editor") {
    if (S.editing) closeInlineEditor(true);
    if (isDirty() && !(await save(true))) return;
  }
  S.view = view;
  for (const v of $$(".view")) v.hidden = true;
  $("#view-" + view).hidden = false;
  $$("#mainnav button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  showSaveState();
  if (view === "forms") await showForms();
  if (view === "register") await showRegister();
  if (view === "settings") await showSettings();
}

// ------------------------------------------------------------------ forms
async function showForms() {
  const tpls = await api("/api/templates");
  const tl = $("#tplList");
  tl.innerHTML = tpls.length ? "" : `<div class="empty">No forms yet. Click <b>+ Add a form</b> and scan an empty certificate.</div>`;
  for (const t of tpls) {
    const el = document.createElement("div");
    el.className = "tcard";
    el.innerHTML = `<div class="thumb" style="background-image:url('/api/templates/${t.id}/thumb?${encodeURIComponent(t.updated)}')"></div>
      <div class="body"><div class="name">${esc(t.name)}</div><div class="meta">${esc(t.doc_type)} · ${esc(t.size)} · ${t.fields} fields</div>
      <div class="count">${t.records ? `${t.records} in the register` : "not used yet"}</div></div>
      <div class="row"><button class="btn primary" data-a="fill">Fill in</button></div>
      <div class="more"><button class="btn" data-a="adjust">Adjust fields</button><button class="btn" data-a="rename">Rename</button>
      <button class="btn" data-a="dup">Copy</button><button class="btn danger-ghost" data-a="del">Delete</button></div>`;
    el.querySelector(".thumb").onclick = () => newRecord(t.id);
    el.querySelector("[data-a=fill]").onclick = () => newRecord(t.id);
    el.querySelector("[data-a=adjust]").onclick = () => newRecord(t.id, true);
    el.querySelector("[data-a=rename]").onclick = async () => {
      const n = await promptBox("Name of the form", t.name);
      if (n && n.trim()) { await api(`/api/templates/${t.id}`, { method: "PUT", json: { name: n.trim() } }); showForms(); }
    };
    el.querySelector("[data-a=dup]").onclick = async () => { await api(`/api/templates/${t.id}/duplicate`, { method: "POST" }); showForms(); };
    el.querySelector("[data-a=del]").onclick = async () => {
      if (await confirmBox(`Delete the form <b>${esc(t.name)}</b>?<br><span class="muted small">Its ${t.records} certificates stay in the register (searchable and exportable) but can no longer be printed.</span>`, "Delete")) {
        await api(`/api/templates/${t.id}`, { method: "DELETE" }); showForms();
      }
    };
    tl.appendChild(el);
  }
}

// ------------------------------------------------------------------ add a form
function setUploadFile(files) {
  const list = files ? Array.from(files.length === undefined ? [files] : files) : [];
  // Pages in the order of the file names (scanner apps name files by date and time).
  list.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  S.uploadFiles = list;
  S.uploadFile = list[0] || null;
  $("#fileName").innerHTML = !list.length ? "PDF, JPG, PNG, TIFF or HEIC" : list.length === 1
    ? `${esc(list[0].name)} (${(list[0].size / 1048576).toFixed(1)} MB)`
    : `<b>${list.length} pages:</b> ` + list.map((f, i) => `${i + 1}. ${esc(f.name)}`).join(" · ");
  $("#btnAnalyze").disabled = !list.length;
  if (list.length && !$("#upName").value) $("#upName").value = list[0].name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
}
// ---- scanning directly from the scanner (Windows, WIA)
S.scanFiles = [];
S.scan = { status: null, known: null, busy: false };
function applyScanStatus(st) {
  S.scan.status = st;
  const list = st.supported ? st.scanners : [];
  // header chip
  const chip = $("#scanChip");
  chip.hidden = !st.supported;
  chip.classList.toggle("on", list.length > 0);
  chip.classList.toggle("busy", S.scan.busy);
  chip.textContent = S.scan.busy ? "Scanning…" : list.length ? `Scanner: ${list[0].name}` : "No scanner";
  chip.title = list.length ? "Scanner ready – click to scan a new form" : (st.message || "No scanner found");
  $("#btnScanNew").hidden = !list.length;
  // scan section in "Add a form"
  $("#scanBox").hidden = !st.supported;
  const keep = $("#scanDev").value;
  $("#scanDev").innerHTML = list.map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("") || `<option value="">–</option>`;
  if (list.some((d) => d.id === keep)) $("#scanDev").value = keep;
  if (!S.scan.busy) $("#btnScan").disabled = !list.length;
  if (!S.scan.busy) $("#scanMsg").textContent = list.length ? "" : (st.message || "");
}
async function loadScanners() {
  let st;
  try { st = await api("/api/scanners"); } catch (_) { st = { supported: false, scanners: [] }; }
  // tell the user when a scanner is switched on / off (not on the first check)
  const ids = new Map((st.scanners || []).map((d) => [d.id, d.name]));
  if (S.scan.known) {
    for (const [id, name] of ids) if (!S.scan.known.has(id)) toast(`Scanner connected: ${name}`, "ok", 4000);
    for (const [id, name] of S.scan.known) if (!ids.has(id)) toast(`Scanner disconnected: ${name}`, "", 4000);
  }
  S.scan.known = ids;
  applyScanStatus(st);
  return st;
}
// Look for scanners every 4 seconds while the window is visible (Windows only).
let scanTimer = null;
function watchScanners() {
  const tick = async () => {
    if (document.hidden || S.scan.busy) return;
    const st = await loadScanners();
    if (!st.supported && scanTimer) { clearInterval(scanTimer); scanTimer = null; }   // not Windows: stop
  };
  tick();
  scanTimer = setInterval(tick, 4000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && scanTimer) tick(); });
}
function openScan(autostart) {
  setUploadFile(null); S.scanFiles = []; renderScanPages();
  show("upload");
  if (S.scan.status) applyScanStatus(S.scan.status);
  if (autostart && !$("#btnScan").disabled) scanPage();
}
function renderScanPages() {
  $("#scanPages").innerHTML = S.scanFiles.map((f, i) =>
    `<div class="scan-page"><img src="${f._url}" alt=""><button data-i="${i}" title="Remove this page">×</button>Page ${i + 1}</div>`).join("");
  $$("#scanPages button").forEach((b) => (b.onclick = () => {
    S.scanFiles.splice(+b.dataset.i, 1);
    S.scanFiles = S.scanFiles.map((f, i) => { const g = new File([f], `scan-${String(i + 1).padStart(2, "0")}.jpg`, { type: "image/jpeg" }); g._url = f._url; return g; });
    renderScanPages(); setUploadFile(S.scanFiles.length ? S.scanFiles : null);
  }));
  $("#btnScan").textContent = S.scanFiles.length ? `Scan page ${S.scanFiles.length + 1}` : "Scan page";
}
async function scanPage() {
  const [paper, orientation] = $("#scanPaper").value.split("|");
  const btn = $("#btnScan");
  btn.disabled = true;
  S.scan.busy = true;
  if (S.scan.status) applyScanStatus(S.scan.status);
  btn.textContent = "Scanning…";
  $("#scanMsg").textContent = "The scanner is working – this takes up to a minute.";
  try {
    const r = await api("/api/scan", { method: "POST", json: { scanner: $("#scanDev").value, paper, orientation, dpi: 300, color: $("#scanColor").value === "1" } });
    const blob = await r.blob();
    const f = new File([blob], `scan-${String(S.scanFiles.length + 1).padStart(2, "0")}.jpg`, { type: "image/jpeg" });
    f._url = URL.createObjectURL(blob);
    S.scanFiles.push(f);
    $("#scanMsg").textContent = "";
    setUploadFile(S.scanFiles);
    if (!$("#upName").value || /^scan /i.test($("#upName").value)) $("#upName").value = "";
  } catch (e) {
    $("#scanMsg").textContent = "";
    toast(e.message, "err", 8000);
  } finally {
    S.scan.busy = false;
    btn.disabled = false;
    if (S.scan.status) applyScanStatus(S.scan.status);
    renderScanPages();
  }
}

async function addForm() {
  if (!S.uploadFile) return;
  $("#analyzeBusy").hidden = false;
  $("#btnAnalyze").disabled = true;
  const fd = new FormData();
  for (const f of S.uploadFiles || [S.uploadFile]) fd.append("file", f);
  fd.append("name", $("#upName").value);
  fd.append("doc_type", $("#upType").value);
  fd.append("options", JSON.stringify({ auto_perspective: $("#optPersp").checked, deskew: $("#optDeskew").checked,
    clean_background: $("#optClean").value, rotation: +$("#optRotate").value }));
  try {
    const tpl = await api("/api/analyze", { method: "POST", body: fd });
    setUploadFile(null); $("#upName").value = ""; S.scanFiles = []; renderScanPages();
    const notes = tpl.pages.flatMap((p) => p.notes || []).filter((n) => /check/i.test(n));
    const msg = tpl.fields.length
      ? `${tpl.fields.length} fields found. Before the first print, check once that every empty box has a field – use <b>Adjust fields</b> if one is missing or misplaced.${notes.length ? " " + esc(notes.join(" ")) : ""}`
      : `No empty boxes were found automatically. Use <b>Adjust fields</b> and draw them yourself.`;
    await openEditor(tpl, null, { banner: msg, adjust: !tpl.fields.length });
  } catch (e) {
    toast(e.message, "err", 7000);
    $("#btnAnalyze").disabled = false;
  } finally { $("#analyzeBusy").hidden = true; }
}

// ------------------------------------------------------------------ register
const REG = { rows: [], shown: [], page: 1, size: 10, selected: new Set(), tplIds: new Set(), tpls: [] };
const AVATAR_COLORS = [["#fde2e8", "#be185d"], ["#dbeafe", "#1d4ed8"], ["#d1fae5", "#047857"], ["#ede9fe", "#6d28d9"],
  ["#fef3c7", "#b45309"], ["#ccfbf1", "#0f766e"], ["#ffe4e6", "#be123c"], ["#e0e7ff", "#4338ca"]];
const ICONS = {
  baptism: '<svg viewBox="0 0 24 24" width="15" height="15"><path d="M12 3c3 4 6 7.3 6 11a6 6 0 0 1-12 0c0-3.7 3-7 6-11z" fill="currentColor"/></svg>',
  marriage: '<svg viewBox="0 0 24 24" width="16" height="15"><circle cx="9" cy="13" r="5.5" fill="none" stroke="currentColor" stroke-width="2.2"/><circle cx="15" cy="13" r="5.5" fill="none" stroke="currentColor" stroke-width="2.2"/></svg>',
  confirmation: '<svg viewBox="0 0 24 24" width="15" height="15"><path d="M12 2l2.6 6.9L22 9.3l-5.6 4.8L18.2 22 12 18l-6.2 4 1.8-7.9L2 9.3l7.4-.4z" fill="currentColor"/></svg>',
  communion: '<svg viewBox="0 0 24 24" width="15" height="15"><circle cx="12" cy="9" r="6" fill="none" stroke="currentColor" stroke-width="2.2"/><path d="M12 6v6M9 9h6" stroke="currentColor" stroke-width="2"/><path d="M8 20h8" stroke="currentColor" stroke-width="2.2"/></svg>',
  death: '<svg viewBox="0 0 24 24" width="15" height="15"><path d="M10.5 3h3v5h5v3h-5v10h-3V11h-5V8h5z" fill="currentColor"/></svg>',
  other: '<svg viewBox="0 0 24 24" width="15" height="15"><path d="M6 2h9l5 5v15H6z" fill="none" stroke="currentColor" stroke-width="2"/><path d="M9 12h8M9 16h8" stroke="currentColor" stroke-width="2"/></svg>',
  edit: '<svg viewBox="0 0 24 24" width="18" height="18"><path d="M4 20h4L19 9l-4-4L4 16z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>',
  view: '<svg viewBox="0 0 24 24" width="19" height="19"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
  more: '<svg viewBox="0 0 24 24" width="18" height="18"><circle cx="5" cy="12" r="2" fill="currentColor"/><circle cx="12" cy="12" r="2" fill="currentColor"/><circle cx="19" cy="12" r="2" fill="currentColor"/></svg>',
};
function certKind(docType) {
  const t = (docType || "").toLowerCase();
  if (/bapt|tauf|pag[eë]z|batt|bapt[eê]me/.test(t)) return "baptism";
  if (/marri|trau|hochzeit|ehe|mart[eë]s|kuror|mariage|matrimon/.test(t)) return "marriage";
  if (/confirm|firm|krezm|cresim/.test(t)) return "confirmation";
  if (/commun|kungim|kommunion/.test(t)) return "communion";
  if (/death|tod|sterbe|vdekj|d[eé]c[eè]s|funeral|burial/.test(t)) return "death";
  return "other";
}
function initials(name) {
  const words = String(name || "").split(/[\s&,]+/).filter((w) => /\p{L}/u.test(w));
  return (words.slice(0, 2).map((w) => w.match(/\p{L}/u)[0]).join("") || "?").toUpperCase();
}
function avatarStyle(name) {
  let h = 0;
  for (const ch of String(name)) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  const [bg, fg] = AVATAR_COLORS[h % AVATAR_COLORS.length];
  return `background:${bg};color:${fg}`;
}
function findValue(data, re) {
  for (const [k, v] of Object.entries(data)) if (re.test(k)) return v;
  return "";
}
function relTime(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  const n = (x) => Math.max(1, Math.floor(x));
  if (s < 60) return "just now";
  if (s < 3600) return `${n(s / 60)} minute${n(s / 60) > 1 ? "s" : ""} ago`;
  if (s < 86400) return `${n(s / 3600)} hour${n(s / 3600) > 1 ? "s" : ""} ago`;
  if (s < 172800) return "yesterday";
  if (s < 604800) return `${n(s / 86400)} days ago`;
  if (s < 2592000) return `${n(s / 604800)} week${n(s / 604800) > 1 ? "s" : ""} ago`;
  if (s < 31536000) return `${n(s / 2592000)} month${n(s / 2592000) > 1 ? "s" : ""} ago`;
  return fmtDate(iso);
}

async function showRegister() {
  const sel = $("#regForm");
  const keep = sel.value;
  REG.tpls = await api("/api/templates");
  sel.innerHTML = `<option value="">All forms</option>` + REG.tpls.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  sel.value = REG.tpls.some((t) => t.id === keep) ? keep : "";
  REG.tplIds = new Set(REG.tpls.map((t) => t.id));
  REG.rows = await api(`/api/records?q=${encodeURIComponent($("#regSearch").value)}&template_id=${encodeURIComponent(sel.value)}&limit=5000`);
  REG.page = 1;
  renderRegister();
}

function filteredRows() {
  const status = $("#regStatus").value, days = +$("#regWhen").value;
  const since = days ? (days === 1 ? new Date(new Date().toDateString()).getTime() : Date.now() - days * 86400000) : 0;
  return REG.rows.filter((r) => (!status || (status === "printed" ? !!r.printed_at : !r.printed_at)) &&
    (!since || new Date(r.updated).getTime() >= since));
}

function renderRegister() {
  REG.size = +$("#regPageSize").value || 10;
  REG.shown = filteredRows();
  const total = REG.shown.length, pages = Math.max(1, Math.ceil(total / REG.size));
  REG.page = Math.min(REG.page, pages);
  const start = (REG.page - 1) * REG.size, pageRows = REG.shown.slice(start, start + REG.size);
  const tb = $("#regTable tbody");
  const filtering = $("#regSearch").value || $("#regForm").value || $("#regStatus").value || $("#regWhen").value;
  tb.innerHTML = pageRows.length ? "" : `<tr><td colspan="7" class="muted" style="padding:28px;text-align:center">${filtering ? "Nobody found with these filters." :
    "No certificates yet. Click <b>＋ New certificate</b> to fill in the first one."}</td></tr>`;
  for (const r of pageRows) {
    const printable = REG.tplIds.has(r.template_id);
    const kind = certKind(r.doc_type || r.template_name);
    const name = r.title || "(no name)";
    const born = findValue(r.data, /date of birth|birth ?date|dat[eë] ?lind|geburtsdatum|dies nativ|\bborn\b|nascita|naissance/i);
    const place = findValue(r.data, /place of birth|vendlind|geburtsort|locus nativ|lieu de naiss|luogo di nasc/i);
    const parents = [findValue(r.data, /father|vater|\bati\b|pater|p[èe]re|padre/i), findValue(r.data, /mother|mutter|[eëé]ma\b|mater|m[èe]re|madre/i)].filter(Boolean);
    const sub = born ? `born ${born}` : (r.summary.split(" · ").find((v) => v !== name) || "");
    const details = [place, parents.length ? `Parents: ${parents.join(", ")}` : ""].filter(Boolean).join(" · ") || r.summary;
    const tr = document.createElement("tr");
    if (REG.selected.has(r.id)) tr.className = "selected";
    tr.innerHTML = `<td class="cb"><input type="checkbox" data-id="${r.id}" ${REG.selected.has(r.id) ? "checked" : ""}></td>
      <td><div class="person" data-a="view"><div class="avatar" style="${avatarStyle(name)}">${esc(initials(name))}</div>
        <div><div class="nm">${esc(name)}</div><div class="sub">${esc(sub)}</div></div></div></td>
      <td><span class="chip c-${kind}">${ICONS[kind]} ${esc(r.doc_type && r.doc_type !== "Other" ? r.doc_type.replace(/ certificate$/i, "") : r.template_name)}</span>${printable ? "" : '<div class="sub muted small">form deleted</div>'}</td>
      <td class="details" title="${esc(Object.entries(r.data).map(([k, v]) => `${k}: ${v}`).join("\n"))}">${esc(details)}</td>
      <td>${r.printed_at ? `<span class="status printed">Printed${r.print_count > 1 ? ` <small>${r.print_count}×</small>` : ""}</span>` : '<span class="status open">Not printed</span>'}</td>
      <td class="when" title="${esc(new Date(r.updated).toLocaleString("de-CH"))}">${relTime(r.updated)}</td>
      <td class="act"><button class="icon-btn" data-a="edit" title="Open &amp; edit" ${printable ? "" : "disabled"}>${ICONS.edit}</button><button class="icon-btn" data-a="view" title="Show certificate">${ICONS.view}</button><button class="icon-btn" data-a="more" title="More">${ICONS.more}</button></td>`;
    tr.querySelector("input").onchange = (e) => { if (e.target.checked) REG.selected.add(r.id); else REG.selected.delete(r.id); tr.classList.toggle("selected", e.target.checked); updateBulk(); };
    tr.querySelectorAll("[data-a=view]").forEach((el) => (el.onclick = () => showRecord(r, printable)));
    tr.querySelector("[data-a=edit]").onclick = () => openRecord(r.id);
    tr.querySelector("[data-a=more]").onclick = (e) => recordMenu(e.currentTarget, r, printable);
    tb.appendChild(tr);
  }
  $("#regAll").checked = pageRows.length > 0 && pageRows.every((r) => REG.selected.has(r.id));
  $("#regShowing").textContent = total ? `Showing ${start + 1}–${Math.min(start + REG.size, total)} of ${total} ${total === 1 ? "person" : "people"}` : "";
  const pg = $("#regPager");
  let html = `<button data-p="${REG.page - 1}" ${REG.page <= 1 ? "disabled" : ""}>‹</button>`;
  for (let i = 1; i <= pages; i++) {
    if (pages > 7 && i > 2 && i < pages - 1 && Math.abs(i - REG.page) > 1) { if (!html.endsWith("…</span>")) html += `<span class="muted">…</span>`; continue; }
    html += `<button data-p="${i}" class="${i === REG.page ? "on" : ""}">${i}</button>`;
  }
  html += `<button data-p="${REG.page + 1}" ${REG.page >= pages ? "disabled" : ""}>›</button>`;
  pg.innerHTML = html;
  $$("#regPager button").forEach((b) => (b.onclick = () => { REG.page = +b.dataset.p; renderRegister(); }));
  updateBulk();
}
function updateBulk() {
  const n = REG.selected.size;
  $("#bulkBar").hidden = n === 0;
  $("#bulkCount").textContent = `${n} selected`;
}
function closeMenu() { const m = $(".menu"); if (m) m.remove(); }
function recordMenu(btn, r, printable) {
  closeMenu();
  const m = document.createElement("div");
  m.className = "menu";
  const items = [];
  if (printable) items.push(["print", "Print again"], ["dup", "Copy as new certificate"]);
  items.push(["pdf", "Open PDF"], ["dl", "Download PDF"], ["-"], ["del", "Delete"]);
  m.innerHTML = items.map(([a, l]) => (a === "-" ? "<hr>" : `<button data-a="${a}" class="${a === "del" ? "danger" : ""}">${l}</button>`)).join("");
  document.body.appendChild(m);
  const b = btn.getBoundingClientRect();
  m.style.top = Math.min(window.innerHeight - m.offsetHeight - 8, b.bottom + 6) + "px";
  m.style.left = Math.max(8, b.right - m.offsetWidth) + "px";
  m.onclick = async (e) => {
    const a = e.target.dataset.a;
    if (!a) return;
    closeMenu();
    await recordAction(a, r);
  };
  setTimeout(() => document.addEventListener("click", closeMenu, { once: true }), 0);
}
async function recordAction(a, r) {
  if (a === "pdf") window.open(`/api/records/${r.id}/file`, "_blank");
  if (a === "dl") window.location = `/api/records/${r.id}/file?download=1`;
  if (a === "open") openRecord(r.id);
  if (a === "print") { await openRecord(r.id); printDialog(); }
  if (a === "dup") { const c = await api(`/api/records/${r.id}/duplicate`, { method: "POST", json: {} }); openRecord(c.id); }
  if (a === "del" && await confirmBox(`Delete <b>${esc(r.title)}</b> and its saved PDF from the register?`, "Delete")) {
    await api(`/api/records/${r.id}`, { method: "DELETE" });
    REG.selected.delete(r.id);
    showRegister();
  }
}
async function exportRows(ids) {
  const r = await api("/api/records/export", { method: "POST", json: { ids } });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = "DocFill register.csv";
  document.body.appendChild(a); a.click(); a.remove();
}
async function chooseForm() {
  const tpls = REG.tpls.length ? REG.tpls : await api("/api/templates");
  if (!tpls.length) { toast("Add a form first (Forms → + Add a form)."); show("forms"); return; }
  const p = modal(`<h3>Which certificate?</h3><div class="form-pick">${tpls.map((t) =>
    `<button data-id="${t.id}"><img src="/api/templates/${t.id}/thumb?${encodeURIComponent(t.updated)}" alt=""><span>${esc(t.name)}</span></button>`).join("")}</div>`,
  [{ label: "Cancel", value: null }], true);
  $$(".form-pick button").forEach((b) => (b.onclick = () => modal.close(b.dataset.id)));
  const id = await p;
  if (id) newRecord(id);
}

async function showRecord(r, printable) {
  const rows = Object.entries(r.data).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  const html = `<div class="rec-detail">
      <a href="/api/records/${r.id}/file" target="_blank" title="Open the saved PDF"><img src="/api/records/${r.id}/preview?v=${encodeURIComponent(r.file_saved || r.updated)}" alt="Certificate"></a>
      <div>
        <h3>${esc(r.title || "(untitled)")}</h3>
        <p class="muted small">${esc(r.template_name)} · saved ${fmtDate(r.updated)}${r.printed_at ? ` · printed ${fmtDate(r.printed_at)}${r.print_count > 1 ? ` (${r.print_count}×)` : ""}` : " · not printed yet"}</p>
        <dl class="facts">${rows || '<dd class="muted">No entries.</dd>'}</dl>
      </div></div>`;
  const buttons = [{ label: "Close", value: null }, { label: "Delete", value: "del", cls: "danger-ghost" },
    { label: "Download PDF", value: "dl" }, { label: "Open PDF", value: "pdf" }];
  if (printable) buttons.push({ label: "Copy", value: "dup" }, { label: "Print again", value: "print" }, { label: "Open & edit", value: "open", cls: "primary" });
  const act = await modal(html, buttons, true);
  if (act === "pdf") window.open(`/api/records/${r.id}/file`, "_blank");
  if (act === "dl") window.location = `/api/records/${r.id}/file?download=1`;
  if (act === "open") openRecord(r.id);
  if (act === "print") { await openRecord(r.id); printDialog(); }
  if (act === "dup") { const c = await api(`/api/records/${r.id}/duplicate`, { method: "POST", json: {} }); openRecord(c.id); }
  if (act === "del" && await confirmBox(`Delete <b>${esc(r.title)}</b> and its saved PDF from the register?`, "Delete")) {
    await api(`/api/records/${r.id}`, { method: "DELETE" }); showRegister();
  }
}

// ------------------------------------------------------------------ settings / printer alignment
async function showSettings() {
  const [health, tpls] = await Promise.all([api("/api/health"), api("/api/templates")]);
  S.settings = await api("/api/settings");
  S.health = health;
  renderUpdateInfo();
  const sizes = new Map();
  for (const t of tpls) {
    const full = await api(`/api/templates/${t.id}`);
    const p = full.pages[0];
    sizes.set(`${round(p.width_mm, 1)}x${round(p.height_mm, 1)}`, `${p.size_name} ${p.width_mm > p.height_mm ? "landscape" : "portrait"} (${round(p.width_mm, 1)} × ${round(p.height_mm, 1)} mm) – ${t.name}`);
  }
  for (const [n, [w, h]] of [["A4", PAPER.A4], ["A5", PAPER.A5]]) {
    if (!sizes.has(`${w}x${h}`)) sizes.set(`${w}x${h}`, `${n} portrait (${w} × ${h} mm)`);
    if (!sizes.has(`${h}x${w}`)) sizes.set(`${h}x${w}`, `${n} landscape (${h} × ${w} mm)`);
  }
  const keep = $("#calPaper").value;
  $("#calPaper").innerHTML = [...sizes].map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  if (keep && sizes.has(keep)) $("#calPaper").value = keep;
  updateCalHints();
  const ps = S.settings.printer_profiles || [];
  $("#profileList").innerHTML = ps.length ? ps.map((p) => `<li><span><b>${esc(p.name)}</b> · paper ${p.page ? `${p.page[0]} × ${p.page[1]} mm` : "?"} · correction ${p.dx >= 0 ? "+" : ""}${p.dx} / ${p.dy >= 0 ? "+" : ""}${p.dy} mm</span>
    <button class="btn small danger-ghost" data-del="${p.id}">Delete</button></li>`).join("")
    : `<li class="muted">No alignment saved yet – prints use no correction.</li>`;
  $$("#profileList [data-del]").forEach((b) => (b.onclick = async () => { S.settings = await api(`/api/printer-profiles/${b.dataset.del}`, { method: "DELETE" }); showSettings(); }));
  renderSigGrid();
  $("#dataInfo").innerHTML = `Data folder: <b>${esc(health.data_dir)}</b><br>Text recognition: ${esc(health.ocr_engines.join(", ") || "none")}`;
}
function calPaper() { const [w, h] = $("#calPaper").value.split("x").map(Number); return { w, h }; }
function updateCalHints() {
  const { w, h } = calPaper();
  $("#calCx").placeholder = round(w - 20, 1).toFixed(1);
  $("#calCy").placeholder = round(h - 20, 1).toFixed(1);
}
function profileFor(page) {
  const ps = (S.settings && S.settings.printer_profiles) || [];
  const exact = ps.filter((p) => p.page && Math.abs(p.page[0] - page.width_mm) < 1.5 && Math.abs(p.page[1] - page.height_mm) < 1.5);
  return exact.find((p) => p.id === S.settings.default_profile) || exact[exact.length - 1] || null;
}

// ================================================================== editor
const design = () => S.adjust;
const curPage = () => S.template.pages[S.page];
const fieldById = (id) => S.fields.find((f) => f.id === id);
const scale = () => S.zoom * PX_PER_MM;
function normField(f) {
  const g = { ...FIELD_DEFAULTS, ...f };
  for (const k of ["x", "y", "w", "h", "size", "baseline_offset", "padding", "letter_spacing", "line_height"]) g[k] = +g[k] || 0;
  g.w = Math.max(1, g.w); g.h = Math.max(1, g.h); g.size = Math.max(2, g.size || 11); g.line_height = g.line_height || 1.25;
  return g;
}
const orderedFields = () => [...S.fields].sort((a, b) => a.page - b.page || Math.round(a.y / 3) - Math.round(b.y / 3) || a.x - b.x);

async function newRecord(templateId, adjust = false) {
  const tpl = await api(`/api/templates/${templateId}`);
  await openEditor(tpl, null, { adjust });
}
async function openRecord(id) {
  const rec = await api(`/api/records/${id}`);
  const tpl = await api(`/api/templates/${rec.template_id}`);
  await openEditor(tpl, rec, {});
}

async function openEditor(tpl, rec, { banner = "", adjust = false } = {}) {
  S.template = tpl;
  S.record = rec;
  S.fields = tpl.fields.map(normField);
  S.values = rec ? { ...rec.values } : {};
  S.page = 0; S.selected.clear(); S.undo = []; S.redo = []; S.mode = "select";
  S.sig = { on: !!(tpl.sigstamp && tpl.sigstamp.on), items: { ...((tpl.sigstamp && tpl.sigstamp.items) || {}) } };
  showSigToggle();
  S.dirtyValues = false; S.dirtyFields = false; S.titleTouched = false;
  await show("editor");
  $("#edForm").textContent = tpl.name;
  $("#recTitle").value = rec ? rec.title : "";
  setBanner(banner);
  $("#pageSel").innerHTML = tpl.pages.map((p, i) => `<option value="${i}">Page ${i + 1} / ${tpl.pages.length}</option>`).join("");
  $("#pageSel").hidden = tpl.pages.length < 2;
  fillFontSelect();
  await ensureFieldFonts(S.fields);
  await loadPageImage();
  zoomFit();
  if (S.sig.on) { await loadSigStatus(); if (ensureSigPlaces()) saveSig(); }
  setAdjust(adjust);
  if (!adjust) {
    const first = orderedFields().find((f) => f.kind !== "checkbox" && !S.values[f.id]);
    if (first) setTimeout(() => { const inp = $(`#fillList [data-fill="${first.id}"]`); if (inp) inp.focus(); }, 60);
  }
}
function setBanner(html, kind = "") {
  const b = $("#banner");
  b.hidden = !html;
  b.className = "banner " + kind;
  b.innerHTML = html ? `<span>${html}</span><button class="btn" id="bannerClose">OK</button>` : "";
  if (html) $("#bannerClose").onclick = () => setBanner("");
}

function setAdjust(on) {
  if (S.editing) closeInlineEditor(true);
  S.adjust = on;
  S.mode = "select";
  S.selected.clear();
  $("#tbDesign").hidden = !on;
  $("#designPanel").hidden = !on;
  $("#fillPanel").hidden = on;
  $("#btnAdjust").classList.toggle("active", on);
  $("#btnFromRegister").hidden = on;
  $("#btnPrint").hidden = on;
  if (on) {
    switchTab("fields");
    renderPageTab();
    setBanner(`You are adjusting the form <b>${esc(S.template.name)}</b>: changes apply to every certificate printed with it. ` +
      `Drag fields to move them, drag the corners to resize, <b>＋ Field</b> to add a missing one.`, "info");
  } else if ($("#banner").classList.contains("info")) setBanner("");
  renderLists(); render(); refreshProps();
}

function fillPageSelect() { $("#pageSel").value = S.page; }
async function loadPageImage() {
  const img = $("#pageImg");
  const url = `/api/templates/${S.template.id}/pages/${S.page}/image?v=${encodeURIComponent(S.template.updated || "")}`;
  if (img.dataset.src !== url) {
    img.dataset.src = url;
    await new Promise((res) => { img.onload = res; img.onerror = res; img.src = url; });
  }
}
function layoutPage() {
  const p = curPage(), s = scale();
  $("#page").style.width = p.width_mm * s + "px";
  $("#page").style.height = p.height_mm * s + "px";
  $("#zoomLabel").textContent = Math.round(S.zoom * 100) + "%";
  $("#textLayer").setAttribute("viewBox", `0 0 ${p.width_mm * s} ${p.height_mm * s}`);
  render();
}
function zoomTo(z, anchor) {
  const wrap = $("#canvasWrap"), old = scale(), rect = $("#page").getBoundingClientRect();
  const wr = wrap.getBoundingClientRect();
  const ax = anchor ? anchor.x : wr.left + wrap.clientWidth / 2, ay = anchor ? anchor.y : wr.top + wrap.clientHeight / 2;
  const mmX = (ax - rect.left) / old, mmY = (ay - rect.top) / old;
  S.zoom = Math.min(8, Math.max(0.2, z));
  layoutPage();
  const r2 = $("#page").getBoundingClientRect();
  wrap.scrollLeft += r2.left + mmX * scale() - ax;
  wrap.scrollTop += r2.top + mmY * scale() - ay;
}
function zoomFit() {
  S.zoom = Math.max(0.2, ($("#canvasWrap").clientWidth - 60) / (curPage().width_mm * PX_PER_MM));
  layoutPage();
}

// ---------------------------------------------------------------- render page
function render() {
  if (S.view !== "editor" || !S.template) return;
  const s = scale(), pg = $("#page");
  pg.classList.toggle("design", design());
  pg.classList.toggle("fill", !design());
  pg.classList.toggle("show-outlines", true);
  pg.classList.toggle("draw", S.mode === "draw");
  pg.classList.toggle("pick", S.mode === "pick");
  const svg = [], boxes = [];
  const single = S.selected.size === 1 && design();
  for (const f of S.fields) {
    if (f.page !== S.page) continue;
    const sel = S.selected.has(f.id);
    let shown = S.values[f.id] ?? f.default ?? "", sample = false;
    if (design() && !shown) { shown = f.kind === "checkbox" ? "x" : f.name || "Sample"; sample = true; }
    const hidden = S.editing && S.editing.id === f.id;
    if (!hidden && f.kind === "checkbox") {
      if (isChecked(shown)) {
        const inset = Math.min(f.w, f.h) * 0.22, wdt = Math.max(0.25, Math.min(f.w, f.h) * 0.09) * s;
        const x0 = (f.x + inset) * s, y0 = (f.y + inset) * s, x1 = (f.x + f.w - inset) * s, y1 = (f.y + f.h - inset) * s;
        svg.push(`<g stroke="${f.color}" stroke-width="${wdt}" stroke-linecap="round" class="${sample ? "sample" : ""}"><line x1="${x0}" y1="${y0}" x2="${x1}" y2="${y1}"/><line x1="${x0}" y1="${y1}" x2="${x1}" y2="${y0}"/></g>`);
      }
    } else if (!hidden && shown) {
      for (const r of layoutText(f, String(shown))) {
        svg.push(`<text x="${r.x * s}" y="${r.baseline * s}" font-family="${fontAlias(f.font)}" font-size="${r.size * MM_PER_PT * s}" fill="${f.color}"` +
          `${f.letter_spacing ? ` letter-spacing="${f.letter_spacing * MM_PER_PT * s}"` : ""} class="${sample ? "sample" : ""}" xml:space="preserve">${esc(r.text)}</text>`);
      }
    }
    const handles = sel && single ? ["nw", "n", "ne", "e", "se", "s", "sw", "w"].map((h) => `<div class="handle" data-h="${h}"></div>`).join("") : "";
    const empty = !design() && !String(S.values[f.id] ?? f.default ?? "").trim() ? " empty-required" : "";
    boxes.push(`<div class="fbox kind-${f.kind}${sel ? " sel" : ""}${empty}" data-id="${f.id}" style="left:${f.x * s}px;top:${f.y * s}px;width:${f.w * s}px;height:${f.h * s}px" title="${esc(f.name)}"><div class="tag">${esc(f.name || "Field")}</div>${handles}</div>`);
  }
  if (S.sig.on && S.sigStatus) {
    for (const k of SIG_KINDS) {
      const it = S.sig.items[k], st = S.sigStatus[k];
      if (!it || !st || !st.present || it.page !== S.page) continue;
      const hs = ["nw", "ne", "se", "sw"].map((h) => `<div class="handle" data-h="${h}"></div>`).join("") +
        `<div class="handle rot" data-h="rot" title="Drag to rotate – double-click to straighten"></div>`;
      boxes.push(`<div class="sbox${S.sigSel === k ? " sel" : ""}" data-sig="${k}" style="left:${it.x * s}px;top:${it.y * s}px;width:${it.w * s}px;height:${it.h * s}px;transform:rotate(${it.rot || 0}deg)" title="${SIG_LABEL[k]} – drag to move, corners to resize, round handle to rotate">` +
        `<img src="/api/sigstamp/${k}/image?v=${st.v}" alt=""><div class="tag">${SIG_LABEL[k]}</div>${hs}</div>`);
    }
  }
  const sel = S.sig.on && S.sigSel && S.sig.items[S.sigSel];
  if (sel && sel.page === S.page && S.sigStatus && S.sigStatus[S.sigSel] && S.sigStatus[S.sigSel].present) {
    const r = sel.rot || 0, rad = r * Math.PI / 180;
    const bh = sel.w * Math.abs(Math.sin(rad)) + sel.h * Math.abs(Math.cos(rad));
    const bw = sel.w * Math.abs(Math.cos(rad)) + sel.h * Math.abs(Math.sin(rad));
    const left = (sel.x + sel.w / 2 - bw / 2) * s, top = (sel.y + sel.h / 2 + bh / 2) * s + 10;
    boxes.push(`<div class="sbar" style="left:${left}px;top:${top}px">` +
      `<b>${SIG_LABEL[S.sigSel]}</b>` +
      `<label>Size <input type="number" id="sbSize" min="10" max="500" step="5" value="${Math.round(sel.w / sigBaseW(S.sigSel) * 100)}"> %</label>` +
      `<label>Angle <input type="number" id="sbRot" min="-180" max="180" step="1" value="${r}"> °</label>` +
      `<button class="btn small" id="sbReset" title="Original size, straight">Reset</button>` +
      `<button class="btn small" id="sbClose" title="Close" aria-label="Close">×</button></div>`);
  }
  $("#textLayer").innerHTML = svg.join("");
  $("#boxLayer").innerHTML = boxes.join("");
  if (sel && $("#sbSize")) {
    const apply = (w, rot) => {
      const it = S.sig.items[S.sigSel], asp = it.w / it.h, cx = it.x + it.w / 2, cy = it.y + it.h / 2;
      if (w != null) { it.w = round(Math.max(5, w)); it.h = round(it.w / asp); it.x = round(cx - it.w / 2); it.y = round(cy - it.h / 2); }
      if (rot != null) it.rot = Math.round((((rot + 180) % 360 + 360) % 360 - 180) * 10) / 10;
      render(); saveSig();
    };
    $("#sbSize").onchange = (e) => { const v = parseFloat(e.target.value); if (v > 0) apply(sigBaseW(S.sigSel) * v / 100, null); };
    $("#sbRot").onchange = (e) => { const v = parseFloat(e.target.value); if (!isNaN(v)) apply(null, v); };
    $("#sbReset").onclick = () => apply(sigBaseW(S.sigSel), 0);
    $("#sbClose").onclick = () => { S.sigSel = null; render(); };
  }
}

// ---------------------------------------------------------------- signature & stamp
const SIG_KINDS = ["signature", "stamp"];
const SIG_LABEL = { signature: "Signature", stamp: "Stamp" };
async function loadSigStatus() {
  try { S.sigStatus = await api("/api/sigstamp"); } catch (_) { S.sigStatus = { signature: { present: false }, stamp: { present: false } }; }
  return S.sigStatus;
}
// 100 % = the size it gets when first placed
function sigBaseW(k) {
  const st = S.sigStatus && S.sigStatus[k];
  if (!st || !st.aspect) return 50;
  let w = k === "stamp" ? 35 : 55;
  const maxH = k === "stamp" ? 45 : 25;
  if (w / st.aspect > maxH) w = maxH * st.aspect;
  return w;
}
function showSigToggle() {
  $("#sigOn").checked = !!S.sig.on;
  $("#sigToggle").classList.toggle("on", !!S.sig.on);
}
// Put each available image at the bottom of the page the first time; follow a replaced image's proportions.
function ensureSigPlaces() {
  let changed = false;
  const p = S.template.pages[S.page] || S.template.pages[0];
  for (const k of SIG_KINDS) {
    const st = S.sigStatus && S.sigStatus[k];
    if (!st || !st.present) continue;
    const it = S.sig.items[k];
    if (!it) {
      let w = k === "stamp" ? 35 : 55, h = w / st.aspect;
      const maxH = k === "stamp" ? 45 : 25;
      if (h > maxH) { h = maxH; w = h * st.aspect; }
      const x = k === "stamp" ? p.width_mm / 2 - 10 - w : p.width_mm / 2 + 10;
      S.sig.items[k] = { page: S.page, x: round(x), y: round(p.height_mm - 25 - h), w: round(w), h: round(h) };
      changed = true;
    } else if (Math.abs(it.w / it.h - st.aspect) > 0.02 * st.aspect) {
      it.h = round(it.w / st.aspect); changed = true;
    }
  }
  return changed;
}
function saveSig() {
  const tid = S.template.id, body = { sigstamp: S.sig };
  S.sigSaving = api(`/api/templates/${tid}`, { method: "PUT", json: body })
    .then((t) => { if (S.template && S.template.id === tid) S.template.sigstamp = t.sigstamp; })
    .catch((e) => toast("Saving signature and stamp failed: " + e.message, "err", 6000));
  return S.sigSaving;
}
async function toggleSig(on) {
  if (on) {
    const st = await loadSigStatus();
    if (!SIG_KINDS.some((k) => st[k] && st[k].present)) {
      showSigToggle();
      if (await confirmBox("No signature or stamp added yet. Add them once under <b>Printer &amp; settings</b> – open it now?", "Open settings")) {
        if (!isDirty() || (await save(true))) show("settings");
      }
      return;
    }
    ensureSigPlaces();
  }
  S.sig.on = on;
  showSigToggle();
  render();
  saveSig();
  if (on) $("#statusMsg").textContent = "Drag signature and stamp to their place – corners resize them";
}

async function renderSigGrid() {
  const st = await loadSigStatus();
  const canScan = !!(S.scan && S.scan.status && S.scan.status.supported && S.scan.status.scanners.length);
  $("#sigGrid").innerHTML = SIG_KINDS.map((k) => {
    const x = st[k] || {};
    return `<div class="sig-slot"><b>${SIG_LABEL[k]}</b>
      <div class="sig-prev">${x.present ? `<img src="/api/sigstamp/${k}/image?v=${x.v}" alt="${SIG_LABEL[k]}">` : `<span class="muted">Not added yet</span>`}</div>
      <div class="actions-inline">
        <button class="btn small" data-sig-up="${k}">${x.present ? "Replace…" : "Upload…"}</button>
        ${canScan ? `<button class="btn small" data-sig-scan="${k}">Scan</button>` : ""}
        ${x.present ? `<button class="btn small danger-ghost" data-sig-del="${k}">Remove</button>` : ""}
      </div></div>`;
  }).join("");
  $$("[data-sig-up]").forEach((b) => (b.onclick = () => { S.sigKind = b.dataset.sigUp; $("#sigFile").value = ""; $("#sigFile").click(); }));
  $$("[data-sig-scan]").forEach((b) => (b.onclick = () => scanSig(b.dataset.sigScan, b)));
  $$("[data-sig-del]").forEach((b) => (b.onclick = async () => {
    if (!(await confirmBox(`Remove the ${SIG_LABEL[b.dataset.sigDel].toLowerCase()}?`, "Remove"))) return;
    S.sigStatus = await api(`/api/sigstamp/${b.dataset.sigDel}`, { method: "DELETE" });
    renderSigGrid();
  }));
}
async function uploadSig(kind, file, name) {
  const fd = new FormData();
  fd.append("file", file, name || file.name || "image.jpg");
  S.sigStatus = await api(`/api/sigstamp/${kind}`, { method: "POST", body: fd });
  toast(`${SIG_LABEL[kind]} saved`, "ok", 2500);
  renderSigGrid();
}
async function scanSig(kind, btn) {
  const dev = S.scan.status.scanners[0];
  btn.disabled = true; btn.textContent = "Scanning…";
  S.scan.busy = true;
  try {
    const r = await api("/api/scan", { method: "POST", json: { scanner: dev.id, paper: "A4", dpi: 300, color: true } });
    await uploadSig(kind, await r.blob(), "scan.jpg");
  } catch (e) { toast(e.message, "err", 8000); renderSigGrid(); }
  finally { S.scan.busy = false; }
}

// ---------------------------------------------------------------- side lists
function renderLists() { if (design()) renderFieldList(); else renderFillList(); }

function renderFillList() {
  const box = $("#fillList");
  const fields = orderedFields();
  if (!fields.length) { box.innerHTML = `<div class="pad muted">This form has no fields yet. Click <b>Adjust fields</b> to add them.</div>`; return; }
  const multi = S.template.pages.length > 1;
  let html = "", lastPage = -1;
  for (const f of fields) {
    if (multi && f.page !== lastPage) { html += `<div class="fl-page">Page ${f.page + 1}</div>`; lastPage = f.page; }
    const v = S.values[f.id] ?? f.default ?? "";
    const sel = S.selected.has(f.id) ? " sel" : "";
    let input;
    if (f.kind === "checkbox") input = `<label class="check"><input type="checkbox" data-fill="${f.id}" ${isChecked(v) ? "checked" : ""}> ${esc(f.name)}</label>`;
    else if (f.kind === "multiline") input = `<label for="in_${f.id}">${esc(f.name)}</label><textarea id="in_${f.id}" data-fill="${f.id}">${esc(v)}</textarea>`;
    else input = `<label for="in_${f.id}">${esc(f.name)}</label><input id="in_${f.id}" data-fill="${f.id}" value="${esc(v)}" autocomplete="off">`;
    html += `<div class="fl-fill${sel}" data-id="${f.id}">${input}</div>`;
  }
  const st = box.parentElement.scrollTop;
  box.innerHTML = html;
  box.parentElement.scrollTop = st;
}
function syncFillInput(id) {
  const inp = $(`#fillList [data-fill="${id}"]`);
  if (!inp || document.activeElement === inp) return;
  if (inp.type === "checkbox") inp.checked = isChecked(S.values[id]);
  else inp.value = S.values[id] ?? "";
}
function highlightFill(id) {
  $$("#fillList .fl-fill").forEach((el) => el.classList.toggle("sel", el.dataset.id === id));
}

function renderFieldList() {
  const box = $("#fieldList");
  const fields = orderedFields();
  if (!fields.length) { box.innerHTML = `<div class="pad muted">No fields yet. Click <b>＋ Field</b> and drag a rectangle over an empty box on the form.</div>`; return; }
  let html = "", lastPage = -1;
  for (const f of fields) {
    if (S.template.pages.length > 1 && f.page !== lastPage) { html += `<div class="fl-page">Page ${f.page + 1}</div>`; lastPage = f.page; }
    const kind = { text: "line", multiline: "several lines", checkbox: "checkbox" }[f.kind];
    html += `<div class="fl-item${S.selected.has(f.id) ? " sel" : ""}" data-id="${f.id}"><span class="nm">${esc(f.name || "Field")}</span><span class="kd">${kind} · ${round(f.size, 1)} pt</span></div>`;
  }
  const st = box.parentElement.scrollTop;
  box.innerHTML = html;
  box.parentElement.scrollTop = st;
}

// ---------------------------------------------------------------- selection + undo
function selectOnly(id, scrollTo = true) {
  S.selected = new Set(id ? [id] : []);
  const f = id && fieldById(id);
  if (f && f.page !== S.page) { S.page = f.page; fillPageSelect(); loadPageImage().then(layoutPage); }
  render(); renderLists(); refreshProps();
  if (f && scrollTo) scrollFieldIntoView(f);
}
function scrollFieldIntoView(f) {
  const wrap = $("#canvasWrap"), s = scale(), pg = $("#page");
  const top = pg.offsetTop + f.y * s, left = pg.offsetLeft + f.x * s;
  if (top < wrap.scrollTop + 40 || top + f.h * s > wrap.scrollTop + wrap.clientHeight - 40) wrap.scrollTop = top - wrap.clientHeight / 3;
  if (left < wrap.scrollLeft || left + f.w * s > wrap.scrollLeft + wrap.clientWidth) wrap.scrollLeft = left - 40;
}
function snapshot() { S.undo.push(JSON.stringify(S.fields)); if (S.undo.length > 80) S.undo.shift(); S.redo = []; }
function undo() {
  if (!S.undo.length) return;
  S.redo.push(JSON.stringify(S.fields));
  S.fields = JSON.parse(S.undo.pop());
  S.selected = new Set([...S.selected].filter((id) => fieldById(id)));
  markFields(); render(); renderLists(); refreshProps();
}
function redo() {
  if (!S.redo.length) return;
  S.undo.push(JSON.stringify(S.fields));
  S.fields = JSON.parse(S.redo.pop());
  markFields(); render(); renderLists(); refreshProps();
}

// ---------------------------------------------------------------- pointer
let drag = null;
function pagePoint(ev) { const r = $("#page").getBoundingClientRect(), s = scale(); return { x: (ev.clientX - r.left) / s, y: (ev.clientY - r.top) / s }; }
const rectOf = (a, b) => ({ x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) });
function updateMarquee() {
  const m = $("#marquee"), s = scale(), r = rectOf(drag.start, drag.cur);
  Object.assign(m.style, { left: r.x * s + "px", top: r.y * s + "px", width: r.w * s + "px", height: r.h * s + "px" });
  m.hidden = false;
}
function setMode(m) {
  S.mode = m;
  $("#btnAddField").classList.toggle("active", m === "draw");
  $("#statusMsg").textContent = m === "draw" ? "Drag a rectangle over the empty box (Esc cancels)" :
    m === "pick" ? "Drag a rectangle around printed text on the form (Esc cancels)" : "";
  render();
}

function onPointerDown(ev) {
  if (ev.button !== 0 || ev.target.closest(".inline-edit")) return;
  const pt = pagePoint(ev), handle = ev.target.closest(".handle"), box = ev.target.closest(".fbox");
  if (S.editing) closeInlineEditor(true);
  if (ev.target.closest(".sbar")) return;
  const sb = ev.target.closest(".sbox");
  if (!sb && S.sigSel) { S.sigSel = null; render(); }
  if (sb && S.mode === "select") {
    const k = sb.dataset.sig;
    if (S.sigSel !== k) { S.sigSel = k; render(); }
    drag = { type: "sig", kind: k, h: handle ? handle.dataset.h : "", start: pt, orig: { ...S.sig.items[k] }, moved: false };
    $("#page").setPointerCapture(ev.pointerId);
    ev.preventDefault(); return;
  }
  if ((S.mode === "draw" || S.mode === "pick") && design()) {
    drag = { type: S.mode, start: pt, cur: pt };
    $("#page").setPointerCapture(ev.pointerId);
    updateMarquee(); ev.preventDefault(); return;
  }
  if (!design()) {
    if (box) {
      const f = fieldById(box.dataset.id);
      S.selected = new Set([f.id]); highlightFill(f.id);
      if (f.kind === "checkbox") toggleCheckbox(f); else openInlineEditor(f);
    } else { S.selected.clear(); highlightFill(null); render(); }
    ev.preventDefault(); return;
  }
  if (handle && box) {
    const f = fieldById(box.dataset.id);
    drag = { type: "resize", h: handle.dataset.h, start: pt, orig: { ...f }, id: f.id, snap: false };
  } else if (box) {
    const id = box.dataset.id;
    if (ev.shiftKey || ev.ctrlKey || ev.metaKey) { if (S.selected.has(id)) S.selected.delete(id); else S.selected.add(id); }
    else if (!S.selected.has(id)) S.selected = new Set([id]);
    drag = { type: "move", start: pt, orig: [...S.selected].map((i) => ({ ...fieldById(i) })), snap: false };
    render(); renderLists(); refreshProps();
  } else {
    if (!ev.shiftKey) S.selected.clear();
    drag = { type: "marquee", start: pt, cur: pt, base: new Set(S.selected) };
    updateMarquee(); render(); renderLists(); refreshProps();
  }
  $("#page").setPointerCapture(ev.pointerId);
  ev.preventDefault();
}
function onPointerMove(ev) {
  const pt = pagePoint(ev);
  $("#cursorPos").textContent = `x ${pt.x.toFixed(1)} mm   y ${pt.y.toFixed(1)} mm`;
  if (!drag) return;
  const dx = pt.x - drag.start.x, dy = pt.y - drag.start.y;
  if (drag.type === "sig") {
    const it = S.sig.items[drag.kind], o = drag.orig;
    if (!drag.moved && Math.hypot(dx, dy) * scale() < 2) return;
    drag.moved = true;
    if (!drag.h) { it.x = round(o.x + dx); it.y = round(o.y + dy); }
    else if (drag.h === "rot") {
      const cx = o.x + o.w / 2, cy = o.y + o.h / 2;
      let a = Math.atan2(pt.x - cx, cy - pt.y) * 180 / Math.PI;     // 0° = handle straight up
      if (Math.abs(a) < 2) a = 0;
      it.rot = Math.round(a * 10) / 10;
      $("#statusMsg").textContent = `${SIG_LABEL[drag.kind]}: rotated ${it.rot.toFixed(1)}°`;
      render(); return;
    } else if (o.rot) {
      // turned: resize around the centre, along the image's own axes
      const r = o.rot * Math.PI / 180, lx = dx * Math.cos(r) + dy * Math.sin(r);
      const asp = o.w / o.h, east = drag.h.includes("e");
      const w = Math.max(5, o.w + 2 * (east ? lx : -lx)), h = w / asp;
      it.w = round(w); it.h = round(h);
      it.x = round(o.x + (o.w - w) / 2); it.y = round(o.y + (o.h - h) / 2);
    } else {
      const asp = o.w / o.h, east = drag.h.includes("e"), south = drag.h.includes("s");
      const w = Math.max(5, o.w + (east ? dx : -dx));
      const h = w / asp;
      it.w = round(w); it.h = round(h);
      it.x = round(east ? o.x : o.x + o.w - w);
      it.y = round(south ? o.y : o.y + o.h - h);
    }
    $("#statusMsg").textContent = `${SIG_LABEL[drag.kind]}: ${it.w.toFixed(1)} × ${it.h.toFixed(1)} mm`;
    render(); return;
  }
  if (drag.type === "move") {
    if (!drag.snap && Math.hypot(dx, dy) * scale() < 3) return;
    if (!drag.snap) { snapshot(); drag.snap = true; }
    for (const o of drag.orig) { const f = fieldById(o.id); f.x = round(o.x + dx); f.y = round(o.y + dy); }
    $("#statusMsg").textContent = `moved ${dx.toFixed(1)} / ${dy.toFixed(1)} mm`;
    render(); markFields();
  } else if (drag.type === "resize") {
    if (!drag.snap) { snapshot(); drag.snap = true; }
    const f = fieldById(drag.id), o = drag.orig, h = drag.h;
    let x0 = o.x, y0 = o.y, x1 = o.x + o.w, y1 = o.y + o.h;
    if (h.includes("w")) x0 = Math.min(x1 - 1, o.x + dx);
    if (h.includes("e")) x1 = Math.max(x0 + 1, o.x + o.w + dx);
    if (h.includes("n")) y0 = Math.min(y1 - 1, o.y + dy);
    if (h.includes("s")) y1 = Math.max(y0 + 1, o.y + o.h + dy);
    Object.assign(f, { x: round(x0), y: round(y0), w: round(x1 - x0), h: round(y1 - y0) });
    $("#statusMsg").textContent = `${f.w.toFixed(1)} × ${f.h.toFixed(1)} mm`;
    render(); markFields();
  } else {
    drag.cur = pt; updateMarquee();
    if (drag.type === "marquee") {
      const r = rectOf(drag.start, pt);
      S.selected = new Set(drag.base);
      for (const f of S.fields) if (f.page === S.page && f.x < r.x + r.w && f.x + f.w > r.x && f.y < r.y + r.h && f.y + f.h > r.y) S.selected.add(f.id);
      render();
    }
  }
}
function onPointerUp(ev) {
  if (!drag) return;
  const d = drag; drag = null;
  $("#marquee").hidden = true; $("#statusMsg").textContent = "";
  if (d.type === "sig") { if (d.moved) saveSig(); return; }
  const pt = pagePoint(ev);
  if (d.type === "draw") {
    let r = rectOf(d.start, pt);
    if (r.w < 3 || r.h < 2) r = { x: d.start.x, y: d.start.y - 7, w: 50, h: 7 };
    snapshot();
    const ref = S.fields[0] || {};
    const style = {};
    for (const k of STYLE_KEYS) if (ref[k] !== undefined) style[k] = ref[k];
    const f = normField({ ...FIELD_DEFAULTS, ...style, id: uid(), page: S.page, name: `Field ${S.fields.length + 1}`,
      x: round(r.x), y: round(r.y), w: round(r.w), h: round(r.h), kind: r.h > 16 ? "multiline" : "text", valign: r.h > 16 ? "top" : "baseline" });
    S.fields.push(f);
    if (!ev.shiftKey) setMode("select");
    selectOnly(f.id, false);
    switchTab("props");
    markFields();
    setTimeout(() => { const n = $("#props [name=name]"); n.focus(); n.select(); }, 30);
  } else if (d.type === "pick") {
    setMode("select");
    const r = rectOf(d.start, pt);
    if (r.w > 2 && r.h > 1.5) matchFont(r);
  } else { renderLists(); refreshProps(); }
}

// ---------------------------------------------------------------- typing on the page
function toggleCheckbox(f) {
  S.values[f.id] = isChecked(S.values[f.id] ?? f.default) ? "" : "x";
  markValues(); render(); syncFillInput(f.id);
}
function openInlineEditor(f) {
  closeInlineEditor(true);
  const s = scale(), multi = f.kind === "multiline";
  const el = document.createElement(multi ? "textarea" : "input");
  el.className = "inline-edit";
  el.value = S.values[f.id] ?? f.default ?? "";
  el.setAttribute("autocomplete", "off");
  const px = f.size * MM_PER_PT * s;
  Object.assign(el.style, {
    left: f.x * s + "px", top: f.y * s + "px", width: f.w * s + "px", height: f.h * s + "px",
    font: `${px}px "${fontAlias(f.font)}"`, color: f.color, textAlign: f.align,
    paddingLeft: f.padding * s + "px", paddingRight: f.padding * s + "px",
    letterSpacing: f.letter_spacing ? f.letter_spacing * MM_PER_PT * s + "px" : "normal", lineHeight: multi ? f.line_height : "normal",
  });
  if (!multi) el.style.paddingTop = Math.max(0, (f.h - f.baseline_offset) * s - px * 1.05) + "px";
  S.editing = { id: f.id, el, old: el.value };
  $("#page").appendChild(el);
  if (!multi) attachSuggestions(el, f);
  el.addEventListener("input", () => { S.values[f.id] = el.value; markValues(); syncFillInput(f.id); });
  el.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { S.values[f.id] = S.editing.old; closeInlineEditor(false); e.preventDefault(); }
    else if (e.key === "Tab" || (e.key === "Enter" && !multi)) { e.preventDefault(); nextField(f, e.shiftKey ? -1 : 1); }
  });
  el.addEventListener("blur", () => setTimeout(() => { if (S.editing && S.editing.el === el) closeInlineEditor(true); }, 0));
  render();
  el.focus();
  if (!multi) el.select();
}
function closeInlineEditor(keep) {
  if (!S.editing) return;
  const { id, el } = S.editing;
  if (keep) S.values[id] = el.value;
  S.editing = null;
  el.remove();
  syncFillInput(id);
  render();
}
function nextField(f, dir) {
  const list = orderedFields().filter((x) => x.kind !== "checkbox");
  const i = list.findIndex((x) => x.id === f.id);
  const n = list[(i + dir + list.length) % list.length];
  closeInlineEditor(true);
  S.selected = new Set([n.id]); highlightFill(n.id);
  if (n.page !== S.page) { S.page = n.page; fillPageSelect(); loadPageImage().then(() => { layoutPage(); openInlineEditor(n); }); return; }
  scrollFieldIntoView(n);
  openInlineEditor(n);
}

// suggestions from the register (native datalist – works with the keyboard)
let suggTimer = null;
function attachSuggestions(input, f) {
  input.setAttribute("list", "sugg");
  input.addEventListener("input", () => {
    clearTimeout(suggTimer);
    const q = input.value.trim();
    if (q.length < 1) { $("#sugg").innerHTML = ""; return; }
    suggTimer = setTimeout(async () => {
      try {
        const items = await api(`/api/suggest?field=${encodeURIComponent(f.name)}&q=${encodeURIComponent(q)}`);
        $("#sugg").innerHTML = items.map((i) => `<option value="${esc(i.value)}">${esc(i.record_title)}</option>`).join("");
      } catch (_) { /* suggestions are optional */ }
    }, 120);
  });
}

// ---------------------------------------------------------------- fill from register
async function fillFromRegister() {
  let chosen = null;
  const html = `<h3>Fill from the register</h3>
    <p class="muted small">Choose a saved certificate. Matching details (names, dates, parents …) are copied into the <b>empty</b> fields of this form – also between different forms, e.g. from a baptism to a marriage certificate.</p>
    <input type="search" id="pickSearch" placeholder="Search by name, date, place…"><div class="pick-list" id="pickList"></div>`;
  const load = async () => {
    const rows = await api(`/api/records?q=${encodeURIComponent($("#pickSearch").value)}&limit=60`);
    $("#pickList").innerHTML = rows.filter((r) => !S.record || r.id !== S.record.id).map((r) =>
      `<div class="pick-item" data-id="${r.id}"><div class="t">${esc(r.title || "(untitled)")}</div><div class="s">${esc(r.template_name)} · ${esc(r.summary)}</div></div>`).join("")
      || `<div class="pad muted">Nothing found.</div>`;
    $$("#pickList .pick-item").forEach((el) => (el.onclick = () => { chosen = el.dataset.id; modal.close("pick"); }));
  };
  const p = modal(html, [{ label: "Cancel", value: null }], true);
  await load();
  $("#pickSearch").oninput = () => { clearTimeout(load._t); load._t = setTimeout(load, 150); };
  $("#pickSearch").focus();
  await p;
  if (!chosen) return;
  const src = await api(`/api/records/${chosen}`);
  const targetRoles = await api(`/api/templates/${S.template.id}/roles`);
  let role = "";
  const ask = async (title, list) => modal(`<h3>${title}</h3>`, [{ label: "Cancel", value: null }, ...list.map((r) => ({ label: r, value: r, cls: "primary" }))]);
  if (targetRoles.length >= 2) {
    role = await ask(`Copy “${esc(src.title)}” as which person on this form?`, targetRoles);
    if (!role) return;
  } else if (src.roles && src.roles.length >= 2 && src.template_id !== S.template.id) {
    role = await ask(`Which person of “${esc(src.title)}” should be copied?`, src.roles);
    if (!role) return;
  }
  const res = await api(`/api/records/${chosen}/map`, { method: "POST", json: { template_id: S.template.id, role } });
  let n = 0;
  for (const [fid, v] of Object.entries(res.values)) {
    if (!String(S.values[fid] ?? "").trim()) { S.values[fid] = v; n++; }
  }
  markValues(); render(); renderFillList();
  toast(n ? `${n} field(s) filled from “${src.title}”. Please check them.` : "No matching empty fields found.", n ? "ok" : "", 5000);
}

// ---------------------------------------------------------------- properties (adjust mode)
function fillFontSelect() {
  const groups = { bundled: "Built into DocFill", user: "Added fonts", system: "Installed on this computer" };
  const used = new Set(S.fields.map((f) => f.font));
  let html = "";
  const seen = new Set();
  for (const [src, label] of Object.entries(groups)) {
    const list = S.fonts.filter((f) => f.source === src && !(src === "system" && seen.has(f.label)));
    list.forEach((f) => seen.add(f.label));
    if (list.length) html += `<optgroup label="${label}">` + list.map((f) => `<option value="${esc(f.id)}">${esc(f.label)}</option>`).join("") + "</optgroup>";
  }
  const missing = [...used].filter((id) => !S.fontMap[id]);
  if (missing.length) html += `<optgroup label="Not available here">` + missing.map((id) => `<option value="${esc(id)}">${esc(id)}</option>`).join("") + "</optgroup>";
  $("#fontSel").innerHTML = html;
}
function refreshProps() {
  if (!design()) return;
  const sel = S.fields.filter((f) => S.selected.has(f.id));
  const form = $("#props");
  $("#propsEmpty").hidden = sel.length > 0;
  form.hidden = sel.length === 0;
  $("#matchResults").hidden = true;
  if (!sel.length) return;
  const common = (k) => (sel.every((f) => f[k] === sel[0][k]) ? sel[0][k] : "");
  $("#multiNote").hidden = sel.length < 2;
  $("#multiNote").textContent = `${sel.length} fields selected – changes apply to all of them.`;
  for (const el of form.elements) {
    if (!el.name || el.name === "colorHex") continue;
    const v = common(el.name);
    if (el.type === "checkbox") el.checked = !!v;
    else if (document.activeElement !== el) el.value = typeof v === "number" ? round(v, 2) : v;
  }
  form.elements.name.disabled = sel.length > 1;
  form.elements.default.disabled = sel.length > 1;
  form.elements.colorHex.value = common("color");
  $$("#alignSeg button").forEach((b) => b.classList.toggle("on", common("align") === b.dataset.v));
  form.elements.line_height.parentElement.hidden = common("kind") !== "multiline";
  form.elements.baseline_offset.disabled = common("valign") !== "baseline";
}
let propSnapTaken = false;
function applyProp(name, raw, commit) {
  const targets = S.propTargets || S.selected;
  const sel = S.fields.filter((f) => targets.has(f.id));
  if (!sel.length) return;
  if (!propSnapTaken) { snapshot(); propSnapTaken = true; }
  const numeric = ["x", "y", "w", "h", "size", "letter_spacing", "line_height", "baseline_offset", "padding"];
  for (const f of sel) {
    if (numeric.includes(name)) {
      const v = parseFloat(raw);
      if (Number.isNaN(v)) continue;
      f[name] = name === "w" || name === "h" ? Math.max(1, v) : name === "size" ? Math.max(2, v) : v;
    } else if (name === "auto_shrink") f[name] = !!raw;
    else f[name] = raw;
    if (name === "kind" && raw === "multiline" && f.valign === "baseline") f.valign = "top";
    if (name === "kind" && raw === "checkbox") { f.valign = "middle"; f.align = "center"; }
  }
  markFields();
  if (name === "font") ensureFont(raw).then(render); else render();
  if (commit) { propSnapTaken = false; renderLists(); refreshProps(); }
}
async function matchFont(r) {
  const box = $("#matchResults");
  switchTab("props");
  box.hidden = false;
  box.innerHTML = `<div class="hdr">Comparing fonts…</div>`;
  try {
    const res = await api(`/api/templates/${S.template.id}/match-font`, { method: "POST", json: { page: S.page, ...r } });
    if (!res.ranking.length) { box.innerHTML = `<div class="hdr">No match – select a longer word.</div>`; return; }
    await Promise.all(res.ranking.map((m) => ensureFont(m.font)));
    const sample = (res.text || "").slice(0, 28);
    box.innerHTML = `<div class="hdr">Found “${esc(res.text)}”. Click a font to use it (size and colour included).</div>` +
      res.ranking.map((m, i) => `<div class="mr" data-i="${i}"><span class="pv" style="font-family:'${fontAlias(m.font)}'">${esc(sample)}</span>` +
        `<span class="small muted">${esc(m.label)}<br>${Math.round(m.similarity * 100)} % · ${m.size} pt</span></div>`).join("");
    $$(".mr", box).forEach((el) => (el.onclick = () => {
      const m = res.ranking[+el.dataset.i];
      if (!S.selected.size) { toast("Select the field(s) first."); return; }
      snapshot();
      for (const f of S.fields) if (S.selected.has(f.id)) { f.font = m.font; f.size = m.size; f.color = res.color; }
      markFields(); render(); renderLists(); refreshProps();
      toast(`${m.label}, ${m.size} pt`, "ok");
    }));
  } catch (e) { box.innerHTML = `<div class="hdr">${esc(e.message)}</div>`; }
}
function switchTab(name) {
  $$("#sideTabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  for (const t of ["fields", "props", "page"]) $("#tab-" + t).hidden = t !== name;
}
function renderPageTab() {
  const p = curPage();
  $("#pgFormat").innerHTML = Object.keys(PAPER).map((k) => `<option>${k}</option>`).join("") + `<option value="Custom">Custom size</option>`;
  $("#pgFormat").value = PAPER[p.size_name] ? p.size_name : "Custom";
  $("#pgOrient").value = p.width_mm > p.height_mm ? "l" : "p";
  $("#pgW").value = round(p.width_mm, 1);
  $("#pgH").value = round(p.height_mm, 1);
  $("#pgNote").textContent = p.size_confident ? "" : "The paper size was estimated from a photo – please check it.";
  $("#tplName").value = S.template.name;
  $("#tplType").value = S.template.doc_type || "";
  api("/api/templates").then((list) => {
    $("#importSel").innerHTML = `<option value="">Choose…</option>` + list.filter((t) => t.id !== S.template.id).map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
  });
}
function setPageSize(w, h, name) {
  const p = curPage();
  p.width_mm = round(w, 2); p.height_mm = round(h, 2); p.size_name = name; p.size_confident = true;
  markFields(); layoutPage(); renderPageTab();
}
function deleteSelected() {
  if (!S.selected.size) return;
  snapshot();
  S.fields = S.fields.filter((f) => !S.selected.has(f.id));
  S.selected.clear();
  markFields(); render(); renderLists(); refreshProps();
}
function duplicateSelected() {
  if (!S.selected.size) return;
  snapshot();
  const copies = S.fields.filter((f) => S.selected.has(f.id)).map((f) => ({ ...f, id: uid(), name: f.name + " 2", y: round(f.y + f.h + 2), source: "manual" }));
  S.fields.push(...copies);
  S.selected = new Set(copies.map((f) => f.id));
  markFields(); render(); renderLists(); refreshProps();
}

// ---------------------------------------------------------------- save
async function save(silent = false, snapshot = true) {
  if (S.editing) closeInlineEditor(true);
  try {
    if (S.dirtyFields) {
      S.template = await api(`/api/templates/${S.template.id}`, { method: "PUT", json: {
        fields: S.fields, pages: S.template.pages, name: $("#tplName").value || S.template.name, doc_type: $("#tplType").value || S.template.doc_type } });
      S.dirtyFields = false;
      $("#edForm").textContent = S.template.name;
    }
    const hasValues = Object.values(S.values).some((v) => String(v ?? "").trim());
    const title = S.titleTouched ? $("#recTitle").value : (S.record ? S.record.title : "");
    // Every real save also keeps the finished certificate as a PDF in the register;
    // the 20-second auto-save only stores the data.
    if (S.record && (S.dirtyValues || S.titleTouched || (snapshot && (!silent || !S.record.file_saved)))) {
      S.record = await api(`/api/records/${S.record.id}`, { method: "PUT", json: { title, values: S.values, snapshot } });
    } else if (!S.record && (hasValues || (S.titleTouched && $("#recTitle").value.trim()))) {
      S.record = await api("/api/records", { method: "POST", json: { template_id: S.template.id, title, values: S.values, snapshot } });
    }
    S.dirtyValues = false; S.titleTouched = false;
    if (S.record && document.activeElement !== $("#recTitle")) $("#recTitle").value = S.record.title;
    showSaveState();
    if (!silent) toast("Saved", "ok", 1500);
    return true;
  } catch (e) { toast("Saving failed: " + e.message, "err", 6000); return false; }
}
setInterval(() => { if (S.view === "editor" && (S.dirtyValues || S.titleTouched) && !drag && !S.adjust) save(true, false); }, 20000);

// ---------------------------------------------------------------- print
async function printDialog() {
  if (!(await save(true))) return;
  if (S.sigSaving) await S.sigSaving;
  const p = S.template.pages[0];
  S.settings = await api("/api/settings");
  const prof = profileFor(p);
  const empty = S.fields.filter((f) => f.kind !== "checkbox" && !String(S.values[f.id] ?? f.default ?? "").trim()).length;
  const html = `<h3>Print</h3>
    <div class="print-grid"><div>
      <label class="radio-card"><input type="radio" name="pmode" value="text_only" checked><span><b>Onto the original certificate</b>
        <small>Only your text is printed. Put the empty certificate into the printer, the right way up.</small></span></label>
      <label class="radio-card"><input type="radio" name="pmode" value="full"><span><b>Test print on plain paper</b>
        <small>Form and text together – hold it against the light over a certificate to check the position.</small></span></label>
      <p class="small">${prof ? `Printer alignment: <b>${esc(prof.name)}</b> (correction ${prof.dx} / ${prof.dy} mm)` :
        `<span style="color:#a15c00">No printer alignment for this paper size yet</span> – set it up once under <i>Printer &amp; settings</i> for an exact position.`}</p>
      ${empty ? `<p class="small muted">${empty} field(s) are still empty – that is fine if they are not needed.</p>` : ""}
      <div class="hint">In the print window choose <b>Actual size / 100 %</b> (not “Fit”), paper ${esc(p.size_name)} ${p.width_mm > p.height_mm ? "landscape" : "portrait"}.</div>
    </div><div><img id="pvImg" alt="Preview"></div></div>`;
  const pv = async () => {
    const mode = $("input[name=pmode]:checked").value;
    const r = await api("/api/preview", { method: "POST", json: { template_id: S.template.id, fields: S.fields, values: S.values, page: 0, dpi: 60, mode, sigstamp: S.sig } });
    $("#pvImg").src = URL.createObjectURL(await r.blob());
  };
  let win = null;
  const run = async (download) => {
    const mode = $("input[name=pmode]:checked").value;
    const body = { template_id: S.template.id, fields: S.fields, values: S.values, format: "pdf", mode,
      sigstamp: S.sig, profile_id: prof ? prof.id : "", name: S.record ? S.record.title || S.template.name : S.template.name,
      record_id: S.record ? S.record.id : "", mark_printed: !download && mode === "text_only" };
    if (!download) win = window.open("", "_blank");
    try {
      const r = await api("/api/export", { method: "POST", json: body });
      const url = URL.createObjectURL(await r.blob());
      if (download) {
        const a = document.createElement("a");
        a.href = url; a.download = `${body.name}${mode === "text_only" ? " (text only)" : ""}.pdf`;
        document.body.appendChild(a); a.click(); a.remove();
      } else if (win) win.location = url; else window.open(url, "_blank");
    } catch (e) { if (win) win.close(); toast(e.message, "err", 6000); return false; }
    return true;
  };
  const p2 = modal(html, [{ label: "Close", value: 0 }, { label: "Save as PDF", value: 0, action: () => run(true) },
    { label: "Print", value: 1, cls: "primary", action: () => run(false) }], true);
  $$("input[name=pmode]").forEach((r) => (r.onchange = pv));
  pv();
  await p2;
}

// ================================================================== wiring
function wire() {
  $("#brand").onclick = () => show("forms");
  $$("#mainnav button").forEach((b) => (b.onclick = () => show(b.dataset.view)));
  $("#btnNew").onclick = () => openScan(false);
  $("#btnUpdateNow").onclick = updateDialog;
  $("#btnUpdateLater").onclick = () => { try { localStorage.setItem(skipKey(S.update.latest), "1"); } catch (_) {} $("#updateBar").hidden = true; };
  $("#btnUpdCheck").onclick = () => checkUpdate(true);
  $("#updAuto").onchange = async (e) => { S.settings = await api("/api/settings", { method: "PUT", json: { auto_update_check: e.target.checked } }); };
  $("#btnScanNew").onclick = () => openScan(true);
  $("#scanChip").onclick = () => { if (!S.scan.busy) openScan(!!(S.scan.status && S.scan.status.scanners.length)); };
  $("#btnUploadCancel").onclick = () => show("forms");
  const drop = $("#drop");
  $("#fileInput").onchange = (e) => { S.scanFiles = []; renderScanPages(); setUploadFile(e.target.files); };
  $("#btnScan").onclick = scanPage;
  $("#btnScanRefresh").onclick = loadScanners;
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files.length) setUploadFile(e.dataTransfer.files); });
  $("#btnAnalyze").onclick = addForm;

  // register
  $("#regSearch").oninput = () => { clearTimeout(showRegister._t); showRegister._t = setTimeout(showRegister, 200); };
  $("#regForm").onchange = showRegister;
  $("#regStatus").onchange = () => { REG.page = 1; renderRegister(); };
  $("#regWhen").onchange = () => { REG.page = 1; renderRegister(); };
  $("#regPageSize").onchange = () => { REG.page = 1; renderRegister(); };
  $("#regReset").onclick = () => { $("#regSearch").value = ""; $("#regForm").value = ""; $("#regStatus").value = ""; $("#regWhen").value = ""; REG.selected.clear(); showRegister(); };
  $("#regAll").onchange = (e) => {
    const start = (REG.page - 1) * REG.size;
    for (const r of REG.shown.slice(start, start + REG.size)) { if (e.target.checked) REG.selected.add(r.id); else REG.selected.delete(r.id); }
    renderRegister();
  };
  $("#btnCsv").onclick = () => exportRows(REG.shown.map((r) => r.id));
  $("#bulkExport").onclick = () => exportRows([...REG.selected]);
  $("#bulkDelete").onclick = async () => {
    const n = REG.selected.size;
    if (!(await confirmBox(`Delete ${n} certificate${n > 1 ? "s" : ""} and their saved PDFs from the register?`, "Delete"))) return;
    for (const id of REG.selected) await api(`/api/records/${id}`, { method: "DELETE" });
    REG.selected.clear();
    showRegister();
  };
  $("#btnNewCert").onclick = chooseForm;

  // settings
  $("#calPaper").onchange = updateCalHints;
  $("#btnCalPdf").onclick = () => { const { w, h } = calPaper(); window.open(`/api/calibration.pdf?w=${w}&h=${h}`, "_blank"); };
  $("#btnCalSave").onclick = async () => {
    const { w, h } = calPaper();
    const vals = ["#calAx", "#calAy", "#calCx", "#calCy"].map((s) => parseFloat($(s).value.replace(",", ".")));
    if (vals.some(Number.isNaN)) { toast("Please enter all four measurements.", "err"); return; }
    try {
      const r = await api("/api/printer-profiles", { method: "POST", json: { name: $("#calName").value || "My printer", w, h, ax: vals[0], ay: vals[1], cx: vals[2], cy: vals[3] } });
      S.settings = r.settings;
      ["#calAx", "#calAy", "#calCx", "#calCy"].forEach((s) => ($(s).value = ""));
      toast(`Saved – prints are now shifted by ${-r.profile.dx} / ${-r.profile.dy} mm to compensate.`, "ok", 6000);
      showSettings();
    } catch (e) { toast(e.message, "err", 7000); }
  };

  // editor toolbar
  $("#btnBack").onclick = () => show("forms");
  $("#btnAdjust").onclick = () => setAdjust(!S.adjust);
  $("#sigOn").onchange = (e) => toggleSig(e.target.checked);
  $("#page").addEventListener("dblclick", (e) => {
    const h = e.target.closest(".handle.rot"), sb = h && h.closest(".sbox");
    if (!sb) return;
    e.stopPropagation(); e.preventDefault();
    S.sig.items[sb.dataset.sig].rot = 0; render(); saveSig();
  }, true);
  $("#sigFile").onchange = async (e) => {
    const f = e.target.files[0];
    if (!f || !S.sigKind) return;
    try { await uploadSig(S.sigKind, f); } catch (err) { toast(err.message, "err", 8000); }
  };
  $("#btnDoneAdjust").onclick = async () => { if (S.dirtyFields) await save(true); setAdjust(false); toast("Form saved", "ok", 1500); };
  $("#btnFromRegister").onclick = fillFromRegister;
  $("#btnSave").onclick = () => save();
  $("#btnPrint").onclick = printDialog;
  $("#recTitle").oninput = () => { S.titleTouched = true; showSaveState(); };
  $("#btnAddField").onclick = () => setMode(S.mode === "draw" ? "select" : "draw");
  $("#btnDelField").onclick = deleteSelected;
  $("#btnDupField").onclick = duplicateSelected;
  $("#btnUndo").onclick = undo;
  $("#btnRedo").onclick = redo;
  $("#btnZoomIn").onclick = () => zoomTo(S.zoom * 1.25);
  $("#btnZoomOut").onclick = () => zoomTo(S.zoom / 1.25);
  $("#btnZoomFit").onclick = zoomFit;
  $("#pageSel").onchange = async (e) => { S.page = +e.target.value; S.selected.clear(); await loadPageImage(); layoutPage(); if (S.adjust) renderPageTab(); refreshProps(); };
  const pg = $("#page");
  pg.addEventListener("pointerdown", onPointerDown);
  pg.addEventListener("pointermove", onPointerMove);
  pg.addEventListener("pointerup", onPointerUp);
  pg.addEventListener("dblclick", (e) => {
    const box = e.target.closest(".fbox");
    if (box && design()) { selectOnly(box.dataset.id, false); switchTab("props"); setTimeout(() => $("#props [name=name]").focus(), 20); }
  });
  $("#canvasWrap").addEventListener("wheel", (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    zoomTo(S.zoom * (e.deltaY < 0 ? 1.12 : 1 / 1.12), { x: e.clientX, y: e.clientY });
  }, { passive: false });
  window.addEventListener("resize", () => { if (S.view === "editor") layoutPage(); });

  // fill list
  const fl = $("#fillList");
  fl.addEventListener("focusin", (e) => {
    const id = e.target.dataset.fill;
    if (!id) return;
    const f = fieldById(id);
    S.selected = new Set([id]); highlightFill(id);
    if (e.target.tagName === "INPUT" && e.target.type !== "checkbox" && !e.target._sugg) { attachSuggestions(e.target, f); e.target._sugg = true; }
    if (f.page !== S.page) { S.page = f.page; fillPageSelect(); loadPageImage().then(layoutPage); } else render();
    scrollFieldIntoView(f);
  });
  fl.addEventListener("input", (e) => {
    const id = e.target.dataset.fill;
    if (!id) return;
    S.values[id] = e.target.type === "checkbox" ? (e.target.checked ? "x" : "") : e.target.value;
    markValues(); render();
  });
  fl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.tagName === "INPUT" && e.target.type !== "checkbox") {
      e.preventDefault();
      const inputs = $$("#fillList [data-fill]");
      const i = inputs.indexOf(e.target);
      if (inputs[i + 1]) inputs[i + 1].focus();
    }
  });

  // adjust panel
  $$("#sideTabs button").forEach((b) => (b.onclick = () => switchTab(b.dataset.tab)));
  $("#fieldList").addEventListener("click", (e) => {
    const it = e.target.closest("[data-id]");
    if (!it) return;
    if (e.shiftKey) { S.selected.add(it.dataset.id); render(); renderLists(); refreshProps(); } else selectOnly(it.dataset.id);
  });
  const form = $("#props");
  form.addEventListener("input", (e) => {
    const el = e.target;
    if (!el.name) return;
    if (el.name === "colorHex") { if (/^#[0-9a-fA-F]{6}$/.test(el.value)) { applyProp("color", el.value.toLowerCase(), false); form.elements.color.value = el.value; } return; }
    applyProp(el.name, el.type === "checkbox" ? el.checked : el.value, false);
    if (el.name === "color") form.elements.colorHex.value = el.value;
  });
  form.addEventListener("change", (e) => {
    const el = e.target;
    if (!el.name || el.name === "colorHex") { propSnapTaken = false; return; }
    applyProp(el.name, el.type === "checkbox" ? el.checked : el.value, true);
  });
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("focusin", () => { S.propTargets = new Set(S.selected); });
  form.addEventListener("focusout", () => setTimeout(() => { if (!form.contains(document.activeElement)) S.propTargets = null; }, 0));
  $$("#alignSeg button").forEach((b) => (b.onclick = () => applyProp("align", b.dataset.v, true)));
  $("#btnMatchFont").onclick = () => setMode("pick");
  $("#fontUpload").onchange = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData(); fd.append("file", file);
    try {
      const f = await api("/api/fonts", { method: "POST", body: fd });
      await loadFonts(); fillFontSelect();
      if (S.selected.size) applyProp("font", f.id, true);
      toast(`Font “${f.label}” added`, "ok");
    } catch (err) { toast(err.message, "err", 6000); }
    e.target.value = "";
  };
  $("#btnStyleAll").onclick = async () => {
    const src = S.fields.find((f) => S.selected.has(f.id));
    if (!src) return;
    if (!(await confirmBox(`Use font, size and colour of “${esc(src.name)}” for all ${S.fields.length} fields?`, "Apply"))) return;
    snapshot();
    for (const f of S.fields) for (const k of STYLE_KEYS) f[k] = src[k];
    markFields(); render(); renderLists();
  };
  const applyFormat = () => {
    const name = $("#pgFormat").value;
    if (name === "Custom") return;
    const [a, b] = PAPER[name], land = $("#pgOrient").value === "l";
    setPageSize(land ? b : a, land ? a : b, name);
  };
  $("#pgFormat").onchange = applyFormat;
  $("#pgOrient").onchange = () => { if ($("#pgFormat").value === "Custom") { const p = curPage(); setPageSize(p.height_mm, p.width_mm, "Custom"); } else applyFormat(); };
  $("#pgW").onchange = () => setPageSize(+$("#pgW").value || curPage().width_mm, curPage().height_mm, "Custom");
  $("#pgH").onchange = () => setPageSize(curPage().width_mm, +$("#pgH").value || curPage().height_mm, "Custom");
  $("#tplName").oninput = markFields;
  $("#tplType").oninput = markFields;
  $("#btnReanalyze").onclick = async () => {
    const res = await modal(`<h3>Read the form again</h3>
      <label>Rotate<select id="raRot"><option value="0">No rotation</option><option value="90">90° clockwise</option><option value="180">180°</option><option value="270">90° counter-clockwise</option></select></label>
      <label class="check"><input type="checkbox" id="raPersp" checked> Correct photo perspective</label>
      <label class="check"><input type="checkbox" id="raDeskew" checked> Straighten</label>
      <p class="muted small">Automatically found fields are replaced; fields you drew yourself are kept.</p>`,
      [{ label: "Cancel", value: false }, { label: "Read again", value: true, cls: "primary" }]);
    if (!res) return;
    const opts = { rotation: +$("#raRot").value, auto_perspective: $("#raPersp").checked, deskew: $("#raDeskew").checked };
    toast("Reading the form…", "", 20000);
    try {
      if (S.dirtyFields) await save(true);
      const tpl = await api(`/api/templates/${S.template.id}/reanalyze`, { method: "POST", json: { options: opts, keep_manual: true } });
      toast(`${tpl.fields.length} fields`, "ok");
      await openEditor(tpl, S.record, { adjust: true });
    } catch (e) { toast(e.message, "err", 6000); }
  };
  $("#importSel").onchange = async (e) => {
    const from = e.target.value;
    if (!from) return;
    e.target.value = "";
    if (!(await confirmBox("Replace all fields of this form with the fields of the chosen form?", "Replace"))) return;
    if (S.dirtyFields) await save(true);
    const tpl = await api(`/api/templates/${S.template.id}/import-fields`, { method: "POST", json: { from, mode: "replace" } });
    await openEditor(tpl, S.record, { adjust: true });
  };

  // keyboard
  document.addEventListener("keydown", (e) => {
    if (S.view !== "editor") return;
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && e.key.toLowerCase() === "s") { e.preventDefault(); save(); return; }
    if (ctrl && e.key.toLowerCase() === "p" && !S.adjust) { e.preventDefault(); printDialog(); return; }
    if (e.target.matches("input, textarea, select") || !$("#modal").hidden) return;
    if (e.key === "Escape") { setMode("select"); selectOnly(null); return; }
    if (!design()) return;
    if (ctrl && e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
    if (ctrl && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); return; }
    if (ctrl && e.key.toLowerCase() === "d") { e.preventDefault(); duplicateSelected(); return; }
    if (ctrl && e.key.toLowerCase() === "a") { e.preventDefault(); S.selected = new Set(S.fields.filter((f) => f.page === S.page).map((f) => f.id)); render(); renderLists(); refreshProps(); return; }
    if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); deleteSelected(); return; }
    if (e.key.toLowerCase() === "a" && !ctrl) { setMode("draw"); return; }
    const arrows = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    if (arrows[e.key] && S.selected.size) {
      e.preventDefault();
      const step = e.shiftKey ? 1 : 0.1;
      if (!S._nudge) snapshot();
      S._nudge = true; clearTimeout(S._nudgeT); S._nudgeT = setTimeout(() => (S._nudge = false), 600);
      for (const f of S.fields) if (S.selected.has(f.id)) {
        if (e.altKey) { f.w = Math.max(1, round(f.w + arrows[e.key][0] * step)); f.h = Math.max(1, round(f.h + arrows[e.key][1] * step)); }
        else { f.x = round(f.x + arrows[e.key][0] * step); f.y = round(f.y + arrows[e.key][1] * step); }
      }
      markFields(); render(); refreshProps();
    }
  });
}

// ---- updates (published by the person who manages DocFill on GitHub)
S.update = null;
function skipKey(v) { return "docfill.skipUpdate." + v; }
async function checkUpdate(manual) {
  let u;
  try { u = await api("/api/update/check"); } catch (e) { u = { available: false, message: e.message }; }
  S.update = u;
  let skipped = false;
  try { skipped = !manual && u.available && localStorage.getItem(skipKey(u.latest)) === "1"; } catch (_) {}
  $("#updateBar").hidden = !(u.available && !skipped);
  if (u.available) $("#updateText").textContent = `A new DocFill is ready: version ${u.latest} (you have ${u.current}).`;
  if (S.view === "settings") renderUpdateInfo();
  if (manual) {
    if (u.available) updateDialog();
    else toast(u.message || "DocFill is up to date.", u.configured === false ? "" : "ok", 5000);
  }
  return u;
}
function renderUpdateInfo() {
  const u = S.update;
  let t = `You have DocFill <b>${esc(S.health ? S.health.version : "")}</b>.`;
  if (u && u.available) t += ` Version <b>${esc(u.latest)}</b> is ready – <a href="#" id="updOpen">update now</a>.`;
  else if (u && u.message) t += " " + esc(u.message);
  $("#updInfo").innerHTML = t;
  const a = $("#updOpen"); if (a) a.onclick = (e) => { e.preventDefault(); updateDialog(); };
  $("#updAuto").checked = S.settings ? S.settings.auto_update_check !== false : true;
}
async function updateDialog() {
  const u = S.update;
  if (!u || !u.available) return;
  if (!u.can_install) {
    await modal(`<h3>DocFill ${esc(u.latest)} is available</h3>
      ${u.notes ? `<div class="upd-notes">${esc(u.notes)}</div>` : ""}
      <p class="small">This copy of DocFill was not installed with the Setup, so it cannot update itself.
      Download <b>DocFill-${esc(u.latest)}-Setup.exe</b> and install it – your register and forms are kept.</p>
      ${u.page ? `<p><a href="${esc(u.page)}" target="_blank" rel="noopener">Open the download page</a></p>` : ""}`,
      [{ label: "Close", value: 0 }]);
    return;
  }
  const go = await modal(`<h3>Update DocFill to ${esc(u.latest)}</h3>
    ${u.notes ? `<p class="small muted">What is new:</p><div class="upd-notes">${esc(u.notes)}</div>` : ""}
    <p class="small">Your register, forms and printer settings are kept (a copy of the register is saved first).
    DocFill closes for about a minute and opens again by itself.</p>
    <div class="upd-progress" hidden id="updBarWrap"><div id="updBarFill"></div></div><p class="small muted" id="updMsg"></p>`,
    [{ label: "Later", value: false },
     { label: "Update now", cls: "primary", value: true, action: runUpdate }]);
  if (go === false) { try { localStorage.setItem(skipKey(u.latest), "1"); } catch (_) {} $("#updateBar").hidden = true; }
}
async function runUpdate() {
  const btns = $$("#modalActions button"); btns.forEach((b) => (b.disabled = true));
  const msg = $("#updMsg"); $("#updBarWrap").hidden = false;
  try {
    if (isDirty()) await save(true, false);
    let st = await api("/api/update/download", { method: "POST" });
    while (st.phase === "downloading") {
      await new Promise((r) => setTimeout(r, 400));
      st = await api("/api/update/status");
      const pct = st.total ? Math.min(100, Math.round((100 * st.done) / st.total)) : 0;
      $("#updBarFill").style.width = pct + "%";
      msg.textContent = `Downloading… ${pct} %  (${(st.done / 1048576).toFixed(1)} of ${(st.total / 1048576).toFixed(1)} MB)`;
    }
    if (st.phase !== "ready") throw new Error(st.error || "The download failed.");
    $("#updBarFill").style.width = "100%";
    msg.textContent = "Installing…";
    await api("/api/update/install", { method: "POST" });
  } catch (e) {
    msg.textContent = ""; toast(e.message, "err", 8000);
    btns.forEach((b) => (b.disabled = false));
    return false;
  }
  S.updating = true;
  $("#modalBody").innerHTML = `<h3>Installing DocFill ${esc(S.update.latest)}…</h3>
    <p>DocFill opens again by itself in about a minute. This window closes now.</p>`;
  $("#modalActions").innerHTML = "";
  setTimeout(() => { try { window.close(); } catch (_) {} }, 4000);
  return false;
}

// Tell the engine the window is open (the desktop app quits when it is closed).
function ping() { if (!S.updating) fetch("/api/ping", { method: "POST" }).catch(() => {}); }
setInterval(ping, 15000);
window.addEventListener("pagehide", () => { navigator.sendBeacon("/api/ping?bye=1"); });

(async function init() {
  wire();
  ping();
  try {
    S.settings = await api("/api/settings");
    await loadFonts();
  } catch (e) { toast("Could not reach the DocFill engine: " + e.message, "err", 10000); }
  show("forms");
  watchScanners();
  try { S.health = await api("/api/health"); } catch (_) {}
  if (!S.settings || S.settings.auto_update_check !== false) {
    setTimeout(() => checkUpdate(false), 3000);
    setInterval(() => checkUpdate(false), 6 * 3600 * 1000);
  }
})();
