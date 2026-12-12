"""Extract core plain-text fields from a V2 warning details response."""

import re
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser

_PARAGRAPH_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "blockquote",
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

_LIST_MARKER = r"(?:[-+*•‣◦▪\u2013\u2014]|[+-]?[0-9]+[.)]|[A-Za-z][.)])(?=\s)"
_PLAIN_LIST_ITEM = re.compile(_LIST_MARKER)
_TEXT_BOUNDARY = re.compile(r"\r?\n[ \t]*\r?\n|\r?\n(?=[ \t]*" + _LIST_MARKER + ")")


def normalise_warning_text(value: object) -> str:
    """Expose the warning text normaliser for list and detail display fields."""
    return _normalise_text(value)


def _list_number(value: str | None) -> int | None:
    """Read a bounded HTML start/value attribute, not arbitrary markup."""
    if value is not None and re.fullmatch(r"[+-]?[0-9]{1,9}", value.strip()):
        return int(value)
    return None


def _normalise_line(raw: str, list_indents: list[int]) -> str:
    """Keep list indentation and continuation lines, not incidental spacing."""
    text = " ".join(raw.split())
    if not text:
        return ""
    raw = raw.lstrip("\r\n")
    leading = raw[: len(raw) - len(raw.lstrip())]
    indent = len(leading.expandtabs(4))
    while list_indents and indent <= list_indents[-1]:
        list_indents.pop()
    if _PLAIN_LIST_ITEM.match(text):
        list_indents.append(indent)
    return " " * indent + text if list_indents else text


def _normalise_lines(value: str) -> str:
    """Drop blank lines while retaining indentation of plain-text lists."""
    list_indents: list[int] = []
    lines = (_normalise_line(raw, list_indents) for raw in value.splitlines())
    return "\n".join(line for line in lines if line)


@dataclass(slots=True)
class _ListItem:
    """Track the first line and continuation lines of one HTML list item."""

    indent: int
    number: int | None
    started: bool = False

    def render(self, text: str, first: bool) -> str:
        marker = "• " if self.number is None else f"{self.number}. "
        prefix = marker if first else " " * len(marker)
        return " " * self.indent + prefix + text


@dataclass(slots=True)
class _ListState:
    """Track one list's numbering independently of its nested lists."""

    tag: str
    next_number: int
    step: int = 1
    relative: bool = False
    count: int = 0
    deferred: list[_ListItem] = field(default_factory=list)
    item: _ListItem | None = None

    def start_item(self, indent: int, value: int | None) -> None:
        self.count += 1
        if self.tag == "ol" and value is not None:
            self.next_number = value
            self.relative = False
        number = self.next_number if self.tag == "ol" else None
        self.item = _ListItem(indent, number)
        if self.relative:
            self.deferred.append(self.item)
        self.next_number += self.step

    def finish(self) -> None:
        # Reversed lists without an explicit start use their direct item count.
        for item in self.deferred:
            if item.number is not None:
                item.number += self.count
        self.deferred.clear()


class _WarningTextParser(HTMLParser):
    """Collect visible text and list structure, never markup or raw attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._lines: list[tuple[str, _ListItem | None, bool]] = []
        self._ignored: list[str] = []
        self._lists: list[_ListState] = []
        self._plain_list_indents: list[int] = []

    def _flush_line(self) -> None:
        raw = "".join(self._parts)
        self._parts.clear()
        text = " ".join(raw.split())
        if not text:
            return
        item = self._lists[-1].item if self._lists else None
        if item is not None:
            self._lines.append((text, item, not item.started))
            item.started = True
        else:
            text = _normalise_line(raw, self._plain_list_indents)
            self._lines.append((text, None, False))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _IGNORED_TAGS:
            self._ignored.append(tag)
        elif self._ignored:
            return
        elif tag in {"ul", "ol"}:
            self._flush_line()
            self._plain_list_indents.clear()
            attributes = dict(attrs)
            start = _list_number(attributes.get("start"))
            reversed_list = tag == "ol" and "reversed" in attributes
            relative = reversed_list and start is None
            self._lists.append(
                _ListState(
                    tag,
                    start if start is not None else (0 if relative else 1),
                    -1 if reversed_list else 1,
                    relative,
                )
            )
        elif tag == "li":
            self._flush_line()
            if self._lists:
                # Bound indentation for pathological markup depth.
                indent = 4 * min(len(self._lists) - 1, 32)
                self._lists[-1].start_item(
                    indent, _list_number(dict(attrs).get("value"))
                )
        elif tag in _PARAGRAPH_TAGS or tag == "br":
            self._flush_line()

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
        elif tag in {"ul", "ol"}:
            self._flush_line()
            if self._lists and self._lists[-1].tag == tag:
                self._lists.pop().finish()
        elif tag == "li":
            self._flush_line()
            if self._lists:
                self._lists[-1].item = None
        elif tag in _PARAGRAPH_TAGS:
            self._flush_line()

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            # Source wrapping is whitespace; blank lines and explicit list lines
            # are boundaries even inside mixed plain text and inline HTML.
            for index, part in enumerate(_TEXT_BOUNDARY.split(data)):
                if index:
                    self._flush_line()
                self._parts.append(part)

    def text(self) -> str:
        self._flush_line()
        while self._lists:
            self._lists.pop().finish()
        return "\n".join(
            item.render(text, first) if item is not None else text
            for text, item, first in self._lines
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
        value = parser.text()
    else:
        value = _normalise_lines(unescape(value))

    # Incomplete or entity-escaped markup can survive HTMLParser as text.
    # Omit such ambiguous fields rather than publishing tag-like content.
    if _HTML_TAG.search(value):
        return ""

    return value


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
            result[target] = "\n".join(texts)
    return result
