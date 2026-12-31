"""Extract sanitised text and structured fields from V2 warning details."""

import re
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .warning_common import is_valid_warning_product_path
from .warning_images import MAX_IMAGES_PER_WARNING
from .warning_river_heights import RiverHeight, parse_river_heights

WarningFields = dict[
    str, str | list[str] | list[RiverHeight] | list[dict[str, str | int]]
]
MAX_REFERENCE_LINKS = 32
MAX_LINK_LENGTH = 2048
_HTTPS_LINK = re.compile(r"(?<![\w:/])https://[^\s<>\"']+", re.IGNORECASE)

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


def _append_link(links: list[str], value: str) -> None:
    """Collect explicit HTTPS links only; never fetch or rewrite them."""
    if (
        len(links) >= MAX_REFERENCE_LINKS
        or len(value) > MAX_LINK_LENGTH
        or value in links
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
        or "\\" in value
    ):
        return
    try:
        url = urlsplit(value)
        if (
            url.scheme == "https"
            and url.hostname
            and re.fullmatch(r"[A-Za-z0-9.-]+", url.hostname)
            and "." in url.hostname
            and url.username is None
            and url.password is None
            and url.port in (None, 443)
        ):
            links.append(value)
    except ValueError:
        pass


def _collect_text_links(links: list[str], text: str) -> None:
    for match in _HTTPS_LINK.finditer(text):
        if len(links) >= MAX_REFERENCE_LINKS:
            break
        value = match.group().rstrip(".,;:!?")
        if len(value) > MAX_LINK_LENGTH:
            continue
        # Remove prose closing delimiters, not balanced URL parentheses.
        for opening, closing in (("(", ")"), ("[", "]")):
            excess = value.count(closing) - value.count(opening)
            while excess > 0 and value.endswith(closing):
                value = value[:-1]
                excess -= 1
        _append_link(links, value)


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

    def __init__(self, *, collect_links: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self._collect_links = collect_links
        self._parts: list[str] = []
        self._lines: list[tuple[str, _ListItem | None, bool]] = []
        self._ignored: list[str] = []
        self._lists: list[_ListState] = []
        self._plain_list_indents: list[int] = []
        self.links: list[str] = []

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
        elif tag == "a" and self._collect_links:
            if href := dict(attrs).get("href"):
                _append_link(self.links, href.strip())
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


def _normalise_text(value: object, links: list[str] | None = None) -> str:
    """Normalise a plain-text field or HTML fragment without changing wording."""
    if not isinstance(value, str):
        return ""
    source_links: list[str] = []
    if _HTML_TAG.search(value):
        parser = _WarningTextParser(collect_links=links is not None)
        try:
            parser.feed(value)
            parser.close()
        except AssertionError:
            # HTMLParser can reject malformed declarations; never return raw HTML.
            return ""
        value = parser.text()
        source_links = parser.links
    else:
        value = _normalise_lines(unescape(value))

    # Incomplete or entity-escaped markup can survive HTMLParser as text.
    # Omit such ambiguous fields rather than publishing tag-like content.
    if _HTML_TAG.search(value):
        return ""

    if links is not None:
        for link in source_links:
            _append_link(links, link)
        _collect_text_links(links, value)
    return value


def _join_text(values: list[str]) -> str:
    """Keep distinct complete fragments in source order."""
    return "\n".join(dict.fromkeys(value for value in values if value))


def _section_details(section: dict, links: list[str]) -> str:
    """Keep area, status and prediction together for each source section."""
    label = _normalise_text(section.get("for_text"), links)
    areas = section.get("area_summary")
    if isinstance(areas, list):
        texts = list(
            dict.fromkeys(
                text for item in areas if (text := _normalise_text(item, links))
            )
        )
        separator = "\n" if any("\n" in text for text in texts) else ", "
        area = separator.join(texts)
    else:
        area = _normalise_text(areas, links)
    if label == area:
        area = ""
    separator = (
        "\n" if "\n" in label or "\n" in area or _PLAIN_LIST_ITEM.match(area) else " "
    )
    context = separator.join(part for part in (label, area) if part)
    return _join_text(
        [
            context,
            _normalise_text(section.get("flood_status"), links),
            _normalise_text(section.get("prediction"), links),
        ]
    )


def parse_warning_details(payload: object) -> WarningFields:
    """Extract ordered explicit fields without mutating the response.

    Invalid envelopes/sections are distinct from valid responses with no usable
    enrichment. Identity and revision checks remain the enrichment layer's job.
    """
    if not isinstance(payload, dict) or not all(
        isinstance(payload.get(key), dict) for key in ("ref", "meta", "warning")
    ):
        raise ValueError("Invalid warning details envelope")
    warning = payload["warning"]
    sections = warning.get("info")
    if not isinstance(sections, list) or not all(
        isinstance(section, dict) for section in sections
    ):
        raise ValueError("Invalid warning details sections")

    links: list[str] = []
    result: WarningFields = {}
    for source, target in (("summary", "summary"), ("situation", "weather_situation")):
        text = _join_text(
            [_normalise_text(section.get(source), links) for section in sections]
        )
        if text:
            result[target] = text
    if text := _join_text([_section_details(section, links) for section in sections]):
        result["details"] = text
    advice = _normalise_text(warning.get("advice"), links)
    heading, _, body = advice.partition("\n")
    if heading.casefold().rstrip(":") == "safety advice":
        advice = body
    if text := _join_text(
        [
            advice,
            _normalise_text(warning.get("advice_contact"), links),
            _normalise_text(warning.get("instruction"), links),
        ]
    ):
        result["safety_advice"] = text
    for source, target in (
        ("next_issue", "next_issue"),
        ("validity_text", "validity_period"),
    ):
        if text := _normalise_text(warning.get(source), links):
            result[target] = text
    if links:
        result["reference_links"] = links
    from .api_client import API_BASE

    images = []
    seen = set()
    for section in sections:
        path = section.get("link_image")
        if (
            is_valid_warning_product_path(path)
            and path not in seen
            and len(images) < MAX_IMAGES_PER_WARNING
        ):
            seen.add(path)
            images.append(
                {
                    "sequence": len(images) + 1,
                    "url": API_BASE + path,
                    "content_type": "image/png",
                }
            )
    if images:
        result["images"] = images
    if observations := parse_river_heights(payload):
        result["river_heights"] = observations
    return result
