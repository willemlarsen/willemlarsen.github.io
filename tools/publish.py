import os
import re
import stat
import struct
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from html import escape
from pathlib import Path

BLANK_LINES = re.compile(r"\n(?:[ \t]*\n)+")
PAIRED_ASTERISKS = re.compile(r"\*([^*\n]+)\*")
HEADER_LINE = re.compile(r"([a-z]+):[ \t]*(.*)")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")
NOT_SLUG_CHARACTERS = re.compile(r"[^a-z0-9]+")
IMAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(jpg|jpeg|png)", re.IGNORECASE)
DEFAULT_SLUG_LIMIT = 60
LOCK_PATH = "posts/.publish.lock"
NEW_FILE_MODE = 0o644
REQUIRED_FIELDS = ("title", "date", "image", "alt")
KNOWN_KEYS = (*REQUIRED_FIELDS, "slug")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_START = b"\xff\xd8"
PNG_HEADER = struct.Struct(">4sII")
PNG_HEADER_OFFSET = 12
JPEG_SEGMENT_LENGTH = struct.Struct(">H")
JPEG_FRAME_SIZE = struct.Struct(">HH")
JPEG_MARKER_PREFIX = 0xFF
JPEG_FRAME_MARKERS = range(0xC0, 0xD0)
JPEG_NON_FRAME_MARKERS = (0xC4, 0xC8, 0xCC)
EXTENSION_FORMATS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg"}
MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
NOTE_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Willem Larsen</title>
<meta name="description" content="{description}">
<meta name="generator" content="publishing-desk">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500;9..144,700&family=Nunito:ital,wght@0,400;0,600;1,400&display=swap" rel="stylesheet">
<link rel="stylesheet" href="../style.css">
</head>
<body>
<main class="note">
  <nav><a href="../">Willem Larsen</a> · <a href="./">Field notes</a></nav>
  <h1>{title}</h1>
  <p class="date">{date}</p>
  <img class="art" src="img/{image}" alt="{alt}" width="{width}" height="{height}">
{paragraphs}
  <p class="about">Field notes from my work at <a href="https://clickchain.ai">ClickChain AI</a>. I write the notes by hand; the images are made with AI.</p>
</main>
<footer class="banner">Willem Larsen · Designing agentic systems people can trust</footer>
</body>
</html>
"""
INDEX_REGION_START = '  <ul class="notes">\n'
INDEX_REGION_END = "  </ul>\n"
INDEX_ENTRY = (
    '    <li data-generated="publishing-desk" data-slug="{slug}">'
    '<img src="img/{image}" alt="" loading="lazy"><div>'
    '<a href="{slug}.html"><strong>{title}</strong></a>'
    "<span>{date} · {summary}</span></div></li>\n"
)
LISTED_DATE = re.compile(r"<span>([A-Z][a-z]+) ([0-9]{1,2}), ([0-9]{4}) ·")
SUMMARY_LIMIT = 140
INDEX_NAME = "notes/index.html"
GENERATED_ITEM = re.compile(r'<li data-generated="publishing-desk" data-slug="([^"]*)">')
GENERATED_RANK = 0
HAND_BUILT_RANK = 1
GENERATOR_MARKER = b'<meta name="generator" content="publishing-desk">'
INPUT_PATHS = (
    ("posts/", Path.is_dir, "not a directory"),
    ("notes/", Path.is_dir, "not a directory"),
    ("notes/img/", Path.is_dir, "not a directory"),
    (INDEX_NAME, Path.is_file, "not a file"),
)
WRITABLE_INPUTS = ("notes/", INDEX_NAME)
NOT_READABLE = "not readable (permission denied)"
NOT_WRITABLE = "not writable (permission denied)"


class PostError(Exception):
    pass


@dataclass(frozen=True)
class Post:
    title: str
    date: date
    slug: str
    image: str
    alt: str
    paragraphs: tuple


def parse_post(data, name):
    header, body = _sections(_normalized(_decoded(data, name)))
    fields = _header_fields(header, name)
    _require_fields(fields, name)
    return Post(
        title=_collapsed(fields["title"]),
        date=_post_date(fields["date"], name),
        slug=_post_slug(fields, name),
        image=_post_image(fields["image"], name),
        alt=_collapsed(fields["alt"]),
        paragraphs=_body_paragraphs(body, name),
    )


def _decoded(data, name):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise PostError(f"{name}: not valid UTF-8") from None


def _sections(text):
    header, *rest = BLANK_LINES.split(text, 1)
    return header, "".join(rest)


def _post_slug(fields, name):
    if "slug" not in fields:
        return _default_slug(_collapsed(fields["title"]), name)
    slug = fields["slug"]
    if not SLUG.fullmatch(slug):
        raise PostError(f"{name}: invalid slug '{slug}'")
    return slug


def _post_image(image, name):
    if not IMAGE_NAME.fullmatch(image):
        raise PostError(_invalid_image(name, image))
    return image


def _invalid_image(name, image):
    return f"{name}: invalid image '{image}': the image must be a file in notes/img"


def _default_slug(title, name):
    slug = _cut_at_hyphen(_kebab_case(title))
    if not slug:
        raise PostError(f"{name}: empty slug from title '{title}'")
    return slug


def _kebab_case(text):
    return NOT_SLUG_CHARACTERS.sub("-", text.lower()).strip("-")


def _cut_at_hyphen(slug):
    if len(slug) <= DEFAULT_SLUG_LIMIT:
        return slug
    hyphen = slug.rfind("-", 0, DEFAULT_SLUG_LIMIT + 1)
    return slug[:hyphen] if hyphen > 0 else slug[:DEFAULT_SLUG_LIMIT]


def _post_date(value, name):
    try:
        if ISO_DATE.fullmatch(value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise PostError(f"{name}: invalid date '{value}'")


def _body_paragraphs(body, name):
    paragraphs = _paragraphs(body)
    if not paragraphs:
        raise PostError(f"{name}: empty body")
    return paragraphs


def _require_fields(fields, name):
    for key in REQUIRED_FIELDS:
        problem = _field_problem(fields.get(key))
        if problem:
            raise PostError(f"{name}: {problem} {key}")


def _field_problem(value):
    if value is None:
        return "missing"
    return "" if value else "empty"


def _normalized(text):
    return text.removeprefix("\N{BYTE ORDER MARK}").replace("\r\n", "\n").replace("\r", "\n")


def _collapsed(value):
    return " ".join(value.split())


def _header_fields(header, name):
    fields = {}
    for line in header.splitlines():
        key, value = _header_field(line, name)
        if key in fields:
            raise PostError(f"{name}: duplicate header key '{key}'")
        fields[key] = value
    return fields


def _header_field(line, name):
    match = HEADER_LINE.fullmatch(line)
    if not match:
        raise PostError(f"{name}: malformed header line '{line}'")
    key, value = match.groups()
    if key not in KNOWN_KEYS:
        raise PostError(f"{name}: unknown header key '{key}'")
    return key, value.strip()


def _paragraphs(body):
    paragraphs = (_paragraph(block) for block in BLANK_LINES.split(body))
    return tuple(paragraph for paragraph in paragraphs if paragraph)


def _paragraph(block):
    return "\n".join(line.rstrip() for line in block.splitlines()).strip()


def render_note(post, image_size):
    width, height = image_size
    return NOTE_PAGE.format(
        title=escape(post.title),
        description=escape(_one_line(post.paragraphs[0])),
        date=_long_date(post.date),
        image=escape(post.image),
        alt=escape(post.alt),
        width=width,
        height=height,
        paragraphs=_paragraph_lines(post.paragraphs),
    )


def _long_date(day):
    return f"{MONTH_NAMES[day.month - 1]} {day.day}, {day.year}"


def _one_line(paragraph):
    return paragraph.replace("\n", " ")


def _paragraph_html(paragraph):
    return _bold_phrases(escape(paragraph)).replace("\n", "<br>")


def _bold_phrases(escaped_text):
    return PAIRED_ASTERISKS.sub(r"<strong>\1</strong>", escaped_text)


def _paragraph_lines(paragraphs):
    return "\n".join(f"  <p>{_paragraph_html(paragraph)}</p>" for paragraph in paragraphs)


def upsert_index(index_html, post):
    lines = index_html.splitlines(keepends=True)
    start, end = _region(lines)
    sort_keys = {
        at: _listed_key(lines[at], at + 1)
        for at in range(start, end)
        if lines[at].lstrip().startswith("<li")
    }
    return "".join(_upserted(lines, sort_keys, end, post))


def _upserted(lines, sort_keys, end, post):
    entry, key = _index_entry(post), _sort_key(post.date, GENERATED_RANK, post.slug)
    own = _own_line(sort_keys, post.slug)
    if sort_keys.pop(own, None) == key:
        lines[own] = entry
        return lines
    if own is not None:
        lines[own] = ""
    lines.insert(_insertion_point(sort_keys, key, end), entry)
    return lines


def _insertion_point(sort_keys, key, end):
    return next((at for at, other in sort_keys.items() if other > key), end)


def _region(lines):
    try:
        if lines.count(INDEX_REGION_START) == 1:
            start = lines.index(INDEX_REGION_START) + 1
            return start, lines.index(INDEX_REGION_END, start)
    except ValueError:
        pass
    raise PostError(f"{INDEX_NAME}: expected exactly one notes list")


def _own_line(sort_keys, slug):
    owned = [at for at, key in sort_keys.items() if key[1:] == (GENERATED_RANK, slug)]
    if len(owned) > 1:
        raise PostError(f"{INDEX_NAME}: duplicate index entry for slug '{slug}'")
    return next(iter(owned), None)


def _sort_key(day, rank, slug):
    return -day.toordinal(), rank, slug


def _listed_key(line, number):
    day = _listed_date(line, number)
    generated = GENERATED_ITEM.match(line.lstrip())
    if generated:
        return _sort_key(day, GENERATED_RANK, generated.group(1))
    return _sort_key(day, HAND_BUILT_RANK, "")


def _index_entry(post):
    return INDEX_ENTRY.format(
        slug=escape(post.slug),
        image=escape(post.image),
        title=escape(post.title),
        date=_long_date(post.date),
        summary=escape(_summary(post.paragraphs[0])),
    )


def _summary(paragraph):
    text = _one_line(paragraph)
    if len(text) <= SUMMARY_LIMIT:
        return text
    cut = text[: SUMMARY_LIMIT + 1].rsplit(" ", 1)[0]
    return cut[:SUMMARY_LIMIT].rstrip() + "…"


def _listed_date(line, number):
    match = LISTED_DATE.search(line)
    try:
        if match:
            month, day, year = match.groups()
            return date(int(year), MONTH_NAMES.index(month) + 1, int(day))
    except ValueError:
        pass
    raise PostError(f"{INDEX_NAME}: unparseable date in line {number}")


def image_size(path, name=None):
    name = path if name is None else name
    data = _image_bytes(path, name)
    read_size = _size_reader(data, path, name)
    try:
        return _positive(read_size(data))
    except (struct.error, IndexError, ValueError):
        raise PostError(f"{name}: truncated or malformed image header") from None


def _image_bytes(path, name):
    try:
        return Path(path).read_bytes()
    except OSError:
        raise PostError(f"{name}: unreadable image") from None


def _size_reader(data, path, name):
    image_format = _image_format(data)
    if image_format is None:
        raise PostError(f"{name}: truncated or malformed image header")
    if EXTENSION_FORMATS.get(Path(path).suffix.lower()) != image_format:
        raise PostError(f"{name}: extension does not match the image format")
    return _png_size if image_format == "png" else _jpeg_size


def _image_format(data):
    if data.startswith(PNG_SIGNATURE):
        return "png"
    if data.startswith(JPEG_START):
        return "jpeg"
    return None


def _positive(size):
    if min(size) < 1:
        raise ValueError(size)
    return size


def _png_size(data):
    chunk, width, height = PNG_HEADER.unpack_from(data, PNG_HEADER_OFFSET)
    if chunk != b"IHDR":
        raise ValueError(chunk)
    return width, height


def _jpeg_size(data):
    offset = len(JPEG_START)
    while True:
        marker, offset = _jpeg_marker(data, offset)
        if _is_frame_marker(marker):
            height, width = JPEG_FRAME_SIZE.unpack_from(data, offset + 3)
            return width, height
        offset += JPEG_SEGMENT_LENGTH.unpack_from(data, offset)[0]


def _jpeg_marker(data, offset):
    if data[offset] != JPEG_MARKER_PREFIX:
        raise ValueError(offset)
    while data[offset] == JPEG_MARKER_PREFIX:
        offset += 1
    return data[offset], offset + 1


def _is_frame_marker(marker):
    return marker in JPEG_FRAME_MARKERS and marker not in JPEG_NON_FRAME_MARKERS


def main(root=None):
    root = Path(root or ".")
    errors = _input_errors(root)
    return _report_errors(errors) if errors else _locked(root, _report_plan)


def _report_errors(errors):
    for error in sorted(errors):
        print(error, file=sys.stderr)
    return 1


def _input_errors(root):
    problems = _path_problems(root)
    if "posts/" not in problems:
        problems.update(_unreadable_posts(root))
    return [f"{name}: {problem}" for name, problem in problems.items()]


def _path_problems(root):
    problems = {}
    for name, is_kind, wrong_kind in INPUT_PATHS:
        if not any(name.startswith(parent) for parent in problems):
            problems.update(_path_problem(root / name, name, is_kind, wrong_kind))
    return problems


def _path_problem(path, name, is_kind, wrong_kind):
    problem = _kind_problem(path, is_kind, wrong_kind) or _access_problem(
        path, name in WRITABLE_INPUTS
    )
    return {name: problem} if problem else {}


def _kind_problem(path, is_kind, wrong_kind):
    if not path.exists():
        return "missing"
    return None if is_kind(path) else wrong_kind


def _access_problem(path, writable):
    if not os.access(path, os.R_OK):
        return NOT_READABLE
    if writable and not os.access(path, os.W_OK):
        return NOT_WRITABLE
    return None


def _unreadable_posts(root):
    return {
        f"posts/{path.name}": NOT_READABLE
        for path in (root / "posts").glob("*.txt")
        if not os.access(path, os.R_OK)
    }


def _locked(root, run):
    lock = root / LOCK_PATH
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        print(f"{LOCK_PATH}: another run is in progress", file=sys.stderr)
        return 1
    try:
        return run(root)
    finally:
        lock.unlink()


def _report_plan(root):
    errors, files = _plan(root)
    return _report_errors(errors) if errors else _write_changed(root, files)


def _plan(root):
    posts, parse_errors = _parsed_posts(root)
    errors = parse_errors + _post_errors(root, posts)
    try:
        index = _new_index(root, posts)
    except PostError as error:
        return [*errors, str(error)], {}
    if not parse_errors:
        errors += _orphan_errors(root, index, _slugs(posts))
    return errors, {} if errors else _planned_files(root, posts, index)


def _new_index(root, posts):
    index = _decoded((root / INDEX_NAME).read_bytes(), INDEX_NAME)
    for post in _by_slug(posts):
        index = upsert_index(index, post)
    return index


def _planned_files(root, posts, index):
    files = {}
    for post in _by_slug(posts):
        size = image_size(root / "notes" / "img" / post.image)
        files[f"notes/{post.slug}.html"] = render_note(post, size).encode("utf-8")
    files[INDEX_NAME] = index.encode("utf-8")
    return files


def _by_slug(posts):
    return sorted((post for _, post in posts), key=lambda post: post.slug)


def _slugs(posts):
    return {post.slug for _, post in posts}


def _write_changed(root, files):
    changed = _changed_paths(root, files)
    for path in changed:
        try:
            _replace(root / path, files[path])
        except OSError as error:
            return _write_failed(path, error)
        print(f"wrote {path}")
    if not changed:
        print("no changes")
    return 0


def _changed_paths(root, files):
    return [path for path, data in files.items() if _differs(root / path, data)]


def _differs(target, data):
    return not target.is_file() or target.read_bytes() != data


def _write_failed(path, error):
    print(f"{path}: write failed: {error.strerror}", file=sys.stderr)
    print("run again after fixing the cause; no files were removed", file=sys.stderr)
    return 2


def _replace(target, data):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete_on_close=False) as temp:
        temp.write(data)
        temp.close()
        os.chmod(temp.name, _target_mode(target))
        os.replace(temp.name, target)


def _target_mode(target):
    return stat.S_IMODE(os.stat(target).st_mode) if target.exists() else NEW_FILE_MODE


def _post_errors(root, posts):
    errors = _duplicate_slug_errors(posts)
    for name, post in posts:
        errors += _page_errors(root, name, post) + _image_errors(root, name, post)
    return errors


def _orphan_errors(root, index, slugs):
    return _orphan_page_errors(root, slugs) + _orphan_entry_errors(index, slugs)


def _orphan_page_errors(root, slugs):
    return [
        f"notes/{page.name}: orphaned generated page: restore its post's slug or delete the page"
        for page in sorted((root / "notes").glob("*.html"))
        if page.stem not in slugs and _marker_lines(page)
    ]


def _marker_lines(page):
    return page.read_bytes().splitlines().count(GENERATOR_MARKER)


def _orphan_entry_errors(index, slugs):
    return [
        f"{INDEX_NAME}: orphaned index entry for slug '{slug}':"
        " restore its post's slug or delete the entry"
        for slug in _generated_slugs(index)
        if slug not in slugs
    ]


def _generated_slugs(index):
    entries = (GENERATED_ITEM.match(line.lstrip()) for line in index.splitlines())
    return [entry.group(1) for entry in entries if entry]


def _parsed_posts(root):
    posts, errors = [], []
    for path in sorted((root / "posts").glob("*.txt")):
        name = f"posts/{path.name}"
        try:
            posts.append((name, parse_post(path.read_bytes(), name)))
        except PostError as error:
            errors.append(str(error))
    return posts, errors


def _duplicate_slug_errors(posts):
    owners, errors = {}, []
    for name, post in posts:
        owner = owners.setdefault(post.slug, name)
        if owner != name:
            errors.append(f"{owner}: slug '{post.slug}' also used by {name}")
    return errors


def _page_errors(root, name, post):
    page = f"notes/{post.slug}.html"
    if not (root / page).exists():
        return []
    markers = _marker_lines(root / page)
    if markers == 0:
        return [f"{name}: slug '{post.slug}' collides with hand-built note {page}"]
    if markers > 1:
        return [f"{name}: slug '{post.slug}' page {page} has more than one generator marker"]
    return []


def _image_errors(root, name, post):
    folder = root / "notes" / "img"
    real = (folder / post.image).resolve()
    if not (real.is_relative_to(folder.resolve()) and real.is_file()):
        return [_invalid_image(name, post.image)]
    try:
        image_size(folder / post.image, f"notes/img/{post.image}")
    except PostError as error:
        return [str(error)]
    return []


if __name__ == "__main__":
    sys.exit(main())
