"""Exercise the production reader's explanation controls with local fixtures.

Build as for offline_smoke.py, then run venv/bin/python app/test/explanation_smoke.py.
Pass --webkit to run the same checks on Playwright WebKit.
"""

import argparse
import os
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from offline_smoke import DICTIONARY, DIST, ocr_fixture, pdf


def pencil(button, action="tap"):
    # Simulate pen contact *without* a subsequent compatibility click.
    button.evaluate("""(button, action) => {
        const box = button.getBoundingClientRect()
        const send = (type, offset = 0) => button.dispatchEvent(new PointerEvent(type, {
            bubbles: true, cancelable: true, pointerType: 'pen', pointerId: 7, isPrimary: true,
            clientX: box.x + box.width/2 + offset, clientY: box.y + box.height/2, button: 0
        }))
        send('pointerdown')
        if (action === 'drag') send('pointermove', 45)
        send(action === 'cancel' ? 'pointercancel' : 'pointerup')
    }""", action)


def smoke(browser, origin):
    context = browser.new_context(has_touch=True, service_workers="block")
    ocr = ocr_fixture()

    def route_request(route):
        url = route.request.url
        if url.endswith("/jmdict-v4.json"):
            route.fulfill(json=DICTIONARY, headers={"Access-Control-Allow-Origin": "*"})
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
    page.add_init_script(r"""
        window.calls = []
        const original = window.fetch
        window.fetch = (url, options) => {
            if (!String(url).endsWith('/api/explain')) return original(url, options)
            const {body, signal} = options
            calls.push({body: JSON.parse(body), signal})
            if (window.hold) return new Promise((_, reject) =>
                signal.addEventListener('abort', () => reject(signal.reason), {once: true}))
            const event = {type: 'response.output_text.delta', delta: 'Answer ' + calls.length}
            const done = {type: 'response.completed'}
            return Promise.resolve(new Response([event, done].map(e =>
                'data: ' + JSON.stringify(e) + '\n\n').join('')))
        }
    """)
    page.goto(origin)
    page.locator("input[type=file]").set_input_files(pdf("white", "grey"))
    page.get_by_text("Dictionary saved for offline use.").wait_for()
    page.locator(".group.cursor-pointer").tap()
    target = page.locator("[data-page-panel] .cursor-pointer").last
    target.tap()
    dialog = page.get_by_role("dialog")
    explain = dialog.get_by_role("button", name="やさしく説明", exact=True)
    expect(explain).to_be_visible()
    expect(dialog.get_by_role("textbox")).to_have_count(0)
    pencil(explain, "drag")
    pencil(explain, "cancel")
    assert page.evaluate("calls.length") == 0
    pencil(explain)
    page.get_by_text("Answer 1", exact=True).wait_for()
    # A late synthesized click must not issue another request.
    explain.dispatch_event("click", {"detail": 1})
    assert page.evaluate("calls.length") == 1
    explain.press("Enter")
    page.get_by_text("Answer 2", exact=True).wait_for()
    explain.tap()
    page.get_by_text("Answer 3", exact=True).wait_for()
    pencil(dialog.get_by_role("button", name="質問を追加"))
    prompt = dialog.get_by_role("textbox")
    prompt.fill("なぜ")
    prompt.press("Enter")
    page.get_by_text("Answer 4", exact=True).wait_for()
    assert page.evaluate("calls.at(-1).body.userPrompt") == "なぜ"
    dialog.get_by_role("button", name="質問を閉じる").click()
    page.evaluate("window.hold = true")
    pencil(explain)
    assert page.evaluate("calls.length === 5 && !calls.at(-1).signal.aborted")
    assert page.evaluate("calls.at(-1).body.userPrompt") == ""
    dialog.get_by_role("button", name="Close dictionary").tap()
    page.wait_for_function("calls.at(-1).signal.aborted")

    # Selecting a region starts one automatic request. A Pencil re-explanation
    # uses the same tap guard and aborts when the image sheet closes.
    page.evaluate("window.hold = false")
    page.get_by_title("Explain image region (Shift-drag)").tap()
    rect = target.bounding_box()
    x, y = rect["x"] + rect["width"]/2, rect["y"] + rect["height"]/2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 100, y + 100)
    page.mouse.up()
    page.get_by_text("Answer 6", exact=True).wait_for()
    assert page.evaluate("calls.at(-1).body.imageData.startsWith('data:image/')")
    page.evaluate("window.hold = true")
    pencil(page.get_by_role("button", name="再説明"))
    assert page.evaluate("calls.length === 7 && !calls.at(-1).signal.aborted")
    page.get_by_role("button", name="×", exact=True).tap()
    page.wait_for_function("calls.at(-1).signal.aborted")
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--webkit", action="store_true")
    parser.add_argument("--dist", type=Path, default=DIST)
    args = parser.parse_args()
    handler = partial(SimpleHTTPRequestHandler, directory=args.dist)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as playwright:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        engine = playwright.webkit if args.webkit else playwright.chromium
        browser = engine.launch(executable_path=os.getenv(engine.name.upper() + "_EXECUTABLE"))
        try:
            smoke(browser, f"http://127.0.0.1:{server.server_port}/")
        finally:
            browser.close()
            server.shutdown()
    print("Reader explanation smoke test passed.")
