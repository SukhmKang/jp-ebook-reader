"""Only synthetic data and isolated loopback sockets are used in these tests."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

if __package__:
    from . import server
else:
    import server


TOKEN = str(uuid4())
CODE = "0123456789012345"
PAIR = {"action": "pair", "code": CODE}
PROFILE = {"asOf": 1700000000123, "kanji": ["読"], "known": []}
RANKS = {"読む": 40}
COMPUTER_PAIR = {"action": "pair", "code": "990123456789"}
COMPUTER_PROFILE = {"asOf": 1700000000456, "kanji": ["読", "書"], "known": ["書く"]}


def lookup():
    key = str(uuid4())
    return {"id": key, "rev": 1, "value": {
        "id": key, "key": "読む|よむ", "term": "読む", "reading": "よむ", "surface": "読んだ",
        "at": 1710000000000, "day": "2024-03-09", "ms": 3100, "scroll": False, "expanded": True,
        "explain": False, "book": "", "page": 7, "sense": "to read", "manual": False, "name": False,
    }}


class ServerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, CONFIG_DIR=temp.name, DATA_DIR=temp.name))
        for name, data in [("code.txt", CODE), ("profile.json", json.dumps(PROFILE)),
                           ("ranks.json", json.dumps(RANKS))]:
            (self.root / name).write_text(data, encoding="utf-8")
        self.trial = server.Trial()
        self.trial.initialize()
        http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        http.trial = self.trial
        self.port = http.server_port
        thread = threading.Thread(target=http.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)

    def request(self, obj=PAIR, token=TOKEN, origin=server.ORIGIN, method="POST",
                path=server.ENDPOINT, mime="application/json", status=200):
        headers = {"Origin": origin, "Content-Type": mime}
        if token:
            headers["Authorization"] = "Bearer " + token
        body = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            conn.request(method, path, body, headers)
            result = conn.getresponse()
            data = result.read()
            self.assertEqual(result.status, status)
            self.assertEqual(result.getheader("Cache-Control"), "no-store")
            self.assertEqual(result.getheader("Access-Control-Allow-Origin"),
                             origin if origin == server.ORIGIN else None)
            if status == 429:
                self.assertEqual(result.getheader("Retry-After"), "60")
            if status == 204:
                self.assertEqual(result.getheader("Access-Control-Allow-Headers"), "Authorization, Content-Type")
            if status != 200:
                self.assertIn(data, (b"", b"{}"))
            return json.loads(data) if data else None

    def sync(self, *rows, **kwargs):
        return self.request({"action": "sync", "rows": rows}, **kwargs)

    def exported(self, *args):
        return json.loads(subprocess.check_output([sys.executable, "-B", server.__file__, "export", *args]))

    def enable_computer(self):
        (self.root / "computer-profile.json").write_text(json.dumps(COMPUTER_PROFILE), encoding="utf-8")
        (self.root / "computer-code.txt").write_text(COMPUTER_PAIR["code"] + "\n", encoding="ascii")
        self.trial.initialize()

    def test_private_endpoint(self):
        self.request(method="OPTIONS", token=None, status=204)
        self.request(method="OPTIONS", origin="null", status=403)
        self.request(method="GET", status=405)
        self.request(path="/reader/api/trial?export=1", status=403)
        self.request(origin="https://other.invalid", status=403)
        self.request(mime="text/plain", status=415)
        self.request(token=None, status=403)
        self.request(token="invalid", status=403)
        self.request(b"bad json", status=400)
        self.request(b"x" * (256 * 1024 + 1), status=413)
        self.sync(lookup(), status=403)
        self.assertEqual(self.exported(), {"profile": PROFILE, "ranks": RANKS, "startedAt": None, "rows": []})

    def test_pair_and_retry_after_restart(self):
        baseline = self.request()
        self.assertEqual(baseline["profile"], PROFILE)
        self.assertEqual(baseline["ranks"], RANKS)
        self.assertIsInstance(baseline["startedAt"], int)
        (self.root / "code.txt").unlink()
        self.trial.initialize()
        self.assertEqual(self.request(), baseline)
        other = str(uuid4())
        self.request(token=other, status=403)
        self.sync(lookup(), token=other, status=403)
        self.request({"action": "export"}, status=400)
        self.assertEqual(self.exported(), {**baseline, "rows": []})
        self.assertNotIn(TOKEN.encode(), self.trial.path.read_bytes())

    def test_concurrent_devices_cannot_both_pair(self):
        tokens = [str(uuid4()), str(uuid4())]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda t: self.trial.post(t, PAIR)[0], tokens))
        self.assertCountEqual(replies, [200, 403])

    def test_computer_is_opt_in_and_requires_an_already_paired_primary(self):
        self.assertFalse((self.root / "trial-computer.sqlite3").exists())
        self.enable_computer()
        computer = str(uuid4())
        self.request(COMPUTER_PAIR, token=computer, status=403)
        self.sync(lookup(), token=computer, status=403)
        primary = self.request()
        self.assertEqual(primary["profile"], PROFILE)
        self.request(PAIR, token=computer, status=403)
        # Misconfiguring a duplicate code cannot reactivate the original one.
        code = self.root / "computer-code.txt"
        code.write_text(CODE, encoding="ascii")
        self.request(PAIR, token=computer, status=403)
        code.write_text(COMPUTER_PAIR["code"], encoding="ascii")
        # A retry with an already bound token cannot consume the other slot.
        self.assertEqual(self.request(COMPUTER_PAIR), primary)
        second = self.request(COMPUTER_PAIR, token=computer)
        self.assertEqual(second["profile"], COMPUTER_PROFILE)
        self.assertEqual(second["ranks"], RANKS)
        self.assertIsInstance(second["startedAt"], int)
        self.request(COMPUTER_PAIR, token=str(uuid4()), status=403)
        self.sync(lookup(), token=str(uuid4()), status=403)

    def test_computer_restart_preserves_both_logs_and_independent_revisions(self):
        primary = self.request()
        row = lookup()
        exclude = {"id": "exclude:読む|よむ", "value": True, "rev": 1}
        self.sync(row, exclude)
        self.enable_computer()
        token = str(uuid4())
        second = self.request(COMPUTER_PAIR, token=token)
        (self.root / "computer-code.txt").unlink()
        self.trial.initialize()
        self.assertEqual(self.request(COMPUTER_PAIR, token=token), second)
        self.assertEqual(self.request(), primary)
        # Conflicting IDs and revisions on one client must never edit the other's data.
        reset = {**exclude, "value": False, "rev": 2}
        withdrawn = {**row, "rev": 3, "value": None}
        self.sync(row, exclude, token=token)
        self.sync(withdrawn, reset, token=token)
        self.sync(row, exclude, token=token)
        new = lookup()
        self.sync(new, token=token)
        self.sync(lookup(), {"id": "broken"}, token=token, status=400)
        self.assertEqual(self.exported(), {**primary, "rows": [row, exclude]})
        self.assertEqual(self.exported("--device", "computer"), {**second, "rows": [withdrawn, reset, new]})
        self.assertNotIn(token.encode(), (self.root / "trial-computer.sqlite3").read_bytes())

    def test_computer_pairing_race_has_one_winner(self):
        primary = self.request()
        self.enable_computer()
        tokens = [str(uuid4()), str(uuid4())]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda t: self.trial.post(t, COMPUTER_PAIR)[0], tokens))
        self.assertCountEqual(replies, [200, 403])
        self.sync(lookup(), token=tokens[replies.index(403)], status=403)
        self.sync(lookup(), token=tokens[replies.index(200)])
        self.assertEqual(self.exported(), {**primary, "rows": []})

    def test_computer_requires_credentials_without_disabling_ipad(self):
        primary = self.request()
        self.enable_computer()
        code = self.root / "computer-code.txt"
        code.unlink()
        token = str(uuid4())
        self.request(COMPUTER_PAIR, token=token, status=403)
        code.write_text(COMPUTER_PAIR["code"], encoding="ascii")
        self.request(COMPUTER_PAIR, token=token)
        (self.root / "computer-profile.json").unlink()
        self.trial.initialize()
        self.sync(lookup(), token=token, status=403)
        self.assertEqual(self.request(), primary)

    def test_computer_bad_baseline_and_throttle_leave_primary_usable(self):
        primary = self.request()
        self.enable_computer()
        (self.root / "computer-profile.json").write_text("{}", encoding="utf-8")
        self.request(COMPUTER_PAIR, token=str(uuid4()), status=503)
        (self.root / "computer-profile.json").write_text(json.dumps(COMPUTER_PROFILE), encoding="utf-8")
        for _ in range(5):
            self.request({"action": "pair", "code": "7" * 12}, token=str(uuid4()), status=403)
        self.trial.initialize()
        self.request(COMPUTER_PAIR, token=str(uuid4()), status=429)
        row = lookup()
        self.sync(row)
        self.assertEqual(self.exported(), {**primary, "rows": [row]})
        with patch.object(server.time, "time_ns", return_value=server.time.time_ns() + 61_000_000_000):
            self.request(COMPUTER_PAIR, token=str(uuid4()))

    def test_failed_setup_and_throttle(self):
        (self.root / "ranks.json").write_text("{}", encoding="utf-8")
        self.request(status=503)
        (self.root / "ranks.json").write_text(json.dumps(RANKS), encoding="utf-8")
        self.request({"action": "pair", "code": 123}, status=400)
        for _ in range(5):
            self.request({"action": "pair", "code": "1" * 12}, token=str(uuid4()), status=403)
        self.trial.initialize()
        self.request(status=429)
        with patch.object(server.time, "time_ns", return_value=server.time.time_ns() + 61_000_000_000):
            self.request()

    def test_idempotent_sync_and_tombstones(self):
        baseline = self.request()
        row = lookup()
        exclusion = {"id": "exclude:読む|よむ", "value": True, "rev": 1}
        self.assertEqual(self.sync(row, exclusion), {"ok": True})
        self.sync(row, exclusion)
        self.assertEqual(self.exported(), {**baseline, "rows": [row, exclusion]})
        revised = {**row, "rev": 3, "value": {**row["value"], "ms": 6000}}
        self.sync(revised, {**row, "rev": 2})
        self.assertEqual(self.trial.export()["rows"][0], revised)
        withdrawn = {**row, "rev": 4, "value": None}
        reset = {**exclusion, "rev": 2, "value": False}
        self.sync(withdrawn, reset)
        self.sync(revised, exclusion)
        self.assertEqual(self.exported()["rows"], [withdrawn, reset])
        self.assertEqual(self.request(), baseline)  # No history over HTTP.

    def test_reject_entire_invalid_batch(self):
        self.request()
        row = lookup()
        for invalid in ({"rev": False}, {"rev": 0}, {"id": "bogus"}, {"value": True},
                        {"id": "exclude:word"}, {"raw": "private"}):
            self.sync(row, {**row, **invalid}, status=400)
        for invalid in ({"ms": -1}, {"scroll": 1}, {"day": "2026-02-29"}, {"book": "a" * 121},
                        {"id": str(uuid4())}, {"paraText": "private"}, {"reading": "mismatch"}):
            self.sync(row, {**row, "value": {**row["value"], **invalid}}, status=400)
        self.sync(*[row] * 61, status=400)
        self.assertEqual(self.trial.export()["rows"], [])
        rows = [lookup() for _ in range(60)]
        self.sync(*rows)
        self.assertEqual(self.trial.export()["rows"], rows)


if __name__ == "__main__":
    unittest.main()
