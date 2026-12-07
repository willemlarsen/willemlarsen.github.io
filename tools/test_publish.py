import errno
import io
import os
import shutil
import stat
import struct
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest import mock

from publish import Post, PostError, image_size, main, parse_post, render_note, upsert_index

VALID_POST = (
    "title: Watersheds\n"
    "date: 2026-11-30\n"
    "slug: watersheds\n"
    "image: watersheds.jpg\n"
    "alt: Map: a river delta seen from above\n"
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


def _bad_date_body_or_encoding_cases():
    date_line = _header_line("date")
    header, _ = VALID_POST.split("\n\n", 1)
    yield (
        "date not YYYY-MM-DD",
        VALID_POST.replace(date_line, "date: 20261130\n").encode(),
        "invalid date '20261130'",
    )
    yield (
        "impossible date",
        VALID_POST.replace(date_line, "date: 2026-02-30\n").encode(),
        "invalid date '2026-02-30'",
    )
    yield "blank body", f"{header}\n\n  \n\t\n".encode(), "empty body"
    yield "no blank line after header", f"{header}\n".encode(), "empty body"
    yield (
        "invalid UTF-8",
        VALID_POST.encode().replace(b"Second", b"Sec\xffond"),
        "not valid UTF-8",
    )


def _titled_without_slug(title):
    return VALID_POST.replace(_header_line("slug"), "").replace(
        _header_line("title"), f"title: {title}\n"
    )


def _with_slug(slug):
    return VALID_POST.replace(_header_line("slug"), f"slug: {slug}\n")


def _slug_cases():
    yield "default from title", _titled_without_slug("Watersheds"), "watersheds"
    yield (
        "apostrophe, accent and punctuation runs",
        _titled_without_slug("¿Don't Panic -- Café   Notes!?"),
        "don-t-panic-caf-notes",
    )
    yield (
        "long title cut at a hyphen",
        _titled_without_slug(
            "A long walk through the watershed of the river that feeds the wide delta"
        ),
        "a-long-walk-through-the-watershed-of-the-river-that-feeds",
    )
    yield "long word cut at 60", _titled_without_slug("w" * 70), "w" * 60
    yield "explicit valid slug", _with_slug("rivers-2026"), "rivers-2026"
    yield "upper case", _with_slug("Watersheds"), "invalid slug 'Watersheds'"
    yield "path", _with_slug("../watersheds"), "invalid slug '../watersheds'"
    yield "leading hyphen", _with_slug("-watersheds"), "invalid slug '-watersheds'"
    yield "too long", _with_slug("w" * 62), f"invalid slug '{'w' * 62}'"
    yield "empty explicit", _with_slug(""), "invalid slug ''"
    yield (
        "punctuation-only title",
        _titled_without_slug("?!"),
        "empty slug from title '?!'",
    )
    yield (
        "non-ASCII title",
        _titled_without_slug("流域"),
        "empty slug from title '流域'",
    )


def _slug_outcome(data):
    try:
        return parse_post(data, "posts/watersheds.txt").slug
    except PostError as error:
        return str(error).removeprefix("posts/watersheds.txt: ")


def _with_image(image):
    return VALID_POST.replace(_header_line("image"), f"image: {image}\n")


def _image_cases():
    for valid in ("watersheds.jpg", "River_Delta-2.JPEG", "map.v2.png"):
        yield valid, valid
    for invalid in (
        "img/watersheds.jpg",
        "img\\watersheds.jpg",
        "../watersheds.jpg",
        "..jpg",
        "/etc/passwd.jpg",
        "watersheds.gif",
        "watersheds.jpg.txt",
        "watersheds",
        ".jpg",
        "-watersheds.png",
    ):
        yield invalid, (
            f"invalid image '{invalid}': the image must be a file in notes/img"
        )


def _image_outcome(data):
    try:
        return parse_post(data, "posts/watersheds.txt").image
    except PostError as error:
        return str(error).removeprefix("posts/watersheds.txt: ")


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MALFORMED = "truncated or malformed image header"
MISMATCHED = "extension does not match the image format"
REAL_JPEG = Path(__file__).parent.parent / "notes" / "img" / "mob-programming-rpg.jpg"


def _png(width, height):
    ihdr = struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00"
    return PNG_SIGNATURE + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00" * 4


def _jpeg_segment(marker, payload):
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def _jpeg(width, height, sof_marker=0xC0):
    sof = b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    return (
        b"\xff\xd8"
        + _jpeg_segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
        + b"\xff\xff"
        + _jpeg_segment(0xC4, b"\x00" * 6)
        + _jpeg_segment(sof_marker, sof)
        + b"\xff\xd9"
    )


def _image_files():
    yield "png", "map.png", _png(3, 2), (3, 2)
    yield "baseline jpeg", "map.jpg", _jpeg(5, 4), (5, 4)
    yield "progressive jpeg", "map.JPEG", _jpeg(7, 6, sof_marker=0xC2), (7, 6)
    yield "truncated png", "short.png", _png(3, 2)[:20], MALFORMED
    yield "truncated jpeg", "short.jpg", _jpeg(5, 4)[:30], MALFORMED
    yield "zero-width png", "flat.png", _png(0, 2), MALFORMED
    yield "not an image", "text.png", b"plain text, no image", MALFORMED
    yield "png named jpg", "map2.jpg", _png(3, 2), MISMATCHED
    yield "jpeg named png", "map2.png", _jpeg(5, 4), MISMATCHED


def _image_size_cases(folder):
    for case, file_name, data, expected in _image_files():
        path = folder / file_name
        path.write_bytes(data)
        yield case, path, expected
    yield "unreadable", folder / "missing.jpg", "unreadable image"
    yield "real jpeg", REAL_JPEG, (1400, 933)


def _image_size_outcome(path):
    try:
        return image_size(path)
    except PostError as error:
        return str(error).removeprefix(f"{path}: ")


class ImageSizeTest(unittest.TestCase):
    def test_jpeg_and_png_sizes_are_read_and_bad_files_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for case, path, expected in _image_size_cases(Path(folder)):
                with self.subTest(case=case):

                    outcome = _image_size_outcome(path)

                    self.assertEqual(outcome, expected)


MARKUP = "<>&\"'"
ESCAPED_MARKUP = "&lt;&gt;&amp;&quot;&#x27;"
MARKUP_POST = (
    f"title: Odd {MARKUP} marks\n"
    "date: 2026-12-05\n"
    "slug: odd-marks\n"
    "image: odd.png\n"
    f"alt: A sign reading {MARKUP}\n"
    "\n"
    f"First line {MARKUP}\n"
    "second line.\n"
    "\n"
    "Second paragraph.\n"
)


def _markup_fragments():
    return (
        f"<title>Odd {ESCAPED_MARKUP} marks · Willem Larsen</title>",
        f'<meta name="description" content="First line {ESCAPED_MARKUP} second line.">',
        f"<h1>Odd {ESCAPED_MARKUP} marks</h1>",
        '<p class="date">December 5, 2026</p>',
        f'alt="A sign reading {ESCAPED_MARKUP}"',
        f"  <p>First line {ESCAPED_MARKUP}<br>second line.</p>",
        "  <p>Second paragraph.</p>",
    )


class RenderNoteTest(unittest.TestCase):
    def test_watersheds_post_renders_to_the_fixture_page(self):
        fixtures = Path(__file__).parent / "fixtures"
        post = parse_post((fixtures / "watersheds.txt").read_bytes(), "posts/watersheds.txt")
        expected = (fixtures / "watersheds.html").read_text(encoding="utf-8")

        page = render_note(post, (1400, 933))

        self.assertEqual(page, expected)

    def test_line_breaks_become_br_and_markup_characters_are_escaped_in_every_context(self):
        post = parse_post(MARKUP_POST.encode(), "posts/odd-marks.txt")

        page = render_note(post, (800, 600))

        for fragment in _markup_fragments():
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, page)

    def test_a_paired_asterisk_phrase_in_a_body_paragraph_renders_as_strong_with_its_text_still_escaped(self):
        for paragraph, expected in STRONG_CASES:
            post = _index_post(date(2026, 12, 7), paragraph="Opening paragraph.")
            post = replace(post, paragraphs=(post.paragraphs[0], paragraph))

            page = render_note(post, (800, 600))

            with self.subTest(paragraph=paragraph):
                self.assertIn(f"  <p>{expected}</p>\n", page)

    def test_unpaired_empty_or_line_spanning_asterisks_stay_literal_and_the_description_and_index_summary_keep_them_as_written(self):
        for case, render, expected in LITERAL_ASTERISK_CASES:
            with self.subTest(case=case):

                output = render()

                self.assertIn(expected, output)


def _note_with_body_paragraph(paragraph):
    post = _index_post(date(2026, 12, 7), paragraph="Opening paragraph.")
    return render_note(replace(post, paragraphs=(post.paragraphs[0], paragraph)), (800, 600))


def _note_opening_with(paragraph):
    return render_note(_index_post(date(2026, 12, 7), paragraph=paragraph), (800, 600))


def _index_listing(paragraph):
    return upsert_index(SMALL_INDEX, _index_post(date(2026, 12, 7), paragraph=paragraph))


LITERAL_ASTERISK_CASES = (
    ("lone asterisk", lambda: _note_with_body_paragraph("5 * 3 is fifteen"), "  <p>5 * 3 is fifteen</p>\n"),
    ("empty pair", lambda: _note_with_body_paragraph("a ** b"), "  <p>a ** b</p>\n"),
    ("asterisk run", lambda: _note_with_body_paragraph("a *** b"), "  <p>a *** b</p>\n"),
    ("pair across a line break", lambda: _note_with_body_paragraph("*one\ntwo*"), "  <p>*one<br>two*</p>\n"),
    (
        "meta description",
        lambda: _note_opening_with("*your* trust"),
        '<meta name="description" content="*your* trust">',
    ),
    ("index summary", lambda: _index_listing("*your* trust"), "<span>December 7, 2026 · *your* trust</span>"),
)


STRONG_CASES = (
    (
        "there is no metric more important than *your* growing sense",
        "there is no metric more important than <strong>your</strong> growing sense",
    ),
    ("*rivers* carve and *roads* follow", "<strong>rivers</strong> carve and <strong>roads</strong> follow"),
    ("both *a & b* and <c>", "both <strong>a &amp; b</strong> and &lt;c&gt;"),
)

REAL_INDEX = Path(__file__).parent.parent / "notes" / "index.html"
SHORT_PARAGRAPH = "Short note,\nsecond line."
LONG_PARAGRAPH = "Rivers & roads carve the valley floor, " * 5


def _hand_built(slug, long_date, summary):
    return (
        f'    <li><img src="img/{slug}.jpg" alt="" loading="lazy"><div>'
        f'<a href="{slug}.html"><strong>{slug}</strong></a>'
        f"<span>{long_date} · {summary}</span></div></li>\n"
    )


SMALL_INDEX = (
    "<main>\n"
    '  <ul class="notes">\n'
    + _hand_built("newest", "November 30, 2026", "Newest note.")
    + _hand_built("wrapped", "November 5, 2026", "Wrapped note\n  continues here.")
    + _hand_built("oldest", "November 2, 2026", "Oldest note.")
    + "  </ul>\n"
    "</main>\n"
)


def _index_post(day, paragraph=SHORT_PARAGRAPH):
    return Post(
        title="Rivers & Roads",
        date=day,
        slug="rivers",
        image="rivers.jpg",
        alt="A river beside a road",
        paragraphs=(paragraph, "Second paragraph."),
    )


def _entry(long_date, summary, slug="rivers"):
    return (
        f'    <li data-generated="publishing-desk" data-slug="{slug}">'
        '<img src="img/rivers.jpg" alt="" loading="lazy"><div>'
        f'<a href="{slug}.html"><strong>Rivers &amp; Roads</strong></a>'
        f"<span>{long_date} · {summary}</span></div></li>\n"
    )


def _inserted(index_html, at, entry):
    lines = index_html.splitlines(keepends=True)
    return "".join(lines[:at] + [entry] + lines[at:])


def _line_of(index_html, text):
    return next(
        at for at, line in enumerate(index_html.splitlines()) if text in line
    )


def _placement_cases():
    yield "newest goes first", SMALL_INDEX, date(2026, 12, 5), "December 5, 2026", 2
    yield "between two notes", SMALL_INDEX, date(2026, 11, 20), "November 20, 2026", 3
    yield "after a wrapped note", SMALL_INDEX, date(2026, 11, 4), "November 4, 2026", 5
    yield "equal date goes above", SMALL_INDEX, date(2026, 11, 2), "November 2, 2026", 5
    yield "oldest goes at the end", SMALL_INDEX, date(2026, 10, 1), "October 1, 2026", 6
    real = REAL_INDEX.read_text(encoding="utf-8")
    yield (
        "real index",
        real,
        date(2026, 11, 21),
        "November 21, 2026",
        _line_of(real, "<span>November 20, 2026 ·"),
    )


def _insertion_cases():
    for case, index_html, day, long_date, at in _placement_cases():
        entry = _entry(long_date, "Short note, second line.")
        yield case, index_html, _index_post(day), _inserted(index_html, at, entry)
    cut = "Rivers &amp; roads carve the valley floor, " * 3 + "Rivers &amp; roads carve…"
    yield (
        "long summary cut at a word boundary",
        SMALL_INDEX,
        _index_post(date(2026, 12, 5), LONG_PARAGRAPH),
        _inserted(SMALL_INDEX, 2, _entry("December 5, 2026", cut)),
    )


NEW_SUMMARY = "Short note, second line."
OLD_ENTRY_NOV_30 = _entry("November 30, 2026", "Old summary.").replace(
    "Rivers &amp; Roads", "Old Title"
)
MARKED_INDEX = _inserted(SMALL_INDEX, 3, _entry("November 20, 2026", "Old summary."))
B_POST_INDEX = _inserted(SMALL_INDEX, 2, _entry("November 30, 2026", NEW_SUMMARY, "b-post"))
BAD_INDEX = "notes/index.html: expected exactly one notes list"


def _slug_post(slug, day):
    return replace(_index_post(day), slug=slug)


def _upsert_outcome(index_html, post):
    try:
        return upsert_index(index_html, post)
    except PostError as error:
        return str(error)


def _undated(long_date):
    return _inserted(SMALL_INDEX, 6, _hand_built("undated", long_date, "No date."))


def _moving_cases():
    yield (
        "same date is replaced in place, even below a same-date hand-built note",
        _inserted(SMALL_INDEX, 3, OLD_ENTRY_NOV_30),
        _index_post(date(2026, 11, 30)),
        _inserted(SMALL_INDEX, 3, _entry("November 30, 2026", NEW_SUMMARY)),
    )
    yield (
        "a later date moves the entry up",
        MARKED_INDEX,
        _index_post(date(2026, 12, 5)),
        _inserted(SMALL_INDEX, 2, _entry("December 5, 2026", NEW_SUMMARY)),
    )
    yield (
        "an earlier date moves the entry down",
        MARKED_INDEX,
        _index_post(date(2026, 11, 4)),
        _inserted(SMALL_INDEX, 5, _entry("November 4, 2026", NEW_SUMMARY)),
    )


def _same_date_cases():
    for slug, at in (("a-post", 2), ("c-post", 3)):
        yield (
            f"same-date generated {slug} sorts by slug, above hand-built",
            B_POST_INDEX,
            _slug_post(slug, date(2026, 11, 30)),
            _inserted(B_POST_INDEX, at, _entry("November 30, 2026", NEW_SUMMARY, slug)),
        )


def _bad_index_cases():
    duplicate = _inserted(MARKED_INDEX, 3, _entry("November 20, 2026", "Copy."))
    yield "duplicate marker", duplicate, "notes/index.html: duplicate index entry for slug 'rivers'"
    yield "no notes list", SMALL_INDEX.replace('  <ul class="notes">\n', ""), BAD_INDEX
    yield "unclosed notes list", SMALL_INDEX.replace("  </ul>\n", ""), BAD_INDEX
    yield "two notes lists", SMALL_INDEX + '  <ul class="notes">\n  </ul>\n', BAD_INDEX
    for long_date in ("Someday", "Smarch 3, 2026", "February 30, 2026"):
        yield long_date, _undated(long_date), "notes/index.html: unparseable date in line 7"


def _upsert_cases():
    yield from _moving_cases()
    yield from _same_date_cases()
    for case, index_html, problem in _bad_index_cases():
        yield case, index_html, _index_post(date(2026, 12, 5)), problem


class UpsertIndexTest(unittest.TestCase):
    def test_marked_entry_is_replaced_or_moved_same_date_entries_are_ordered_and_a_bad_index_is_refused(self):
        for case, index_html, post, expected in _upsert_cases():
            with self.subTest(case=case):

                outcome = _upsert_outcome(index_html, post)

                self.assertEqual(outcome, expected)

    def test_new_entry_is_inserted_by_date_with_a_cut_summary_and_every_other_line_unchanged(self):
        for case, index_html, post, expected in _insertion_cases():
            with self.subTest(case=case):

                index = upsert_index(index_html, post)

                self.assertEqual(index, expected)


class ParsePostTest(unittest.TestCase):
    def test_image_name_must_be_a_plain_jpeg_or_png_file_name(self):
        for image, expected in _image_cases():
            with self.subTest(image=image):

                outcome = _image_outcome(_with_image(image).encode())

                self.assertEqual(outcome, expected)

    def test_slug_defaults_from_title_and_must_be_valid_and_non_empty(self):
        for case, text, expected in _slug_cases():
            with self.subTest(case=case):

                outcome = _slug_outcome(text.encode())

                self.assertEqual(outcome, expected)

    def test_valid_post_becomes_post(self):
        data = VALID_POST.encode()

        post = parse_post(data, "watersheds.txt")

        self.assertEqual(
            post,
            Post(
                title="Watersheds",
                date=date(2026, 11, 30),
                slug="watersheds",
                image="watersheds.jpg",
                alt="Map: a river delta seen from above",
                paragraphs=(
                    "First paragraph,\nwith a second line.",
                    "Second paragraph.",
                    "Third paragraph.",
                ),
            ),
        )

    def test_bom_crlf_and_whitespace_are_normalized(self):
        data = (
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
        ).encode()

        post = parse_post(data, "watersheds.txt")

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
                    parse_post(text.encode(), "posts/watersheds.txt")

                self.assertEqual(
                    str(raised.exception),
                    f"posts/watersheds.txt: {problem} {field}",
                )

    def test_unknown_duplicate_or_malformed_header_line_is_refused(self):
        for case, text, problem in _bad_header_cases():
            with self.subTest(case=case):

                with self.assertRaises(PostError) as raised:
                    parse_post(text.encode(), "posts/watersheds.txt")

                self.assertEqual(
                    str(raised.exception),
                    f"posts/watersheds.txt: {problem}",
                )

    def test_bad_date_empty_body_or_invalid_utf8_is_refused(self):
        for case, data, problem in _bad_date_body_or_encoding_cases():
            with self.subTest(case=case):

                with self.assertRaises(PostError) as raised:
                    parse_post(data, "posts/watersheds.txt")

                self.assertEqual(
                    str(raised.exception),
                    f"posts/watersheds.txt: {problem}",
                )


REAL_NOTES = Path(__file__).parent.parent / "notes"
GOOD_POST = VALID_POST.replace("slug: watersheds", "slug: river-test").replace(
    "image: watersheds.jpg", "image: mob-programming-rpg.jpg"
)
BAD_POSTS = {
    "zz-good.txt": GOOD_POST,
    "b-bad-date.txt": GOOD_POST.replace("date: 2026-11-30", "date: 2026-02-30"),
    "a-typo.txt": GOOD_POST.replace("title:", "titel:"),
}
BAD_POSTS_STDERR = (
    "posts/a-typo.txt: unknown header key 'titel'\n"
    "posts/b-bad-date.txt: invalid date '2026-02-30'\n"
)


MARKER_LINE = '<meta name="generator" content="publishing-desk">\n'
INVALID_IMAGE = "invalid image '{0}': the image must be a file in notes/img"


def _no_setup(root):
    pass


def _twice_marked_page(root):
    (root / "notes" / "river-test.html").write_text(MARKER_LINE * 2, encoding="utf-8")


def _escaping_symlink(root):
    outside = root / "outside.jpg"
    shutil.copyfile(REAL_NOTES / "img" / "mob-programming-rpg.jpg", outside)
    (root / "notes" / "img" / "escape.jpg").symlink_to(outside)


def _broken_image(root):
    (root / "notes" / "img" / "broken.jpg").write_bytes(b"not an image")


def _post_with_image(image):
    return GOOD_POST.replace("image: mob-programming-rpg.jpg", f"image: {image}")


def _refused_plan_cases():
    yield (
        "hand-built collision",
        {"watersheds.txt": GOOD_POST.replace("slug: river-test", "slug: watersheds")},
        _no_setup,
        "posts/watersheds.txt: slug 'watersheds' collides with hand-built note"
        " notes/watersheds.html\n",
    )
    yield (
        "two markers",
        {"river-test.txt": GOOD_POST},
        _twice_marked_page,
        "posts/river-test.txt: slug 'river-test' page notes/river-test.html"
        " has more than one generator marker\n",
    )
    yield (
        "duplicate slug",
        {"b.txt": GOOD_POST, "a.txt": GOOD_POST},
        _no_setup,
        "posts/a.txt: slug 'river-test' also used by posts/b.txt\n",
    )
    yield (
        "symlink escaping notes/img",
        {"escape.txt": _post_with_image("escape.jpg")},
        _escaping_symlink,
        f"posts/escape.txt: {INVALID_IMAGE.format('escape.jpg')}\n",
    )
    yield (
        "image not in notes/img",
        {"absent.txt": _post_with_image("absent.jpg")},
        _no_setup,
        f"posts/absent.txt: {INVALID_IMAGE.format('absent.jpg')}\n",
    )
    yield (
        "unreadable image header",
        {"broken.txt": _post_with_image("broken.jpg")},
        _broken_image,
        "notes/img/broken.jpg: truncated or malformed image header\n",
    )


ORPHAN_PAGE_ERROR = (
    "notes/old-slug.html: orphaned generated page:"
    " restore its post's slug or delete the page\n"
)
ORPHAN_ENTRY_ERROR = (
    "notes/index.html: orphaned index entry for slug 'old-entry':"
    " restore its post's slug or delete the entry\n"
)


def _orphan_page(root):
    (root / "notes" / "old-slug.html").write_text(
        f"<head>\n{MARKER_LINE}</head>\n", encoding="utf-8"
    )


def _orphan_entry(root):
    index = root / "notes" / "index.html"
    entry = _entry("December 1, 2026", "Gone.", slug="old-entry")
    notes_list = '  <ul class="notes">\n'
    text = index.read_text(encoding="utf-8")
    index.write_text(text.replace(notes_list, notes_list + entry), encoding="utf-8")


def _orphan_page_and_entry(root):
    _orphan_page(root)
    _orphan_entry(root)


def _orphan_cases():
    yield "orphan page", _orphan_page, ORPHAN_PAGE_ERROR
    yield "orphan index entry", _orphan_entry, ORPHAN_ENTRY_ERROR
    yield "both", _orphan_page_and_entry, ORPHAN_ENTRY_ERROR + ORPHAN_PAGE_ERROR


LOCK_ERROR = "posts/.publish.lock: another run is in progress\n"


def _lock(root):
    return root / "posts" / ".publish.lock"


def _lock_release_cases():
    yield "only valid posts", {"river-test.txt": GOOD_POST}, 0
    yield "a bad post", BAD_POSTS, 1


def _blog_copy(folder, posts):
    root = Path(folder)
    shutil.copytree(REAL_NOTES, root / "notes")
    (root / "posts").mkdir()
    for name, text in posts.items():
        (root / "posts" / name).write_text(text, encoding="utf-8")
    return root


def _tree(root):
    return {path: path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _run_main(root):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(root)
    return code, out.getvalue(), err.getvalue()


FIXTURES = Path(__file__).parent / "fixtures"
HAPPY_SLUG = "river-crossing"
HAPPY_PAGE = f"notes/{HAPPY_SLUG}.html"
INDEX_PAGE = "notes/index.html"


def _happy_post_text():
    text = (FIXTURES / "watersheds.txt").read_text(encoding="utf-8")
    return text.replace("slug: watersheds", f"slug: {HAPPY_SLUG}").replace(
        "date: 2026-11-25", "date: 2026-12-05"
    )


def _happy_post(post_text):
    return parse_post(post_text.encode("utf-8"), f"posts/{HAPPY_SLUG}.txt")


def _expected_page(post):
    return render_note(post, image_size(REAL_NOTES / "img" / post.image)).encode("utf-8")


def _expected_index(index_bytes, post):
    return upsert_index(index_bytes.decode("utf-8"), post).encode("utf-8")


def _marked_lines(index_bytes):
    marker = f'data-slug="{HAPPY_SLUG}"'.encode()
    return [line for line in index_bytes.splitlines(keepends=True) if marker in line]


def _unmarked_lines(index_bytes):
    marked = _marked_lines(index_bytes)
    return [line for line in index_bytes.splitlines(keepends=True) if line not in marked]


INDEX_MODES = (0o644, 0o664)
NEW_FILE_MODE = 0o644


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def _without(tree, *paths):
    return {path: data for path, data in tree.items() if path not in paths}


FAILING_WRITE = 2
FIRST_PAGE = "notes/river-east.html"
SECOND_PAGE = "notes/river-west.html"
TWO_POSTS = {
    "a-west.txt": GOOD_POST.replace("slug: river-test", "slug: river-west"),
    "b-east.txt": GOOD_POST.replace("slug: river-test", "slug: river-east"),
}
WRITE_FAILED_STDERR = (
    f"{SECOND_PAGE}: write failed: No space left on device\n"
    "run again after fixing the cause; no files were removed\n"
)


def _failing_second_replace():
    real_replace, calls = os.replace, []

    def replace(source, target):
        calls.append(target)
        if len(calls) == FAILING_WRITE:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_replace(source, target)

    return replace


def _recording_replace(renamed):
    real_replace = os.replace

    def replace(source, target):
        renamed[Path(target)] = Path(source).read_bytes()
        return real_replace(source, target)

    return replace


def _relative_tree(root):
    return {path.relative_to(root): data for path, data in _tree(root).items()}


NOT_READABLE = "not readable (permission denied)"
NOT_WRITABLE = "not writable (permission denied)"


def _posts_removed(root):
    shutil.rmtree(root / "posts")
    return []


def _img_as_file(root):
    shutil.rmtree(root / "notes" / "img")
    (root / "notes" / "img").write_bytes(b"not a folder")
    return []


def _index_as_folder(root):
    (root / "notes" / "index.html").unlink()
    (root / "notes" / "index.html").mkdir()
    return []


def _img_unreadable(root):
    return [(root / "notes" / "img", 0o000)]


def _index_read_only(root):
    return [(root / "notes" / "index.html", 0o444)]


def _post_unreadable(root):
    return [(root / "posts" / "river-test.txt", 0o000)]


def _input_diagnostic_cases():
    yield "posts missing", _posts_removed, "posts/: missing\n"
    yield "notes/img a file", _img_as_file, "notes/img/: not a directory\n"
    yield "index a directory", _index_as_folder, "notes/index.html: not a file\n"
    yield "notes/img chmod 000", _img_unreadable, f"notes/img/: {NOT_READABLE}\n"
    yield "index read-only", _index_read_only, f"notes/index.html: {NOT_WRITABLE}\n"
    yield "post chmod 000", _post_unreadable, f"posts/river-test.txt: {NOT_READABLE}\n"


@contextmanager
def _permissions(changes):
    originals = [(path, path.stat().st_mode) for path, _ in changes]
    for path, mode in changes:
        path.chmod(mode)
    try:
        yield
    finally:
        for path, mode in originals:
            path.chmod(mode)


def _rewrite_index(root, old, new):
    index = root / "notes" / "index.html"
    index.write_text(index.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def _undatable_entry(root):
    _rewrite_index(root, "<span>November 25, 2026 ·", "<span>Someday ·")


def _notes_list_removed(root):
    _rewrite_index(root, '  <ul class="notes">\n', "")


def _index_not_utf8(root):
    index = root / "notes" / "index.html"
    index.write_bytes(index.read_bytes() + b"\xff\n")


def _index_error_cases():
    yield "undatable entry", _undatable_entry, "notes/index.html: unparseable date in line 20\n"
    yield "no notes list", _notes_list_removed, (
        "notes/index.html: expected exactly one notes list\n"
    )
    yield "not UTF-8", _index_not_utf8, "notes/index.html: not valid UTF-8\n"


RIVER_POST = GOOD_POST.replace("slug: river-test", "slug: river")
RIVER_ORPHANS = (
    "notes/index.html: orphaned index entry for slug 'river':"
    " restore its post's slug or delete the entry\n"
    "notes/river.html: orphaned generated page: restore its post's slug or delete the page\n"
)


def _published_river(folder):
    root = _blog_copy(folder, {"river.txt": RIVER_POST})
    _run_main(root)
    return root


def _river_changed_cases():
    yield "post fails to parse", RIVER_POST.replace("title:", "titel:"), (
        "posts/river.txt: unknown header key 'titel'\n"
    )
    yield "every post parses", RIVER_POST.replace("slug: river", "slug: river-renamed"), (
        RIVER_ORPHANS
    )


QUOTING_SLUG = "quoting-note"
QUOTING_PAGE = f"notes/{QUOTING_SLUG}.html"
QUOTING_LINE = f"<p>We tag pages with {MARKER_LINE.rstrip()} in the head.</p>\n"


def _quoting_page(root):
    (root / QUOTING_PAGE).write_text(f"<head>\n</head>\n{QUOTING_LINE}", encoding="utf-8")


def _quoting_cases():
    yield "post with that slug", {
        "quoting.txt": GOOD_POST.replace("slug: river-test", f"slug: {QUOTING_SLUG}")
    }, 1, (), (
        f"posts/quoting.txt: slug '{QUOTING_SLUG}' collides with hand-built note {QUOTING_PAGE}\n"
    )
    yield "no post with that slug", {"river-test.txt": GOOD_POST}, 0, (
        Path("notes/river-test.html"),
        Path(INDEX_PAGE),
    ), ""


def _wrote_lines(written):
    return "".join(f"wrote {path}\n" for path in written)


def _uninterrupted_tree(posts):
    with tempfile.TemporaryDirectory() as folder:
        root = _blog_copy(folder, posts)
        _run_main(root)
        return _relative_tree(root)


class MainTest(unittest.TestCase):
    def test_one_bad_post_means_nothing_is_written_and_every_error_is_printed_sorted_with_exit_1(self):
        with tempfile.TemporaryDirectory() as folder:
            root = _blog_copy(folder, BAD_POSTS)
            before = _tree(root)

            code, out, err = _run_main(root)

            self.assertEqual(err, BAD_POSTS_STDERR)
            self.assertEqual(out, "")
            self.assertEqual(code, 1)
            self.assertEqual(_tree(root), before)

    def test_slug_collisions_and_images_outside_notes_img_are_refused_with_exit_1_and_nothing_written(self):
        for case, posts, setup, expected in _refused_plan_cases():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = _blog_copy(folder, posts)
                setup(root)
                before = _tree(root)

                code, out, err = _run_main(root)

                self.assertEqual(err, expected)
                self.assertEqual(out, "")
                self.assertEqual(code, 1)
                self.assertEqual(_tree(root), before)

    def test_orphaned_generated_pages_and_index_entries_are_reported_with_exit_1_and_nothing_deleted(self):
        for case, setup, expected in _orphan_cases():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = _blog_copy(folder, {"river-test.txt": GOOD_POST})
                setup(root)
                before = _tree(root)

                code, out, err = _run_main(root)

                self.assertEqual(err, expected)
                self.assertEqual(out, "")
                self.assertEqual(code, 1)
                self.assertEqual(_tree(root), before)

    def test_an_existing_lock_refuses_the_run_and_a_run_that_took_the_lock_removes_it(self):
        with self.subTest(case="existing lock"), tempfile.TemporaryDirectory() as folder:
            root = _blog_copy(folder, {"river-test.txt": GOOD_POST})
            _lock(root).write_text("held by another run\n", encoding="utf-8")
            before = _tree(root)

            code, out, err = _run_main(root)

            self.assertEqual(err, LOCK_ERROR)
            self.assertEqual(out, "")
            self.assertEqual(code, 1)
            self.assertEqual(_tree(root), before)
        for case, posts, expected_code in _lock_release_cases():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = _blog_copy(folder, posts)

                code, _, _ = _run_main(root)

                self.assertEqual(code, expected_code)
                self.assertFalse(_lock(root).exists())

    def test_a_happy_run_writes_the_page_and_index_and_a_second_run_changes_nothing(self):
        post_text = _happy_post_text()
        post = _happy_post(post_text)
        with tempfile.TemporaryDirectory() as folder:
            root = _blog_copy(folder, {f"{HAPPY_SLUG}.txt": post_text})
            page, index = root / HAPPY_PAGE, root / INDEX_PAGE
            before = _tree(root)

            with self.subTest(run="first"):
                code, out, err = _run_main(root)

                after = _tree(root)
                self.assertEqual(out, f"wrote {HAPPY_PAGE}\nwrote {INDEX_PAGE}\n")
                self.assertEqual(err, "")
                self.assertEqual(code, 0)
                self.assertEqual(after[page], _expected_page(post))
                self.assertEqual(after[index], _expected_index(before[index], post))
                self.assertEqual(len(_marked_lines(after[index])), 1)
                self.assertEqual(_unmarked_lines(after[index]), _unmarked_lines(before[index]))
                self.assertEqual(_without(after, page, index), _without(before, index))
            with self.subTest(run="second"):
                code, out, err = _run_main(root)

                self.assertEqual(out, "no changes\n")
                self.assertEqual(err, "")
                self.assertEqual(code, 0)
                self.assertEqual(_tree(root), after)

    def test_a_rewritten_file_keeps_its_original_mode_and_a_new_page_gets_0644(self):
        for index_mode in INDEX_MODES:
            with self.subTest(index_mode=oct(index_mode)), tempfile.TemporaryDirectory() as folder:
                root = _blog_copy(folder, {f"{HAPPY_SLUG}.txt": _happy_post_text()})
                (root / INDEX_PAGE).chmod(index_mode)

                code, out, err = _run_main(root)

                self.assertEqual((code, out, err), (0, f"wrote {HAPPY_PAGE}\nwrote {INDEX_PAGE}\n", ""))
                self.assertEqual(_mode(root / INDEX_PAGE), index_mode)
                self.assertEqual(_mode(root / HAPPY_PAGE), NEW_FILE_MODE)

    def test_a_failed_second_write_leaves_a_partial_commit_exits_2_and_a_clean_rerun_completes_it(self):
        expected = _uninterrupted_tree(TWO_POSTS)
        with tempfile.TemporaryDirectory() as folder:
            root = _blog_copy(folder, TWO_POSTS)
            first_page = root / FIRST_PAGE
            before = _tree(root)

            with self.subTest(run="failed"):
                with mock.patch("publish.os.replace", side_effect=_failing_second_replace()):
                    code, out, err = _run_main(root)

                after = _tree(root)
                self.assertEqual(out, f"wrote {FIRST_PAGE}\n")
                self.assertEqual(err, WRITE_FAILED_STDERR)
                self.assertEqual(code, 2)
                self.assertEqual(after[first_page], expected[Path(FIRST_PAGE)])
                self.assertFalse((root / SECOND_PAGE).exists())
                self.assertEqual(_without(after, first_page), before)
                self.assertFalse(_lock(root).exists())
            with self.subTest(run="rerun"):
                code, out, err = _run_main(root)

                self.assertEqual(out, f"wrote {SECOND_PAGE}\nwrote {INDEX_PAGE}\n")
                self.assertEqual(err, "")
                self.assertEqual(code, 0)
                self.assertEqual(_relative_tree(root), expected)

    def test_a_missing_wrong_kind_unreadable_or_unwritable_input_is_reported_with_exit_1_no_lock_and_nothing_changed(self):
        for case, setup, expected in _input_diagnostic_cases():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = _blog_copy(folder, {"river-test.txt": GOOD_POST})
                changes = setup(root)
                before = _tree(root)

                with _permissions(changes):
                    code, out, err = _run_main(root)

                self.assertEqual(err, expected)
                self.assertEqual(out, "")
                self.assertEqual(code, 1)
                self.assertEqual(_tree(root), before)
                self.assertFalse(_lock(root).exists())

    def test_an_index_that_cannot_be_parsed_or_decoded_is_a_plan_error_with_exit_1_no_lock_and_nothing_written(self):
        for case, setup, expected in _index_error_cases():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = _blog_copy(folder, {"river-test.txt": GOOD_POST})
                setup(root)
                before = _tree(root)

                code, out, err = _run_main(root)

                self.assertEqual(err, expected)
                self.assertEqual(out, "")
                self.assertEqual(code, 1)
                self.assertEqual(_tree(root), before)
                self.assertFalse(_lock(root).exists())

    def test_a_generated_page_whose_post_fails_to_parse_is_not_reported_orphaned_but_is_once_every_post_parses(self):
        for case, post_text, expected in _river_changed_cases():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = _published_river(folder)
                (root / "posts" / "river.txt").write_text(post_text, encoding="utf-8")
                before = _tree(root)

                code, out, err = _run_main(root)

                self.assertEqual(err, expected)
                self.assertEqual(out, "")
                self.assertEqual(code, 1)
                self.assertEqual(_tree(root), before)

    def test_a_page_that_only_quotes_the_marker_inside_a_longer_line_is_hand_built_not_generated(self):
        for case, posts, expected_code, written, expected_err in _quoting_cases():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                root = _blog_copy(folder, posts)
                _quoting_page(root)
                before = _without(_relative_tree(root), *written)

                code, out, err = _run_main(root)

                self.assertEqual(err, expected_err)
                self.assertEqual(out, _wrote_lines(written))
                self.assertEqual(code, expected_code)
                self.assertEqual(_without(_relative_tree(root), *written), before)

    def test_a_run_that_raises_unexpectedly_still_removes_the_lock_and_changes_nothing_else(self):
        with tempfile.TemporaryDirectory() as folder:
            root = _blog_copy(folder, {"river-test.txt": GOOD_POST})
            before = _tree(root)

            with (
                mock.patch("publish._plan", side_effect=RuntimeError("boom")),
                self.assertRaises(RuntimeError),
            ):
                _run_main(root)

            self.assertFalse(_lock(root).exists())
            self.assertEqual(_tree(root), before)

    def test_each_temp_file_is_complete_when_it_is_renamed_into_place(self):
        with tempfile.TemporaryDirectory() as folder:
            root = _blog_copy(folder, {f"{HAPPY_SLUG}.txt": _happy_post_text()})
            renamed = {}

            with mock.patch("publish.os.replace", side_effect=_recording_replace(renamed)):
                code, out, err = _run_main(root)

            self.assertEqual((code, out, err), (0, f"wrote {HAPPY_PAGE}\nwrote {INDEX_PAGE}\n", ""))
            self.assertEqual(set(renamed), {root / HAPPY_PAGE, root / INDEX_PAGE})
            for target, source_bytes in renamed.items():
                self.assertEqual(source_bytes, target.read_bytes())


if __name__ == "__main__":
    unittest.main()
