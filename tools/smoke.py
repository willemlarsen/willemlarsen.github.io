import argparse
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError

from written import written_files, written_paths

sleep = time.sleep
FETCH_TIMEOUT_SECONDS = 20
USER_AGENT = "publishing-desk-smoke"
ALLOWED_SCHEMES = ("http", "https")


def fetch(url):
    if urllib.parse.urlsplit(url).scheme not in ALLOWED_SCHEMES:
        raise ValueError(f"{url}: refusing to fetch, scheme is not http or https")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:  # nosec B310 - scheme checked above
            return response.status, response.read()
    except HTTPError as error:
        with error:
            return error.code, error.read()


@dataclass(frozen=True)
class _Site:
    blog_root: Path
    base_url: str
    fetch: Callable

    def is_live(self, path):
        try:
            answer = self.fetch(f"{self.base_url}/{path}")
        except (OSError, HTTPException):
            return False
        return answer == (200, (self.blog_root / path).read_bytes())

    def not_live(self, paths):
        return [path for path in paths if not self.is_live(path)]


@dataclass(frozen=True)
class Polling:
    rounds: int
    interval: float
    sleep: Callable

    def not_live_after_rounds(self, site, paths):
        not_live = site.not_live(paths)
        for _ in range(self.rounds - 1):
            if not not_live:
                break
            self.sleep(self.interval)
            not_live = site.not_live(not_live)
        return tuple(not_live)


def smoke(wrote_lines, blog_root, base_url, *, fetch, polling):
    return polling.not_live_after_rounds(_Site(Path(blog_root), base_url, fetch), written_paths(wrote_lines))


def main(argv=None):
    args = _arguments(argv)
    written = written_files(Path(args.wrote).read_text(encoding="utf-8").splitlines(), args.blog)
    polling = Polling(args.rounds, args.interval, sleep)
    not_live = polling.not_live_after_rounds(_Site(Path(args.blog), args.base_url, fetch), written.paths)
    problems = [*written.problems, *(f"{path}: not live after {args.rounds} rounds" for path in not_live)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


def _arguments(argv):
    parser = argparse.ArgumentParser(description="Check that each page publish.py wrote is live.")
    parser.add_argument("--blog", required=True)
    parser.add_argument("--wrote", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--interval", type=float, default=30)
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
