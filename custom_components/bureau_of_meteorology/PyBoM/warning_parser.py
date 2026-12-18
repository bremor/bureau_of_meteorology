"""Extract core plain-text fields from a V2 warning details response."""

import re
from html import unescape
from html.parser import HTMLParser

_PARAGRAPH_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "blockquote",
        "ul",
        "ol",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    }
)
_IGNORED_TAGS = frozenset({"script", "style", "template", "noscript", "svg"})
_HTML_TAG = re.compile(r"<[a-zA-Z!?/]")


class _WarningTextParser(HTMLParser):
    """Collect visible text and boundaries, never markup or attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _IGNORED_TAGS:
            self._ignored.append(tag)
        elif not self._ignored:
            if tag in _PARAGRAPH_TAGS:
                self.parts.append("\n\n")
            elif tag in {"br", "li"}:
                self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
        elif tag in _PARAGRAPH_TAGS:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            # Collapse HTML source wrapping but keep explicit blank lines.
            paragraphs = re.split(r"\r?\n[ \t]*\r?\n", data)
            self.parts.append(
                "\n\n".join(re.sub(r"\s+", " ", part) for part in paragraphs)
            )


def _normalise_text(value: object) -> str:
    """Normalise a plain-text field or HTML fragment without changing wording."""
    if not isinstance(value, str):
        return ""
    if _HTML_TAG.search(value):
        parser = _WarningTextParser()
        try:
            parser.feed(value)
            parser.close()
        except AssertionError:
            # HTMLParser can reject malformed declarations; never return raw HTML.
            return ""
        value = "".join(parser.parts)
    else:
        value = unescape(value)

    # Incomplete or entity-escaped markup can survive HTMLParser as text.
    # Omit such ambiguous fields rather than publishing tag-like content.
    if _HTML_TAG.search(value):
        return ""

    # Keep paragraph and line boundaries; collapse horizontal whitespace.
    lines = [" ".join(line.split()) for line in value.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def parse_warning_details(payload: object) -> dict[str, str]:
    """Extract ordered summary and situation text without mutating the payload.

    Raise ValueError for an invalid details envelope or section structure.
    Return an empty dict for a valid response with no usable core text. Missing,
    null and non-string text fields are omitted. Output is plain text, not HTML.
    Identity/revision validation belongs to the future enrichment layer; this
    function only validates shape.
    """
    if not isinstance(payload, dict) or not all(
        isinstance(payload.get(key), dict) for key in ("ref", "meta", "warning")
    ):
        raise ValueError("Invalid warning details envelope")
    sections = payload["warning"].get("info")
    if not isinstance(sections, list) or not all(
        isinstance(section, dict) for section in sections
    ):
        raise ValueError("Invalid warning details sections")

    result: dict[str, str] = {}
    for source, target in (("summary", "summary"), ("situation", "weather_situation")):
        # Exact whole-field deduplication retains distinct narrative and order.
        texts = dict.fromkeys(
            _normalise_text(section.get(source)) for section in sections
        )
        texts.pop("", None)
        if texts:
            result[target] = "\n\n".join(texts)
    return result
