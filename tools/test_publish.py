import unittest
from datetime import date

from publish import Post, PostError, parse_post

VALID_POST = (
    "title: Watersheds\n"
    "date: 2026-11-30\n"
    "slug: watersheds\n"
    "image: watersheds.jpg\n"
    "alt: A river delta seen from above\n"
    "\n"
    "First paragraph,\n"
    "with a second line.\n"
    "\n"
    "Second paragraph.\n"
    "\n"
    "Third paragraph.\n"
)


def _header_line(field):
    return next(
        line for line in VALID_POST.splitlines(keepends=True)
        if line.startswith(f"{field}:")
    )


def _required_field_cases():
    for field in ("title", "date", "image", "alt"):
        line = _header_line(field)
        yield field, "missing", VALID_POST.replace(line, "")
        yield field, "empty", VALID_POST.replace(line, f"{field}:   \n")


def _bad_header_cases():
    title = _header_line("title")
    date_line = _header_line("date")
    yield (
        "unknown key",
        VALID_POST.replace(title, "titel: Watersheds\n"),
        "unknown header key 'titel'",
    )
    yield (
        "duplicate key",
        VALID_POST.replace(date_line, date_line + "date: 2026-12-01\n"),
        "duplicate header key 'date'",
    )
    yield (
        "no colon",
        VALID_POST.replace(title, title + "just some words\n"),
        "malformed header line 'just some words'",
    )
    yield (
        "upper-case key",
        VALID_POST.replace(title, "Title: Watersheds\n"),
        "malformed header line 'Title: Watersheds'",
    )


class ParsePostTest(unittest.TestCase):
    def test_valid_post_becomes_post(self):
        text = VALID_POST

        post = parse_post(text, "watersheds.txt")

        self.assertEqual(
            post,
            Post(
                title="Watersheds",
                date=date(2026, 11, 30),
                slug="watersheds",
                image="watersheds.jpg",
                alt="A river delta seen from above",
                paragraphs=(
                    "First paragraph,\nwith a second line.",
                    "Second paragraph.",
                    "Third paragraph.",
                ),
            ),
        )

    def test_bom_crlf_and_whitespace_are_normalized(self):
        text = (
            "\N{BYTE ORDER MARK}title: Watersheds   and\tWastelands\r\n"
            "date: 2026-11-30\r\n"
            "slug: watersheds\r\n"
            "image: watersheds.jpg\r\n"
            "alt: A river  delta\r\n"
            " \t\r\n"
            "First paragraph,   \r\n"
            "with a second line.\r\n"
            "  \r"
            "Second paragraph.\r\n"
        )

        post = parse_post(text, "watersheds.txt")

        self.assertEqual(
            post,
            Post(
                title="Watersheds and Wastelands",
                date=date(2026, 11, 30),
                slug="watersheds",
                image="watersheds.jpg",
                alt="A river delta",
                paragraphs=(
                    "First paragraph,\nwith a second line.",
                    "Second paragraph.",
                ),
            ),
        )

    def test_missing_or_empty_required_field_is_refused(self):
        for field, problem, text in _required_field_cases():
            with self.subTest(field=field, problem=problem):

                with self.assertRaises(PostError) as raised:
                    parse_post(text, "posts/watersheds.txt")

                self.assertEqual(
                    str(raised.exception),
                    f"posts/watersheds.txt: {problem} {field}",
                )

    def test_unknown_duplicate_or_malformed_header_line_is_refused(self):
        for case, text, problem in _bad_header_cases():
            with self.subTest(case=case):

                with self.assertRaises(PostError) as raised:
                    parse_post(text, "posts/watersheds.txt")

                self.assertEqual(
                    str(raised.exception),
                    f"posts/watersheds.txt: {problem}",
                )


if __name__ == "__main__":
    unittest.main()
