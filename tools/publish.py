import re
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Post:
    title: str
    date: date
    slug: str
    image: str
    alt: str
    paragraphs: tuple


def parse_post(text, name):
    header, body = text.split("\n\n", 1)
    fields = dict(_header_field(line) for line in header.splitlines())
    return Post(
        title=fields["title"],
        date=date.fromisoformat(fields["date"]),
        slug=fields["slug"],
        image=fields["image"],
        alt=fields["alt"],
        paragraphs=_blocks(body),
    )


def _header_field(line):
    key, value = line.split(":", 1)
    return key, value.strip()


def _blocks(body):
    return tuple(block.strip() for block in re.split(r"\n\s*\n", body) if block.strip())
