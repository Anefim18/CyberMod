"""Bounded, plain Tk preview of a Nexus description with working links."""

from html.parser import HTMLParser
import re
from urllib.parse import urlsplit


MAX_MARKUP = 100_000
MAX_TEXT = 24_000
MAX_RUNS = 500
_SPACES = re.compile(r"\s+")
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = {"article", "blockquote", "div", "hr", "ol", "p", "section", "table", "ul"}
_HIDDEN = {"head", "iframe", "script", "style", "svg"}


class _PreviewParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.runs = []
        self.remaining = MAX_TEXT
        self.clipped = False
        self.gap = 0
        self.hidden = None
        self.heading = None
        self.link = None

    def _append(self, text, style="", link=None):
        if not text or self.clipped:
            return
        if len(self.runs) >= MAX_RUNS:
            self.clipped = True
            return
        chunk = text[:self.remaining]
        if chunk:
            self.runs.append((chunk, style, link))
            self.remaining -= len(chunk)
        self.clipped = len(chunk) < len(text)

    def _start_line(self, lines=1):
        if self.runs:
            self.gap = max(self.gap, lines)

    def handle_starttag(self, tag, attrs):
        if self.hidden or self.clipped:
            return
        if tag in _HIDDEN:
            self.hidden = tag
        elif tag == "a":
            url = dict(attrs).get("href") or ""
            try:
                address = urlsplit(url)
                self.link = url if address.scheme in {"https", "http"} and address.hostname else None
            except ValueError:
                self.link = None
        elif tag in _HEADINGS:
            self.heading = tag
            self._start_line(2)
        elif tag == "li":
            self._start_line()
            self.handle_data("• ")
        elif tag in {"br", "th", "td"}:
            self._start_line()
        elif tag in _BLOCKS:
            self._start_line(2)

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden == tag:
                self.hidden = None
        elif tag == "a":
            self.link = None
        elif tag in _HEADINGS:
            self.heading = None
            self._start_line()
        elif tag in _BLOCKS:
            self._start_line(2)
        elif tag in {"li", "tr"}:
            self._start_line()

    def handle_data(self, value):
        if self.hidden or self.clipped or not value:
            return
        text = _SPACES.sub(" ", value)
        if not self.runs or self.gap or self.runs[-1][0].endswith(" "):
            text = text.lstrip()
        if not text:
            return
        if self.gap:
            self._append("\n" * self.gap)
            self.gap = 0
        self._append(text, "heading" if self.heading else "", self.link)


def preview_description(html, source_clipped=False):
    parser = _PreviewParser()
    parser.feed(html[:MAX_MARKUP])
    parser.close()
    text = "".join(run[0] for run in parser.runs).strip()
    if parser.clipped or source_clipped or len(html) > MAX_MARKUP:
        parser.runs.append(("\n\nПродолжение описания доступно на странице мода.", "note", None))
    return text, tuple(parser.runs)
