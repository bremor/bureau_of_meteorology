"""Shared BoM HTTP contract, independent of clients and payload mapping."""

API_BASE = "https://api.bom.gov.au/apikey/v1"
DEFAULT_HEADERS = {"User-Agent": "MakeThisAPIOpenSource/1.0.0"}


class BoMApiError(RuntimeError):
    """Raised when a newer BoM API request returns a non-success status."""

    def __init__(self, status: int, url: str) -> None:
        self.status = status
        self.url = url
        super().__init__(f"BoM API request to {url} returned HTTP {status}")
