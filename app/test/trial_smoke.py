"""Opt in, record an offline lookup, quit Chromium and sync on reconnect.

Also exercise the eighth reading day of an already-paired trial installation.

Build as for offline_smoke.py, then run venv/bin/python app/test/trial_smoke.py.
DIST overrides app/dist. Only the local build and synthetic fixtures are used.
"""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from playwright.sync_api import expect, sync_playwright

from offline_smoke import DICTIONARY, DIST, ReaderAPI, ocr_fixture, pdf


CODE = "314159265358"
STATE = """async () => {
    const db = await new Promise((resolve, reject) => {
        const open = indexedDB.open('reader-trial')
        open.onsuccess = () => resolve(open.result)
        open.onerror = () => reject(open.error)
    })
    try {
        const tx = db.transaction(['rows', 'config'])
        const rows = tx.objectStore('rows').getAll()
        const keys = tx.objectStore('config').getAllKeys()
        await new Promise((r, j) => { tx.oncomplete = r; tx.onabort = j })
        return {rows: rows.result, keys: keys.result}
    } finally { db.close() }
}"""


def wait_rows(page, total, pending):
    page.wait_for_function("""async ([total, pending]) => {
        const {rows} = await (""" + STATE + """)()
        return rows.length === total && rows.filter(r => r.dirty === 1).length === pending
    }""", arg=[total, pending])
    return page.evaluate(STATE)["rows"]


def trial_panel(page):
    panel = page.locator("details").filter(has_text="Anki · Reading deck")
    if panel.get_attribute("open") is None:
        panel.locator("summary").tap()
    return panel


def lookup(page, number=1):
    page.locator(".group.cursor-pointer").tap()
    panel = page.locator("[data-page-panel]").nth(2 - number)
    panel.locator("img").wait_for()
    panel.locator(".cursor-pointer").tap()
    dialog = page.get_by_role("dialog")
    meanings = ["briefcase★", "bag"] if number == 1 else ["bag", "briefcase"]
    expect(dialog.get_by_role("listitem")).to_have_text(meanings)
    return dialog


def close_lookup(page):
    page.get_by_role("button", name="Close dictionary").tap()
    page.get_by_role("button", name="← 図書室").tap()
    return trial_panel(page)


def smoke(playwright, origin, profile):
    requests, errors = [], []
    reader = ReaderAPI(origin, DICTIONARY, ocr_fixture())

    def route_request(route):
        req = route.request
        # Playwright can fulfill an intercepted request even in offline mode.
        # Only service worker caches and IndexedDB should work in this phase.
        if not reader.online:
            return route.abort()
        if req.url.endswith("/api/trial"):
            if req.method == "OPTIONS":
                return route.fulfill(status=204, headers=reader.cors)
            body = req.post_data_json
            assert req.headers.get("authorization") != reader.auth
            requests.append((req.headers.get("authorization"), body))
            if body["action"] == "pair":
                now = int(time.time() * 1000)
                response = {"profile": {"asOf": now, "kanji": ["鞄"], "known": []},
                            "startedAt": now, "ranks": {}}
            else:
                response = {"ok": True}
            return route.fulfill(json=response, headers=reader.cors)
        return reader.route(route)

    def launch(offline):
        ctx = playwright.chromium.launch_persistent_context(
            profile, executable_path=os.getenv("CHROMIUM_EXECUTABLE"), has_touch=True,
            is_mobile=True, viewport={"width": 1024, "height": 670},
            args=["--disable-background-networking",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        ctx.set_offline(offline)
        ctx.route("**/*", route_request)
        page = ctx.pages[0]
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(12000)
        page.goto(origin)
        page.wait_for_function("!!navigator.serviceWorker.controller")
        assert page.evaluate("navigator.onLine") != offline
        return page

    page = launch(False)
    reader.pair(page)
    page.locator("input[type=file]").set_input_files(pdf("white", "grey"))
    page.get_by_text("Dictionary saved for offline use.").wait_for()
    dialog = lookup(page)
    expect(dialog.get_by_role("button", name="知ってる")).to_have_count(0)
    panel = close_lookup(page)
    assert page.evaluate(STATE) == {"rows": [], "keys": []} and not requests

    panel.get_by_label("Pairing code").fill(CODE)
    panel.get_by_role("button", name="Enable Reading deck").tap()
    panel.get_by_role("button", name="Pause").wait_for()
    [(auth, pair)] = requests
    assert auth.startswith("Bearer ") and pair == {"action": "pair", "code": CODE}
    reader.online = False
    page.context.set_offline(True)
    dialog = lookup(page)
    dialog.get_by_role("button", name="知ってる").wait_for()
    page.wait_for_timeout(1100)  # A short dictionary check is still recorded.
    panel = close_lookup(page)
    [queued] = wait_rows(page, 1, 1)
    value = queued["value"]
    assert queued["id"] == value["id"] and queued["rev"] == 1
    assert value["ms"] >= 1000 and value["at"] > 0 and value["day"]
    assert {k: v for k, v in value.items() if k not in ("id", "at", "ms", "day")} == {
        "term": "鞄", "reading": "かばん", "key": "鞄|かばん", "surface": "鞄",
        "book": "offline_book", "page": 1, "sense": "briefcase", "name": False,
        "manual": False, "scroll": False, "expanded": False, "explain": False,
    }, value
    assert len(requests) == 1
    page.context.close()

    page = launch(True)
    page.get_by_role("button", name="Device paired").wait_for()
    panel = trial_panel(page)
    assert wait_rows(page, 1, 1) == [queued] and len(requests) == 1
    expect(panel.locator("summary")).to_contain_text("Logging · 1 pending sync")
    expect(panel).to_contain_text("1 reading day · 1 lookup")
    expect(panel).not_to_contain_text("would add")
    expect(panel.get_by_role("listitem")).to_contain_text("★ briefcase · offline_book p. 1")
    with page.expect_download() as exported:
        panel.get_by_role("button", name="Export log").tap()
    log = json.loads(exported.value.path().read_bytes())
    assert log["lookups"] == log["readingDays"] == 1 and "candidates" not in log
    assert log["words"][0]["attempts"] == [value]
    assert "known" not in log and "kanji" not in log and "token" not in log
    reader.online = True
    page.context.set_offline(False)
    wait_rows(page, 1, 0)
    expect(panel.locator("summary")).to_contain_text("Logging · Lookups synced")
    assert requests[1:] == [(auth, {"action": "sync", "rows": [
        {k: queued[k] for k in ("id", "rev", "value")}
    ]})]
    panel.get_by_role("button", name="Pause").tap()
    panel.get_by_role("button", name="Resume").wait_for()
    lookup(page)
    panel = close_lookup(page)
    assert len(page.evaluate(STATE)["rows"]) == 1 and len(requests) == 2
    panel.get_by_role("button", name="Resume").tap()
    panel.get_by_role("button", name="Pause").wait_for()

    dialog = lookup(page, number=2)
    known = dialog.get_by_role("button", name="知ってる")
    known.tap()
    expect(known).to_have_attribute("aria-pressed", "true")
    panel = close_lookup(page)
    rows = wait_rows(page, 3, 0)
    expect(panel.locator("summary")).to_contain_text("Logging · Lookups synced")
    panel.get_by_label("Only marked known").check()
    expect(panel.get_by_role("listitem")).to_contain_text("Marked known")
    data = {r["id"]: r["value"] for r in rows}
    assert data["exclude:鞄|かばん"] is True
    assert any(isinstance(v, dict) and v["page"] == 2 and not v["sense"] for v in data.values())
    assert all(token == auth and body["action"] == "sync" for token, body in requests[1:])
    sent = [r for _, body in requests[1:] for r in body["rows"]]
    assert len(sent) == 3 and {r["id"]: r["value"] for r in sent} == data

    # Prior installations have a full week recorded in the legacy config.
    for day in range(2, 8):
        page.clock.set_fixed_time(value["at"] + day * 86400000)
        dialog = lookup(page)
        dialog.get_by_role("button", name="✓ 知ってる").wait_for()
        panel = close_lookup(page)
        wait_rows(page, day + 2, 0)
    expect(panel).to_contain_text("7 reading days")
    page.evaluate("""async () => {
        const db = await new Promise(resolve => {
            const req = indexedDB.open('reader-trial')
            req.onsuccess = () => resolve(req.result)
        })
        const tx = db.transaction(['config', 'rows'], 'readwrite')
        const config = tx.objectStore('config')
        const rows = tx.objectStore('rows').getAll()
        rows.onsuccess = () => {
            const trial = config.get('trial')
            trial.onsuccess = () => {
                const days = [...new Set(rows.result.map(r => r.value.day).filter(Boolean))]
                if (days.length !== 7) throw Error('Expected seven distinct local dates')
                config.put({...trial.result, days, paused: true}, 'trial')
            }
        }
        await new Promise((resolve, reject) => { tx.oncomplete = resolve; tx.onabort = reject })
        db.close()
    }""")
    page.context.close()
    reader.online = False
    page = launch(True)
    page.clock.set_fixed_time(value["at"] + 8 * 86400000)
    panel = trial_panel(page)
    expect(panel.locator("summary")).to_contain_text("Paused")
    panel.get_by_role("button", name="Resume").tap()
    panel.get_by_role("button", name="Pause").wait_for()
    dialog = lookup(page)
    dialog.get_by_role("button", name="✓ 知ってる").wait_for()
    panel = close_lookup(page)
    wait_rows(page, 10, 1)
    expect(panel).to_contain_text("8 reading days · 9 lookups")
    panel.get_by_role("button", name="Undo").tap()
    wait_rows(page, 10, 2)
    expect(panel.locator("summary")).to_contain_text("Logging · 2 pending sync")
    reader.online = True
    page.context.set_offline(False)
    wait_rows(page, 10, 0)
    expect(panel.locator("summary")).to_contain_text("Logging · Lookups synced")
    assert all(token == auth and body["action"] == "sync" for token, body in requests[1:])
    assert any(r == {"id": "exclude:鞄|かばん", "rev": 2, "value": False}
               for _, body in requests[1:] for r in body["rows"])

    # Older devices may have thousands of rows. The collapsed panel needs
    # only the dirty index, and opening it should render one page of words.
    sync_count = len(requests)
    page.evaluate("""async value => {
        const db = await new Promise(resolve => {
            const req = indexedDB.open('reader-trial')
            req.onsuccess = () => resolve(req.result)
        })
        const tx = db.transaction('rows', 'readwrite')
        for (let n = 0; n < 45; n++) {
            const id = crypto.randomUUID(), term = '単語' + n
            const event = {...value, id, term, key: term + '|たんご', reading: 'たんご'}
            tx.objectStore('rows').put({id, value: event, dirty: 0, rev: 1})
        }
        await new Promise((resolve, reject) => { tx.oncomplete = resolve; tx.onabort = reject })
        db.close()
    }""", value)
    page.add_init_script("""(() => {
        const getAll = IDBObjectStore.prototype.getAll
        window.historyLoads = 0
        IDBObjectStore.prototype.getAll = function (...args) {
            if (this.name === 'rows') window.historyLoads++
            return getAll.apply(this, args)
        }
    })()""")
    page.reload()
    page.get_by_text("Lookups synced", exact=False).wait_for()
    assert page.evaluate("window.historyLoads") == 0
    panel = trial_panel(page)
    expect(panel.get_by_role("listitem")).to_have_count(40)
    panel.get_by_role("button", name="Show older words").tap()
    expect(panel.get_by_role("listitem")).to_have_count(46)
    assert len(requests) == sync_count
    assert not errors, errors
    page.context.close()


if __name__ == "__main__":
    dist = Path(os.environ.get("DIST", DIST))
    if not (dist / "sw.js").exists():
        raise SystemExit("Build the reader in app/ first.")
    handler = partial(SimpleHTTPRequestHandler, directory=dist)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as pw:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as profile:
                smoke(pw, f"http://127.0.0.1:{server.server_port}/", profile)
        finally:
            server.shutdown()
    print("Reading deck pairing, cold offline restart, sync, pause, exclusion and day eight passed.")
