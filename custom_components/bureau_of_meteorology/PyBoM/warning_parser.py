"""Extract the initial plain-text fields from a warning bulletin."""

import re
from html.parser import HTMLParser

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCKS = _HEADINGS | {"p", "div", "section", "article", "li"}
_IGNORED = {"script", "style", "table", "svg", "template", "noscript", "head"}
_LABEL = re.compile(
    r"^(warning summary|summary|weather situation)\s*(?::\s*(.*))?$", re.IGNORECASE
)
_METADATA = re.compile(
    r"^(issued\s+(?:at|on|by)\b|(?:\w+\s+)*warning number\s*:)", re.IGNORECASE
)
_OTHER_SECTION = re.compile(
    r"^(?:.*\bsafety advice|next issue|latest river heights|warning details|"
    r"details|affected areas|locations (?:which|that|likely to)\b[^:]*|impacts?|"
    r"validity period|validity|valid for|reference links|further information)"
    r"\s*(?::|$)",
    re.IGNORECASE,
)
_UNSAFE = re.compile(r"<\s*/?\s*[a-zA-Z][^>]*>|\bdata:[^\s]*;base64,", re.IGNORECASE)
MAX_FIELD_LENGTH = 8192


class _BulletinHTMLParser(HTMLParser):
    """Collect visible text blocks and preserve section boundaries."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self._parts = []
        self._kind = ""
        self._ignored = []

    def _flush(self):
        text = " ".join("".join(self._parts).split())
        if text:
            self.blocks.append(
                ("boundary", "")
                if len(text) > MAX_FIELD_LENGTH or _UNSAFE.search(text)
                else (self._kind, text)
            )
        self._parts.clear()

    def handle_starttag(self, tag, attrs):
        if self._ignored:
            if tag in _IGNORED:
                self._ignored.append(tag)
            return
        if tag in _IGNORED or tag == "hr":
            self._flush()
            self._kind = ""
            self.blocks.append(("boundary", ""))
            if tag in _IGNORED:
                self._ignored.append(tag)
        elif tag in _BLOCKS:
            self._flush()
            classes = (dict(attrs).get("class") or "").split()
            self._kind = "metadata" if {"p-id", "date"}.intersection(classes) else tag
        elif tag == "br":
            self._flush()

    def handle_endtag(self, tag):
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
        elif tag in _BLOCKS:
            self._flush()
            self._kind = ""

    def handle_data(self, data):
        if not self._ignored:
            self._parts.append(data)

    def finish(self):
        self.close()
        self._flush()
        return self.blocks


def _is_body(kind, text):
    return (
        bool(text)
        and kind not in _HEADINGS | {"metadata", "li", "boundary"}
        and not (
            _LABEL.fullmatch(text)
            or _METADATA.match(text)
            or _OTHER_SECTION.match(text)
        )
    )


def parse_warning_bulletin(payload: object) -> dict[str, str]:
    """Read labelled fields and the documented introductory flood paragraph."""
    if not isinstance(payload, dict) or not isinstance(
        data := payload.get("data"), dict
    ):
        return {}
    message = data.get("message")
    if not isinstance(message, str) or not message.strip():
        return {}
    if re.search(r"<[a-zA-Z!/]", message):
        parser = _BulletinHTMLParser()
        try:
            parser.feed(message)
            blocks = parser.finish()
        except (ValueError, AssertionError):
            return {}
    else:
        blocks = [
            ("boundary", "")
            if len(text) > MAX_FIELD_LENGTH or _UNSAFE.search(text)
            else ("", text)
            for line in message.splitlines()
            if (text := " ".join(line.split()))
        ]

    fields = {}
    summary_label_seen = False
    for index, (kind, text) in enumerate(blocks):
        label = _LABEL.fullmatch(text)
        if label is None or kind in {"metadata", "li", "boundary"}:
            continue
        field = (
            "weather_situation"
            if label[1].lower() == "weather situation"
            else "summary"
        )
        summary_label_seen |= field == "summary"
        value = label[2] or ""
        if not value and index + 1 < len(blocks):
            next_kind, next_text = blocks[index + 1]
            if _is_body(next_kind, next_text):
                value = next_text
        if value and len(value) <= MAX_FIELD_LENGTH:
            fields.setdefault(field, value)

    if not summary_label_seen and data.get("type") in ("flood_warning", "flood_watch"):
        title_seen = False
        for kind, text in blocks:
            if kind in _HEADINGS:
                if title_seen:
                    break
                title_seen = kind in {"h1", "h2"} and "flood" in text.casefold()
            elif title_seen:
                if (
                    kind == "boundary"
                    or _LABEL.fullmatch(text)
                    or _OTHER_SECTION.match(text)
                ):
                    break
                if kind == "p" and _is_body(kind, text):
                    if len(text) <= MAX_FIELD_LENGTH:
                        fields["summary"] = text
                    break
    return fields
