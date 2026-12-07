"""End-to-end test of the real editor in headless Chromium.

Start DocFill first (python -m docfill --no-browser), then:  python tests/ui_smoke.py [screenshot folder]
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8765/"
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/ui")
SHOTS.mkdir(parents=True, exist_ok=True)

BAPTISM = {
    "Name of the child": "Lukas Beispiel",
    "Date of birth": "01.01.1998",
    "Place of birth": "Bern",
    "Father": "Peter Beispiel",
    "Mother (maiden name)": "Maria Beispiel-Muster",
    "Date of baptism": "05.05.1998",
    "Officiating minister": "Pfr. Thomas Vorlage",
}


def add_form(page, sample: str, name: str, doc_type: str) -> None:
    page.click("#mainnav [data-view=forms]")
    page.click("#btnNew")
    page.set_input_files("#fileInput", str(ROOT / "samples" / sample))
    page.fill("#upName", name)
    page.select_option("#upType", doc_type)
    page.click("#btnAnalyze")
    page.wait_for_selector("#view-editor:not([hidden]) #fillList .fl-fill", timeout=120_000)


def fill(page, values: dict[str, str]) -> int:
    n = 0
    for label, value in values.items():
        loc = page.locator(f"#fillList .fl-fill:has(label:text-is('{label}')) input")
        if loc.count():
            loc.first.fill(value)
            n += 1
    return n


def main() -> int:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1500, "height": 950}, accept_downloads=True)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(URL)
        page.wait_for_selector("#tplList")
        page.screenshot(path=str(SHOTS / "1_forms_empty.png"))

        # ---- add the baptism form from a phone photo, fill it in
        add_form(page, "baptism_certificate_photo.jpg", "Baptism certificate", "Baptism certificate")
        print("banner:", page.inner_text("#banner")[:90].replace("\n", " "))
        print("fields:", page.locator("#fillList [data-fill]").count())
        print("filled:", fill(page, BAPTISM))
        page.locator("#boxLayer .fbox.kind-checkbox").first.click()          # tick "Infant baptism"
        church = page.locator("#boxLayer .fbox[title='Church']").first
        church.click()                                                        # type directly on the form
        page.keyboard.type("St. Example, Bern")
        page.keyboard.press("Tab")
        page.keyboard.type("Anna Beispiel")                                   # -> Godparents
        page.keyboard.press("Enter")
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / "2_fill.png"))

        # ---- adjust fields once: add a missing field, match the font
        page.click("#btnAdjust")
        page.evaluate("document.querySelector('#canvasWrap').scrollTop = 0")
        page.click("#btnAddField")
        box = page.locator("#page").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.62, box["y"] + 30)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.85, box["y"] + 60, steps=5)
        page.mouse.up()
        page.fill("#props [name=name]", "Certificate number")
        page.locator("#props [name=name]").press("Enter")
        lab = page.evaluate("""() => { const f = S.template.labels.find(l => /Name of the child/i.test(l.text));
                                       return f ? [f.x, f.y, f.w, f.h] : null; }""")
        page.locator("#boxLayer .fbox[title='Name of the child']").first.click()
        page.click("#btnMatchFont")
        page.evaluate("document.querySelector('#canvasWrap').scrollTop = 0")
        s = page.evaluate("scale()")
        r = page.locator("#page").bounding_box()
        page.mouse.move(r["x"] + (lab[0] - 1) * s, r["y"] + (lab[1] - 1) * s)
        page.mouse.down()
        page.mouse.move(r["x"] + (lab[0] + lab[2] + 1) * s, r["y"] + (lab[1] + lab[3] + 1) * s, steps=4)
        page.mouse.up()
        page.wait_for_selector("#matchResults .mr", timeout=60_000)
        print("font match:", page.inner_text("#matchResults .mr >> nth=0").replace("\n", " "))
        page.screenshot(path=str(SHOTS / "3_adjust.png"))
        page.click("#btnDoneAdjust")
        page.wait_for_timeout(400)
        print("fields after adjust:", page.locator("#fillList [data-fill]").count())
        page.click("#btnSave")
        page.wait_for_timeout(400)
        print("title:", page.input_value("#recTitle"))

        # ---- print dialog
        page.click("#btnPrint")
        page.wait_for_selector("#pvImg[src^='blob:']")
        page.wait_for_timeout(400)
        page.screenshot(path=str(SHOTS / "4_print.png"))
        with page.expect_download() as dl:
            page.click("#modalActions >> text=Save as PDF")
        out = SHOTS / "baptism_text_only.pdf"
        dl.value.save_as(out)
        print("pdf:", out.stat().st_size, "bytes")
        page.click("#btnPrint")
        page.wait_for_selector("#pvImg[src^='blob:']")
        with ctx.expect_page() as newp:
            page.click("#modalActions >> text=Print")
        newp.value.wait_for_load_state()
        print("print window opened:", newp.value.url[:20])
        newp.value.close()

        # ---- second form: marriage, fill the groom from the baptism record
        add_form(page, "marriage_certificate.pdf", "Marriage certificate", "Marriage certificate")
        page.fill("#fillList .fl-fill:has(label:text-is('Full name (Bride)')) input", "Sara Exempel")
        inp = page.locator("#fillList .fl-fill:has(label:text-is('Father (Bride)')) input")
        inp.click()
        page.keyboard.type("Pet")
        page.wait_for_timeout(500)
        print("suggestions for 'Pet':", page.evaluate("Array.from(document.querySelectorAll('#sugg option')).map(o => o.value)"))
        inp.fill("Hans Exempel")
        page.click("#btnFromRegister")
        page.wait_for_selector("#pickList .pick-item")
        page.fill("#pickSearch", "lukas")
        page.wait_for_timeout(400)
        page.locator("#pickList .pick-item").first.click()
        page.click("#modalActions >> text=Groom")
        page.wait_for_timeout(500)
        got = page.evaluate("""() => Object.fromEntries(S.fields.filter(f => S.values[f.id]).map(f => [f.name, S.values[f.id]]))""")
        print("marriage after 'Fill from register':", got)
        page.screenshot(path=str(SHOTS / "5_marriage.png"))
        page.click("#btnSave")
        page.wait_for_timeout(400)

        # ---- register
        page.click("#mainnav [data-view=register]")
        page.wait_for_selector("#regTable tbody .person")
        print("register rows:", page.locator("#regTable tbody tr").count())
        page.fill("#regSearch", "exempel")
        page.wait_for_timeout(500)
        print("search 'exempel':", page.locator("#regTable tbody tr").count(), page.inner_text("#regTable tbody .person .nm >> nth=0"))
        page.fill("#regSearch", "lukas")
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / "6_register.png"))
        page.locator("#regTable tbody [data-a=view].icon-btn").first.click()
        page.wait_for_selector(".rec-detail img")
        page.wait_for_function("document.querySelector('.rec-detail img').naturalWidth > 0")
        page.screenshot(path=str(SHOTS / "6b_record.png"))
        rid = page.evaluate("document.querySelector('.rec-detail a').getAttribute('href').split('/')[3]")
        pdf = page.request.get(f"{URL}api/records/{rid}/file")
        print("saved PDF:", pdf.status, pdf.headers.get("content-type"), len(pdf.body()), "bytes")
        page.click("#modalActions >> text=Close")
        page.fill("#regSearch", "")
        page.wait_for_timeout(400)
        page.locator("#regTable tbody [data-a=more]").first.click()
        page.wait_for_selector(".menu button")
        print("menu:", page.locator(".menu button").all_inner_texts())
        page.keyboard.press("Escape"); page.mouse.click(5, 5)
        page.locator("#regTable tbody input[type=checkbox]").first.check()
        print("bulk bar:", page.inner_text("#bulkCount"))
        with page.expect_download() as dl:
            page.click("#btnCsv")
        csv_path = SHOTS / "register.csv"
        dl.value.save_as(csv_path)
        print("csv header:", csv_path.read_text("utf-8-sig").splitlines()[0][:120])

        # ---- printer alignment
        page.click("#mainnav [data-view=settings]")
        page.wait_for_selector("#calPaper option", state="attached")
        w, h = (float(v) for v in page.input_value("#calPaper").split("x"))
        page.fill("#calAx", "20,6")
        page.fill("#calAy", "19.4")
        page.fill("#calCx", f"{w - 20 + 0.4:.1f}")
        page.fill("#calCy", f"{h - 20 - 0.2:.1f}")
        page.fill("#calName", "Office printer")
        page.click("#btnCalSave")
        page.wait_for_selector("#profileList li button")
        print("alignment:", page.inner_text("#profileList li").replace("\n", " "))
        page.screenshot(path=str(SHOTS / "7_settings.png"))

        # ---- forms overview
        page.click("#mainnav [data-view=forms]")
        page.wait_for_selector(".tcard")
        page.screenshot(path=str(SHOTS / "8_forms.png"))
        print("forms:", [t.replace("\n", " | ") for t in page.locator(".tcard .body").all_inner_texts()])
        browser.close()
    print("CONSOLE ERRORS:", errors or "none")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
