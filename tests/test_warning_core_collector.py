"""Collector wiring regressions; use the upstream Home Assistant environment."""

from copy import deepcopy
from unittest.mock import AsyncMock

import pytest
from test_warning_core_bulletin import FIELDS, WARNING, Response, bulletin, legacy

from custom_components.bureau_of_meteorology.PyBoM import collector as module


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_collector_enrichment_opt_in_and_stale_fallback(enabled, monkeypatch):
    """The normal collector refresh owns both the base and bulletin requests."""
    collector = module.Collector(
        -12.463763, 130.844398, enable_warning_enrichment=enabled
    )
    collector.locations_data = {"data": {"timezone": "Australia/Darwin"}}
    fresh = legacy(WARNING)
    stale = False
    requests = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def get(self, url, **kwargs):
            requests.append(url)
            assert kwargs["allow_redirects"] is False
            return Response(bulletin())

    async def fetch(_session, _url, key):
        if key == "warnings":
            if stale:
                return collector._cache[key]["data"]
            data = deepcopy(fresh)
            collector._cache[key]["data"] = data
            collector._cache[key]["timestamp"] += 1
            return data
        if key == "observations":
            return {"data": {"wind": None, "gust": None}}
        return {"data": []}

    monkeypatch.setattr(module.aiohttp, "ClientSession", lambda **kwargs: Session())
    monkeypatch.setattr(collector, "_fetch_with_retry", AsyncMock(side_effect=fetch))
    expected = legacy({**WARNING, **FIELDS}) if enabled else fresh
    await collector.async_update(no_throttle=True)
    assert collector.warnings_data == expected
    assert collector._cache["warnings"]["data"] == fresh
    assert len(requests) == int(enabled)
    stale = True
    await collector.async_update(no_throttle=True)
    assert collector.warnings_data == expected
    assert len(requests) == int(enabled)
    stale = False
    fresh = legacy()
    await collector.async_update(no_throttle=True)
    assert collector.warnings_data == fresh
    assert len(requests) == int(enabled)
    if enabled:
        assert not collector._warning_bulletins._fields
