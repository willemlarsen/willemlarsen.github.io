from dataclasses import dataclass
from pathlib import Path

WROTE = "wrote "


def written_paths(wrote_lines):
    return [line.removeprefix(WROTE) for line in wrote_lines if line.startswith(WROTE)]


@dataclass(frozen=True)
class WrittenFiles:
    paths: tuple
    problems: tuple


def _path_problem(blog_root, path):
    target = (blog_root / path).resolve()
    if not target.is_relative_to(blog_root.resolve()):
        return f"{path}: outside the blog root"
    if not target.is_file():
        return f"{path}: missing"
    return None


def written_files(wrote_lines, blog_root):
    checked = [(path, _path_problem(Path(blog_root), path)) for path in written_paths(wrote_lines)]
    return WrittenFiles(
        paths=tuple(path for path, problem in checked if problem is None),
        problems=tuple(problem for _, problem in checked if problem is not None),
    )
