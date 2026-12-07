import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import check_page
import smoke

BASE_URL = "https://willemlarsen.github.io"
OUTSIDE_PAGE = "<!doctype html><html><title>Outside</title></html>\n"


def _run_check_page(blog, wrote):
    return check_page.main(["--blog", str(blog), "--wrote", str(wrote)]), []


def _run_smoke(blog, wrote):
    fetched = []

    def fetch(url):
        fetched.append(url)
        return 404, b"Not Found"

    argv = ["--blog", str(blog), "--wrote", str(wrote), "--base-url", BASE_URL, "--rounds", "2", "--interval", "0"]
    with mock.patch("smoke.fetch", fetch), mock.patch("smoke.sleep", lambda seconds: None):
        exit_code = smoke.main(argv)
    return exit_code, fetched


CASES = (
    ("check_page, missing", _run_check_page, "notes/gone.html", "notes/gone.html: missing\n"),
    ("check_page, outside", _run_check_page, "../outside.html", "../outside.html: outside the blog root\n"),
    ("smoke, missing", _run_smoke, "notes/gone.html", "notes/gone.html: missing\n"),
    ("smoke, outside", _run_smoke, "../outside.html", "../outside.html: outside the blog root\n"),
)


def _tree(temp, path):
    blog = Path(temp) / "blog"
    (blog / "notes").mkdir(parents=True)
    (Path(temp) / "outside.html").write_text(OUTSIDE_PAGE, encoding="utf-8")
    wrote = Path(temp) / "wrote.txt"
    wrote.write_text(f"wrote {path}\n", encoding="utf-8")
    return blog, wrote


class WrittenPathCliTest(unittest.TestCase):
    def test_a_wrote_path_missing_on_disk_or_outside_the_blog_root_is_one_line_exit_1_and_no_traceback_in_check_page_and_smoke(
        self,
    ):
        for name, run, path, expected_stderr in CASES:
            with self.subTest(name), tempfile.TemporaryDirectory() as temp:
                blog, wrote = _tree(temp, path)
                stderr = io.StringIO()

                with contextlib.redirect_stderr(stderr):
                    exit_code, fetched = run(blog, wrote)

                self.assertEqual((exit_code, stderr.getvalue(), fetched), (1, expected_stderr, []))


if __name__ == "__main__":
    unittest.main()
