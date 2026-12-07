from html.parser import HTMLParser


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


NOTE_RULES = (_lang_problem, _title_problem, _h1_problem, _art_problem, _nav_problem)


def _facts_of(html_text):
    facts = _PageFacts()
    facts.feed(html_text)
    facts.close()
    return facts


def check_page(html_text, page_kind):
    facts = _facts_of(html_text)
    return tuple(filter(None, (rule(facts) for rule in NOTE_RULES)))
