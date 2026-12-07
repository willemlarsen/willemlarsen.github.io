import tempfile
import unittest
from pathlib import Path

from smoke import smoke

BASE_URL = "https://willemlarsen.github.io"
NOTE_BYTES = b"<!doctype html><title>River Crossing</title>\n"
STALE_NOTE_BYTES = b"<!doctype html><title>River Crossing (old)</title>\n"
INDEX_BYTES = b"<!doctype html><title>Notes</title>\n"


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

            not_live = smoke(wrote, blog, BASE_URL, rounds=20, interval=30, fetch=pages.fetch, sleep=pages.sleep)

            self.assertEqual(not_live, ())
            self.assertEqual(pages.fetched, [note_url, index_url, note_url, note_url])
            self.assertEqual(pages.slept, [30, 30])


if __name__ == "__main__":
    unittest.main()
