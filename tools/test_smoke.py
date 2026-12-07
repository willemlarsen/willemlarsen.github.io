import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from smoke import Polling, main, smoke

BASE_URL = "https://willemlarsen.github.io"
NOTE_BYTES = b"<!doctype html><title>River Crossing</title>\n"
STALE_NOTE_BYTES = b"<!doctype html><title>River Crossing (old)</title>\n"
INDEX_BYTES = b"<!doctype html><title>Notes</title>\n"
PAGES = {"river-crossing.html": NOTE_BYTES, "index.html": INDEX_BYTES}


class _FakePages:
    def __init__(self, live_bytes, late_url, early_responses):
        self.live_bytes = live_bytes
        self.late_url = late_url
        self.early_responses = list(early_responses)
        self.fetched = []
        self.slept = []

    def fetch(self, url):
        self.fetched.append(url)
        if url == self.late_url and self.early_responses:
            return self.early_responses.pop(0)
        return 200, self.live_bytes[url]

    def sleep(self, seconds):
        self.slept.append(seconds)


class SmokeTest(unittest.TestCase):
    def test_polls_each_written_page_until_live_with_the_committed_bytes_and_stops_when_all_are_live(self):
        with tempfile.TemporaryDirectory() as temp:
            blog = Path(temp)
            (blog / "notes").mkdir()
            (blog / "notes" / "river-crossing.html").write_bytes(NOTE_BYTES)
            (blog / "notes" / "index.html").write_bytes(INDEX_BYTES)
            note_url = BASE_URL + "/notes/river-crossing.html"
            index_url = BASE_URL + "/notes/index.html"
            early = [(404, b"Not Found"), (200, STALE_NOTE_BYTES)]
            pages = _FakePages({note_url: NOTE_BYTES, index_url: INDEX_BYTES}, note_url, early)
            wrote = ["wrote notes/river-crossing.html", "wrote notes/index.html"]
            polling = Polling(rounds=20, interval=30, sleep=pages.sleep)

            not_live = smoke(wrote, blog, BASE_URL, fetch=pages.fetch, polling=polling)

            self.assertEqual(not_live, ())
            self.assertEqual(pages.fetched, [note_url, index_url, note_url, note_url])
            self.assertEqual(pages.slept, [30, 30])


class SmokeCliTest(unittest.TestCase):
    def _run(self, temp, live_urls, wrote_text):
        blog = Path(temp)
        (blog / "notes").mkdir()
        for name, content in PAGES.items():
            (blog / "notes" / name).write_bytes(content)
        wrote = blog / "wrote.txt"
        wrote.write_text(wrote_text, encoding="utf-8")
        fetched = []
        slept = []

        def fetch(url):
            fetched.append(url)
            if url in live_urls:
                return 200, PAGES[url.rsplit("/", 1)[1]]
            return 404, b"Not Found"

        argv = ["--blog", temp, "--wrote", str(wrote), "--base-url", BASE_URL, "--rounds", "2", "--interval", "7"]
        err = io.StringIO()
        with mock.patch("smoke.fetch", fetch), mock.patch("smoke.sleep", slept.append), redirect_stderr(err):
            exit_code = main(argv)
        return exit_code, err.getvalue(), sorted(fetched), slept

    def test_pages_still_not_live_after_n_rounds_are_each_listed_with_exit_1_and_a_run_that_wrote_nothing_exits_0(self):
        river_url = BASE_URL + "/notes/river-crossing.html"
        index_url = BASE_URL + "/notes/index.html"
        both_wrote = "wrote notes/river-crossing.html\nwrote notes/index.html\n"
        cases = {
            "two pages never live": (
                set(),
                both_wrote,
                (
                    1,
                    "notes/river-crossing.html: not live after 2 rounds\nnotes/index.html: not live after 2 rounds\n",
                    [index_url, index_url, river_url, river_url],
                    [7],
                ),
            ),
            "wrote nothing": (set(), "no changes\n", (0, "", [], [])),
            "one live, one not": (
                {index_url},
                both_wrote,
                (1, "notes/river-crossing.html: not live after 2 rounds\n", [index_url, river_url, river_url], [7]),
            ),
        }
        for name, (live_urls, wrote_text, expected) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as temp:
                outcome = self._run(temp, live_urls, wrote_text)

                self.assertEqual(outcome, expected)


if __name__ == "__main__":
    unittest.main()
