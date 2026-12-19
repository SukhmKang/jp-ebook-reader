import copy
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from book_store import validate_page
from novel_numbers import repair_numbers, repair_stops


def fixture(*tokens):
    words = [dict(text=t, bounding_box=dict(x=40, y=64 * i, w=64, h=64))
             for i, t in enumerate(tokens)]
    text = "".join(tokens)
    para = dict(text=text, words=words)
    image = Image.new("L", (144, 64 * len(words)), 255)
    page = dict(width=image.width, height=image.height,
                full_text=text, blocks=[dict(text=text, paragraphs=[para])])
    return page, para, image


def print_digits(image, slot, value):
    # Keep two distinct ink components even with a proportionally spaced font.
    try:
        font = ImageFont.load_default(size=64)
    except (TypeError, ImportError):
        raise unittest.SkipTest("Requires Pillow's scalable default font")
    for i, digit in enumerate(value):
        tile = Image.new("L", (100, 100), 0)
        ImageDraw.Draw(tile).text((8, 2), digit, font=font, fill=255)
        tile = tile.crop(tile.getbbox())
        tile = tile.resize((min(tile.width, 26), tile.height))
        x = 72 + (32 * i - 16 if len(value) == 2 else 0)
        left, top = x - tile.width // 2, 64 * slot + 32 - tile.height // 2
        image.paste(0, (left, top, left + tile.width, top + tile.height), tile)


class NumberAuditTests(unittest.TestCase):
    def test_side_by_side_pairs_calendar_and_ruby_offsets(self):
        page, para, image = fixture("𠮷", "1", "月", "2", "日", "晴")
        ruby = dict(start=6, end=7, base="晴", text="はれ", confidence=.95,
                    bounding_box=dict(x=110, y=320, w=18, h=40))
        para["ruby"] = [ruby]
        print_digits(image, 1, "12")
        print_digits(image, 3, "21")
        boxes = [w["bounding_box"].copy() for w in para["words"]]
        events = repair_numbers(page, image)
        self.assertEqual([(e["action"], e["after"]) for e in events], [("fixed", "12"), ("fixed", "21")])
        self.assertEqual(page["full_text"], "𠮷12月21日晴")
        self.assertEqual((ruby["start"], ruby["end"]), (8, 9))
        self.assertEqual([w["bounding_box"] for w in para["words"]], boxes)
        validate_page(page, 0)
        self.assertEqual(repair_numbers(page, image), [])

    def test_wrong_pair_and_truncated_single_digit(self):
        page, para, image = fixture("24", "歳", "4", "度")
        print_digits(image, 0, "21")
        print_digits(image, 2, "40")
        repair_numbers(page, image)
        self.assertEqual(para["text"], "21歳40度")
        validate_page(page, 0)

    def test_no_evidence_no_change(self):
        for value in ("", "2", "21"):
            page, _, image = fixture("21", "日")
            print_digits(image, 0, value)
            original = copy.deepcopy(page)
            self.assertEqual(repair_numbers(page, image), [])
            self.assertEqual(page, original)

    def test_horizontal_and_manga_skipped(self):
        for manga in (False, True):
            page, para, image = fixture("1", "月")
            if manga:
                page["blocks"][0]["manga"] = True
            else:
                para["words"][1]["bounding_box"].update(x=104, y=0, w=40)
            print_digits(image, 0, "12")
            self.assertEqual(repair_numbers(page, image), [])
            self.assertEqual(para["text"], "1月")

    def test_ambiguity_only_reports_and_ruby_base_is_never_rewritten(self):
        page, para, image = fixture("1", "日")
        print_digits(image, 0, "12")
        with patch("novel_numbers._read_digit", return_value=("2", 22, 1)):
            self.assertEqual(repair_numbers(page, image)[0]["action"], "review")
        para["ruby"] = [dict(start=0, end=2, base="1日", text="ついたち", confidence=.95,
                             bounding_box=dict(x=110, y=0, w=18, h=40))]
        self.assertEqual(repair_numbers(page, image)[0]["action"], "review")
        self.assertEqual(page["full_text"], "1日")
        validate_page(page, 0)

    def test_impossible_date_does_not_override_the_text(self):
        page, _, image = fixture("2", "月", "3", "日")
        print_digits(image, 2, "31")
        events = repair_numbers(page, image)
        self.assertEqual([e["kind"] for e in events], ["vertical_number", "calendar"])
        self.assertTrue(all(e["action"] == "review" for e in events))
        self.assertEqual(page["full_text"], "2月3日")

    def test_calendar_flags_explicit_year_conflicts_only(self):
        for text in ("2024年2月29日（木）", "2月29日(日)"):
            page, _, image = fixture(text)
            self.assertEqual(repair_numbers(page, image), [])
        for text in ("2024年2月29日(火)", "2023年2月29日", "2月31日"):
            page, _, image = fixture(text)
            self.assertEqual(repair_numbers(page, image)[0]["kind"], "calendar")
            self.assertEqual(page["full_text"], text)

    def test_isolated_zero_needs_ring_and_unique_quote_anchor(self):
        for case in ("ring", "solid", "ambiguous", "no_quote"):
            page, para, image = fixture("声", "」", "次")
            image = Image.new("L", (144, 256), 255)
            page["height"] = image.height
            para["words"][1]["bounding_box"]["h"] = 26
            para["words"][2]["bounding_box"]["y"] = 192
            para["ruby"] = [dict(start=2, end=3, base="次", text="つぎ", confidence=.95,
                                 bounding_box=dict(x=110, y=192, w=18, h=40))]
            if case == "ambiguous":
                page["blocks"].append(copy.deepcopy(page["blocks"][0]))
            if case == "no_quote":
                para["words"][1]["text"] = "の"
                para["text"] = page["blocks"][0]["text"] = "声の次"
            ImageDraw.Draw(image).ellipse((84, 128, 103, 147), outline=0, width=3,
                                          fill=0 if case == "solid" else None)
            zero = dict(text="0", bounding_box=dict(x=84, y=128, w=20, h=20))
            page["blocks"].insert(0, dict(text="0", paragraphs=[dict(text="0", words=[zero])]))
            page["full_text"] = "".join(b["text"] for b in page["blocks"])
            original = copy.deepcopy(page)
            events = repair_stops(page, image)
            if case == "ring":
                self.assertEqual(page["full_text"], "声」。次")
                self.assertEqual(events[0]["action"], "fixed")
                self.assertEqual(para["ruby"][0]["start"], 3)
            else:
                self.assertEqual(events, [])
                self.assertEqual(page, original)
            validate_page(page, 0)
            self.assertEqual(repair_stops(page, image), [])


if __name__ == "__main__":
    unittest.main()
