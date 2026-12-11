# DocFill – scan paper forms, fill them in digitally, print them exactly

DocFill turns a blank paper form (baptism certificate, marriage certificate, any form with
lines, boxes and tables) into a fillable digital template. You scan it once, check the
detected fields, and from then on fill it in on screen and print a document that looks like
the original form was typed by hand – same page size, same layout, matching font.

Everything runs **locally on your Windows PC**. No document is uploaded anywhere.

> Use DocFill only for forms you are authorised to complete (e.g. a parish office issuing its own certificates).

---

## 1. Installation (Windows 10/11)

1. Install **Python 3.13** – *Windows installer (64-bit)* – from <https://www.python.org/downloads/windows/>.
   During setup tick **“Add python.exe to PATH”**. (3.10 – 3.13 work and 3.13 is the tested version;
   3.12 no longer has a Windows installer; 3.14 and newer are not tested yet.)
2. Unzip the `DocFill` folder to a permanent place, e.g. `C:\DocFill`.
3. Double-click **`install.bat`**. It creates a private Python environment in `.venv`,
   downloads the packages once (≈ 250 MB, internet needed only for this step) and puts a
   **DocFill** shortcut on the desktop.

**Optional – better recognition of German umlauts:** install Tesseract OCR from
<https://github.com/UB-Mannheim/tesseract/wiki> and tick *German* in the language list.
DocFill finds it automatically. Without it, the built-in RapidOCR engine is used; it reads
the labels well but sometimes drops ä/ö/ü – this only affects the suggested field names.

## 2. Start

Double-click the **DocFill** desktop shortcut (or `start.bat`). A small console window starts
the local engine and the editor opens as an app window (Microsoft Edge app mode, otherwise
your default browser) at `http://127.0.0.1:8765`. Close the console window to quit.

Options: `start.bat --port 9000` (other port), `start.bat --no-browser`.

## 2b. Make DocFill a normal Windows app (free)

To get `DocFill.exe` with its own icon – no Python, no black window, nothing to install for the
people you give it to – double-click **`build_app.bat`** (after `install.bat`). It takes 2–5 minutes
and creates, in the `dist` folder:

| File | What for |
|---|---|
| `dist\DocFill\DocFill.exe` | the app – double-click to start |
| `dist\DocFill-<version>-portable.zip` | **to share**: the other person unzips it anywhere and starts `DocFill.exe` |
| `dist\DocFill-<version>-Setup.exe` | a normal installer with Start menu and desktop icon – only if the free [Inno Setup 6](https://jrsoftware.org/isdl.php) is installed; no admin rights needed to install |

The app opens its own window, reuses an open DocFill when started twice, and quits by itself
about 20 seconds after its window is closed. Data stays in `%LOCALAPPDATA%\DocFill`, so the app
and `start.bat` share the same forms and register. A `data` folder next to `DocFill.exe` makes it
portable (e.g. on a USB stick). Problems are written to `%LOCALAPPDATA%\DocFill\docfill.log`.

Windows shows *“Windows protected your PC”* the first time, because the app is not code-signed
(signing certificates cost money): click **More info → Run anyway**.


### On GitHub: automatic builds and updates

The project lives at **https://github.com/Leonard2k20/docfill**. GitHub builds the Windows app by
itself (`.github/workflows/build.yml`), so no build on your own PC is needed:

1. Raise `VERSION` in `docfill/config.py` (e.g. 1.4.1) and upload the changed files.
2. On GitHub: **Releases → Draft a new release → tag `v1.4.1`** (must equal VERSION) → **Publish release**.
3. About 10–15 minutes later `DocFill-1.4.1-Setup.exe` is attached to the release, and every
   installed DocFill offers **Update now**.

`build_app.bat` below still works for building on your own PC.

### Automatic updates (optional, free)

DocFill can update itself on the other PCs: you publish a new version once, every installed DocFill
shows **"A new DocFill is ready – Update now"**, downloads it, checks it and installs it; it opens
again by itself. Register, forms and printer settings are kept (the register is copied to
`backups` first). Only the version number is asked from GitHub – no data leaves the PC.

Set up once:
1. On github.com (free account) create a **public** repository named **`docfill-updates`** (it only
   holds the installers, not the code).
2. Install Inno Setup 6, then run `build_app.bat`. The first time it asks your GitHub user name
   (saved in `docfill\update_repo.txt`).
3. Install `DocFill-<version>-Setup.exe` on the other PC by hand – this one time.

Each new version:
1. Run `build_app.bat`. At the end the GitHub "new release" page opens with the version filled in.
2. Drag `dist\DocFill-<version>-Setup.exe` into it and click **Publish release** (not "pre-release").

The version must be higher than the installed one (`docfill/config.py`). Only DocFill installed with
the Setup updates itself; a portable or `start.bat` copy shows the download link instead.
In *Printer & settings → Updates* the check can be switched off or run by hand.

## 3. How it works

**Add a form once** – *Forms → + Add a form*: scan or photograph an **empty** certificate (or use
its PDF). DocFill finds the empty boxes and lines by itself and names them after the printed
labels (“Name of the child”, “Father”, “Full name (Groom)” …).
Before the first print, check once that every empty box has a field. If one is missing or
misplaced, click **Adjust fields**: drag fields to move them, drag the corners to resize,
**＋ Field** to draw a missing one. **Same as form…** finds the font that matches the printed
labels. Click **Done adjusting** – the form is saved and used for every certificate.

**Scan directly** – in *Add a form* there is a **Scan page** button (Windows): DocFill talks to the
scanner itself through Windows' built-in scanner interface (WIA) – no Windows Scan or printer app
needed. Choose the scanner and paper size, put the certificate face down in the corner with the
arrow, click **Scan page**; for more pages click again. It scans exactly the paper size at 300 dpi,
so positions are exact. Any scanner or all-in-one printer that works with Windows can be used.

DocFill **notices the scanner by itself**: it checks every few seconds, shows "Scanner connected"
when you switch the printer on or plug it in, and shows the scanner's name at the top right. Click
that name, or **Scan a new form** on the Forms page, and the scan starts straight away.

If you scan with another app and it saves the **whole scanner glass** (slightly larger than A4),
DocFill cuts out the paper at its real size instead of stretching it.

**Forms with two or more pages** – scan each page (a scanner app usually saves one file per page),
then select all page files at once in *Add a form* (Ctrl+click). They become one form, pages in the
order of the file names. A multi-page PDF works directly. Printing gives one page per sheet – use
*Print on both sides* in the print window for a front/back certificate.

**Fill in a certificate** – *Forms → Fill in*:
* Type in the list on the right or click a box on the form. `Tab`/`Enter` jumps to the next field,
  checkboxes toggle with a click. Empty fields are tinted yellow.
* While you type, names and places entered earlier are **suggested** from the register.
* **Fill from register…** copies the details of a saved certificate into the empty fields – also
  across forms: e.g. pick the baptism record of the groom and choose *Groom* – name, date and
  place of birth, father and mother go into the groom column of the marriage certificate.
  Details of the event itself (church, minister, register numbers, witnesses) are never copied.
* Everything is saved automatically in the register (and with **Save** / Ctrl+S).

**Print** (Ctrl+P):
* **Onto the original certificate** – only your text is printed, corrected by the printer
  alignment. Put the empty certificate into the printer the right way up.
* **Test print on plain paper** – form and text together, to hold against the light over a
  certificate and check the position.
* In the print window choose **Actual size / 100 %**. *Save as PDF* stores the file instead.

**Register** – every filled-in certificate, newest first, saved twice: as data (searchable) and as
the finished PDF (form + entries, exactly as it was saved or printed). Search by name, surname,
date, place or parents; click a result to see the certificate and all its details, then
**Open PDF**, **Download PDF**, **Print again**, **Open & edit** or **Copy**. **Export to Excel (CSV)**
gives the whole register as a table. The saved PDFs stay even if the form is later changed or deleted.
The register keeps when and how often each certificate was printed. If a form is deleted, its
certificates stay in the register (searchable, exportable).

### Keyboard shortcuts

| Key | Action |
|---|---|
| Tab / Enter | next field (Shift+Tab: previous) |
| Ctrl+S / Ctrl+P | save / print |
| Ctrl+mouse wheel | zoom at the cursor |
| *Adjust fields:* Arrow keys / Shift+Arrow | move 0.1 mm / 1 mm |
| *Adjust fields:* Alt+Arrow | resize |
| *Adjust fields:* `A`, Ctrl+D, Del, Ctrl+Z / Ctrl+Y | new field, duplicate, delete, undo / redo |

### Signature and stamp

1. **Printer & settings → Signature and stamp**: sign or stamp on white paper, then **Scan** or **Upload…** a photo. DocFill cuts out the ink; the paper becomes transparent.
2. In a form, tick **Signature & stamp** (next to *Adjust fields*). Both appear at the bottom of the page: drag them to their place, drag a corner to resize. The position is saved with the form.
3. While ticked, signature and stamp are included in everything – print, PDF and the copy in the register. Untick to leave them out.

The images are kept in the data folder under `signature\`.

## 4. Printing onto pre-printed certificates exactly

1. **Printer alignment, once per printer and paper size** (*Printer & settings*): choose the paper
   size, open the alignment page, print it on plain paper at **Actual size / 100 %**, measure from
   the left and top paper edges to the centres of crosses A and C, enter the four numbers, save.
   From then on every print is shifted/scaled to compensate (typical correction 0.5–3 mm).
2. Make one **test print on plain paper** and hold it against the light over a certificate.
3. Print onto the certificate. Feed it the same way as the alignment page (same tray, same side).

Good scans make good results: flatbed scanner, 300 dpi, colour, no “auto-enhance”. Photos work
(perspective and lighting are corrected), but check the paper size afterwards under
*Adjust fields → Page*.

## 5. Technical limitations – and what DocFill does about them

| Limitation | Practical solution in DocFill |
|---|---|
| **Exact font identification from a scan is not possible in general.** A raster image carries no font name; the original font may not be installed; scanning blurs strokes; many fonts look almost identical at 10 pt. | Visual matching: the printed label is re-rendered in every candidate font and compared on width, outline shape and stroke weight. You get a ranked list (with size and colour) and decide. Digital PDFs are exact: the embedded font name is read directly. Any `.ttf/.otf` can be uploaded. Bundled metric-compatible fonts (Liberation = Times/Arial/Courier metrics) plus typewriter and script fonts. |
| **Font size from a scan** is an estimate. | Measured from the real glyph height of the matched font – typically within ±0.25 pt. Adjustable to 0.25 pt. |
| **Printers are not exact.** Typical offsets are 0.5–3 mm, plus a small scale error and paper skew from the feed. | Exact-size PDF (no margins, no scaling) + printer calibration profiles. Skewed paper feed can only be fixed at the printer’s paper guides. |
| **Printers cannot print to the paper edge** (≈ 3–5 mm unprintable margin). | A test print with the form loses a thin edge strip on most printers. Entries are normally far from the edges, so printing onto the original certificate is unaffected. |
| **Reprinting a scan is a copy of a copy.** Paper texture, slight blur and shadows are reproduced. | Digital PDFs keep their original **vector** page as background (perfect). Scans are embedded at 300 dpi; *Even out lighting* removes shadows from photos while keeping the paper colour. Printing onto the original certificate avoids this completely. |
| **Automatic field detection is a starting point.** Unusual layouts (fields without any line or box, decorative borders) can be missed or over-detected. | Full manual control: add, move, resize, delete, rename; re-analyze with other options; copy a layout from another template. Detected: underlines (solid/dotted/dashed), boxes, table cells (named “row (column)”), checkboxes, “Label:” followed by empty space, and existing PDF form fields. |
| **Background pictures and photos of forms.** Many certificates print a faint picture behind the table; phone photos add shadows, slight curvature and a strip of desk at the edge. | Ink is measured relative to the darkest text, so faint background pictures are ignored; thin rules that drift or break in photos are joined; a table whose outer border is faint is closed from its row lines; desk slivers at the page edge are painted over. Tested on a real Albanian/Latin baptism certificate photographed on a desk: all 20 fields found. |
| **Phone photos**: page size is not stored in the image. | The true aspect ratio is reconstructed from the camera geometry, then snapped to the nearest standard size; the result is shown for confirmation. |

## 6. Where is my data?

`%LOCALAPPDATA%\DocFill` (e.g. `C:\Users\<you>\AppData\Local\DocFill`):

```
templates\<id>\template.json   fields, page sizes, labels
templates\<id>\source.*        the original upload (for re-analysis)
templates\<id>\page_N.png      the corrected page at 300 dpi
register.db                    the register: all filled-in certificates (SQLite, one file)
records\<id>.pdf / .jpg         the saved certificate of each register entry + its preview
fonts\                         uploaded fonts
settings.json                  printer profiles, style presets
```

Back up this folder to back up everything (forms, register, printer alignment). **Portable mode:** create a folder named `data`
next to `start.bat` – DocFill then stores everything there (e.g. on a USB stick).
You can also set the environment variable `DOCFILL_DATA`.

## 7. Architecture

```
DocFill/
├─ install.bat / start.bat       Windows setup and launcher
├─ build_app.bat                builds DocFill.exe (+ installer) – see 2b
├─ packaging/                   PyInstaller recipe, Inno Setup script, icon
├─ docfill/
│  ├─ __main__.py                starts the local server (127.0.0.1 only) and opens the window
│  ├─ server.py                  FastAPI REST API + static editor
│  ├─ config.py                  paths, paper sizes, units
│  ├─ models.py                  field data model and validation
│  ├─ storage.py                 forms (templates) and settings
│  ├─ register.py                the register (SQLite): search, suggestions, copy between forms, CSV
│  ├─ fonts.py                   font registry: bundled, uploaded, installed fonts
│  ├─ render.py                  PDF/PNG/JPEG writer, text layout, calibration
│  ├─ imaging/
│  │  ├─ ingest.py               PDF / image loading (PyMuPDF, Pillow)
│  │  ├─ preprocess.py           page edges, perspective, aspect ratio, deskew, page size, lighting
│  │  ├─ ocr.py                  RapidOCR (built in) / Tesseract (optional), fully offline
│  │  ├─ layout.py               rules, boxes, table cells, checkboxes, empty areas, label naming
│  │  ├─ typography.py           text colour, size estimation, visual font matching
│  │  └─ analyze.py              the whole analysis pipeline
│  ├─ static/                    editor UI (HTML/CSS/JavaScript, no build step)
│  └─ fonts/                     bundled SIL-OFL fonts
├─ tests/                        sample generator, pipeline tests, end-to-end UI test
└─ samples/                      generated sample certificates (fictional)
```

* **Register:** each record stores the entries by field (to print it again) and by field name
  (to search, export and reuse them). Copying between forms matches fields by meaning
  (name, date/place of birth, father, mother, residence …, in English, German, French and Italian)
  and by role in brackets (“Groom”, “Bride”).
* **Units:** all geometry is stored in millimetres from the top-left page corner, font sizes in
  points. Screens, rasters and printers are only views of these numbers.
* **One layout engine, two renderers:** `render.py` (PDF) and `static/app.js` (editor) use the
  same text-layout rules and the same font files; the *Preview* step is rendered by the PDF
  engine itself.
* **Detection pipeline:** load → page quad + perspective (with true aspect ratio from camera
  geometry) → deskew → page size → normalise to 300 dpi → separate ruled lines from text →
  OCR on a copy without lines → detect cells, checkboxes, underline fields, “Label:” blanks →
  name fields from nearby labels (tables: “row (column)”) → estimate size/colour → suggest font.

## 8. Tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python tests\make_samples.py         # sample baptism + marriage certificates
.venv\Scripts\python -m pytest -q tests             # detection accuracy, PDF geometry, calibration, register
.venv\Scripts\python -m playwright install chromium
start.bat --no-browser    (in a second window)
.venv\Scripts\python tests\ui_smoke.py              # drives the real editor end to end
```

The samples are a digital PDF, a simulated 300 dpi scan (rotated 1.1°, noise) and a simulated
phone photo (pinhole camera tilted 24°/9°, uneven light) of a baptism certificate, plus a
landscape marriage certificate on cream paper with a table, as PDF and scan.
Current results: all 19 / 18 fields found on every variant with no false detections, page
size recognised, text baseline in the PDF within 0.15 mm of its target, photo geometry
within ≈0.1 mm after correction.

## 9. Troubleshooting

* **“Python was not found”** – reinstall Python with “Add python.exe to PATH”, then `install.bat` again.
* **Window does not open** – open `http://127.0.0.1:8765` in any browser; the console shows the address.
* **Port in use** – DocFill automatically uses the next free port (shown in the console).
* **Fonts missing in the list** – fonts installed after starting DocFill appear after a restart.
* **Printed text is shifted** – print at Actual size / 100 % and set up the printer alignment.
* **A box was not detected** – *Adjust fields → ＋ Field* and drag a rectangle over it.
* **Wrong page size after a photo** – *Adjust fields → Page*; fields keep their mm positions.

## 10. Licences

Bundled fonts: Liberation Serif/Sans/Mono (SIL OFL 1.1), Crimson Text, Courier Prime, Great Vibes,
Pinyon Script, Kalam (SIL OFL 1.1) – see `docfill/fonts/`. Libraries: PyMuPDF (AGPL-3.0 or
commercial licence – fine for internal use; check before redistributing DocFill commercially),
OpenCV, RapidOCR/ONNX Runtime, FastAPI, Pillow (permissive licences).
