import re
from dataclasses import dataclass
from datetime import date

BLANK_LINES = re.compile(r"\n(?:[ \t]*\n)+")
HEADER_LINE = re.compile(r"([a-z]+):[ \t]*(.*)")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
REQUIRED_FIELDS = ("title", "date", "image", "alt")
KNOWN_KEYS = (*REQUIRED_FIELDS, "slug")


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
        slug=fields["slug"],
        image=fields["image"],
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
