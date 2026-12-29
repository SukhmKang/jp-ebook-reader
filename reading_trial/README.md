# Reading vocabulary trial

This is a log-only trial. It never creates decks or notes, changes reviews, or requests Anki sync. It makes no model calls. No device starts recording until paired.

## Using the reader

On the intended device, open **Library → Anki trial**, enter the single-use pairing code while online, then choose **Start trial**. Use the same installed reader for the whole trial. The code binds one device. The app keeps the device token in a separate IndexedDB database named `reader-trial`. A lost pairing response can be retried on that device.

The panel shows **Would add**, **All words**, sync state, **Pause**, and **Export log**. The offline JSON report contains the reasons and lookup evidence, excluding credentials and the underlying Anki lists. Tap **知ってる** in the dictionary or trial panel to exclude a word, or undo it in the panel.

Seven distinct local dates with a qualifying dictionary match containing kanji count as reading days. Skipped lookups such as brief glances count towards the days too. The entire seventh day is included. Logging stops after that day. Keep the app installed and reopen it online if a sync is pending. Stopping capture preserves the log for review. Device data and private server data remain until removed.

The iPad and computer pair separately. Each has its own seven reading days, frozen Anki profile, exclusions and log. They use the same frequency list. Pairing starts capture only on that installation and cannot recover earlier lookups. Pairing for access to books is separate.

## How the trial works

- Only the final matched term in a popup counts. The reader records the dictionary spelling, reading, selected form, short starred gloss if available, book ID, page, time and behavioral signals. It excludes kana-only matches, unmatched input, PDF content, surrounding passages, typed questions and model responses.
- A hidden popup checkpoints the selection and stops the visible timer. Correcting or withdrawing the same event updates its revision. The server ignores duplicate or older revisions. Pending records retry on reconnect, foreground, opening the reader and periodically while online.
- A single-character card in the Genki kanji deck needs at least one rated answer. A vocabulary example never qualifies its component kanji. Every kanji in both the printed form and dictionary form must pass. Likely names and known words are excluded.
- The frozen Anki baseline treats vocabulary as known for a mature review card with an interval of at least 21 days, two or more Good/Easy responses and a most recent Good/Easy response. Suspended vocabulary is excluded from that baseline. Exact spelling matches can include homographs.
- Under one second is ignored. A visible duration of at least three seconds qualifies, as does at least one second with scrolling, expanding a definition or requesting an explanation. Count distinct days per spelling and reading. Require three deliberate days for ranks 1–2,000, two through 5,000 and one otherwise.
- Ranks come from kanji-containing Sudachi lemmas in the local KanjiFlow Tatoeba examples, restricted to course characters. An unranked term may simply be absent. Inspect common unranked false positives during the audit. See [Tatoeba](https://tatoeba.org/) and the credits in `frequency.py`.

## Audit from the Mac

Work at the repository root. Keep all files private. Use the paired iPad's synced data on the existing VPS, or Export log on the device if the VPS is unavailable. The web API cannot read history. The SSH export includes the original private baseline. Set READER_VPS to the existing SSH target for api.sknitterinstance.com.

```sh
umask 077
audit_dir=$(mktemp -d)
ssh "$READER_VPS" 'python3 -B /opt/reader-trial/server.py export' > "$audit_dir/source.json"
node reading_trial/report.mjs < "$audit_dir/source.json" > "$audit_dir/baseline.json"
python3 -B reading_trial/anki_profile.py > "$audit_dir/current.json"
node reading_trial/report.mjs "$audit_dir/current.json" < "$audit_dir/source.json" > "$audit_dir/rechecked.json"
# When the computer slot is configured, audit it separately.
ssh "$READER_VPS" 'python3 -B /opt/reader-trial/server.py export --device computer' > "$audit_dir/computer.json"
node reading_trial/report.mjs < "$audit_dir/computer.json" > "$audit_dir/computer-baseline.json"
node reading_trial/report.mjs "$audit_dir/current.json" < "$audit_dir/computer.json" > "$audit_dir/computer-rechecked.json"
```

Check pairing, number of reading days and recency before drawing conclusions. The first report reproduces the reader. The second is a counterfactual replay against the latest locally available reviews. Compare accepted candidates, manual exclusions, frequent repeats, near misses, weak signals and kanji unlocked during the week. Ask the reader to judge uncertain examples. Keep card creation disabled pending an explicit request.

## Deployment and checks

Use Python 3.12 on the VPS, a loopback service and an exact Caddy route. Install `server.py` in `/opt/reader-trial/`, the systemd service under `/etc/systemd/system/` and import `reader-trial.caddy` before the API site's fallback. Keep the other reader routes intact. Create `/etc/reader-trial` as root with mode 0700. Put the outputs of `anki_profile.py` and `frequency.py` in `profile.json` and `ranks.json` and an independently generated random 12–16 digit code in `code.txt`, all mode 0600. The service uses systemd credentials and a private state directory. Validate Caddy and systemd before reloading. Never put credentials or generated data in the public frontend or Git. Test using isolated synthetic credentials and state to preserve the user's pairing slot.

```sh
venv/bin/python -B -m unittest discover -s reading_trial -p 'test_*.py'
(cd app && npm test && npm run lint && npm run build)
venv/bin/python -B app/test/offline_smoke.py
venv/bin/python -B app/test/trial_smoke.py
(cd app && npm run build)
```

## Optional computer slot

Pair the iPad first. Back up the original `trial.sqlite3` using SQLite's backup API and leave its files and credentials intact. Install a fresh read-only Anki snapshot as `/etc/reader-trial/computer-profile.json` and a distinct random 16-digit code as `/etc/reader-trial/computer-code.txt`, both root-only (0600). Install `reader-trial-computer.conf` as `/etc/systemd/system/reader-trial.service.d/50-computer.conf`. For enrollment only, add the following temporary drop-in at `/run/systemd/system/reader-trial.service.d/90-enroll.conf`.

```ini
[Service]
LoadCredential=computer-code.txt:/etc/reader-trial/computer-code.txt
```

Run `systemctl daemon-reload` and `systemctl restart reader-trial`. Pair online in the computer's usual reader. Verify **Logging** there and a start time in the computer export. Remove the temporary drop-in and computer code, reload and restart again. Keep the profile drop-in and `trial-computer.sqlite3` for future syncs and pairing retries by that installation. Verify both exports. A third device cannot claim either slot.
