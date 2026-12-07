from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

WROTE = "wrote "


def _written_paths(wrote_lines):
    return [line.removeprefix(WROTE) for line in wrote_lines if line.startswith(WROTE)]


@dataclass(frozen=True)
class _Site:
    blog_root: Path
    base_url: str
    fetch: Callable

    def is_live(self, path):
        return self.fetch(f"{self.base_url}/{path}") == (200, (self.blog_root / path).read_bytes())

    def not_live(self, paths):
        return [path for path in paths if not self.is_live(path)]


def smoke(wrote_lines, blog_root, base_url, *, rounds, interval, fetch, sleep):
    site = _Site(Path(blog_root), base_url, fetch)
    not_live = site.not_live(_written_paths(wrote_lines))
    for _ in range(rounds - 1):
        if not not_live:
            break
        sleep(interval)
        not_live = site.not_live(not_live)
    return tuple(not_live)
