import argparse
import sys
from html.parser import HTMLParser
from pathlib import Path


def _words(attributes, name):
    return (attributes.get(name) or "").split()


class _PageFacts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.lang = None
        self.title = ""
        self.h1_count = 0
        self.art_alt = ""
        self.nav_links = 0
        self.imgs_without_alt = []
        self._in_title = False
        self._nav_depth = 0

    def handle_starttag(self, tag, attrs):
        handler = getattr(self, f"_start_{tag}", None)
        if handler:
            handler(dict(attrs))

    def handle_endtag(self, tag):
        handler = getattr(self, f"_end_{tag}", None)
        if handler:
            handler()

    def handle_data(self, data):
        if self._in_title:
            self.title += data

    def _start_html(self, attributes):
        self.lang = attributes.get("lang")

    def _start_title(self, attributes):
        self._in_title = True

    def _end_title(self):
        self._in_title = False

    def _start_h1(self, attributes):
        self.h1_count += 1

    def _start_img(self, attributes):
        if "art" in _words(attributes, "class"):
            self.art_alt = " ".join(_words(attributes, "alt"))
        elif "alt" not in attributes:
            self.imgs_without_alt.append(attributes.get("src", ""))

    def _start_nav(self, attributes):
        self._nav_depth += 1

    def _end_nav(self):
        self._nav_depth -= 1

    def _start_a(self, attributes):
        if self._nav_depth:
            self.nav_links += 1


def _lang_problem(facts):
    return None if facts.lang == "en" else 'html lang is not "en"'


def _title_problem(facts):
    return None if facts.title.strip() else "title is empty"


def _h1_problem(facts):
    return None if facts.h1_count == 1 else f"expected one h1, found {facts.h1_count}"


def _art_problem(facts):
    return None if facts.art_alt else "art image alt is empty or missing"


def _nav_problem(facts):
    return None if facts.nav_links else "nav links are missing"


def _alt_missing_problem(facts):
    return f"img without alt: {', '.join(facts.imgs_without_alt)}" if facts.imgs_without_alt else None


NOTE_RULES = (_lang_problem, _title_problem, _h1_problem, _art_problem, _alt_missing_problem, _nav_problem)
INDEX_RULES = (_lang_problem, _title_problem, _h1_problem, _alt_missing_problem, _nav_problem)
RULES = {"note": NOTE_RULES, "index": INDEX_RULES}
INDEX_PATH = "notes/index.html"
WROTE = "wrote "


def _facts_of(html_text):
    facts = _PageFacts()
    facts.feed(html_text)
    facts.close()
    return facts


def check_page(html_text, page_kind):
    if page_kind not in RULES:
        raise ValueError(f"unknown page kind {page_kind!r}")
    facts = _facts_of(html_text)
    return tuple(filter(None, (rule(facts) for rule in RULES[page_kind])))


def _page_kind(path):
    return "index" if path == INDEX_PATH else "note"


def _written_paths(wrote_text):
    return [line.removeprefix(WROTE) for line in wrote_text.splitlines() if line.startswith(WROTE)]


def _page_problems(blog, path):
    html_text = (blog / path).read_text(encoding="utf-8")
    return [f"{path}: {problem}" for problem in check_page(html_text, _page_kind(path))]


def _written_page_problems(blog, wrote_text):
    return [line for path in _written_paths(wrote_text) for line in _page_problems(blog, path)]


def main(argv=None):
    args = _arguments(argv)
    problems = _written_page_problems(Path(args.blog), Path(args.wrote).read_text(encoding="utf-8"))
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


def _arguments(argv):
    parser = argparse.ArgumentParser(description="Check the pages publish.py wrote for the accessibility rules.")
    parser.add_argument("--blog", required=True)
    parser.add_argument("--wrote", required=True)
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
