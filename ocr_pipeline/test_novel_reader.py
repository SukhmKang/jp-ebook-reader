"""Offline reader gate. No network, installed app assets or real books required."""

import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from novel_reader import APP, verify_reader


LOOKUP = {"boxes": 23, "japaneseBoxes": 20, "rubyBoxes": 1, "noMatch": 3,
          "misdirectedCenters": 1, "misdirectedJapaneseCenters": 0,
          "misdirectedRubyCenters": 0, "misdirectedPages": [{"page": 7, "boxes": 1, "ruby": 0}]}
RANKED = {"decisions": 17, "expected": 17, "rejected": 0, "starred": 13, "abstained": 4}
BOOK = Path("path to a local book.json")


def output(stats):
    return subprocess.CompletedProcess([], 0, stdout=json.dumps(stats), stderr="")


class ReaderTests(unittest.TestCase):
    @patch("novel_reader.subprocess.run", return_value=output(LOOKUP))
    def test_report_names_and_duplicate_page_numbers_without_stopping(self, run):
        self.assertEqual(verify_reader(BOOK), LOOKUP)
        self.assertEqual(run.call_args.args[0],
                         ["node", "scripts/audit_lookup.js", str(BOOK.resolve()), "--json"])
        self.assertEqual(run.call_args.kwargs["cwd"], APP)

    @patch("novel_reader.subprocess.run")
    def test_misdirected_text_or_ruby_fails_before_scoring(self, run):
        for key in ("misdirectedJapaneseCenters", "misdirectedRubyCenters"):
            run.return_value = output({**LOOKUP, key: 1})
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "pages 7"):
                verify_reader(BOOK)
        run.return_value = output(dict(LOOKUP, boxes=0))
        with self.assertRaisesRegex(RuntimeError, "no text targets"):
            verify_reader(BOOK)

    @patch("novel_reader.subprocess.run", return_value=output(RANKED))
    def test_replay_after_scoring_checks_all_decisions_including_abstentions(self, run):
        self.assertEqual(verify_reader(BOOK, ranked=True), RANKED)
        self.assertEqual(run.call_args.args[0][1], "scripts/audit_senses.js")
        for invalid in (dict(RANKED, rejected=1), dict(RANKED, expected=18), {}, {"rejected": False}):
            run.return_value = output(invalid)
            with self.subTest(result=invalid), self.assertRaises(RuntimeError):
                verify_reader(BOOK, ranked=True)

    @patch("novel_reader.subprocess.run")
    def test_fail_closed_on_tool_errors(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, "", "Unmatched decision on page 5 at 3")
        with self.assertRaisesRegex(RuntimeError, "page 5"):
            verify_reader(BOOK, ranked=True)
        run.return_value = subprocess.CompletedProcess([], 0, "not JSON", "")
        with self.assertRaisesRegex(RuntimeError, "JSON"):
            verify_reader(BOOK)
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("node", 900)):
            run.side_effect = error
            with self.assertRaisesRegex(RuntimeError, "audit_lookup"):
                verify_reader(BOOK)
