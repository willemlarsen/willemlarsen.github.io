import re
from dataclasses import dataclass
from datetime import date

BLANK_LINES = re.compile(r"\n(?:[ \t]*\n)+")
REQUIRED_FIELDS = ("title", "date", "image", "alt")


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
    fields = dict(_header_field(line) for line in header.splitlines())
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


def _header_field(line):
    key, value = line.split(":", 1)
    return key, value.strip()


def _paragraphs(body):
    paragraphs = (_paragraph(block) for block in BLANK_LINES.split(body))
    return tuple(paragraph for paragraph in paragraphs if paragraph)


def _paragraph(block):
    return "\n".join(line.rstrip() for line in block.splitlines()).strip()
