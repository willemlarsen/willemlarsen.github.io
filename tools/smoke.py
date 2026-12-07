import argparse
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from written import written_paths

sleep = time.sleep


def fetch(url):
    raise NotImplementedError(f"no fetch for {url} until the urllib fetch lands")


@dataclass(frozen=True)
class _Site:
    blog_root: Path
    base_url: str
    fetch: Callable

    def is_live(self, path):
        return self.fetch(f"{self.base_url}/{path}") == (200, (self.blog_root / path).read_bytes())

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
    wrote_lines = Path(args.wrote).read_text(encoding="utf-8").splitlines()
    polling = Polling(args.rounds, args.interval, sleep)
    not_live = smoke(wrote_lines, args.blog, args.base_url, fetch=fetch, polling=polling)
    for path in not_live:
        print(f"{path}: not live after {args.rounds} rounds", file=sys.stderr)
    return 1 if not_live else 0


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
