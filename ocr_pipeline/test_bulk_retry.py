import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bulk_ocr_upload as bulk
import retry_nulls as retry


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sys.stdout", new=io.StringIO()))
        self.enterContext(patch("sys.stderr", new=io.StringIO()))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pdfs = Path(tmp.name)
        for name in ("a", "b"):
            (self.pdfs / f"{name}.pdf").touch()

    def test_bulk_continues_after_failure_but_returns_nonzero(self):
        with patch.object(bulk, "PDFS_DIR", self.pdfs), \
                patch.object(sys, "argv", ["bulk", "--local-only", "--repair-existing"]), \
                patch.object(bulk, "run_pipeline", side_effect=[ValueError("bad"), None]) as run, \
                self.assertRaises(SystemExit) as stopped:
            bulk.main()
        self.assertEqual(stopped.exception.code, 1)
        self.assertEqual(run.call_count, 2)
        self.assertTrue(run.call_args.kwargs["local_only"])
        self.assertTrue(run.call_args.kwargs["repair_existing"])

    def test_auth_error_stops_immediately(self):
        with patch.object(bulk, "PDFS_DIR", self.pdfs), \
                patch.object(sys, "argv", ["bulk"]), \
                patch.object(bulk, "run_pipeline", side_effect=bulk.VisionConfigurationError("bad key")) as run, \
                self.assertRaises(SystemExit) as stopped:
            bulk.main()
        self.assertEqual(stopped.exception.code, 1)
        run.assert_called_once()

    def test_retry_skips_backups_dictionaries_and_complete_pages(self):
        client = Mock()
        keys = ["backups/a.json", "jmdict-v4.json", "a.json", "b.json"]
        client.get_paginator.return_value.paginate.return_value = [
            {"Contents": [{"Key": key} for key in keys]}
        ]
        client.get_object.side_effect = [
            {"Body": io.BytesIO(json.dumps(dict(filename=name, page_count=1, pages=[page])).encode())}
            for name, page in [("a", {"blocks": []}), ("b", None)]
        ]
        with patch.object(retry, "make_r2_client", return_value=client), \
                patch.object(retry, "get_env", return_value="bucket"), \
                patch.object(sys, "argv", ["retry", "--pdf-dir", str(self.pdfs), "--local-only"]), \
                patch.object(retry, "run_pipeline") as run:
            retry.main()
        self.assertEqual(client.get_object.call_count, 2)
        client.put_object.assert_not_called()
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["pdf_path"], self.pdfs / "b.pdf")
        self.assertTrue(run.call_args.kwargs["repair_existing"])
        self.assertTrue(run.call_args.kwargs["local_only"])
