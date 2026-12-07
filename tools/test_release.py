import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from release import Released, release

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
IMAGE_BYTES = b"\xff\xd8\xff\xd9"
HERON_BYTES = b"\xff\xd8heron\xff\xd9"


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


if __name__ == "__main__":
    unittest.main()
