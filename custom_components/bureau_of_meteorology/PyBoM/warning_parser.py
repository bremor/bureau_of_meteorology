"""Extract concise, plain-text fields from a legacy warning bulletin."""

import re
from html.parser import HTMLParser

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCK_TAGS = _HEADINGS | {"p", "div", "section", "article", "li"}
_IGNORED_TAGS = frozenset({"script", "style", "table", "svg", "template", "noscript"})
_LABEL = re.compile(
    r"^(warning summary|summary|weather situation)\s*(?::\s*(.*))?$", re.IGNORECASE
)
_METADATA = re.compile(
    r"^(issued\s+(?:at|on|by)\b|(?:\w+\s+)*warning number\s*:)", re.IGNORECASE
)
_OTHER_SECTION = re.compile(
    r"^(?:.*\bsafety advice|next issue|latest river heights|warning details|"
    r"affected areas|locations (?:which|that|likely to)\b[^:]*|impact[s]?)\s*(?::|$)",
    re.IGNORECASE,
)
_UNSAFE_TEXT = re.compile(
    r"<\s*/?\s*[a-zA-Z][^>]*>|\bdata:[^\s]*;base64,", re.IGNORECASE
)


class _BulletinHTMLParser(HTMLParser):
    """Collect visible block text without retaining markup or attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self._parts: list[str] = []
        self._kind = ""
        self._ignored: list[str] = []

    def _flush(self) -> None:
        text = " ".join("".join(self._parts).split())
        if text:
            # Retain a boundary when unsafe content was discarded.
            self.blocks.append(
                ("boundary", "") if _UNSAFE_TEXT.search(text) else (self._kind, text)
            )
        self._parts.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._ignored:
            if tag in _IGNORED_TAGS:
                self._ignored.append(tag)
            return
        if tag in _IGNORED_TAGS:
            self._flush()
            self._kind = ""
            self.blocks.append(("boundary", ""))
            self._ignored.append(tag)
        elif tag in _BLOCK_TAGS:
            self._flush()
            classes = (dict(attrs).get("class") or "").split()
            self._kind = "metadata" if {"p-id", "date"}.intersection(classes) else tag
        elif tag == "br":
            self._flush()
        elif tag == "hr":
            self._flush()
            self.blocks.append(("boundary", ""))
        # Image attributes, links and other inline markup are never collected.

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            self._kind = ""

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self._parts.append(data)

    def finish(self) -> list[tuple[str, str]]:
        """Flush the last block, including an unclosed paragraph."""
        self.close()
        self._flush()
        return self.blocks


def _label(text: str) -> tuple[str, str] | None:
    match = _LABEL.fullmatch(text)
    if not match:
        return None
    field = (
        "weather_situation" if match[1].lower() == "weather situation" else "summary"
    )
    return field, match[2] or ""


def _is_body(kind: str, text: str) -> bool:
    return (
        bool(text)
        and kind not in _HEADINGS
        and kind not in {"metadata", "li", "boundary"}
        and _label(text) is None
        and not _METADATA.match(text)
        and not _OTHER_SECTION.match(text)
    )


def parse_warning_bulletin(payload: object) -> dict[str, str]:
    """Parse a Stage 1 bulletin envelope without network or HA dependencies.

    Prefer explicitly labelled fields. For the documented flood format, an
    unlabelled summary is the first body paragraph after the product title
    and before any subsection. A weather situation is never inferred from
    an unlabelled paragraph. Each field contains at most one text block.
    Missing or unrecognised fields are omitted; the input is not modified.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return {}
    message = payload["data"].get("message")
    if not isinstance(message, str) or not message.strip():
        return {}

    # Plain-text bulletins are supported only when a field is explicitly labelled.
    if not re.search(r"<[a-zA-Z!/][^>]*>", message):
        blocks = [("", " ".join(line.split())) for line in message.splitlines()]
        blocks = [
            ("boundary", "") if _UNSAFE_TEXT.search(text) else (kind, text)
            for kind, text in blocks
            if text
        ]
    else:
        parser = _BulletinHTMLParser()
        try:
            parser.feed(message)
            blocks = parser.finish()
        except (ValueError, AssertionError):
            return {}

    result: dict[str, str] = {}
    seen: set[str] = set()
    for index, (_, text) in enumerate(blocks):
        labelled = _label(text)
        if labelled is None:
            continue
        field, value = labelled
        seen.add(field)
        if not value and index + 1 < len(blocks):
            next_kind, next_text = blocks[index + 1]
            if _is_body(next_kind, next_text):
                value = next_text
        if value:
            result.setdefault(field, value)

    # The repository documents an introductory flood summary before river sections.
    # Restrict this fallback to a titled flood bulletin, not arbitrary HTML.
    if "summary" not in seen and payload["data"].get("type") in (
        "flood_warning",
        "flood_watch",
    ):
        title_seen = False
        for kind, text in blocks:
            if kind in _HEADINGS:
                if title_seen:
                    break
                title_seen = kind in {"h1", "h2"} and "flood" in text.casefold()
            elif title_seen:
                if kind == "boundary" or _label(text) or _OTHER_SECTION.match(text):
                    break
                if kind == "p" and _is_body(kind, text):
                    result["summary"] = text
                    break
    return result
