import errno
import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from release import Released, ReleaseError, main, release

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
    try:
        return release(queue, blog, now).released
    except ReleaseError as error:
        return error.errors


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


if __name__ == "__main__":
    unittest.main()
