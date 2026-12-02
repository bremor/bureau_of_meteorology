"""Retrieve and parse individual BOM HTML warning bulletins."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import NotRequired, TypedDict
from urllib.parse import urlsplit

import aiohttp

WARNING_DETAIL_URL = "https://api.weather.bom.gov.au/v1/warnings/"
WARNING_DETAIL_TIMEOUT = aiohttp.ClientTimeout(total=10)
_WARNING_ID = re.compile(r"[A-Za-z0-9_-]+")
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCKS = _HEADINGS | {"p", "li"}
_IGNORED = {"script", "style", "template", "iframe", "object", "svg"}


class WarningBulletinError(Exception):
    """An individual warning bulletin could not be retrieved or parsed."""


class WarningBulletin(TypedDict):
    """Normalized bulletin, separate from original list metadata."""

    issue_time: str | None
    summary: NotRequired[str]
    weather_situation: NotRequired[str]
    warning_url: NotRequired[str]


@dataclass(frozen=True)
class _Block:
    tag: str
    classes: tuple[str, ...]
    text: str


def _text(value: object) -> str | None:
    """Normalize optional strings."""
    return value.strip() or None if isinstance(value, str) else None


def _bom_url(value: object) -> str | None:
    """Accept absolute HTTPS BOM URLs only; no arbitrary external URLs."""
    value = _text(value)
    if value is None or any(c.isspace() or ord(c) < 32 for c in value):
        return None
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if (
            parsed.scheme == "https"
            and (host == "bom.gov.au" or host.endswith(".bom.gov.au"))
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        ):
            return value
    except ValueError:
        return None
    return None


class _BulletinParser(HTMLParser):
    """Collect text blocks without executing HTML."""

    def __init__(self) -> None:
        """Initialize the parser state."""
        super().__init__(convert_charrefs=True)
        self.blocks: list[_Block] = []
        self._tag: str | None = None
        self._classes: tuple[str, ...] = ()
        self._parts: list[str] = []
        self._ignored: list[str] = []

    def _flush(self) -> None:
        text = " ".join("".join(self._parts).split())
        if self._tag and text:
            self.blocks.append(_Block(self._tag, self._classes, text))
        self._tag = None
        self._classes = ()
        self._parts = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Collect heading and paragraph information."""
        if tag in _IGNORED:
            self._ignored.append(tag)
            return
        if self._ignored:
            return
        attributes = dict(attrs)
        if tag in _BLOCKS:
            self._flush()
            self._tag = tag
            self._classes = tuple((attributes.get("class") or "").split())
        elif tag == "br":
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        """Finish a text block or ignored element."""
        if self._ignored:
            if tag == self._ignored[-1]:
                self._ignored.pop()
            return
        if tag == self._tag or tag == "div":
            self._flush()

    def handle_data(self, data: str) -> None:
        """Collect visible text from the current block."""
        if self._tag and not self._ignored:
            self._parts.append(data)

    def close(self) -> None:
        """Finish parsing and flush trailing text."""
        super().close()
        self._flush()


def _heading(block: _Block) -> str:
    return block.text.casefold().rstrip(":").strip()


def _section(blocks: list[_Block], names: set[str]) -> str | None:
    """Read an explicitly labelled section, excluding unrelated boilerplate."""
    selected = []
    active = False
    for block in blocks:
        if block.tag in _HEADINGS:
            active = _heading(block) in names
        elif active:
            if set(block.classes) & {"sl", "dt", "notice", "source"} or block.text.casefold().startswith(("the next ", "no further warnings", "for information on")):
                active = False
            elif block.tag in {"p", "li"}:
                selected.append(block.text)
    return "\n\n".join(selected) or None


def _summary(blocks: list[_Block], warning_type: object) -> str | None:
    """Extract source text using rules supported by the captured bulletins."""
    selected: list[str] = []
    if warning_type == "flood_warning":
        active = False
        for block in blocks:
            if block.tag == "p" and block.text.casefold().startswith("flood warning number"):
                active = True
                continue
            if active and block.tag in _HEADINGS:
                break
            if active and block.tag == "p":
                selected.append(block.text)
    elif warning_type in ("marine_wind_warning", "fire_weather_warning"):
        section_class = "warning" if warning_type == "marine_wind_warning" else "day"
        active = False
        for block in blocks:
            if block.tag in _HEADINGS:
                active = section_class in block.classes
                if active:
                    selected.append(block.text)
            elif active and block.tag == "p":
                if set(block.classes) & {"dt", "notice", "sl"}:
                    active = False
                else:
                    selected.append(block.text)
    elif warning_type == "heatwave_warning":
        for block in blocks:
            if block.tag in _HEADINGS and _heading(block).startswith("valid for") or block.tag == "p" and re.match(r"^(?:low.intensity|severe|extreme) heatwave warning\b", block.text, re.IGNORECASE):
                selected.append(block.text)
    return "\n\n".join(selected) or _section(blocks, {"summary", "warning summary"})


def parse_warning_bulletin(payload: object, warning_id: str) -> WarningBulletin:
    """Parse the observed data object; accept legacy arrays by exact ID too."""
    if not isinstance(payload, Mapping):
        raise WarningBulletinError("Invalid warning detail response")
    data = payload.get("data")
    candidates = [data] if isinstance(data, Mapping) else data
    if not isinstance(candidates, list):
        raise WarningBulletinError("Invalid warning detail response")
    matches = [item for item in candidates if isinstance(item, Mapping) and item.get("id") == warning_id]
    if len(matches) != 1:
        raise WarningBulletinError("Expected exactly one matching warning")
    detail = matches[0]
    message = _text(detail.get("message"))
    if message is None:
        raise WarningBulletinError("Missing warning bulletin message")
    parser = _BulletinParser()
    try:
        parser.feed(message)
        parser.close()
    except (AssertionError, ValueError) as err:
        raise WarningBulletinError("Invalid warning bulletin HTML") from err
    result = WarningBulletin(issue_time=_text(detail.get("issue_time")))
    if summary := _summary(parser.blocks, detail.get("type")):
        result["summary"] = summary
    if situation := _section(parser.blocks, {"weather situation"}):
        result["weather_situation"] = situation
    if warning_url := _bom_url(detail.get("warning_url")):
        result["warning_url"] = warning_url
    return result


async def async_get_warning_bulletin(session: aiohttp.ClientSession, warning_id: str) -> WarningBulletin:
    """Retrieve one warning with the caller's session; propagate cancellation."""
    if not isinstance(warning_id, str) or not _WARNING_ID.fullmatch(warning_id):
        raise WarningBulletinError("Invalid warning ID")
    try:
        async with session.get(
            WARNING_DETAIL_URL + warning_id,
            timeout=WARNING_DETAIL_TIMEOUT,
            headers={"Accept": "application/json"},
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise WarningBulletinError(f"Warning detail request returned HTTP {response.status}")
            payload = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise WarningBulletinError("Unable to retrieve warning detail") from err
    return await asyncio.to_thread(parse_warning_bulletin, payload, warning_id)
