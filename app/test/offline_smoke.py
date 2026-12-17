"""Exercise the service worker, IndexedDB, PDF.js and offline Jev and dictionary lookups.

Run from the repo root with requirements.txt and Playwright Chromium installed.
    (cd app && VITE_R2_PUBLIC_URL=/fixtures npm run build)
    venv/bin/python app/test/offline_smoke.py

Set CHROMIUM_EXECUTABLE to use an existing Chromium binary instead.
"""

import io
import os
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright

DIST = Path(__file__).resolve().parents[1] / "dist"
DICTIONARY = {
    "__meta__": {"version": 4, "sourceSha256": "fixture"},
    "terms": {"鞄": ["1"]},
    "entries": {"1": {
        "id": "1", "headword": "鞄", "readings": ["かばん"], "pos": ["n"],
        "senses": [
            {"id": "1:1", "pos": ["n"], "glosses": ["bag"]},
            {"id": "1:2", "pos": ["n"], "glosses": ["briefcase"]},
        ],
    }},
}


def ocr_fixture():
    # The two pages have the same word. Only the first has a saved decision.
    key = subprocess.check_output(["node", "--input-type=module", "-e", """
        import { senseKey } from './src/utils/senseSelection.js'
        console.log(senseKey('fixture', '鞄', 0, '鞄', ['1:1', '1:2']))
    """], cwd=DIST.parent, text=True).strip()
    prediction = {
        "lookupVersion": 3, "target": "鞄", "key": key,
        "id": "1:2", "score": 0.96, "second": 0.03,
    }
    word = {"text": "鞄", "bounding_box": {"x": 15, "y": 10, "w": 90, "h": 150}}
    pages = [
        {"width": 120, "height": 180, "full_text": "鞄",
         "blocks": [{"paragraphs": [{"text": "鞄", "words": [item]}]}]}
        for item in ({**word, "sense_ranking": prediction}, word)
    ]
    return {"pages": pages, "sense_reranker": {
        "model": "typesafe/jev-1.16", "lookupVersion": 3,
        "revision": 1, "dictionarySha256": "fixture", "occurrenceCount": 1,
    }}


def pdf(*colors):
    images = [Image.new("RGB", (120, 180), color) for color in colors]
    buf = io.BytesIO()
    images[0].save(buf, format="PDF", save_all=True, append_images=images[1:])
    return {"name": "offline_book.pdf", "mimeType": "application/pdf", "buffer": buf.getvalue()}


def smoke(browser, origin):
    context = browser.new_context()
    online = True
    dictionary = {}
    ocr = ocr_fixture()

    def route_request(route):
        url = route.request.url
        if not online:
            route.abort()
        elif url.endswith("/jmdict-v4.json"):
            route.fulfill(json=dictionary, headers={"Access-Control-Allow-Origin": "*"})
        elif url.endswith("/offline_book.json"):
            route.fulfill(json=ocr, headers={"Access-Control-Allow-Origin": "*"})
        elif url.startswith(origin):
            route.continue_()
        else:
            route.abort()

    context.route("**/*", route_request)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin)
    page.wait_for_function("!!navigator.serviceWorker.controller")
    choose = page.locator("input[type=file]")
    book = page.locator(".group.cursor-pointer")
    saved = page.get_by_text("Dictionary saved for offline use.")
    document = pdf("white", "grey")

    # A quota failure leaves a legacy OCR-only book. No real PDF is needed.
    page.evaluate("""() => {
        const put = IDBObjectStore.prototype.put
        IDBObjectStore.prototype.put = function (...args) {
            if (this.name === 'pdfs') throw new DOMException('Quota exceeded', 'QuotaExceededError')
            return put.apply(this, args)
        }
    }""")
    choose.set_input_files(document)
    page.get_by_text("OCR saved.", exact=False).wait_for()
    page.get_by_role("button", name="Retry").wait_for()
    dictionary = DICTIONARY
    page.get_by_role("button", name="Retry").click()
    saved.wait_for()

    online = False
    context.set_offline(True)
    page.reload()
    book.click()
    page.get_by_role("button", name="Select PDF").wait_for()
    choose.set_input_files(pdf("red"))
    page.get_by_text("PDF and OCR page counts differ.", exact=False).wait_for()
    choose.set_input_files(document)
    page.locator("[data-page-panel] img").nth(1).wait_for()

    # A cold reload must now open the saved PDF and look up the first tap.
    page.reload()
    saved.wait_for()
    book.click()
    # A dictionary hit alone can mask a missing or double-decoded tokenizer.
    assert page.evaluate("""() => new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('Tokenizer timed out')), 15000)
        window.kuromoji.builder({dicPath: '/kuromoji'}).build((error, tokenizer) => {
            clearTimeout(timer)
            if (error) return reject(error)
            resolve(tokenizer.tokenize('食べた')[0].basic_form)
        })
    })""") == '食べる'
    assert not page.evaluate("navigator.onLine")
    panels = page.locator("[data-page-panel]")
    meanings = page.get_by_role("dialog").get_by_role("listitem")
    # Right-hand page first. Jev must promote the second definition and star it.
    panels.nth(1).locator(".cursor-pointer").click()
    expect(meanings).to_have_text(["briefcase★", "bag"])
    page.get_by_role("button", name="Close dictionary").click()
    # A different occurrence of the same word must not inherit that star.
    panels.nth(0).locator(".cursor-pointer").click()
    expect(meanings).to_have_text(["bag", "briefcase"])
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    if not (DIST / "sw.js").exists():
        raise SystemExit("Build the reader in app/ first.")
    handler = partial(SimpleHTTPRequestHandler, directory=DIST)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as playwright:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
        try:
            smoke(browser, f"http://127.0.0.1:{server.server_port}/")
        finally:
            browser.close()
            server.shutdown()
    print("Offline reader smoke test passed.")
