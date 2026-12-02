"""Extract structured, plain-text fields from a legacy warning bulletin."""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .warning_river_heights import RiverHeight, parse_river_heights

WarningFields = dict[str, str | int | list[dict[str, str]] | list[RiverHeight]]
ENRICHMENT_FIELDS = (
    "summary",
    "weather_situation",
    "details",
    "safety_advice",
    "next_issue",
    "warning_number",
    "validity_period",
    "warning_url",
    "reference_links",
    "river_heights",
)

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
    r"affected areas|locations (?:which|that|likely to)\b[^:]*|impact[s]?|"
    r"validity period|validity|valid for|reference links|further information)\s*(?::|$)",
    re.IGNORECASE,
)
_UNSAFE_TEXT = re.compile(
    r"<\s*/?\s*[a-zA-Z][^>]*>|\bdata:[^\s]*;base64,", re.IGNORECASE
)

_EXTENDED_LABEL = re.compile(
    r"^(warning details|details|(?:[a-z ]+ )?safety advice|next issue|"
    r"validity period|validity|valid for)\s*(?::\s*(.*))?$",
    re.IGNORECASE,
)
_WARNING_NUMBER = re.compile(
    r"^(?:[a-z ]+ )?warning number\s*:\s*([0-9]{1,9})$", re.IGNORECASE
)
_PRODUCT_ID = re.compile(r"ID[A-Z][0-9]{5}$")
_PUBLIC_PATH = re.compile(r"/warning/[a-z0-9-]+/(ID[A-Z][0-9]{5})/?")
_FLOOD_HEADING = re.compile(
    r"\b(?:river|creek|brook|catchment|stream|tributar(?:y|ies))\b", re.IGNORECASE
)


def _safe_url(value: object) -> str | None:
    """Accept only absolute web links without credentials or unsafe characters."""
    if (
        not isinstance(value, str)
        or not value
        or _UNSAFE_TEXT.search(value)
        or any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 or char in '\\<>"'
            for char in value
        )
    ):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme in {"http", "https"}
            and url.hostname
            and re.fullmatch(r"[a-zA-Z0-9.-]+", url.hostname)
            and url.username is None
            and url.password is None
            and url.port in {None, 80, 443}
        ):
            return value
    except ValueError:
        return None
    return None


def _public_warning_url(value: object, warning_id: object) -> str | None:
    """Use a supplied public BOM link only if its product ID matches."""
    url = _safe_url(value)
    if url is None or not isinstance(warning_id, str):
        return None
    product = _PRODUCT_ID.fullmatch(warning_id.rsplit("_", 1)[-1])
    parts = urlsplit(url)
    path = _PUBLIC_PATH.fullmatch(parts.path)
    if (
        product
        and path
        and product[0] == path[1]
        and parts.scheme == "https"
        and parts.hostname in {"bom.gov.au", "www.bom.gov.au"}
        and parts.port in {None, 443}
        and not parts.query
        and not parts.fragment
    ):
        return url
    return None


class _BulletinHTMLParser(HTMLParser):
    """Collect visible block text without retaining markup or attributes."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self._parts: list[str] = []
        self._kind = ""
        self._ignored: list[str] = []
        self.links: list[dict[str, str]] = []
        self._link_url: str | None = None
        self._link_parts: list[str] = []

    def _flush(self) -> None:
        text = " ".join("".join(self._parts).split())
        if text:
            # Retain a boundary when unsafe content was discarded.
            self.blocks.append(
                ("boundary", "") if _UNSAFE_TEXT.search(text) else (self._kind, text)
            )
        self._parts.clear()
        self._finish_link()

    def _finish_link(self) -> None:
        label = " ".join("".join(self._link_parts).split())
        if (
            self._link_url
            and label
            and not _UNSAFE_TEXT.search(label)
            and not any(link["url"] == self._link_url for link in self.links)
        ):
            self.links.append({"title": label, "url": self._link_url})
        self._link_url = None
        self._link_parts.clear()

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
        elif tag == "a":
            self._finish_link()
            self._link_url = _safe_url(dict(attrs).get("href"))
        # Image attributes and inline markup are never collected.

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            self._kind = ""
        elif tag == "a":
            self._finish_link()

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self._parts.append(data)
            if self._link_url:
                self._link_parts.append(data)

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
        and _extended_label(text) is None
        and not _METADATA.match(text)
        and not _OTHER_SECTION.match(text)
    )


def _extended_label(text: str) -> tuple[str, str] | None:
    match = _EXTENDED_LABEL.fullmatch(text)
    if not match:
        return None
    label = match[1].lower()
    if label.endswith("safety advice"):
        field = "safety_advice"
    elif label in {"warning details", "details"}:
        field = "details"
    elif label == "next issue":
        field = "next_issue"
    else:
        field = "validity_period"
    return field, match[2] or ""


def _section_boundary(kind: str, text: str) -> bool:
    return bool(
        kind in _HEADINGS
        or kind in {"metadata", "boundary"}
        or _label(text)
        or _extended_label(text)
        or _METADATA.match(text)
        or _OTHER_SECTION.match(text)
        or text.casefold().startswith("for more emergency information,")
    )


def _section_text(blocks: list[tuple[str, str]], index: int, value: str) -> str:
    parts = [value] if value else []
    for kind, text in blocks[index + 1 :]:
        if _section_boundary(kind, text):
            break
        if text:
            parts.append(text)
    return "\n".join(parts)


def _flood_details(blocks: list[tuple[str, str]], index: int) -> str:
    """Read the documented flood narrative and river subsections, not tables."""
    parts = []
    for kind, text in blocks[index + 1 :]:
        if (
            kind in {"h3", "h4"}
            and text.endswith(":")
            and _FLOOD_HEADING.search(text)
            and not (
                _OTHER_SECTION.match(text) or _extended_label(text) or _label(text)
            )
        ):
            parts.append(text)
        elif _section_boundary(kind, text):
            break
        elif kind in {"p", "div", "li", ""} and text:
            parts.append(text)
    # Do not expose an empty river heading as substantive details.
    return "\n".join(parts) if any(not part.endswith(":") for part in parts) else ""


def parse_warning_bulletin(payload: object) -> WarningFields:
    """Parse a Stage 1 bulletin envelope without network or HA dependencies.

    Prefer explicitly labelled fields. For the documented flood format, an
    unlabelled summary is the first body paragraph after the product title
    and before any subsection. A weather situation is never inferred from
    an unlabelled paragraph. Summary and weather situation retain their
    single-block behaviour.
    Extended sections retain paragraph/list boundaries. Public warning links
    must be supplied by the source and match the product ID. Missing or
    unrecognised fields are omitted; the input is not modified.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return {}
    message = payload["data"].get("message")
    if not isinstance(message, str) or not message.strip():
        return {}

    links: list[dict[str, str]] = []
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
            links = parser.links
        except (ValueError, AssertionError):
            return {}

    result: WarningFields = {}
    flood_summary_index: int | None = None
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
        for index, (kind, text) in enumerate(blocks):
            if kind in _HEADINGS:
                if title_seen:
                    break
                title_seen = kind in {"h1", "h2"} and "flood" in text.casefold()
            elif title_seen:
                if (
                    kind == "boundary"
                    or _label(text)
                    or _extended_label(text)
                    or _OTHER_SECTION.match(text)
                ):
                    break
                if kind == "p" and _is_body(kind, text):
                    result["summary"] = text
                    flood_summary_index = index
                    break

    extended_seen: set[str] = set()
    for index, (kind, text) in enumerate(blocks):
        number = _WARNING_NUMBER.fullmatch(text)
        if number and kind != "boundary":
            result.setdefault("warning_number", int(number[1]))
        labelled = _extended_label(text)
        if labelled is None:
            continue
        field, value = labelled
        extended_seen.add(field)
        value = _section_text(blocks, index, value)
        if value:
            result.setdefault(field, value)
    if flood_summary_index is not None and "details" not in extended_seen:
        details = _flood_details(blocks, flood_summary_index)
        if details:
            result["details"] = details
    if links:
        result["reference_links"] = links
    data = payload["data"]
    url = _public_warning_url(data.get("warning_url"), data.get("id"))
    if url is None:
        for link in links:
            url = _public_warning_url(link["url"], data.get("id"))
            if url is not None:
                break
    if url is not None:
        result["warning_url"] = url
    if data.get("type") in ("flood_warning", "flood_watch") and (
        observations := parse_river_heights(message)
    ):
        result["river_heights"] = observations
    return result
