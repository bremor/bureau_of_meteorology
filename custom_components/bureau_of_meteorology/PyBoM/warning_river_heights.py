"""Extract observations from documented BOM river-height HTML tables."""

import math
import re
from html.parser import HTMLParser
from typing import NotRequired, TypedDict


class RiverHeight(TypedDict):
    """A gauge observation with its original time wording."""

    location: str
    height: float
    unit: str
    tendency: NotRequired[str]
    observation_time: NotRequired[str]


_HEADERS = {
    "location": "location",
    "height of river (m)": "height",
    "river height": "height",
    "tendency": "tendency",
    "date/time of observation": "observation_time",
    "time of observation": "observation_time",
}
_REQUIRED = frozenset(_HEADERS.values())
_HIDDEN = frozenset({"script", "style", "template", "noscript", "svg"})
_NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")
_METRE_VALUE = re.compile(r"([+-]?[0-9]+(?:\.[0-9]+)?) m")
_UNSAFE = re.compile(r"<\s*/?\s*[a-zA-Z][^>]*>|\bdata:[^\s]*;base64,", re.IGNORECASE)
_MISSING = frozenset({"", "-", "--", "—", "n/a", "na", "not available", "unknown"})


def _usable(text: str) -> bool:
    """Reject placeholders, escaped markup and embedded data."""
    return text.casefold() not in _MISSING and not _UNSAFE.search(text)


def _observation(
    cells: list[str], columns: list[str], metres_in_header: bool
) -> RiverHeight | None:
    if len(cells) != len(columns):
        return None
    values = dict(zip(columns, cells, strict=True))
    location, height = values["location"], values["height"]
    if not _usable(location):
        return None
    if match := _METRE_VALUE.fullmatch(height):
        number = float(match.group(1))
    elif metres_in_header and _NUMBER.fullmatch(height):
        number = float(height)
    else:
        return None
    if not math.isfinite(number):
        return None
    result: RiverHeight = {"location": location, "height": number, "unit": "m"}
    tendency = values["tendency"].casefold()
    if tendency in {"rising", "falling", "steady"}:
        result["tendency"] = tendency
    if _usable(values["observation_time"]):
        result["observation_time"] = values["observation_time"]
    return result


class _RiverTableParser(HTMLParser):
    """Read complete, unambiguous rows without interpreting other tables."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.observations: list[RiverHeight] = []
        self._depth = 0
        self._hidden: list[str] = []
        self._columns: list[str] = []
        self._metres_in_header = False
        self._rows: list[RiverHeight] = []
        self._row: list[tuple[str, str]] | None = None
        self._cell: str | None = None
        self._parts: list[str] = []
        self._invalid = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Track table, row and cell boundaries."""
        if self._hidden or tag in _HIDDEN:
            if tag in _HIDDEN:
                self._hidden.append(tag)
            return
        if tag == "table":
            if not self._depth:
                self._columns = []
                self._metres_in_header = False
                self._rows = []
                self._row = None
                self._cell = None
                self._parts.clear()
            else:
                self._invalid = True
            self._depth += 1
        elif self._depth == 1:
            if tag == "tr":
                self._row = []
                self._cell = None
                self._parts.clear()
                self._invalid = False
            elif tag in {"td", "th"} and self._row is not None:
                if tag == "th":
                    # A malformed replacement header must not reuse old column positions.
                    self._columns = []
                if self._cell or any(
                    key in {"rowspan", "colspan"} and value != "1"
                    for key, value in attrs
                ):
                    self._invalid = True
                self._cell = tag
                self._parts.clear()
            elif tag == "br" and self._cell:
                self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        """Commit complete rows and tables only."""
        if self._hidden:
            if tag == self._hidden[-1]:
                self._hidden.pop()
            return
        if tag == "table" and self._depth:
            self._depth -= 1
            if not self._depth:
                self.observations.extend(self._rows)
                self._row = None
                self._cell = None
            return
        if self._depth != 1 or self._row is None:
            return
        if tag in {"th", "td"}:
            if tag != self._cell:
                self._invalid = True
            else:
                self._row.append((tag, " ".join("".join(self._parts).split())))
            self._cell = None
            self._parts.clear()
        elif tag == "tr":
            if not self._invalid and self._cell is None:
                self._finish_row(self._row)
            self._row = None
            self._cell = None

    def handle_data(self, data: str) -> None:
        """Retain visible text only."""
        if self._depth == 1 and self._cell and not self._hidden:
            self._parts.append(data)

    def _finish_row(self, row: list[tuple[str, str]]) -> None:
        if not row:
            return
        cells = [text for _, text in row]
        if all(tag == "th" for tag, _ in row):
            headers = [text.casefold() for text in cells]
            columns = [_HEADERS.get(header, "") for header in headers]
            self._metres_in_header = "height of river (m)" in headers
            self._columns = (
                columns
                if len(columns) == len(_REQUIRED) and set(columns) == _REQUIRED
                else []
            )
        elif (
            self._columns
            and all(tag == "td" for tag, _ in row)
            and (
                observation := _observation(
                    cells, self._columns, self._metres_in_header
                )
            )
            is not None
        ):
            self._rows.append(observation)


def parse_river_heights(message: str) -> list[RiverHeight]:
    """Return observations from complete tables matching the documented schema.

    Unsupported layouts are ignored. Invalid rows do not prevent valid rows
    from being returned. Only explicitly identified metre measurements are
    accepted, and observation times are not converted or assigned a timezone.
    """
    parser = _RiverTableParser()
    try:
        parser.feed(message)
        parser.close()
    except (ValueError, AssertionError):
        # Retain observations from previously completed tables.
        pass
    return parser.observations
