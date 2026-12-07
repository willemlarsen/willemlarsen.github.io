import functools
import io
import socket
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import smoke as smoke_module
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


UNAVAILABLE_PATH = "/notes/unavailable.html"
RAW_ANSWERS = {
    "/notes/cut-short.html": b"HTTP/1.0 200 OK\r\nContent-Length: 1000\r\n\r\n" + NOTE_BYTES,
    "/notes/garbled.html": b"NOT AN HTTP STATUS LINE\r\n\r\n",
}


class _QuietHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path in RAW_ANSWERS:
            self.wfile.write(RAW_ANSWERS[self.path])
            return None
        if self.path != UNAVAILABLE_PATH:
            return super().do_GET()
        self.send_response(503)
        self.send_header("Content-Length", str(len(NOTE_BYTES)))
        self.end_headers()
        self.wfile.write(NOTE_BYTES)
        return None

    def log_message(self, *args):
        pass


def _closed_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class SmokeFetchContractTest(unittest.TestCase):
    def _serve(self, directory):
        handler = functools.partial(_QuietHandler, directory=directory)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def _tree(self, pages):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "notes").mkdir()
        for name, content in pages.items():
            (root / "notes" / name).write_bytes(content)
        return root

    def test_the_real_fetch_returns_status_and_bytes_and_a_network_error_counts_as_not_live_without_crashing(self):
        blog = self._tree(
            {
                "river-crossing.html": NOTE_BYTES,
                "missing.html": NOTE_BYTES,
                "stale.html": NOTE_BYTES,
                "unavailable.html": NOTE_BYTES,
            }
        )
        served = self._tree({"river-crossing.html": NOTE_BYTES, "stale.html": STALE_NOTE_BYTES})
        live_url = self._serve(served)
        closed_url = f"http://127.0.0.1:{_closed_port()}"
        cases = {
            "served with the committed bytes": (live_url, "notes/river-crossing.html", ()),
            "a page that 404s": (live_url, "notes/missing.html", ("notes/missing.html",)),
            "connection refused": (closed_url, "notes/river-crossing.html", ("notes/river-crossing.html",)),
            "served with different bytes": (live_url, "notes/stale.html", ("notes/stale.html",)),
            "a 503 carrying the committed bytes": (live_url, "notes/unavailable.html", ("notes/unavailable.html",)),
        }
        for name, (base_url, path, expected) in cases.items():
            with self.subTest(name):
                polling = Polling(rounds=2, interval=0, sleep=lambda seconds: None)

                not_live = smoke([f"wrote {path}"], blog, base_url, fetch=smoke_module.fetch, polling=polling)

                self.assertEqual(not_live, expected)

    def test_a_cut_short_body_or_a_malformed_status_line_counts_as_not_live_without_crashing(self):
        blog = self._tree({"cut-short.html": NOTE_BYTES, "garbled.html": NOTE_BYTES})
        base_url = self._serve(self._tree({}))
        for name in ("cut-short.html", "garbled.html"):
            with self.subTest(name):
                polling = Polling(rounds=2, interval=0, sleep=lambda seconds: None)

                not_live = smoke([f"wrote notes/{name}"], blog, base_url, fetch=smoke_module.fetch, polling=polling)

                self.assertEqual(not_live, (f"notes/{name}",))


class SmokeFetchSchemeTest(unittest.TestCase):
    def test_a_url_whose_scheme_is_not_http_or_https_raises_value_error_naming_it_and_is_never_opened(self):
        for url in ("file:///etc/passwd", "ftp://willemlarsen.github.io/notes/index.html", "gopher-ish://notes"):
            with self.subTest(url), mock.patch("urllib.request.urlopen") as urlopen:
                with self.assertRaises(ValueError) as raised:
                    smoke_module.fetch(url)

                self.assertIn(url, str(raised.exception))
                urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
