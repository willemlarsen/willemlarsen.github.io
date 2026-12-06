import re
from dataclasses import dataclass
from datetime import date

BLANK_LINES = re.compile(r"\n(?:[ \t]*\n)+")
HEADER_LINE = re.compile(r"([a-z]+):[ \t]*(.*)")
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


def parse_post(text, name):
    header, body = BLANK_LINES.split(_normalized(text), 1)
    fields = _header_fields(header, name)
    _require_fields(fields, name)
    return Post(
        title=_collapsed(fields["title"]),
        date=date.fromisoformat(fields["date"]),
        slug=fields["slug"],
        image=fields["image"],
        alt=_collapsed(fields["alt"]),
        paragraphs=_paragraphs(body),
    )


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
