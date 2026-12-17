import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import manga_recognizer as recognizer


def crop(ink):
    image = Image.new("L", (20, 80), 255)
    image.paste(ink, (4, 10, 16, 70))
    return image


class RecognizerTests(unittest.TestCase):
    def test_decode_batched_checkpoint_start_and_padding(self):
        vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "<unused0>", "死", "ぬ"]
        self.assertEqual(recognizer._decode([2, 2, 6, 7, 3, 3, 3], vocab), "死ぬ")
        self.assertEqual(recognizer._decode([2, 6, 3, 0], vocab), "死")
        for ids in ([], [6, 3], [2, 6, 7], [2, 6, 1, 7, 3], [2, 5, 3], [2, 9, 3]):
            self.assertEqual(recognizer._decode(ids, vocab), "", ids)

    def test_empty_and_blank_skip_optional_dependencies(self):
        with patch.object(recognizer, "_load", side_effect=AssertionError):
            self.assertEqual(recognizer.recognize([]), [])
            blank = Image.new("RGB", (100, 20), "white")
            hidden = crop(40).convert("RGBA")
            hidden.putalpha(0)
            self.assertEqual(recognizer.recognize([blank, hidden]), ["", ""])

    def test_bounded_batches_keep_blank_positions_and_source_untouched(self):
        def infer(crops):
            for image in crops:
                self.assertEqual((image.mode, image.size), ("L", (224, 224)))
            return [str(image.getpixel((112, 112))) for image in crops]

        images = [crop(x) for x in (5, 15, 25, 255, 45)]
        with patch.object(recognizer, "BATCH_SIZE", 2), patch.object(
                recognizer, "_infer", side_effect=infer) as model:
            self.assertEqual(recognizer.recognize(images), ["5", "15", "25", "", "45"])
            self.assertEqual(model.call_count, 3)
        self.assertTrue(all(im.size == (20, 80) for im in images))

    def invoke(self, paths):
        stdin = io.StringIO(json.dumps(paths))
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.stdin", stdin), patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            code = recognizer.main()
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_json_array_and_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "一 行.png"
            crop(90).save(path)
            with patch.object(recognizer, "_infer", return_value=["ウワサ", "ウワサ"]):
                code, stdout, stderr = self.invoke([str(path), str(path)])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout), ["ウワサ", "ウワサ"])

    def test_bad_requests_do_not_output_partial_results(self):
        for paths in (None, "not a list", [""], [1], ["missing-manga-crop.png"]):
            code, stdout, stderr = self.invoke(paths)
            self.assertNotEqual(code, 0)
            self.assertEqual(stdout, "")
            self.assertIn("Manga recognition failed", stderr)


if __name__ == "__main__":
    unittest.main()
