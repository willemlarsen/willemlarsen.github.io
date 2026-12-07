import re
import unittest
from pathlib import Path

from check_page import check_page

NOTE_PAGE = (Path(__file__).parent / "fixtures" / "watersheds.html").read_text(encoding="utf-8")
ART_ALT = re.compile(r' alt="[^"]*"')
NAV_LINE = re.compile(r"  <nav>.*</nav>\n")


def _broken(old, new):
    return NOTE_PAGE.replace(old, new, 1)


NOTE_CASES = (
    ("as generated", NOTE_PAGE, ()),
    ("lang missing", _broken('<html lang="en">', "<html>"), ('html lang is not "en"',)),
    ("lang not en", _broken('<html lang="en">', '<html lang="fr">'), ('html lang is not "en"',)),
    (
        "empty title",
        _broken("<title>Watersheds and Wastelands · Willem Larsen</title>", "<title>  </title>"),
        ("title is empty",),
    ),
    (
        "zero h1",
        _broken("<h1>Watersheds and Wastelands</h1>", "<p>Watersheds and Wastelands</p>"),
        ("expected one h1, found 0",),
    ),
    (
        "two h1",
        _broken("<h1>Watersheds and Wastelands</h1>", "<h1>Watersheds</h1><h1>Wastelands</h1>"),
        ("expected one h1, found 2",),
    ),
    ("art alt empty", ART_ALT.sub(' alt=""', NOTE_PAGE, count=1), ("art image alt is empty or missing",)),
    ("art alt missing", ART_ALT.sub("", NOTE_PAGE, count=1), ("art image alt is empty or missing",)),
    ("no nav", NAV_LINE.sub("", NOTE_PAGE, count=1), ("nav links are missing",)),
)


class CheckPageTest(unittest.TestCase):
    def test_a_note_page_passes_and_each_broken_rule_is_reported_once(self):
        for case, html_text, expected in NOTE_CASES:
            with self.subTest(case):
                problems = check_page(html_text, "note")

                self.assertEqual(problems, expected)


if __name__ == "__main__":
    unittest.main()
