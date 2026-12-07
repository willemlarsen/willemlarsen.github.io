import errno
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import FrozenInstanceError, fields
from datetime import date, datetime, timezone
from pathlib import Path
from typing import get_type_hints
from unittest import mock
from zoneinfo import ZoneInfo

from release import CopyError, Released, ReleaseError, main, release
from run_record import record_problems

PACIFIC = ZoneInfo("America/Los_Angeles")
TODAY_POST = (
    "title: River Crossing\n"
    "date: 2026-12-07\n"
    "slug: river-crossing\n"
    "image: river.jpg\n"
    "alt: A ford across a shallow river\n"
    "\n"
    "First paragraph.\n"
).encode()
DST_START_POST = TODAY_POST.replace(b"date: 2026-12-07", b"date: 2026-03-08")
TOMORROW_POST = (
    "title: Heron Morning\n"
    "date: 2026-12-08\n"
    "slug: heron-morning\n"
    "image: heron.jpg\n"
    "alt: A heron standing in reeds\n"
    "\n"
    "Not yet.\n"
).encode()
TWO_DAYS_AGO_POST = TODAY_POST.replace(b"date: 2026-12-07", b"date: 2026-12-05")
THIRTY_DAYS_AGO_POST = (
    "title: Otter Tracks\n"
    "date: 2026-11-07\n"
    "slug: otter-tracks\n"
    "image: otter.jpg\n"
    "alt: Otter tracks in wet sand\n"
    "\n"
    "Held back.\n"
).encode()
THREE_DAYS_AGO_POST = THIRTY_DAYS_AGO_POST.replace(b"date: 2026-11-07", b"date: 2026-12-04")
TOMORROW_TITLE_SLUG_CLASH_POST = (
    "title: River Crossing\n"
    "date: 2026-12-08\n"
    "image: heron.jpg\n"
    "alt: A heron standing in reeds\n"
    "\n"
    "Same slug from the title.\n"
).encode()
CRANE_BAD_DATE_POST = TOMORROW_POST.replace(b"date: 2026-12-08", b"date: 2026-12-9").replace(
    b"heron-morning", b"crane-flight"
)
TODAY_HERON_POST = TOMORROW_POST.replace(b"date: 2026-12-08", b"date: 2026-12-07")
TOMORROW_CRANE_POST = TOMORROW_POST.replace(b"heron-morning", b"crane-flight").replace(
    b"heron.jpg", b"crane.jpg"
)
IMAGE_BYTES = b"\xff\xd8\xff\xd9"
HERON_BYTES = b"\xff\xd8heron\xff\xd9"
OTTER_BYTES = b"\xff\xd8otter\xff\xd9"
HAND_BUILT_BYTES = b"\xff\xd8hand-built\xff\xd9"
TODAY_X_POST = TODAY_POST.replace(b"river.jpg", b"x.jpg")
RELEASED_X_POST = THIRTY_DAYS_AGO_POST.replace(b"otter.jpg", b"x.jpg")
EDITED_X_POST = TODAY_X_POST.replace(b"First paragraph.", b"First draft.")
UNPARSEABLE_X_POST = RELEASED_X_POST.replace(b"date: 2026-11-07", b"date: 2026-11-7")
FIVE_DAYS_AHEAD_X_POST = TOMORROW_POST.replace(b"date: 2026-12-08", b"date: 2026-12-12").replace(
    b"heron.jpg", b"x.jpg"
)


def _queue_with_post(queue, file_name="river-crossing.txt", post=TODAY_POST):
    (queue / "posts").mkdir(parents=True)
    (queue / "img").mkdir()
    (queue / "posts" / file_name).write_bytes(post)
    (queue / "img" / "river.jpg").write_bytes(IMAGE_BYTES)


def _empty_blog(blog):
    (blog / "posts").mkdir(parents=True)
    (blog / "notes" / "img").mkdir(parents=True)


def _blog_files(blog):
    return sorted(p.relative_to(blog).as_posix() for p in blog.rglob("*") if p.is_file())


def _files_holding(blog, secrets):
    return [name for name in _blog_files(blog) if _holds_any((blog / name).read_bytes(), secrets)]


def _holds_any(content, secrets):
    return any(secret in content for secret in secrets)


def _blog_contents(blog):
    return {name: (blog / name).read_bytes() for name in _blog_files(blog)}


def _write_dated(files, mtime_ns):
    for path, content in files:
        path.write_bytes(content)
        os.utime(path, ns=(mtime_ns, mtime_ns))


def _still_dated(paths, mtime_ns):
    return tuple(path.stat().st_mtime_ns == mtime_ns for path in paths)


def _released_or_errors(queue, blog, now):
    outcome = _outcome_or_errors(queue, blog, now)
    return outcome.released if isinstance(outcome, Released) else outcome


def _outcome_or_errors(queue, blog, now):
    try:
        return release(queue, blog, now)
    except ReleaseError as error:
        return error.errors


def _snapshot(root):
    return {path.relative_to(root).as_posix(): _entry(path) for path in root.rglob("*")}


def _entry(path):
    if path.is_symlink():
        return ("symlink", os.readlink(path))
    return "directory" if path.is_dir() else path.read_bytes()


def _hand_built_blog_image(blog, outside):
    (blog / "notes" / "img" / "x.jpg").write_bytes(HAND_BUILT_BYTES)


def _blog_image_directory_named_by_a_post(blog, outside):
    (blog / "posts" / "2026-11-07-otter.txt").write_bytes(RELEASED_X_POST)
    (blog / "notes" / "img" / "x.jpg").mkdir()


def _blog_image_symlink_outside_named_by_a_post(blog, outside):
    (blog / "posts" / "2026-11-07-otter.txt").write_bytes(RELEASED_X_POST)
    (blog / "notes" / "img" / "x.jpg").symlink_to(outside)


def _blog_image_dangling_symlink_named_by_a_post(blog, outside):
    (blog / "posts" / "2026-11-07-otter.txt").write_bytes(RELEASED_X_POST)
    (blog / "notes" / "img" / "x.jpg").symlink_to(outside.with_name("nowhere.jpg"))


def _make_dirs(folder, names):
    for name in names:
        (folder / name).mkdir()


def _blog_image_symlink_inside_notes_img(blog, outside):
    (blog / "notes" / "img" / "y.jpg").write_bytes(HAND_BUILT_BYTES)
    (blog / "notes" / "img" / "x.jpg").symlink_to("y.jpg")


class ReleaseTest(unittest.TestCase):
    def test_a_valid_post_dated_today_is_copied_with_its_image_at_0617_pacific(self):
        with tempfile.TemporaryDirectory() as temp:
            queue, blog = Path(temp, "queue"), Path(temp, "blog")
            _queue_with_post(queue)
            _empty_blog(blog)
            now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

            released = release(queue, blog, now)

            self.assertEqual(
                released,
                Released(
                    released=("posts/river-crossing.txt",),
                    unchanged=(),
                    held=(),
                    images=("river.jpg",),
                ),
            )
            self.assertEqual((blog / "posts" / "river-crossing.txt").read_bytes(), TODAY_POST)
            self.assertEqual((blog / "notes" / "img" / "river.jpg").read_bytes(), IMAGE_BYTES)

    def test_nothing_is_due_before_0600_pacific_on_its_date(self):
        with tempfile.TemporaryDirectory() as temp:
            queue, blog = Path(temp, "queue"), Path(temp, "blog")
            _queue_with_post(queue, "2026-12-07-river.txt")
            _empty_blog(blog)
            now = datetime(2026, 12, 7, 5, 17, tzinfo=PACIFIC)

            released = release(queue, blog, now)

            self.assertEqual(released, Released(released=(), unchanged=(), held=(), images=()))
            self.assertEqual(_blog_files(blog), [])

    def test_today_is_the_pacific_date_across_dst(self):
        due = ("posts/2026-03-08-river.txt",)
        cases = (
            (datetime(2026, 3, 8, 13, 17, tzinfo=timezone.utc), due, ("river.jpg",)),
            (datetime(2026, 3, 8, 13, 0, tzinfo=timezone.utc), due, ("river.jpg",)),
            (datetime(2026, 3, 8, 7, 17, tzinfo=timezone.utc), (), ()),
        )
        for now, expected_posts, expected_images in cases:
            with self.subTest(now=now.isoformat()), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-03-08-river.txt", DST_START_POST)
                _empty_blog(blog)

                released = release(queue, blog, now)

                self.assertEqual(
                    released,
                    Released(released=expected_posts, unchanged=(), held=(), images=expected_images),
                )

    def test_a_post_dated_tomorrow_and_its_image_never_reach_the_blog_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            queue, blog = Path(temp, "queue"), Path(temp, "blog")
            _queue_with_post(queue)
            (queue / "posts" / "2026-12-08-heron.txt").write_bytes(TOMORROW_POST)
            (queue / "img" / "heron.jpg").write_bytes(HERON_BYTES)
            _empty_blog(blog)
            now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

            released = release(queue, blog, now)

            self.assertEqual(
                released,
                Released(
                    released=("posts/river-crossing.txt",),
                    unchanged=(),
                    held=(),
                    images=("river.jpg",),
                ),
            )
            self.assertEqual(_blog_files(blog), ["notes/img/river.jpg", "posts/river-crossing.txt"])
            self.assertEqual(_files_holding(blog, (b"heron-morning", b"Heron Morning", HERON_BYTES)), [])

    def test_catch_up_releases_two_days_back_and_holds_older_posts_until_backfill(self):
        held_otter = (("posts/2026-11-07-otter.txt", date(2026, 11, 7)),)
        cases = (
            (
                False,
                Released(
                    released=("posts/2026-12-05-river.txt",),
                    unchanged=(),
                    held=held_otter,
                    images=("river.jpg",),
                ),
                ["notes/img/river.jpg", "posts/2026-12-05-river.txt"],
            ),
            (
                True,
                Released(
                    released=("posts/2026-11-07-otter.txt", "posts/2026-12-05-river.txt"),
                    unchanged=(),
                    held=(),
                    images=("otter.jpg", "river.jpg"),
                ),
                [
                    "notes/img/otter.jpg",
                    "notes/img/river.jpg",
                    "posts/2026-11-07-otter.txt",
                    "posts/2026-12-05-river.txt",
                ],
            ),
        )
        for backfill, expected, expected_files in cases:
            with self.subTest(backfill=backfill), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-05-river.txt", TWO_DAYS_AGO_POST)
                (queue / "posts" / "2026-11-07-otter.txt").write_bytes(THIRTY_DAYS_AGO_POST)
                (queue / "img" / "otter.jpg").write_bytes(OTTER_BYTES)
                (queue / "posts" / "2026-12-08-heron.txt").write_bytes(TOMORROW_POST)
                (queue / "img" / "heron.jpg").write_bytes(HERON_BYTES)
                _empty_blog(blog)
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                released = release(queue, blog, now, backfill=backfill)

                self.assertEqual(released, expected)
                self.assertEqual(_blog_files(blog), expected_files)

    def test_the_catch_up_window_edge_respects_the_release_time(self):
        nothing = Released(released=(), unchanged=(), held=(), images=())
        edge = Released(
            released=("posts/2026-12-05-river.txt",),
            unchanged=(),
            held=(("posts/2026-12-04-otter.txt", date(2026, 12, 4)),),
            images=("river.jpg",),
        )
        cases = (
            (datetime(2026, 12, 7, 5, 50, tzinfo=PACIFIC), nothing, []),
            (
                datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC),
                edge,
                ["notes/img/river.jpg", "posts/2026-12-05-river.txt"],
            ),
        )
        for now, expected, expected_files in cases:
            with self.subTest(now=now.isoformat()), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-05-river.txt", TWO_DAYS_AGO_POST)
                (queue / "posts" / "2026-12-04-otter.txt").write_bytes(THREE_DAYS_AGO_POST)
                (queue / "img" / "otter.jpg").write_bytes(OTTER_BYTES)
                _empty_blog(blog)

                released = release(queue, blog, now)

                self.assertEqual(released, expected)
                self.assertEqual(_blog_files(blog), expected_files)

    def test_any_invalid_queued_post_raises_release_error_with_sorted_problems_and_copies_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            queue, blog = Path(temp, "queue"), Path(temp, "blog")
            _queue_with_post(queue, "2026-12-07-a-river.txt")
            bad_date = TODAY_POST.replace(b"date: 2026-12-07", b"date: 2026-12-7")
            (queue / "posts" / "2026-12-07-crane.txt").write_bytes(bad_date)
            unknown_key = TOMORROW_POST.replace(b"title:", b"titel:")
            (queue / "posts" / "2026-12-08-heron.txt").write_bytes(unknown_key)
            _empty_blog(blog)
            now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

            with self.assertRaises(ReleaseError) as raised:
                release(queue, blog, now)

            self.assertEqual(
                raised.exception.errors,
                (
                    "queue/posts/2026-12-07-crane.txt: invalid date '2026-12-7'",
                    "queue/posts/2026-12-08-heron.txt: unknown header key 'titel'",
                ),
            )
            self.assertEqual(_blog_files(blog), [])

    def test_drafts_and_non_txt_queue_files_are_never_read(self):
        with tempfile.TemporaryDirectory() as temp:
            queue, blog = Path(temp, "queue"), Path(temp, "blog")
            _queue_with_post(queue)
            (queue / "drafts" / "sub").mkdir(parents=True)
            (queue / "drafts" / "half-written.txt").write_bytes(b"titel: Half Wr\xffitten\n")
            (queue / "drafts" / "sub" / "x.txt").write_bytes(b"date: someday\n")
            (queue / "posts" / "notes.md").write_bytes(b"slug: river-crossing\nnot a post\n")
            _empty_blog(blog)
            now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

            released = release(queue, blog, now)

            self.assertEqual(released.released, ("posts/river-crossing.txt",))
            self.assertEqual(_blog_files(blog), ["notes/img/river.jpg", "posts/river-crossing.txt"])
            self.assertEqual(_files_holding(blog, [b"Half Wr", b"someday", b"not a post"]), [])

    def test_duplicate_slugs_anywhere_in_the_queue_raise_release_error_naming_both_and_copy_nothing(self):
        clash = (
            "queue/posts/2026-12-07-a-river.txt: slug 'river-crossing'"
            " also used by queue/posts/2026-12-08-b-river.txt"
        )
        bad_date = "queue/posts/2026-12-09-crane.txt: invalid date '2026-12-9'"
        cases = (
            ("one clash", {}, (clash,)),
            (
                "clash and a later parse problem",
                {"2026-12-09-crane.txt": CRANE_BAD_DATE_POST},
                (clash, bad_date),
            ),
        )
        for label, extra_posts, expected in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-07-a-river.txt")
                (queue / "posts" / "2026-12-08-b-river.txt").write_bytes(TOMORROW_TITLE_SLUG_CLASH_POST)
                (queue / "img" / "heron.jpg").write_bytes(HERON_BYTES)
                for file_name, post in extra_posts.items():
                    (queue / "posts" / file_name).write_bytes(post)
                _empty_blog(blog)
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                with self.assertRaises(ReleaseError) as raised:
                    release(queue, blog, now)

                self.assertEqual(raised.exception.errors, expected)
                self.assertEqual(_blog_files(blog), [])

    def test_a_due_post_whose_image_is_not_a_file_in_queue_img_raises_release_error_and_copies_nothing(self):
        not_a_file = ("queue/posts/2026-12-07-b-heron.txt: image 'heron.jpg' is not a file in queue/img",)
        cases = (
            ("missing", lambda image, outside: None),
            ("symlink outside queue/img", lambda image, outside: image.symlink_to(outside)),
            ("directory", lambda image, outside: image.mkdir()),
        )
        for label, make_image in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-07-a-river.txt")
                (queue / "posts" / "2026-12-07-b-heron.txt").write_bytes(TODAY_HERON_POST)
                (queue / "posts" / "2026-12-08-c-crane.txt").write_bytes(TOMORROW_CRANE_POST)
                outside = Path(temp, "outside.jpg")
                outside.write_bytes(HERON_BYTES)
                make_image(queue / "img" / "heron.jpg", outside)
                _empty_blog(blog)
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                with self.assertRaises(ReleaseError) as raised:
                    release(queue, blog, now)

                self.assertEqual(raised.exception.errors, not_a_file)
                self.assertEqual(_blog_files(blog), [])

    def test_a_due_post_sharing_an_image_with_a_post_not_yet_due_raises_release_error_and_copies_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            queue, blog = Path(temp, "queue"), Path(temp, "blog")
            _queue_with_post(queue, "2026-12-07-a-river.txt", TODAY_POST.replace(b"river.jpg", b"x.jpg"))
            tomorrow = TOMORROW_POST.replace(b"heron.jpg", b"x.jpg")
            (queue / "posts" / "2026-12-08-b-heron.txt").write_bytes(tomorrow)
            (queue / "img" / "x.jpg").write_bytes(IMAGE_BYTES)
            _empty_blog(blog)
            now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

            with self.assertRaises(ReleaseError) as raised:
                release(queue, blog, now)

            self.assertEqual(
                raised.exception.errors,
                ("queue/posts/2026-12-07-a-river.txt: image 'x.jpg' is also used by a post not yet due",),
            )
            self.assertEqual(_blog_files(blog), [])

    def test_a_post_days_ahead_sharing_a_due_image_fails_the_run_and_a_held_post_sharing_one_does_not(self):
        due = "posts/2026-12-07-a-river.txt"
        held = "posts/2026-11-07-otter.txt"
        cases = (
            (
                "five days ahead",
                "posts/2026-12-12-b-heron.txt",
                FIVE_DAYS_AHEAD_X_POST,
                ("queue/posts/2026-12-07-a-river.txt: image 'x.jpg' is also used by a post not yet due",),
                {},
            ),
            (
                "held",
                held,
                RELEASED_X_POST,
                Released((due,), (), ((held, date(2026, 11, 7)),), ("x.jpg",)),
                {due: TODAY_X_POST, "notes/img/x.jpg": IMAGE_BYTES},
            ),
        )
        for label, sharer, sharer_post, expected, blog_after in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-07-a-river.txt", TODAY_X_POST)
                (queue / sharer).write_bytes(sharer_post)
                (queue / "img" / "x.jpg").write_bytes(IMAGE_BYTES)
                _empty_blog(blog)
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                outcome = _outcome_or_errors(queue, blog, now)

                self.assertEqual(outcome, expected)
                self.assertEqual(_blog_contents(blog), blog_after)

    def test_a_different_blog_image_is_overwritten_only_when_a_blog_post_names_it(self):
        would_overwrite = ("queue/posts/2026-12-07-a-river.txt: would overwrite notes/img/x.jpg",)
        released = ("posts/2026-12-07-a-river.txt",)
        hand_built = {"notes/img/x.jpg": HAND_BUILT_BYTES}
        named = {**hand_built, "posts/2026-11-07-otter.txt": RELEASED_X_POST}
        unparseable = {**hand_built, "posts/2026-11-07-otter.txt": UNPARSEABLE_X_POST}
        identical = {"notes/img/x.jpg": IMAGE_BYTES}
        cases = (
            ("hand-built image", hand_built, would_overwrite, hand_built),
            (
                "image named by a released post",
                named,
                released,
                {**named, "notes/img/x.jpg": IMAGE_BYTES, "posts/2026-12-07-a-river.txt": TODAY_X_POST},
            ),
            ("unparseable blog post names nothing", unparseable, would_overwrite, unparseable),
            ("identical image", identical, released, {**identical, "posts/2026-12-07-a-river.txt": TODAY_X_POST}),
        )
        for label, blog_before, expected, blog_after in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-07-a-river.txt", TODAY_X_POST)
                (queue / "img" / "x.jpg").write_bytes(IMAGE_BYTES)
                _empty_blog(blog)
                for name, content in blog_before.items():
                    (blog / name).write_bytes(content)
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                outcome = _released_or_errors(queue, blog, now)

                self.assertEqual(outcome, expected)
                self.assertEqual(_blog_contents(blog), blog_after)

    def test_a_missing_queue_image_keeps_the_not_a_file_line_and_a_blog_image_that_is_a_directory_or_symlink_is_refused_before_any_write(self):
        not_in_queue = ("queue/posts/2026-12-07-a-river.txt: image 'x.jpg' is not a file in queue/img",)
        not_regular = ("queue/posts/2026-12-07-a-river.txt: image 'x.jpg' is not a regular file in notes/img",)
        cases = (
            ("missing queue image, different blog image", False, _hand_built_blog_image, not_in_queue),
            ("blog image a directory", True, _blog_image_directory_named_by_a_post, not_regular),
            ("blog image a symlink outside the blog", True, _blog_image_symlink_outside_named_by_a_post, not_regular),
            ("blog image a symlink inside notes/img", True, _blog_image_symlink_inside_notes_img, not_regular),
            ("blog image a dangling symlink", True, _blog_image_dangling_symlink_named_by_a_post, not_regular),
        )
        for label, queue_has_image, make_blog_image, expected in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog, outside = Path(temp, "queue"), Path(temp, "blog"), Path(temp, "outside.jpg")
                _queue_with_post(queue, "2026-12-07-a-river.txt", TODAY_X_POST)
                _write_if(queue_has_image, queue / "img" / "x.jpg", IMAGE_BYTES)
                _empty_blog(blog)
                outside.write_bytes(OTTER_BYTES)
                make_blog_image(blog, outside)
                before = _snapshot(Path(temp))
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                outcome = _outcome_or_errors(queue, blog, now)

                self.assertEqual((outcome, _snapshot(Path(temp))), (expected, before))

    def test_two_due_posts_naming_the_same_image_list_it_once_and_the_second_due_posts_blog_image_check_still_fires(self):
        river, heron = "posts/2026-12-07-a-river.txt", "posts/2026-12-07-b-heron.txt"
        heron_x, heron_y = TODAY_HERON_POST.replace(b"heron.jpg", b"x.jpg"), TODAY_HERON_POST.replace(b"heron.jpg", b"y.jpg")
        cases = (
            (
                "two due posts share x.jpg",
                heron_x,
                (),
                Released((river, heron), (), (), ("x.jpg",)),
                {river: TODAY_X_POST, heron: heron_x, "notes/img/x.jpg": IMAGE_BYTES},
            ),
            (
                "second due post's blog image a directory",
                heron_y,
                ("y.jpg",),
                ("queue/posts/2026-12-07-b-heron.txt: image 'y.jpg' is not a regular file in notes/img",),
                {},
            ),
        )
        for label, heron_post, blog_image_dirs, expected, blog_after in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-07-a-river.txt", TODAY_X_POST)
                (queue / heron).write_bytes(heron_post)
                (queue / "img" / "x.jpg").write_bytes(IMAGE_BYTES)
                (queue / "img" / "y.jpg").write_bytes(HERON_BYTES)
                _empty_blog(blog)
                _make_dirs(blog / "notes" / "img", blog_image_dirs)
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                outcome = _outcome_or_errors(queue, blog, now)

                self.assertEqual((outcome, _blog_contents(blog)), (expected, blog_after))

    def test_an_edited_released_post_is_updated_and_an_identical_one_is_listed_unchanged_and_not_rewritten(self):
        name = "posts/2026-12-07-a-river.txt"
        old_ns = 1_000_000_000 * 10**9
        cases = (
            ("identical", TODAY_X_POST, IMAGE_BYTES, Released((), (name,), (), ()), (True, True)),
            ("edited", EDITED_X_POST, HAND_BUILT_BYTES, Released((name,), (), (), ("x.jpg",)), (False, False)),
        )
        for label, blog_post, blog_image, expected, expected_kept in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-07-a-river.txt", TODAY_X_POST)
                (queue / "img" / "x.jpg").write_bytes(IMAGE_BYTES)
                _empty_blog(blog)
                targets = (blog / name, blog / "notes" / "img" / "x.jpg")
                _write_dated(zip(targets, (blog_post, blog_image)), old_ns)
                now = datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC)

                released = release(queue, blog, now)

                self.assertEqual(released, expected)
                self.assertEqual(_blog_contents(blog), {name: TODAY_X_POST, "notes/img/x.jpg": IMAGE_BYTES})
                self.assertEqual(_still_dated(targets, old_ns), expected_kept)


def _six_seventeen_on_december_7_in(tz):
    return datetime(2026, 12, 7, 6, 17, tzinfo=tz)


def _river_and_otter(queue):
    _queue_with_post(queue, "2026-12-05-river.txt", TWO_DAYS_AGO_POST)
    (queue / "posts" / "2026-11-07-otter.txt").write_bytes(THIRTY_DAYS_AGO_POST)
    (queue / "img" / "otter.jpg").write_bytes(OTTER_BYTES)


def _two_invalid_posts(queue):
    _queue_with_post(queue, "2026-12-07-a-river.txt")
    bad_date = TODAY_POST.replace(b"date: 2026-12-07", b"date: 2026-12-7")
    (queue / "posts" / "2026-12-07-crane.txt").write_bytes(bad_date)
    (queue / "posts" / "2026-12-08-heron.txt").write_bytes(TOMORROW_POST.replace(b"title:", b"titel:"))


def _run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class ReleaseCliTest(unittest.TestCase):
    def test_the_cli_prints_released_held_or_nothing_due_and_errors_on_stderr_with_exit_0_or_1(self):
        at_0617 = ["--now", "2026-12-07T06:17:00-08:00"]
        cases = (
            (
                "a release and a held post",
                _river_and_otter,
                at_0617,
                (
                    0,
                    "released posts/2026-12-05-river.txt\n"
                    "held: posts/2026-11-07-otter.txt dated 2026-11-07; run with backfill to release\n",
                    "",
                ),
            ),
            (
                "backfill",
                _river_and_otter,
                [*at_0617, "--backfill"],
                (0, "released posts/2026-11-07-otter.txt\nreleased posts/2026-12-05-river.txt\n", ""),
            ),
            (
                "invalid queue",
                _two_invalid_posts,
                at_0617,
                (
                    1,
                    "",
                    "queue/posts/2026-12-07-crane.txt: invalid date '2026-12-7'\n"
                    "queue/posts/2026-12-08-heron.txt: unknown header key 'titel'\n",
                ),
            ),
            ("nothing due", _queue_with_post, ["--now", "2026-12-07T05:17:00-08:00"], (0, "nothing due\n", "")),
            ("default now is Pacific", _queue_with_post, [], (0, "released posts/river-crossing.txt\n", "")),
        )
        for label, make_queue, extra_args, expected in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                make_queue(queue)
                _empty_blog(blog)

                with mock.patch("release.clock", _six_seventeen_on_december_7_in):
                    outcome = _run_main(["--queue", str(queue), "--blog", str(blog), *extra_args])

                self.assertEqual(outcome, expected)

    def test_a_copy_failure_partway_exits_2_naming_the_post_and_the_reason_on_stderr(self):
        river_files = ["notes/img/river.jpg", "posts/2026-12-07-a-river.txt"]
        cases = (
            ("post copy fails", "2026-12-07-b-heron.txt", river_files),
            ("image copy fails", "heron.jpg", [*river_files, "posts/2026-12-07-b-heron.txt"]),
        )
        for label, failing_file, copied in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                queue, blog = Path(temp, "queue"), Path(temp, "blog")
                _queue_with_post(queue, "2026-12-07-a-river.txt")
                (queue / "posts" / "2026-12-07-b-heron.txt").write_bytes(TODAY_HERON_POST)
                (queue / "img" / "heron.jpg").write_bytes(HERON_BYTES)
                _empty_blog(blog)

                with mock.patch("release.shutil.copyfile", _disk_full_when_writing(failing_file)):
                    outcome = _run_main(["--queue", str(queue), "--blog", str(blog), "--now", "2026-12-07T06:17:00-08:00"])

                self.assertEqual(
                    (outcome, _blog_files(blog)),
                    ((2, "", "posts/2026-12-07-b-heron.txt: copy failed: No space left on device\n"), copied),
                )


def _disk_full_when_writing(file_name):
    real_copyfile = shutil.copyfile

    def copyfile(source, target):
        if Path(target).name == file_name:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real_copyfile(source, target)

    return copyfile


def _contract_post(title, day, slug, image):
    return f"title: {title}\ndate: {day}\nslug: {slug}\nimage: {image}\nalt: {title}\n\nBody.\n".encode()


CONTRACT_POSTS = (
    ("2026-11-07-otter.txt", _contract_post("Otter Tracks", "2026-11-07", "otter-tracks", "otter.jpg"), False),
    ("2026-11-08-wren.txt", _contract_post("Wren Song", "2026-11-08", "wren-song", "wren.jpg"), False),
    ("2026-12-06-a-river.txt", _contract_post("River Crossing", "2026-12-06", "river-crossing", "z.jpg"), False),
    ("2026-12-07-b-heron.txt", _contract_post("Heron Morning", "2026-12-07", "heron-morning", "a.jpg"), False),
    ("2026-12-07-c-crane.txt", _contract_post("Crane Flight", "2026-12-07", "crane-flight", "crane.jpg"), True),
    ("2026-12-07-d-elk.txt", _contract_post("Elk Crossing", "2026-12-07", "elk-crossing", "elk.jpg"), True),
)
CONTRACT_IMAGES = ("z.jpg", "a.jpg", "crane.jpg", "elk.jpg")
CONTRACT_RELEASED = Released(
    released=("posts/2026-12-06-a-river.txt", "posts/2026-12-07-b-heron.txt"),
    unchanged=("posts/2026-12-07-c-crane.txt", "posts/2026-12-07-d-elk.txt"),
    held=(("posts/2026-11-07-otter.txt", date(2026, 11, 7)), ("posts/2026-11-08-wren.txt", date(2026, 11, 8))),
    images=("a.jpg", "z.jpg"),
)
CONTRACT_STDOUT = (
    "released posts/2026-12-06-a-river.txt\n"
    "released posts/2026-12-07-b-heron.txt\n"
    "held: posts/2026-11-07-otter.txt dated 2026-11-07; run with backfill to release\n"
    "held: posts/2026-11-08-wren.txt dated 2026-11-08; run with backfill to release\n"
)
CONTRACT_TYPES = {
    "released": tuple[str, ...],
    "unchanged": tuple[str, ...],
    "held": tuple[tuple[str, date], ...],
    "images": tuple[str, ...],
}
AT_0617 = ["--now", "2026-12-07T06:17:00-08:00"]
NOT_A_TIME = "argument --now: invalid fromisoformat value: 'yesterday'"


def _contract_trees(temp):
    queue, blog = Path(temp, "queue"), Path(temp, "blog")
    (queue / "posts").mkdir(parents=True)
    (queue / "img").mkdir()
    _empty_blog(blog)
    for name, text, already_released in CONTRACT_POSTS:
        (queue / "posts" / name).write_bytes(text)
        _write_if(already_released, blog / "posts" / name, text)
    for image in CONTRACT_IMAGES:
        (queue / "img" / image).write_bytes(image.encode())
        _write_if(image in ("crane.jpg", "elk.jpg"), blog / "notes" / "img" / image, image.encode())
    return queue, blog


def _write_if(wanted, path, content):
    if wanted:
        path.write_bytes(content)


def _contract_release():
    with tempfile.TemporaryDirectory() as temp:
        return release(*_contract_trees(temp), datetime(2026, 12, 7, 6, 17, tzinfo=PACIFIC))


def _contract_cli(extra_args, add_to_queue=None, copyfile=shutil.copyfile):
    with tempfile.TemporaryDirectory() as temp:
        queue, blog = _contract_trees(temp)
        if add_to_queue:
            (queue / "posts" / "2026-12-09-crane.txt").write_bytes(add_to_queue)
        with mock.patch("release.shutil.copyfile", copyfile):
            return _run_main(["--queue", str(queue), "--blog", str(blog), *extra_args])


def _usage_error(argv, message):
    err = io.StringIO()
    with redirect_stderr(err), redirect_stdout(io.StringIO()):
        code = _exit_code_of(argv)
    return code, err.getvalue().startswith("usage:"), err.getvalue().endswith(f"error: {message}\n")


def _exit_code_of(argv):
    try:
        return main(argv)
    except SystemExit as stop:
        return stop.code


def _assignment_error(target, attribute):
    try:
        setattr(target, attribute, ())
    except (FrozenInstanceError, AttributeError) as error:
        return type(error)
    return None


class ReleaseContractTest(unittest.TestCase):
    def test_released_release_error_and_cli_lines_and_exit_codes_hold_the_pinned_contract(self):
        error = ReleaseError(["queue/posts/b.txt: late", "queue/posts/a.txt: early"])

        outcome = _contract_release()

        with self.subTest("Released fields, types and sorted values"):
            self.assertEqual(outcome, CONTRACT_RELEASED)
            self.assertEqual([field.name for field in fields(Released)], list(CONTRACT_TYPES))
            self.assertEqual(get_type_hints(Released), CONTRACT_TYPES)
        with self.subTest("every field a tuple, held entries (str, date)"):
            self.assertEqual({type(getattr(outcome, name)) for name in CONTRACT_TYPES}, {tuple})
            self.assertEqual({tuple(map(type, entry)) for entry in outcome.held}, {(str, date)})
        with self.subTest("Released is frozen"):
            self.assertIs(_assignment_error(outcome, "images"), FrozenInstanceError)
        with self.subTest("ReleaseError.errors is a sorted read-only tuple"):
            self.assertEqual(error.errors, ("queue/posts/a.txt: early", "queue/posts/b.txt: late"))
            self.assertIs(_assignment_error(error, "errors"), AttributeError)
        with self.subTest("CopyError message"):
            self.assertEqual(str(CopyError("posts/x.txt", "Disk full")), "posts/x.txt: copy failed: Disk full")
        with self.subTest("exit 0: released and held lines on stdout"):
            self.assertEqual(_contract_cli(AT_0617), (0, CONTRACT_STDOUT, ""))
        with self.subTest("exit 1: validation problems on stderr"):
            self.assertEqual(
                _contract_cli(AT_0617, add_to_queue=CRANE_BAD_DATE_POST),
                (1, "", "queue/posts/2026-12-09-crane.txt: invalid date '2026-12-9'\n"),
            )
        with self.subTest("exit 2: a copy failure on stderr"):
            self.assertEqual(
                _contract_cli(AT_0617, copyfile=_disk_full_when_writing("a.jpg")),
                (2, "", "posts/2026-12-07-b-heron.txt: copy failed: No space left on device\n"),
            )
        with self.subTest("a usage error (missing --queue or --blog, a bad --now) exits 1 with usage, never 2"):
            self.assertEqual(
                [
                    _usage_error(["--blog", "b"], "the following arguments are required: --queue"),
                    _usage_error(["--queue", "q"], "the following arguments are required: --blog"),
                    _usage_error(["--queue", "q", "--blog", "b", "--now", "yesterday"], NOT_A_TIME),
                ],
                [(1, True, True)] * 3,
            )


RECORD_TIMING = {
    "started": "2026-12-07T06:17:00-08:00",
    "finished": "2026-12-07T06:17:02.500000-08:00",
    "duration_seconds": 2.5,
}
RELEASED_RECORD = {
    "schema": 1,
    "outcome": "released",
    "released": ["posts/2026-12-06-a-river.txt", "posts/2026-12-07-b-heron.txt"],
    "unchanged": ["posts/2026-12-07-c-crane.txt", "posts/2026-12-07-d-elk.txt"],
    "held": [
        {"path": "posts/2026-11-07-otter.txt", "date": "2026-11-07"},
        {"path": "posts/2026-11-08-wren.txt", "date": "2026-11-08"},
    ],
    "images": ["a.jpg", "z.jpg"],
    "errors": [],
    **RECORD_TIMING,
}
INVALID_QUEUE_LINE = "queue/posts/2026-12-09-crane.txt: invalid date '2026-12-9'"
COPY_FAILED_LINE = "posts/2026-12-07-b-heron.txt: copy failed: No space left on device"


def _empty_record(outcome, errors):
    lists = {"released": [], "unchanged": [], "held": [], "images": []}
    return {"schema": 1, "outcome": outcome, **lists, "errors": errors, **RECORD_TIMING}


def _ticking_clock(*readings):
    times = iter(datetime.fromisoformat(reading) for reading in readings)
    return lambda tz: next(times).astimezone(tz)


def _recorded_run(record, now="2026-12-07T06:17:00-08:00", **cli_options):
    with mock.patch("release.clock", _ticking_clock(RECORD_TIMING["started"], RECORD_TIMING["finished"])):
        outcome = _contract_cli(["--now", now, "--record", str(record)], **cli_options)
    return outcome, json.loads(record.read_text(encoding="utf-8")) if record.is_file() else None


class ReleaseRecordTest(unittest.TestCase):
    def test_record_path_gets_a_json_run_record_every_run_and_never_changes_the_exit_code(self):
        cases = (
            ("released", "run.json", {}, ((0, CONTRACT_STDOUT, ""), RELEASED_RECORD)),
            (
                "nothing due before 06:00",
                "run.json",
                {"now": "2026-12-07T05:17:00-08:00"},
                ((0, "nothing due\n", ""), _empty_record("nothing due", [])),
            ),
            (
                "invalid queue, exit 1",
                "run.json",
                {"add_to_queue": CRANE_BAD_DATE_POST},
                ((1, "", f"{INVALID_QUEUE_LINE}\n"), _empty_record("invalid queue", [INVALID_QUEUE_LINE])),
            ),
            (
                "copy failed, exit 2",
                "run.json",
                {"copyfile": _disk_full_when_writing("a.jpg")},
                ((2, "", f"{COPY_FAILED_LINE}\n"), _empty_record("copy failed", [COPY_FAILED_LINE])),
            ),
            (
                "record path is a directory: not written, exit 0 kept",
                ".",
                {},
                ((0, CONTRACT_STDOUT, "{record}: record not written: Is a directory\n"), None),
            ),
        )
        for label, record_name, cli_options, expected in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                record = Path(temp, record_name)

                outcome = _recorded_run(record, **cli_options)

                (code, stdout, stderr), contents = expected
                self.assertEqual(outcome, ((code, stdout, stderr.format(record=record)), contents))


def _remove(*parts):
    return lambda temp: shutil.rmtree(Path(temp, *parts))


def _file_instead(*folders):
    def replace(temp):
        for parts in folders:
            shutil.rmtree(Path(temp, *parts))
            Path(temp, *parts).write_bytes(b"not a folder")

    return replace


def _remove_all(*removals):
    def remove(temp):
        for removal in removals:
            removal(temp)

    return remove


def _tree(root):
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*"))


def _input_run(temp, break_input, now):
    queue, blog, record = Path(temp, "queue"), Path(temp, "blog"), Path(temp, "run.json")
    _queue_with_post(queue, "2026-12-07-a-river.txt")
    _empty_blog(blog)
    break_input(temp)
    before = _tree(Path(temp))
    code, stdout, stderr = _run_main(["--queue", str(queue), "--blog", str(blog), "--now", now, "--record", str(record)])
    written = json.loads(record.read_text(encoding="utf-8"))
    errors = [line.replace(temp, "{temp}") for line in written["errors"]]
    made = [path for path in _tree(Path(temp)) if path not in before]
    return (code, stdout, stderr.replace(temp, "{temp}")), (written["outcome"], errors), record_problems(written), made


def _invalid_input(*errors):
    return (1, "", "".join(f"{line}\n" for line in errors)), ("invalid input", list(errors)), [], ["run.json"]


AT_0517 = "2026-12-07T05:17:00-08:00"
NO_BLOG_POSTS_OR_IMG = _remove_all(_remove("blog", "posts"), _remove("blog", "notes", "img"))
FIRST_RELEASE_MADE = [
    "blog/notes/img",
    "blog/notes/img/river.jpg",
    "blog/posts",
    "blog/posts/2026-12-07-a-river.txt",
    "run.json",
]


class ReleaseInputTest(unittest.TestCase):
    def test_a_missing_or_wrong_kind_input_folder_exits_1_naming_it_before_any_write_and_blog_posts_and_notes_img_are_made_on_first_use(self):
        at_0617 = "2026-12-07T06:17:00-08:00"
        cases = (
            ("--queue missing", _remove("queue"), at_0617, _invalid_input("{temp}/queue: missing")),
            ("queue/posts missing", _remove("queue", "posts"), at_0617, _invalid_input("{temp}/queue/posts: missing")),
            ("queue/posts a file", _file_instead(("queue", "posts")), at_0617, _invalid_input("{temp}/queue/posts: not a directory")),
            ("--blog missing", _remove("blog"), at_0617, _invalid_input("{temp}/blog: missing")),
            ("blog/notes missing", _remove("blog", "notes"), at_0617, _invalid_input("{temp}/blog/notes: missing")),
            (
                "blog/posts and blog/notes/img files",
                _file_instead(("blog", "posts"), ("blog", "notes", "img")),
                at_0617,
                _invalid_input("{temp}/blog/notes/img: not a directory", "{temp}/blog/posts: not a directory"),
            ),
            (
                "queue and blog missing before 06:00",
                _remove_all(_remove("queue"), _remove("blog")),
                AT_0517,
                _invalid_input("{temp}/blog: missing", "{temp}/queue: missing"),
            ),
            (
                "first release makes blog/posts and blog/notes/img",
                NO_BLOG_POSTS_OR_IMG,
                at_0617,
                ((0, "released posts/2026-12-07-a-river.txt\n", ""), ("released", []), [], FIRST_RELEASE_MADE),
            ),
            (
                "nothing due makes no folder",
                NO_BLOG_POSTS_OR_IMG,
                AT_0517,
                ((0, "nothing due\n", ""), ("nothing due", []), [], ["run.json"]),
            ),
        )
        for label, break_input, now, expected in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                outcome = _input_run(temp, break_input, now)

                self.assertEqual(outcome, expected)


NO_OFFSET = "argument --now: must include a UTC offset, e.g. 2026-12-07T06:17:00-08:00"
RIVER_RELEASED = ["notes/img/river.jpg", "posts/2026-12-07-a-river.txt"]


def _now_run(temp, now):
    queue, blog, record = Path(temp, "queue"), Path(temp, "blog"), Path(temp, "run.json")
    _queue_with_post(queue, "2026-12-07-a-river.txt")
    _empty_blog(blog)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = _exit_code_of(["--queue", str(queue), "--blog", str(blog), "--now", now, "--record", str(record)])
    written = json.loads(record.read_text(encoding="utf-8"))["outcome"] if record.is_file() else None
    return code, out.getvalue(), _usage_message(err.getvalue()), written, _blog_files(blog)


def _usage_message(stderr):
    return stderr.startswith("usage:"), stderr.rpartition("error: ")[2]


class ReleaseNowTest(unittest.TestCase):
    def test_a_now_without_a_utc_offset_is_a_usage_error_with_no_record_and_z_or_an_offset_is_accepted(self):
        released = (0, "released posts/2026-12-07-a-river.txt\n", (False, ""), "released", RIVER_RELEASED)
        cases = (
            (
                "no offset: usage error, no record, nothing copied",
                "2026-12-07T06:17:00",
                (1, "", (True, f"{NO_OFFSET}\n"), None, []),
            ),
            ("Z is UTC: 14:17Z is 06:17 Pacific", "2026-12-07T14:17:00Z", released),
            ("Z is UTC: 13:17Z is 05:17 Pacific", "2026-12-07T13:17:00Z", (0, "nothing due\n", (False, ""), "nothing due", [])),
            ("-08:00 accepted", "2026-12-07T06:17:00-08:00", released),
        )
        for label, now, expected in cases:
            with self.subTest(label), tempfile.TemporaryDirectory() as temp:
                outcome = _now_run(temp, now)

                self.assertEqual(outcome, expected)


class ReleaseCrashTest(unittest.TestCase):
    def test_an_unexpected_exception_still_writes_a_crashed_run_record_that_validates_and_is_re_raised(self):
        boom = RuntimeError("boom")
        with tempfile.TemporaryDirectory() as temp:
            record = Path(temp, "run.json")

            with mock.patch("release.release", side_effect=boom), self.assertRaises(RuntimeError) as raised:
                _recorded_run(record)

            written = json.loads(record.read_text(encoding="utf-8"))
        expected_record = _empty_record("crashed", ["RuntimeError: boom"])
        self.assertEqual((raised.exception, written, record_problems(written)), (boom, expected_record, []))


if __name__ == "__main__":
    unittest.main()
