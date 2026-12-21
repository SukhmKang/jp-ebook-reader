"""Hand-drawn stand-ins for repeated vertical print. No OCR service or font needed."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from novel_audit import _apply, finish
from novel_examples import suggest_example
from novel_scan import _missing, inspect, recover_gaps


def scan(absorbed=False):
    image = Image.new("L", (320, 500), 255)
    pen = ImageDraw.Draw(image)
    blocks = []

    def column(x, items):
        words = [dict(text=c, bounding_box=dict(x=x, y=y, w=40, h=h)) for c, y, h in items]
        text = "".join(w["text"] for w in words)
        blocks.append(dict(text=text, paragraphs=[dict(words=words, text=text)]))

    def body(x, y):
        pen.line([(x+27, y), (x+11, y+17), (x+27, y+34)], fill=0, width=3)

    def mark(x, y):
        if absorbed:
            pen.line((x+28, y, x+35, y+10), fill=0, width=3)
        else:
            pen.ellipse((x+25, y, x+37, y+12), outline=0, width=2)

    if absorbed:
        column(200, [("今", 10, 55), ("日", 137, 39)])
        mark(200, 52)
        body(200, 90)
        tokens = [("今", 92, [200, 10, 40, 55]), ("、", 90, [207, 88, 26, 26]),
                  ("く", 95, [209, 138, 20, 18])]
    else:
        column(200, [("書", 10, 40), ("日", 137, 39)])
        body(200, 52)
        mark(200, 94)
        tokens = [("書く", 92, [205, 15, 27, 71]), ("。", 91, [225, 94, 13, 13])]
    pen.rectangle((203, 11, 235, 44), fill=0)
    for x in (40, 110):
        column(x, [("く", 50, 40), ("、" if absorbed else "。", 92, 17)])
        body(x, 52)
        mark(x, 94)
    return dict(width=320, height=500, blocks=blocks), image, tokens


class LocalGapTests(unittest.TestCase):
    def test_running_title_is_never_the_anchor_for_missing_body_text(self):
        page, image, _ = scan()
        para = page["blocks"][0]["paragraphs"][0]
        title = para["words"].pop(0)
        title["bounding_box"].update(y=1, h=15)
        page["blocks"].append(dict(paragraphs=[dict(text="書", words=[title])]))
        para["words"][0]["bounding_box"]["y"] = 98
        para["words"].append(dict(text="の", bounding_box=dict(x=200, y=142, w=40, h=38)))
        image.paste(255, (200, 10, 240, 125))
        ImageDraw.Draw(image).rectangle((203, 30, 236, 63), fill=0)
        event, = _missing(page, image)
        self.assertEqual(event["target"], [0, 0, 0])

    def test_visual_repair_splits_a_short_stop_from_the_word(self):
        page, image, _ = scan()
        gap, = _missing(page, image)
        _apply(page, [dict(gap, after="く。")], image)
        words = page["blocks"][0]["paragraphs"][0]["words"]
        self.assertEqual([w["text"] for w in words], ["書", "く", "。", "日"])
        self.assertEqual(words[2]["bounding_box"]["y"], 94)

    def test_other_pages_must_have_two_independent_print_matches(self):
        page, image, _ = scan()
        image.paste(255, (200, 10, 240, 125))
        pen = ImageDraw.Draw(image)
        pen.rectangle((203, 57, 236, 88), outline=0, width=4)
        gap, = _missing(page, image)
        # The second engine sees a whole word, the first has only 書.
        for text, score in [("詩店", 96), ("書店", 30)]:
            suggest_example(page, gap, [(text, score, [200, 10, 40, 88])])
            self.assertNotIn("candidate", gap)
        suggest_example(page, gap, [("書店", 96, [200, 10, 40, 88])])
        self.assertEqual(gap["candidate"], "店")
        page["full_text"] = "書日く。く。"
        ref = dict(text="店", bounding_box=gap["bounding_box"])
        example = dict(full_text="店店", blocks=[dict(paragraphs=[dict(words=[ref, ref])])])
        rows = [dict(page=1, novel=dict(events=[gap]))]
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for i in range(2):
                image.save(directory / f"page_{i:04d}.jpg")
            # Duplicated references on one page and a different shape on
            # the other must not satisfy the two-page requirement.
            pen.rectangle((203, 57, 236, 88), fill=0)
            image.save(directory / "page_0002.jpg")
            self.assertEqual(finish([page, example, example], rows, directory, None), {"review": 1})
            self.assertNotIn("proof", gap)
            pen.rectangle((207, 61, 232, 84), fill=255)
            image.save(directory / "page_0002.jpg")
            self.assertEqual(finish([page, example, example], rows, directory, None), {"fixed": 1})
        self.assertEqual(gap["proof"], "book_print_and_second_ocr")
        self.assertEqual(page["blocks"][0]["paragraphs"][0]["text"], "書店日")

    def test_final_kana_and_stop_have_separate_tap_boxes(self):
        page, image, tokens = scan()
        with patch("novel_scan.second_read", return_value=tokens):
            _, events = inspect(page, image, None, {})
        _apply(page, [e for e in events if "proof" in e])
        para = page["blocks"][0]["paragraphs"][0]
        self.assertEqual(para["text"], "書く。日")
        self.assertLess(para["words"][1]["bounding_box"]["y"], 55)  # reclaim masked padding
        self.assertEqual(para["words"][2]["bounding_box"]["y"], 94)
        self.assertEqual(list(_missing(page, image)), [])

    def test_shifted_tokens_require_a_matching_absorbed_comma(self):
        page, image, tokens = scan(absorbed=True)
        gaps = list(_missing(page, image))
        self.assertEqual(recover_gaps(page, image, gaps, tokens[-1:]), gaps)
        _apply(page, recover_gaps(page, image, gaps, tokens))
        para = page["blocks"][0]["paragraphs"][0]
        self.assertEqual(para["text"], "今、く日")
        first, comma = [w["bounding_box"] for w in para["words"][:2]]
        self.assertEqual(first["y"]+first["h"], comma["y"])
        self.assertEqual(list(_missing(page, image)), [])

    def test_neither_ocr_nor_shape_alone_can_fill_a_gap(self):
        page, image, tokens = scan()
        gaps = list(_missing(page, image))
        self.assertEqual(len(gaps), 1)
        for proposed in ([], tokens[:1], [("描く", *tokens[0][1:]), tokens[1]],
                         [("書く", 95, [40, 15, 27, 71]), tokens[1]]):
            self.assertEqual(recover_gaps(page, image, gaps, proposed), gaps)
        page["blocks"].pop()
        self.assertEqual(recover_gaps(page, image, gaps, tokens), gaps)

    def test_incomplete_ring_needs_a_hollow_center_in_the_original(self):
        page, image, _ = scan()
        image.paste(255, (200, 10, 240, 125))
        page["blocks"][0]["paragraphs"][0]["words"][0]["bounding_box"]["h"] = 49
        pen = ImageDraw.Draw(image)
        pen.ellipse((225, 57, 237, 69), outline=0, width=2)
        stop, = _missing(page, image)
        self.assertEqual((stop["kind"], stop["trim_previous_to"]), ("missing_stop", 57))
        pen.ellipse((225, 57, 237, 69), fill=0)
        self.assertEqual(list(_missing(page, image)), [])

    def test_existing_one_pixel_stop_moves_without_duplicating_punctuation(self):
        page, image, _ = scan()
        image.paste(255, (200, 10, 240, 125))
        ImageDraw.Draw(image).ellipse((225, 60, 237, 72), outline=0, width=2)
        para = page["blocks"][0]["paragraphs"][0]
        para["words"].insert(1, dict(text="。", bounding_box=dict(x=200, y=89, w=40, h=1)))
        para["text"] = "書。日"
        event, = _missing(page, image)
        self.assertEqual(event["kind"], "clipped_stop")
        _apply(page, [event])
        self.assertEqual(para["text"], "書。日")
        self.assertEqual(para["words"][1]["bounding_box"]["y"], 60)
        self.assertEqual(list(_missing(page, image)), [])

    def test_wider_neighbor_with_emphasis_marks_still_flags_body_size_gap(self):
        page, image, _ = scan()
        image.paste(255, (200, 10, 240, 125))
        ImageDraw.Draw(image).rectangle((203, 57, 236, 88), fill=0)
        neighbor = page["blocks"][0]["paragraphs"][0]["words"][1]["bounding_box"]
        neighbor.update(y=98, w=59)
        gap, = _missing(page, image)
        self.assertEqual((gap["kind"], gap["target"]), ("missing_text", [0, 0, 1]))
        neighbor["x"] += 12
        self.assertEqual(list(_missing(page, image)), [])
