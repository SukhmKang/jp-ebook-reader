"""Private reading trials. Serve behind Caddy or export one device via SSH."""

import argparse
from contextlib import closing
from datetime import date
from hashlib import sha256
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time


ORIGIN = "https://jp-ebook-reader.pages.dev"
ENDPOINT = "/reader/api/trial"
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
CODE = r"[0-9]{12,16}"
FLAGS = {"scroll", "expanded", "explain", "manual", "name"}
LENGTHS = {"term": 64, "reading": 64, "surface": 64, "book": 120, "sense": 100, "day": 10}
EVENT_KEYS = FLAGS | LENGTHS.keys() | {"id", "key", "at", "ms", "page"}


def require(valid):
    if not valid:
        raise ValueError("Invalid trial payload")


def integer(value, low=1, high=2**53 - 1):
    return type(value) is int and low <= value <= high


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def validate(row):
    require(isinstance(row, dict) and row.keys() == {"id", "rev", "value"})
    key, rev, event = row["id"], row["rev"], row["value"]
    require(isinstance(key, str) and integer(rev))
    if key.startswith("exclude:"):
        require(8 < len(key) <= 137 and type(event) is bool)
    else:
        require(re.fullmatch(UUID, key))
        if event is not None:  # A withdrawn lookup retains its revision.
            require(isinstance(event, dict) and event.keys() == EVENT_KEYS and event["id"] == key)
            require(all(type(event[k]) is bool for k in FLAGS))
            require(all(isinstance(event[k], str) and len(event[k]) <= n for k, n in LENGTHS.items()))
            require(event["term"] and event["surface"] and event["key"] == event["term"] + "|" + event["reading"])
            require(date.fromisoformat(event["day"]).isoformat() == event["day"])
            require(integer(event["at"]) and integer(event["page"], 0, 1000000))
            require(integer(event["ms"], 0, 86400000))
    return key, rev, encode(event)


class Trial:
    def __init__(self, device="ipad"):
        require(device in ("ipad", "computer"))
        self.config = Path(os.environ.get("CONFIG_DIR", "/etc/reader-trial"))
        data = Path(os.environ.get("DATA_DIR", "/var/lib/reader-trial"))
        self.path = data / ("trial.sqlite3" if device == "ipad" else "trial-computer.sqlite3")
        prefix = "" if device == "ipad" else "computer-"
        self.profile = self.config / (prefix + "profile.json")
        self.code = self.config / (prefix + "code.txt")
        self.primary = device == "ipad"
        self.secondary = None

    def initialize(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS device (
                    slot INTEGER PRIMARY KEY CHECK(slot=1), digest BLOB, started INTEGER,
                    misses INTEGER DEFAULT 0, last_miss INTEGER DEFAULT 0
                );
                INSERT OR IGNORE INTO device(slot) VALUES(1);
                CREATE TABLE IF NOT EXISTS log (
                    id TEXT PRIMARY KEY, rev INTEGER NOT NULL, value TEXT NOT NULL
                );
            """)
        # Keep the original database, binding, and frozen Anki baseline intact.
        # Identical lookup IDs or exclusions on two devices must never collide.
        self.secondary = None
        if self.primary and (self.config / "computer-profile.json").is_file():
            self.secondary = Trial("computer")
            self.secondary.initialize()

    def baseline(self, started):
        profile = json.loads(self.profile.read_text(encoding="utf-8"))
        ranks = json.loads((self.config / "ranks.json").read_text(encoding="utf-8"))
        require(isinstance(profile, dict) and profile.keys() == {"kanji", "known", "asOf"})
        require(integer(profile["asOf"]) and profile["kanji"])
        for key in ("kanji", "known"):
            require(isinstance(profile[key], list) and all(isinstance(s, str) for s in profile[key]))
        require(isinstance(ranks, dict) and ranks and all(integer(v, high=5000) for v in ranks.values()))
        return {"profile": profile, "ranks": ranks, "startedAt": started}

    def export(self):
        # Local CLI only. An unpaired trial has no start timestamp or events.
        if not self.path.exists():
            return {**self.baseline(None), "rows": []}
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            started, = db.execute("SELECT started FROM device").fetchone()
            rows = [{"id": key, "rev": rev, "value": json.loads(data)} for key, rev, data in
                    db.execute("SELECT id, rev, value FROM log ORDER BY rowid")]
            return {**self.baseline(started), "rows": rows}

    def post(self, token, obj):
        require(isinstance(obj, dict))
        pair = obj.get("action") == "pair"
        if pair:
            require(obj.keys() == {"action", "code"} and isinstance(obj["code"], str)
                    and re.fullmatch(CODE, obj["code"]))
        else:
            require(obj.get("action") == "sync" and obj.keys() == {"action", "rows"})
            require(isinstance(obj["rows"], list) and len(obj["rows"]) <= 60)

        digest = sha256(token.encode("ascii")).digest()
        result = self._post(digest, obj, pair)
        # Only a different token on an already-bound iPad can reach slot two.
        # A bad code or throttled pairing must never fall through.
        if result is None and self.secondary is not None:
            result = self.secondary._post(digest, obj, pair)
        return result if result is not None else (403, {})

    def _post(self, digest, obj, pair):
        with closing(sqlite3.connect(self.path)) as db, db:
            # Serialize pairing attempts and acknowledge sync only after commit.
            db.execute("BEGIN IMMEDIATE")
            bound, started, misses, last = db.execute(
                "SELECT digest, started, misses, last_miss FROM device").fetchone()
            if bound is None:
                if not pair:
                    return 403, {}
                now = time.time_ns() // 1_000_000
                if now - last >= 60000:
                    misses = 0
                if misses >= 5:
                    return 429, {}
                if not self.code.is_file():
                    return 403, {}
                code = self.code.read_text(encoding="ascii").strip()
                if not self.primary:
                    original = self.config / "code.txt"
                    if original.is_file() and compare_digest(code, original.read_text(encoding="ascii").strip()):
                        return 403, {}
                if not compare_digest(code, obj["code"]):
                    db.execute("UPDATE device SET misses=?, last_miss=?", (misses + 1, now))
                    return 403, {}
                db.execute("UPDATE device SET digest=?, started=?, misses=0", (digest, now))
                started = now
            elif not compare_digest(bound, digest):
                return None

            if pair:
                # A lost response can be retried by the original device only.
                try:
                    return 200, self.baseline(started)
                except ValueError as exc:
                    raise OSError("Invalid trial configuration") from exc
            db.executemany("""
                INSERT INTO log(id, rev, value) VALUES(?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET rev=excluded.rev, value=excluded.value
                WHERE excluded.rev > log.rev
            """, map(validate, obj["rows"]))
            return 200, {"ok": True}


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    server_version = "reader"
    sys_version = ""

    def log_message(self, *args):
        pass  # No request lines, credentials or reading history in logs.

    def send_error(self, code, *args, **kwargs):
        self.respond(405 if code == 501 else code)

    def respond(self, status, payload=None):
        body = b"" if payload is None else encode(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Origin")
        if hasattr(self, "headers") and self.headers.get_all("Origin") == [ORIGIN]:
            self.send_header("Access-Control-Allow-Origin", ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        if status == 429:
            self.send_header("Retry-After", "60")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):
        if self.path != ENDPOINT or self.headers.get_all("Origin") != [ORIGIN]:
            return self.respond(403)
        self.respond(204)

    def do_POST(self):
        if self.path != ENDPOINT or self.headers.get_all("Origin") != [ORIGIN]:
            return self.respond(403)
        auth = self.headers.get_all("Authorization", [])
        match = len(auth) == 1 and re.fullmatch("Bearer (" + UUID + ")", auth[0])
        if not match:
            return self.respond(403)
        if self.headers.get_content_type() != "application/json":
            return self.respond(415)
        lengths = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                or not re.fullmatch("[0-9]{1,9}", lengths[0])):
            return self.respond(400)
        length = int(lengths[0])
        if length > 256 * 1024:
            return self.respond(413)
        try:
            raw = self.rfile.read(length)
            require(len(raw) == length)
            status, result = self.server.trial.post(match[1], json.loads(raw.decode("utf-8")))
        except (ValueError, RecursionError):
            status, result = 400, {}
        except (OSError, sqlite3.Error):
            status, result = 503, {}
        self.respond(status, result)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("serve", "export"), default="serve")
    parser.add_argument("--device", choices=("ipad", "computer"), default="ipad",
                        help="Select the private log for export (default: ipad)")
    args = parser.parse_args()
    if args.mode == "export":
        trial = Trial(args.device)
        sys.stdout.buffer.write(encode(trial.export()).encode("utf-8") + b"\n")
        return
    if args.device != "ipad":
        parser.error("--device is only for exports")
    trial = Trial()
    trial.initialize()
    with ThreadingHTTPServer(("127.0.0.1", 18130), Handler) as server:
        server.trial = trial
        server.serve_forever()


if __name__ == "__main__":
    main()
