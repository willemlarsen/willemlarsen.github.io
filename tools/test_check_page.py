import contextlib
import io
import re
import tempfile
import unittest
from pathlib import Path

from check_page import check_page, main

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

    def test_an_index_thumbnail_without_alt_fails_and_a_note_with_an_empty_nav_before_its_links_reports_nav_missing(self):
        for case, html_text, page_kind, expected in SURVIVOR_CASES:
            with self.subTest(case):
                problems = check_page(html_text, page_kind)

                self.assertEqual(problems, expected)


INDEX_PAGE = (Path(__file__).parent.parent / "notes" / "index.html").read_text(encoding="utf-8")
FIRST_THUMBNAIL = '<img src="img/bottom-up-governance.jpg" alt=""'
SURVIVOR_CASES = (
    (
        "index thumbnail alt removed",
        INDEX_PAGE.replace(FIRST_THUMBNAIL, '<img src="img/bottom-up-governance.jpg"', 1),
        "index",
        ("img without alt: img/bottom-up-governance.jpg",),
    ),
    ("index thumbnails with empty alt", INDEX_PAGE, "index", ()),
    (
        "note nav empty with links after it",
        NAV_LINE.sub('  <nav></nav>\n  <p><a href="../">Willem Larsen</a></p>\n', NOTE_PAGE, count=1),
        "note",
        ("nav links are missing",),
    ),
)
WROTE_BOTH = "wrote notes/watersheds.html\nwrote notes/index.html\n"
ART_ALT_LINE = "notes/watersheds.html: art image alt is empty or missing"
EXTRA_IMG_LINE = "notes/watersheds.html: img without alt: img/extra.jpg"
CLI_CASES = (
    ("index and note as generated", INDEX_PAGE, NOTE_PAGE, WROTE_BOTH, (0, "")),
    ("note art alt emptied", INDEX_PAGE, ART_ALT.sub(' alt=""', NOTE_PAGE, count=1), WROTE_BOTH, (1, ART_ALT_LINE + "\n")),
    (
        "thumbnail with a non-empty alt",
        INDEX_PAGE.replace('alt=""', 'alt="A watershed"', 1),
        NOTE_PAGE,
        WROTE_BOTH,
        (0, ""),
    ),
    (
        "extra img without alt after the art",
        INDEX_PAGE,
        _broken('height="933">', 'height="933"><img src="img/extra.jpg">'),
        WROTE_BOTH,
        (1, EXTRA_IMG_LINE + "\n"),
    ),
    ("no changes", INDEX_PAGE, "<p>never read</p>", "no changes\n", (0, "")),
)


def _run_cli(root, index_text, note_text, wrote_text):
    (root / "notes").mkdir()
    (root / "notes" / "index.html").write_text(index_text, encoding="utf-8")
    (root / "notes" / "watersheds.html").write_text(note_text, encoding="utf-8")
    (root / "wrote.txt").write_text(wrote_text, encoding="utf-8")
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        exit_code = main(["--blog", str(root), "--wrote", str(root / "wrote.txt")])
    return exit_code, stderr.getvalue()


class CheckPageCliTest(unittest.TestCase):
    def test_the_cli_checks_each_written_page_by_kind_and_exits_1_on_any_problem(self):
        for case, index_text, note_text, wrote_text, expected in CLI_CASES:
            with self.subTest(case), tempfile.TemporaryDirectory() as temp:
                outcome = _run_cli(Path(temp), index_text, note_text, wrote_text)

                self.assertEqual(outcome, expected)
        with self.subTest("unknown page kind"), self.assertRaises(ValueError):
            check_page(NOTE_PAGE, "post")


if __name__ == "__main__":
    unittest.main()
