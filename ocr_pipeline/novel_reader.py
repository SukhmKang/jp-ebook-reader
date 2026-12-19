"""Replay OCR through the shipped offline dictionary and tap logic locally."""

import json
import subprocess
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / "app"


def verify_reader(path: Path, *, ranked: bool = False) -> dict:
    """Return audit statistics, raising on broken tap or saved decision routing."""
    script = "audit_senses.js" if ranked else "audit_lookup.js"
    try:
        run = subprocess.run(["node", f"scripts/{script}", str(path.resolve()), "--json"],
                             cwd=APP, capture_output=True, text=True, timeout=900)
    except OSError as exc:
        raise RuntimeError(f"Cannot run {script}. Install Node.js and the app dependencies.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Offline reader audit {script} timed out after 15 minutes.") from exc
    if run.returncode:
        # Keep the useful diagnostic without echoing a possible book-sized JSON line.
        lines = run.stderr.splitlines()
        detail = next((s for s in lines if "Error:" in s or "Unmatched decision" in s), "")
        raise RuntimeError(f"Offline reader audit {script} failed ({run.returncode}). "
                           f"{detail[:300] or 'Check the app dependencies and local dictionary.'}")
    try:
        stats = json.loads(run.stdout)
    except ValueError as exc:
        raise RuntimeError(f"Offline reader audit {script} did not return JSON.") from exc
    fields = (("decisions", "expected", "rejected") if ranked else
              ("boxes", "japaneseBoxes", "noMatch", "rubyBoxes", "misdirectedCenters",
               "misdirectedJapaneseCenters", "misdirectedRubyCenters"))
    if not isinstance(stats, dict) or any(type(stats.get(k)) is not int or stats[k] < 0 for k in fields):
        raise RuntimeError(f"Incomplete offline reader audit from {script}.")
    if ranked:
        if stats["rejected"] or stats["decisions"] != stats["expected"]:
            raise RuntimeError("The offline reader rejected or lost Jev decisions.")
    else:
        if not stats["boxes"]:
            raise RuntimeError("The offline reader found no text targets in the book.")
        # An overlapping copy of a printed page number is worth reporting but
        # should not prevent a book from scoring. Names may lack JMdict entries.
        if stats["misdirectedJapaneseCenters"] or stats["misdirectedRubyCenters"]:
            pages = [str(row["page"]) for row in stats.get("misdirectedPages", [])]
            raise RuntimeError("Offline reader taps hit the wrong Japanese text or ruby. "
                               f"Check pages {', '.join(pages[:12]) or 'in the lookup report'}.")
    return stats
