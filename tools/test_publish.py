import unittest
from datetime import date

from publish import Post, parse_post


class ParsePostTest(unittest.TestCase):
    def test_valid_post_becomes_post(self):
        text = (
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


if __name__ == "__main__":
    unittest.main()
