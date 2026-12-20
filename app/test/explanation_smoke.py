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

from offline_smoke import DIST, ReaderAPI, pdf


OLDER = "呼び鈴が鳴った。"
PREVIOUS = "今日も早く起きた。"
PREFIX = "日本語の勉強を始めたばかりで、毎朝駅までの長い道を歩きながらラジオでいろいろな国の人が話す"
SENTENCE = PREFIX + "日本語を聞いている。"
FUTURE = "その夜、手紙が届いた。"
BUBBLES = ("まだ読んでないの？", "それって？", "例の手紙だよ。")


def fixtures():
    # The second 日本語 starts page two. Its reading covers just 日本.
    entries = {}
    for text, reading in [("日本語", "にほんご"), ("日本", "にほん"), ("本", "ほん")]:
        entries[text] = {"headword": text, "readings": [reading], "pos": ["n"], "meanings": [text]}
    dictionary = {"__meta__": {"version": 4}, "terms": {t: [t] for t in entries}, "entries": entries}

    def word(text, x):
        return {"text": text, "bounding_box": {"x": x, "y": 10, "w": 20, "h": 160}}

    def page(*words, ruby=None):
        text = "".join(w["text"] for w in words)
        paragraph = {"text": text, "words": words, "ruby": ruby or []}
        return {"width": 120, "height": 180, "full_text": text,
                "blocks": [{"paragraphs": [paragraph]}]}

    def columns(texts, xs, manga=False):
        blocks = [{"manga": manga, "paragraphs": [{"text": text, "words": [word(text, x)]}]}
                  for text, x in zip(texts, xs)]
        return {"width": 120, "height": 180, "full_text": "\n".join(texts), "blocks": blocks}

    annotation = {"base": "日本", "text": "にほん", "start": 0, "end": 2, "confidence": 1,
                  "bounding_box": {"x": 71, "y": 10, "w": 9, "h": 100}}
    return dictionary, {"pages": [
        columns((OLDER, "玄関に出た。", "誰もいなかった。", PREVIOUS + PREFIX), (90, 65, 40, 15)),
        page(word("日本語", 50), word("を聞いている。" + FUTURE, 20), ruby=[annotation]),
        columns(BUBBLES, (90, 50, 10), manga=True),
    ]}


def check_context(request, before, selected, after):
    older = request.get("storyContext", "")
    near = request["precedingContext"]
    later = request["followingContext"]
    assert before in near and after in later
    assert before not in later and after not in near
    assert before not in older and after not in older
    assert all(selected not in part for part in (older, near, later))
    assert not request.get("pageContext")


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
    reader = ReaderAPI(origin, *fixtures())
    context.route("**/*", reader.route)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script(r"""
        window.calls = []
        const original = window.fetch
        window.fetch = (url, options) => {
            if (!String(url).endsWith('/api/explain')) return original(url, options)
            const {body, signal} = options
            const auth = new Headers(options.headers).get('Authorization')
            calls.push({body: JSON.parse(body), signal, auth})
            if (window.revoked) return Promise.resolve(new Response(null, {status: 401}))
            if (window.hold) return new Promise((_, reject) =>
                signal.addEventListener('abort', () => reject(signal.reason), {once: true}))
            const event = {type: 'response.output_text.delta', delta: 'Answer ' + calls.length}
            const done = {type: 'response.completed'}
            return Promise.resolve(new Response([event, done].map(e =>
                'data: ' + JSON.stringify(e) + '\n\n').join('')))
        }
    """)
    page.goto(origin)
    reader.pair(page)
    page.locator("input[type=file]").set_input_files(pdf("white", "grey", "white"))
    page.get_by_text("Dictionary saved for offline use.").wait_for()
    page.locator(".group.cursor-pointer").tap()
    panels = page.locator("[data-page-panel] .cursor-pointer")
    panels.first.tap()  # Left page of the right-to-left spread.
    dialog = page.get_by_role("dialog")
    explain = dialog.get_by_role("button", name="やさしく説明", exact=True)
    expect(explain).to_be_visible()
    expect(dialog.get_by_role("textbox")).to_have_count(0)
    preview = dialog.get_by_role("group", name="説明する文")
    expect(preview.locator("mark")).to_have_text("日本語")
    expect(preview.locator("p")).to_contain_text("…")
    pencil(preview.get_by_role("button", name="全文を見る"))
    expect(preview.locator("p")).to_have_text(SENTENCE)
    pencil(explain, "drag")
    pencil(explain, "cancel")
    assert page.evaluate("calls.length") == 0
    pencil(explain)
    page.get_by_text("Answer 1", exact=True).wait_for()
    request = page.evaluate("calls[0].body")
    assert request["paraText"] == SENTENCE
    check_context(request, PREVIOUS, PREFIX, FUTURE)
    assert OLDER in request["storyContext"] and OLDER not in request["precedingContext"]
    start = len(PREFIX)
    assert request["focus"] == {
        "text": "日本語", "start": start, "end": start + 3,
        "readings": [{"base": "日本", "text": "にほん", "start": start, "end": start + 2}],
    }
    # A late synthesized click must not issue another request.
    explain.dispatch_event("click", {"detail": 1})
    assert page.evaluate("calls.length") == 1
    # Rotating away from the selected page in a spread must not reset
    # the selection, duplicate the definitions or run the request again.
    landscape = page.viewport_size
    page.set_viewport_size({"width": 375, "height": 740})
    expect(panels).to_have_count(1)
    expect(dialog.get_by_text("Answer 1", exact=True)).to_be_visible()
    expect(preview.locator("p")).to_have_text(SENTENCE)
    page.set_viewport_size(landscape)
    expect(panels).to_have_count(2)
    expect(dialog.get_by_role("listitem")).to_have_count(1)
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
    expect(prompt).to_have_value("なぜ")
    dialog.get_by_role("button", name="質問を閉じる").click()
    page.evaluate("window.hold = true")
    pencil(explain)
    page.wait_for_function("calls.length === 5 && !calls.at(-1).signal.aborted")
    assert page.evaluate("calls.at(-1).body.userPrompt") == ""
    dialog.get_by_role("button", name="Close dictionary").tap()
    page.wait_for_function("calls.at(-1).signal.aborted")

    # An alternative clears the old answer. Moving a character aborts a
    # pending explanation even though the selected sentence hasn't changed.
    page.evaluate("window.hold = false")
    panels.first.tap()
    explain.tap()
    answer = page.get_by_text("Answer 6", exact=True)
    expect(answer).to_be_visible()
    dialog.get_by_role("button", name="日本", exact=True).tap()
    expect(answer).to_have_count(0)
    expect(preview.locator("mark")).to_have_text("日本")
    page.evaluate("window.hold = true")
    explain.tap()
    page.wait_for_function("calls.length === 7")
    assert page.evaluate("calls.at(-1).body.focus.text") == "日本"
    dialog.get_by_role("button", name="Next character").tap()
    page.wait_for_function("calls.at(-1).signal.aborted")
    expect(preview.locator("mark")).to_have_text("本")
    page.evaluate("window.hold = false")
    explain.tap()
    page.get_by_text("Answer 8", exact=True).wait_for()
    focus = page.evaluate("calls.at(-1).body.focus")
    assert focus["text"] == "本" and focus["start"] == start + 1
    dialog.get_by_role("button", name="Edit lookup").tap()
    expect(explain).to_be_disabled()
    dialog.get_by_role("textbox", name="Lookup text").fill("別の言葉")
    dialog.get_by_role("button", name="Look up", exact=True).tap()
    expect(explain).to_have_count(0)
    assert page.evaluate("calls.length") == 8
    dialog.get_by_role("button", name="Close dictionary").tap()

    # A crop of the middle manga bubble should use both surrounding lines
    # for context, while keeping the selection itself out of the OCR hints.
    page.evaluate("window.hold = false")
    page.keyboard.press("ArrowLeft")
    expect(panels).to_have_count(1)
    page.locator("[data-page-panel] img").evaluate("img => img.decode()")
    page.get_by_title("Explain image region (Shift-drag)").tap()
    rect = panels.last.bounding_box()
    x, y = rect["x"] + rect["width"]/2, rect["y"] + rect["height"]/2
    page.mouse.move(x - 24, y - 50)
    page.mouse.down()
    page.mouse.move(x + 24, y + 50)
    page.mouse.up()
    page.get_by_text("Answer 9", exact=True).wait_for()
    image_request = page.evaluate("calls.at(-1).body")
    assert image_request["imageData"].startswith("data:image/")
    check_context(image_request, *BUBBLES)
    # Re-explanation by Pencil keeps the same crop and context.
    page.evaluate("window.hold = true")
    pencil(page.get_by_role("button", name="再説明"))
    page.wait_for_function("calls.length === 10 && !calls.at(-1).signal.aborted")
    assert page.evaluate("calls.at(-1).body") == image_request
    page.get_by_role("button", name="×", exact=True).tap()
    page.wait_for_function("calls.at(-1).signal.aborted")
    page.keyboard.press("ArrowRight")
    expect(panels).to_have_count(2)

    # A server-side revocation disables online access without removing the
    # local dictionary entry or requiring another PDF import.
    page.get_by_role("button", name="← 図書室").tap()
    page.get_by_role("button", name="Device paired").wait_for()
    page.locator(".group.cursor-pointer").tap()
    page.evaluate("window.revoked = true")
    panels.first.tap()
    explain.tap()
    expect(dialog).to_contain_text("Pair this device in Library")
    expect(dialog.get_by_role("listitem")).to_have_count(1)
    dialog.get_by_role("button", name="Close dictionary").tap()
    page.get_by_role("button", name="← 図書室").tap()
    page.get_by_label("Reader code", exact=True).wait_for()
    page.get_by_text("Dictionary saved for offline use.").wait_for()
    assert page.evaluate("calls.length") == 11
    assert page.evaluate("token => calls.every(call => call.auth === token)", reader.auth)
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
