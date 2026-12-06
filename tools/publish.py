import re
import struct
from dataclasses import dataclass
from datetime import date
from pathlib import Path

BLANK_LINES = re.compile(r"\n(?:[ \t]*\n)+")
HEADER_LINE = re.compile(r"([a-z]+):[ \t]*(.*)")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")
NOT_SLUG_CHARACTERS = re.compile(r"[^a-z0-9]+")
IMAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(jpg|jpeg|png)", re.IGNORECASE)
DEFAULT_SLUG_LIMIT = 60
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
        raise PostError(
            f"{name}: invalid image '{image}': the image must be a file in notes/img"
        )
    return image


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


def image_size(path):
    data = _image_bytes(path)
    read_size = _size_reader(data, path)
    try:
        return _positive(read_size(data))
    except (struct.error, IndexError, ValueError):
        raise PostError(f"{path}: truncated or malformed image header") from None


def _image_bytes(path):
    try:
        return Path(path).read_bytes()
    except OSError:
        raise PostError(f"{path}: unreadable image") from None


def _size_reader(data, path):
    image_format = _image_format(data)
    if image_format is None:
        raise PostError(f"{path}: truncated or malformed image header")
    if EXTENSION_FORMATS.get(Path(path).suffix.lower()) != image_format:
        raise PostError(f"{path}: extension does not match the image format")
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
