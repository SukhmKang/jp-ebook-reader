# Reading deck

The iPad and computer collect lookups for a standalone Anki deck named **Reading**. They keep their existing paired installations and offline logs. The reader's old seven-day cutoff no longer applies. Only the Mac writes to Anki.

## Using the reader

- Open **Library → Anki · Reading deck**. An installation that already shows **Logging** needs no new code. For a new slot, pair once online. Pairing for access to books is separate.
- Read normally, even offline. A hidden popup checkpoints its selection and stops the visible timer. Corrections and withdrawals replace earlier revisions. Pending records retry on reconnect, foreground, startup and every minute while online. Reopen the same installation online after reading offline.
- **Lookups synced** means the private server received this device's log. Open the panel to inspect recent words, export this device's log or pause new capture on this device. Pause preserves existing and pending records.
- Tap **知ってる** to exclude a word from future cards. A synced exclusion on either device wins. Undo it on the original device to release pending lookups. Manage existing cards in Anki. The importer never edits or deletes them.
- While logged in on the Mac, keep Anki Desktop open with the usual profile. The worker runs at login and every five minutes. It waits for the newest lookup of a word to be at least five minutes old, skips active reviews, and retries when Anki and the network are available. Normal Anki sync brings the deck to other devices.
- Each word gets one recognition card using the existing **Simple Model**, tagged `reader::auto`. The back shows kana, a contextual meaning, a highlighted example, the book and the reader page number.

## Selection rules

1. Use the final dictionary match. Ignore taps under one second, manual edits, names and taps used for やさしく説明. A separate dictionary lookup or explicitly expanding the dictionary definitions still counts. Longer duration earns no extra credit.
2. Require kanji in both the printed selection and the dictionary form. Check every kanji in both against rated answers to single-character cards in **Genki ALL KANJI COMBINED**. Check the current Mac collection, including unstudied and suspended vocabulary, previous imports, known spelling variants and exclusions. A new lookup can qualify after the missing kanji have been studied.
3. Require a unique match on the indicated page of the private OCR. Retry a missing book after six hours. Use [Jiten](https://jiten.moe/frequency-dictionaries) Novel or Manga ranks by spelling and reading. The top 2,000 require three distinct local reading dates. Ranks 2,001–5,000 and unranked words require two. Lower-frequency ranked words need one. Same-day repeats across devices count once.
4. Give Jev at most two short excerpts, dictionary choices and summary evidence. Require the same decision at 0.80 or better in both choice orders and, for multiple meanings, the same [JMdict](https://www.edrdg.org/jmdict/j_jmdict.html) sense at 0.60 or better. These are model scores. A suggested correction must be a dictionary expression covering the actual tap and pass the checks again. The worker can hold uncertain words until another lookup.
5. Recheck for changed lookup evidence before writing. Use AnkiConnect on loopback to add cards only to **Reading**, then check the new note IDs in the collection. A private ledger remembers processed revisions and added words across retries.

The first batch came from the previously reviewed trial shortlist. The automatic rules above apply to subsequent lookups. The two device logs keep the original dictionary spelling, reading, selected form, short starred gloss, book identifier, page, time and interaction flags. They exclude passages, questions and answers. The Mac reads private book JSON from R2 and sends up to 120 characters per excerpt to Jev via OpenRouter. It omits account details, book IDs, page numbers and timestamps from the model request. The worker keeps a separate local $1 monthly budget in UTC. It caches successful votes and reserves the maximum request cost for uncertain failures.

## Mac operations

Run from the repository root. The per-user launch agent calls this checkout's Python environment and Node. Keep the checkout in place. The worker needs the local AnkiConnect add-on, the configured Anki profile, noninteractive SSH to the existing VPS with a verified host key, and the R2 and OpenRouter credentials already used by the OCR tools. The agent does not copy secrets into its property list. Never commit the logs, book cache, credentials, private word index or ledger.

```sh
state="$HOME/Library/Application Support/JP Reader/Reading"
label=com.sknitterinstance.reader-anki
domain="gui/$(id -u)"
cat "$state/status.json"
launchctl print "$domain/$label"
# Trigger the installed job once.
launchctl kickstart "$domain/$label"
# Stop automatic imports until login, then optionally resume immediately.
launchctl bootout "$domain/$label"
launchctl bootstrap "$domain" "$HOME/Library/LaunchAgents/$label.plist"
```

Keep `ledger.sqlite3` when updating the code. If the worker cannot run, `status.json` contains a timestamp and an error category without private inputs. The worker reads both exports in stable iPad, computer order. The public web API cannot retrieve history.

### Initial setup or recovery

The install is one-time. For a new installation, prepare a private directory, a compatible English JMdict JSON file and Jiten Novel and Manga CSVs (media types 4 and 9). The reviewed CSV needs Word, Reading, Pick, Pick reading, Page(s) and Study meaning. Its baseline is a private JSONL file containing the two SSH exports at review time, one per line in iPad, computer order. Only reviewed revisions are acknowledged on initialization. Restore the existing ledger from backup for an already-seeded installation.

```sh
umask 077
state="$HOME/Library/Application Support/JP Reader/Reading"
mkdir -p "$state"
venv/bin/python -B reading_trial/lexicon.py "$state/lexicon.sqlite3" "$dictionary" "$novel_csv" "$manga_csv"
venv/bin/python -B reading_trial/auto_deck.py --seed "$decisions" --book "$book" --baseline "$baseline" --apply
venv/bin/python -B reading_trial/install_mac.py
```

Omit `--apply` to preview selection without writing Anki notes or advancing processed revisions. A preview of new words can still use Jev and update the private vote cache and budget.

## Historical trial replay

The earlier seven-day report uses the old duration, frozen profile and Tatoeba rules. Use it only to reproduce the experiment. To inspect exports over SSH, set READER_VPS to the existing SSH target for api.sknitterinstance.com and keep the results private.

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

## Private log service and checks

Use Python 3.12 on the VPS, a loopback service and an exact Caddy route. Install `server.py` in `/opt/reader-trial/`, the systemd service under `/etc/systemd/system/` and import `reader-trial.caddy` before the API site's fallback. Keep the other reader routes intact. Create `/etc/reader-trial` as root with mode 0700. Put the outputs of `anki_profile.py` and `frequency.py` in `profile.json` and `ranks.json` and an independently generated random 12–16 digit code in `code.txt`, all mode 0600. The service uses systemd credentials and a private state directory. Validate Caddy and systemd before reloading. Never put credentials or generated data in the public frontend or Git. Test using isolated synthetic credentials and state to preserve the user's pairing slot.

```sh
venv/bin/python -B -m unittest discover -s reading_trial -p 'test_*.py'
node --test reading_trial/passages.test.mjs
(cd app && npm test && npm run lint && npm run build)
venv/bin/python -B app/test/offline_smoke.py
venv/bin/python -B app/test/trial_smoke.py
```

## Optional computer slot

Pair the iPad first. Back up the original `trial.sqlite3` using SQLite's backup API and leave its files and credentials intact. Install a fresh read-only Anki snapshot as `/etc/reader-trial/computer-profile.json` and a distinct random 16-digit code as `/etc/reader-trial/computer-code.txt`, both root-only (0600). Install `reader-trial-computer.conf` as `/etc/systemd/system/reader-trial.service.d/50-computer.conf`. For enrollment only, add the following temporary drop-in at `/run/systemd/system/reader-trial.service.d/90-enroll.conf`.

```ini
[Service]
LoadCredential=computer-code.txt:/etc/reader-trial/computer-code.txt
```

Run `systemctl daemon-reload` and `systemctl restart reader-trial`. Pair online in the computer's usual reader. Verify **Logging** there and a start time in the computer export. Remove the temporary drop-in and computer code, reload and restart again. Keep the profile drop-in and `trial-computer.sqlite3` for future syncs and pairing retries by that installation. Verify both exports. A third device cannot claim either slot.
