import argparse
import json
import shutil
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from publish import PostError, parse_post

PACIFIC = ZoneInfo("America/Los_Angeles")
RELEASE_TIME = time(6, 0)
CATCH_UP = timedelta(days=2)
clock = datetime.now


class ReleaseError(Exception):
    def __init__(self, errors):
        self._errors = tuple(sorted(errors))
        super().__init__("\n".join(self._errors))

    @property
    def errors(self):
        return self._errors


class CopyError(Exception):
    def __init__(self, path, reason):
        super().__init__(f"{path}: copy failed: {reason}")


@dataclass(frozen=True)
class Released:
    released: tuple[str, ...]
    unchanged: tuple[str, ...]
    held: tuple[tuple[str, date], ...]
    images: tuple[str, ...]


NOTHING_RELEASED = Released(released=(), unchanged=(), held=(), images=())


def release(queue_root, blog_root, now, backfill=False):
    queue, blog = Path(queue_root), Path(blog_root)
    pacific_now = now.astimezone(PACIFIC)
    if pacific_now.time() < RELEASE_TIME:
        return NOTHING_RELEASED
    window = CatchUpWindow.ending(pacific_now.date(), backfill)
    queued = _read_queue(queue)
    due = _posts_where(queued, window.is_due)
    not_yet_due = _posts_where(queued, window.is_not_yet_due)
    _raise_any(
        _image_problems(due, queue)
        + _shared_image_problems(due, not_yet_due)
        + _overwrite_problems(due, queue, blog)
    )
    changed, unchanged = _split_by_change(due, queue, blog)
    _copy_all(changed, queue, blog)
    return _released(changed, unchanged, _posts_where(queued, window.is_held))


@dataclass(frozen=True)
class CatchUpWindow:
    earliest: date
    today: date

    @classmethod
    def ending(cls, today, backfill):
        return cls(earliest=date.min if backfill else today - CATCH_UP, today=today)

    def is_due(self, post):
        return self.earliest <= post.date <= self.today

    def is_held(self, post):
        return post.date < self.earliest

    def is_not_yet_due(self, post):
        return post.date > self.today


def _read_queue(queue):
    queued, problems = [], []
    for path in sorted((queue / "posts").glob("*.txt")):
        _parse_into(path, queued, problems)
    _raise_any(problems + _duplicate_slugs(queued))
    return queued


def _raise_any(problems):
    if problems:
        raise ReleaseError(problems)


def _parse_into(path, queued, problems):
    name = f"posts/{path.name}"
    try:
        queued.append((name, parse_post(path.read_bytes(), f"queue/{name}")))
    except PostError as error:
        problems.append(str(error))


def _duplicate_slugs(queued):
    owners, problems = {}, []
    for name, post in queued:
        owner = owners.setdefault(post.slug, name)
        if owner != name:
            problems.append(f"queue/{owner}: slug '{post.slug}' also used by queue/{name}")
    return problems


def _image_problems(due, queue):
    folder = (queue / "img").resolve()
    return [
        f"queue/{name}: image '{post.image}' is not a file in queue/img"
        for name, post in due
        if not _is_file_inside(folder / post.image, folder)
    ]


def _shared_image_problems(due, not_yet_due):
    future_images = {post.image for _, post in not_yet_due}
    return [
        f"queue/{name}: image '{post.image}' is also used by a post not yet due"
        for name, post in due
        if post.image in future_images
    ]


def _overwrite_problems(due, queue, blog):
    named = _images_named_in(blog / "posts")
    return [
        f"queue/{name}: would overwrite notes/img/{post.image}"
        for name, post in due
        if post.image not in named
        and _files_differ(queue / "img" / post.image, blog / "notes" / "img" / post.image)
    ]


def _images_named_in(posts):
    return {post.image for post in map(_parsed_or_none, posts.glob("*.txt")) if post}


def _parsed_or_none(path):
    try:
        return parse_post(path.read_bytes(), f"blog/posts/{path.name}")
    except PostError:
        return None


def _files_differ(source, target):
    return source.is_file() and target.is_file() and source.read_bytes() != target.read_bytes()


def _is_file_inside(path, folder):
    real = path.resolve()
    return real.is_relative_to(folder) and real.is_file()


def _posts_where(queued, keep):
    return [(name, post) for name, post in queued if keep(post)]


def _split_by_change(due, queue, blog):
    unchanged = [entry for entry in due if _is_unchanged(*entry, queue, blog)]
    return _without(due, unchanged), unchanged


def _without(entries, removed):
    return [entry for entry in entries if entry not in removed]


def _is_unchanged(name, post, queue, blog):
    pairs = ((queue / name, blog / name), (queue / "img" / post.image, blog / "notes" / "img" / post.image))
    return all(target.is_file() and not _files_differ(source, target) for source, target in pairs)


def _released(changed, unchanged, held):
    return Released(
        released=_names(changed),
        unchanged=_names(unchanged),
        held=tuple((name, post.date) for name, post in held),
        images=tuple(sorted(post.image for _, post in changed)),
    )


def _names(entries):
    return tuple(name for name, _ in entries)


def _copy_all(changed, queue, blog):
    for name, post in changed:
        try:
            _copy_post(name, post, queue, blog)
        except OSError as error:
            raise CopyError(name, error.strerror) from error


def _copy_post(name, post, queue, blog):
    shutil.copyfile(queue / name, blog / name)
    shutil.copyfile(queue / "img" / post.image, blog / "notes" / "img" / post.image)


def main(argv=None):
    args = _arguments(argv)
    started = clock(PACIFIC)
    code, record = _run(args, started)
    _write_record(args.record, record | _timing(started, clock(PACIFIC)))
    return code


def _run(args, started):
    try:
        outcome = release(args.queue, args.blog, args.now or started, args.backfill)
    except ReleaseError as error:
        return _report_errors(error), _record("invalid queue", NOTHING_RELEASED, error.errors)
    except CopyError as error:
        return _report_copy_failure(error), _record("copy failed", NOTHING_RELEASED, [str(error)])
    _report(outcome)
    return 0, _record(_success_name(outcome), outcome, [])


def _success_name(outcome):
    return "released" if outcome.released else "nothing due"


def _record(outcome_name, outcome, errors):
    return {
        "schema": 1,
        "outcome": outcome_name,
        "released": list(outcome.released),
        "unchanged": list(outcome.unchanged),
        "held": [{"path": name, "date": day.isoformat()} for name, day in outcome.held],
        "images": list(outcome.images),
        "errors": list(errors),
    }


def _timing(started, finished):
    return {
        "started": started.isoformat(),
        "finished": finished.isoformat(),
        "duration_seconds": (finished - started).total_seconds(),
    }


def _write_record(path, record):
    if path is None:
        return
    try:
        Path(path).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"{path}: record not written: {error.strerror}", file=sys.stderr)


def _report_errors(error):
    print("\n".join(error.errors), file=sys.stderr)
    return 1


def _report_copy_failure(error):
    print(error, file=sys.stderr)
    return 2


def _arguments(argv):
    parser = _ArgumentParser(description="Copy due queued posts and their images into the blog.")
    parser.add_argument("--queue", required=True)
    parser.add_argument("--blog", required=True)
    parser.add_argument("--now", type=datetime.fromisoformat)
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--record")
    return parser.parse_args(argv)


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def _report(outcome):
    lines = [f"released {name}" for name in outcome.released] + [
        f"held: {name} dated {day.isoformat()}; run with backfill to release" for name, day in outcome.held
    ]
    print("\n".join(lines or ["nothing due"]))


if __name__ == "__main__":
    sys.exit(main())
