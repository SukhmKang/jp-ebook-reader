"""Mac worker for the private Reading deck. Writes require --apply."""
import argparse
import csv
import fcntl
import json
import os
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys
import time

import httpx

from anki_bridge import AnkiBridge
from judge import Judge
from lexicon import Lexicon
from mining import Gates, alternatives, choose, enlarge, make_card, merge
from reader_source import attach_passages, fetch_logs

HOME = Path.home() / 'Library/Application Support/JP Reader/Reading'
SETTLE_MS = 5 * 60 * 1000
BOOK_RETRY_MS = 6 * 60 * 60 * 1000
BATCH = 60


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS processed (id TEXT PRIMARY KEY, rev INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS retry (id TEXT PRIMARY KEY, rev INTEGER NOT NULL, until_ms INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS imported (term TEXT PRIMARY KEY, note INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY);
    """)


def bootstrap(groups, gates, report, book, home):
    """Import the actual reviewed shortlist, without re-scoring the trial."""
    with report.open(encoding='utf-8-sig', newline='') as stream:
        rows = [r for r in csv.DictReader(stream) if r['Pick']]
    if not rows or len(rows) != len({r['Pick'] for r in rows}):
        raise ValueError('Empty or duplicate review')
    prepared = []
    for r in rows:
        key = r['Word'] + '|' + r['Reading']
        target = r['Pick'] + '|' + r['Pick reading']
        pages = {int(p) for p in r['Page(s)'].split(',')}
        events = [e for e in groups.get(key, []) if e['book'] == book and e['page'] in pages]
        if events and key not in gates.excluded and gates.allowed(target, r['Pick']):
            prepared.append((r, key, target, events))
    attach_passages([e for *_, events in prepared for e in events], home)
    cards = []
    for row, key, target, events in prepared:
        for e in events:
            if e.get('quality') != 'exact':
                continue
            if key != target:
                fix = next((o for o in alternatives(gates.lex, key, e) if o[0] == target), None)
                if not fix:
                    continue
                e = enlarge(e, fix)
            if gates.allowed(target, e['surface']):
                cards.append(make_card(target, row['Study meaning'], e))
                gates.claim(target)
                break
        else:
            raise ValueError('No verified passage for a reviewed pick')
    return cards


def pending(db, groups, now):
    seen = dict(db.execute('SELECT id,rev FROM processed'))
    delayed = dict(db.execute('SELECT id,rev FROM retry WHERE until_ms>?', (now,)))
    todo = {}
    for key, events in sorted(groups.items(), key=lambda pair: pair[1][0]['at']):
        if events[0]['at'] + SETTLE_MS > now:
            continue
        if any(e['rev'] > max(seen.get(e['id'], 0), delayed.get(e['id'], 0)) for e in events):
            todo[key] = events
    return todo


def recent_examples(events, limit=12):
    # Leave room for earlier days even after many repeat taps in one session.
    days, picks = set(), set()
    for i, e in enumerate(events):
        if e['day'] not in days:
            days.add(e['day'])
            picks.add(i)
            if len(picks) == limit:
                break
    for i in range(len(events)):
        if len(picks) >= limit:
            break
        picks.add(i)
    return [events[i] for i in sorted(picks)]


def save(db, events, added, *, initialize=False):
    with db:
        db.executemany('INSERT OR REPLACE INTO processed VALUES(?,?)',
                       ((e['id'], e['rev']) for e in events))
        db.executemany('INSERT OR IGNORE INTO imported VALUES(?,?)', added.items())
        if initialize:
            db.execute("INSERT INTO settings VALUES('initialized')")


def import_cards(db, bridge, cards, done, *, initialize=False):
    # If Anki shuts down mid-write, no source revisions are acknowledged.
    # The next attempt reconciles existing notes instead of adding twice.
    added = bridge.add(cards) if cards else {}
    if set(added) != {card['term'] for card in cards}:
        raise RuntimeError('Anki collection changed during import')
    save(db, done, added, initialize=initialize)
    return len(added)


def process(db, home, lex, bridge, judge, logs, *, apply, seed=None, book=None, baseline=None):
    initialized = db.execute("SELECT 1 FROM settings WHERE name='initialized'").fetchone()
    if bool(initialized) == bool(seed):
        raise RuntimeError('Check Reading initialization state')
    groups, vetoes = merge(logs)
    stats = Counter()
    if seed:
        # A new device can have new lookups while the seed is being prepared.
        # Acknowledge only exact revisions present in the reviewed snapshot.
        old, _ = merge(baseline)
        reviewed = {(e['id'], e['rev']) for events in old.values() for e in events if e['book'] == book}
        todo = {k: [e for e in events if (e['id'], e['rev']) in reviewed]
                for k, events in groups.items()}
        todo = {k: v for k, v in todo.items() if v}
    else:
        now = time.time_ns()//1_000_000
        todo = {k: v for k, v in pending(db, groups, now).items() if k not in vetoes}
        if not todo:
            return stats
    imported = {r[0] for r in db.execute('SELECT term FROM imported')}
    gates = Gates(lex, bridge.snapshot(), vetoes, imported)
    done, cards, retry = [], [], []
    if seed:
        cards = bootstrap(todo, gates, seed, book, home)
        done = [e for events in todo.values() for e in events]
    else:
        batch = {}
        for key, events in todo.items():
            eligible = [e for e in events if gates.allowed(key, e['surface'])]
            if not eligible:
                stats['ineligible'] += 1
                done.extend(events)
            elif len(batch) < BATCH:
                batch[key] = recent_examples(eligible)
        attach_passages([e for events in batch.values() for e in events], home)
        for key, events in batch.items():
            qualities = {e.get('quality') for e in events}
            card = choose(gates, judge, key, events) if 'exact' in qualities else None
            if card:
                cards.append(card)
            elif 'unavailable' in qualities:
                stats['waiting_for_book'] += 1
                retry.extend(todo[key])
                continue
            else:
                stats['held' if 'exact' in qualities else 'no_unique_example'] += 1
            done.extend(todo[key])
    stats['selected'] = len(cards)
    if apply:
        # A sync or a veto may have arrived while we were evaluating a batch.
        if cards:
            latest, excluded = merge(fetch_logs())
            changes = {k for k in todo if [(e['id'], e['rev']) for e in latest.get(k, [])]
                       != [(e['id'], e['rev']) for e in groups.get(k, [])]}
            if changes or excluded != vetoes:
                raise RuntimeError('Lookups changed, retry with fresh evidence')
        stats['added'] = import_cards(db, bridge, cards, done, initialize=bool(seed))
        if retry:
            with db:
                db.execute('DELETE FROM retry WHERE until_ms<=?', (now,))
                db.executemany('INSERT OR REPLACE INTO retry VALUES(?,?,?)',
                               ((e['id'], e['rev'], now + BOOK_RETRY_MS) for e in retry))
    return stats


def run(args):
    home = HOME
    with (home / 'run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        bridge = AnkiBridge()
        if args.apply:
            bridge.check()
        logs = fetch_logs()
        baseline = None
        if args.seed:
            baseline = [json.loads(line) for line in args.baseline.read_text().splitlines()]
        lex = Lexicon(home / 'lexicon.sqlite3')
        with closing(lex.db), closing(sqlite3.connect(home / 'ledger.sqlite3')) as db, \
                httpx.Client(timeout=40, trust_env=False) as client:
            schema(db)
            judge = Judge(db, client)
            result = process(db, home, lex, bridge, judge, logs, apply=args.apply,
                             seed=args.seed, book=args.book, baseline=baseline)
            return {**result, 'cost_usd': round(judge.cost, 8)}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Create and verify Anki notes')
    parser.add_argument('--seed', type=Path, help='One-time reviewed decisions CSV')
    parser.add_argument('--book', help='Book slug for the reviewed decisions')
    parser.add_argument('--baseline', type=Path, help='Private paired exports at review time')
    args = parser.parse_args()
    if len({bool(args.seed), bool(args.book), bool(args.baseline)}) != 1:
        parser.error('Use --seed, --book and --baseline together')
    try:
        status = {'ok': True, **run(args)}
    except BlockingIOError:
        return 0
    except Exception as exc:
        # Never expose SSH output, private examples, credentials or API bodies.
        status = {'ok': False, 'error': type(exc).__name__}
        if type(exc) is RuntimeError and str(exc).startswith(('Anki', 'Jev', 'Lookups', 'Check Reading')):
            status['message'] = str(exc)
    status['at'] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(status))
    if args.apply:
        tmp = HOME / 'status.tmp'
        tmp.write_text(json.dumps(status))
        tmp.replace(HOME / 'status.json')
    return 0 if status['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
