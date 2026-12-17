"""Tests for configuration-time observation station candidate validation."""

import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, call

import aiohttp
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bureau_of_meteorology.PyBoM.api_client import (
    BoMApiError,
    NewApiClient,
)
from custom_components.bureau_of_meteorology.PyBoM.observation_stations import (
    eligible_observations,
    observation_stations,
    validate_observation_stations,
    with_additional_stations,
)

NOW = datetime(2026, 12, 10, tzinfo=UTC)


def observation(station_id, *, age=0, temperature=20):
    return {
        "stn": {"identity": {"bom_stn_num": station_id}},
        "obs": {
            "datetime_utc": (NOW - timedelta(seconds=age)).isoformat(),
            "temp": {"dry_bulb_1min_cel": temperature},
        },
    }


@pytest.fixture
def place():
    return {
        "location_hierarchy": {
            "nearest": {"id": "00123", "name": "Nearest", "distance": 500},
            "nearby": [
                {"id": 123, "name": "Duplicate"},
                {"id": 456, "name": "Alternative", "distance": 2500},
                {"id": "789", "name": "Third"},
            ],
        }
    }


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        "custom_components.bureau_of_meteorology.PyBoM.observation_stations.time.time",
        lambda: NOW.timestamp(),
    )
    return AsyncMock()


def test_station_candidates_preserve_metadata_and_order(place):
    original = deepcopy(place)
    candidates = observation_stations(place)
    assert list(candidates) == ["123", "456", "789"]
    assert candidates["123"] == original["location_hierarchy"]["nearest"]
    assert candidates["456"]["distance"] == 2500
    assert place == original


@pytest.mark.parametrize("hierarchy", [None, [], {}, "invalid"])
def test_invalid_hierarchy_has_no_candidates(hierarchy):
    assert observation_stations({"location_hierarchy": hierarchy}) == {}


def test_invalid_candidates_are_ignored():
    place = {
        "location_hierarchy": {
            "nearest": {"id": True},
            "nearby": [
                None,
                {},
                {"id": ""},
                {"id": -1},
                {"id": "abc"},
                {"id": "１２３"},
                {"id": 123, "type": "place"},
                {"id": 456, "type": "bom_stn"},
            ],
        }
    }
    assert list(observation_stations(place)) == ["456"]


def test_nearest_is_retained_when_nearby_is_malformed(place):
    place["location_hierarchy"]["nearby"] = "invalid"
    assert list(observation_stations(place)) == ["123"]


@pytest.mark.parametrize(
    ("age", "temperature", "expected"),
    [
        (0, 0, True),
        (1800, -5, True),
        (1801, 20, False),
        (-1, 20, True),
        (-300, 20, True),
        (-720, 20, True),
        (-721, 20, False),
        (0, None, False),
        (0, True, False),
        (0, "20", False),
        (0, float("inf"), False),
    ],
)
def test_shared_eligibility(age, temperature, expected):
    assert (
        eligible_observations(
            observation(123, age=age, temperature=temperature), now=NOW.timestamp()
        )
        is expected
    )


@pytest.mark.asyncio
async def test_batch_matches_identity_not_response_order(client, place):
    client.latest_observations_list.return_value = {
        "obs_list": [observation(789), observation(456), observation(123)],
    }
    original = deepcopy(place)
    result = await validate_observation_stations(client, place)
    assert list(result) == ["123", "456", "789"]
    assert all(candidate.availability == "available" for candidate in result.values())
    assert result["123"].station == original["location_hierarchy"]["nearest"]
    assert place == original
    client.latest_observations_list.assert_awaited_once_with(["00123", "456", "789"])
    client.latest_observations.assert_not_awaited()


@pytest.mark.asyncio
async def test_stale_and_invalid_rows_are_retained(client, place):
    client.latest_observations_list.return_value = {
        "obs_list": [
            observation(123, age=1801),
            observation(456, temperature=None),
            observation(789),
        ],
    }
    result = await validate_observation_stations(client, place)
    assert [candidate.availability for candidate in result.values()] == [
        "unusable",
        "unusable",
        "available",
    ]
    client.latest_observations.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_candidate_confirmed_404_only_excludes_that_station(
    client, place
):
    client.latest_observations_list.return_value = {"obs_list": [observation(789)]}
    client.latest_observations.side_effect = [
        BoMApiError(404, "station"),
        observation(456),
    ]
    result = await validate_observation_stations(client, place)
    assert list(result) == ["456", "789"]
    assert all(candidate.availability == "available" for candidate in result.values())
    assert client.latest_observations.await_args_list == [call("00123"), call("456")]
    assert observation_stations(place).keys() == {"123", "456", "789"}


@pytest.mark.asyncio
async def test_duplicate_rows_use_any_eligible_observation(client, place):
    client.latest_observations_list.return_value = {
        "obs_list": [
            observation(123, age=1801),
            observation("00123"),
            observation(456),
            observation(789),
            observation(999),
            None,
            {"stn": "bad"},
        ],
    }
    result = await validate_observation_stations(client, place)
    assert list(result) == ["123", "456", "789"]
    assert all(candidate.availability == "available" for candidate in result.values())
    client.latest_observations.assert_not_awaited()


@pytest.mark.asyncio
async def test_confirmation_budget_retains_unconfirmed_candidates(client):
    place = {"location_hierarchy": {"nearby": [{"id": n} for n in range(1, 6)]}}
    client.latest_observations_list.return_value = {"obs_list": []}
    client.latest_observations.side_effect = [
        BoMApiError(404, "station"),
        observation(2),
        observation(3, age=1801),
    ]
    result = await validate_observation_stations(client, place)
    assert list(result) == ["2", "3", "4", "5"]
    assert [candidate.availability for candidate in result.values()] == [
        "available",
        "unusable",
        "unconfirmed",
        "unconfirmed",
    ]
    assert client.latest_observations.await_args_list == [
        call("1"),
        call("2"),
        call("3"),
    ]


@pytest.mark.asyncio
async def test_mismatched_direct_response_remains_unconfirmed(client, place):
    client.latest_observations_list.return_value = {
        "obs_list": [observation(456), observation(789)],
    }
    client.latest_observations.return_value = observation(456)
    result = await validate_observation_stations(client, place)
    assert result["123"].availability == "unconfirmed"


@pytest.mark.asyncio
async def test_all_confirmed_404_returns_no_candidates(client, place):
    client.latest_observations_list.return_value = {"obs_list": []}
    client.latest_observations.side_effect = BoMApiError(404, "station")
    assert await validate_observation_stations(client, place) == {}
    assert client.latest_observations.await_count == 3


@pytest.mark.asyncio
async def test_no_candidates_makes_no_requests(client):
    assert await validate_observation_stations(client, {}) == {}
    assert client.mock_calls == []


@pytest.mark.parametrize("payload", [None, [], {}, {"obs_list": "invalid"}])
@pytest.mark.asyncio
async def test_malformed_batch_does_not_trigger_individual_requests(
    client, place, payload
):
    client.latest_observations_list.return_value = payload
    with pytest.raises(ValueError, match="Invalid BoM nearby observations response"):
        await validate_observation_stations(client, place)
    client.latest_observations.assert_not_awaited()


@pytest.mark.parametrize("status", [401, 403, 404, 429, 503])
@pytest.mark.asyncio
async def test_batch_http_failure_is_not_station_specific(client, place, status):
    client.latest_observations_list.side_effect = BoMApiError(status, "batch")
    with pytest.raises(BoMApiError) as exc:
        await validate_observation_stations(client, place)
    assert exc.value.status == status
    client.latest_observations.assert_not_awaited()


@pytest.mark.parametrize(
    "error",
    [
        BoMApiError(429, "station"),
        BoMApiError(503, "station"),
        aiohttp.ClientConnectionError(),
        TimeoutError(),
    ],
)
@pytest.mark.asyncio
async def test_temporary_confirmation_failure_stops_fanout(client, place, error):
    client.latest_observations_list.return_value = {"obs_list": []}
    client.latest_observations.side_effect = error
    with pytest.raises(type(error)):
        await validate_observation_stations(client, place)
    client.latest_observations.assert_awaited_once_with("00123")


class _LatestListResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self):
        return self._payload


class _LatestListSession:
    """Emulate BoM's latest-list endpoint, which rejects more than 10 stations."""

    def __init__(self):
        self.requested = []

    def get(self, url, *, params=None, headers=None):
        station_ids = [value for key, value in params if key == "bom_stn_num"]
        self.requested.append(station_ids)
        if len(station_ids) > 10:
            return _LatestListResponse(422, {"errors": [{"code": "DMP-OR-S0034"}]})
        return _LatestListResponse(
            200, {"obs_list": [observation(station) for station in station_ids]}
        )


@pytest.mark.asyncio
async def test_more_than_ten_candidates_are_validated_in_batches(client):
    """Laverton, VIC: nearest station plus ten distinct nearby stations (#434)."""
    nearby = ["87185", "86338", "87113", "86077", "86371"]
    nearby += ["86388", "87184", "86361", "86373", "90180"]
    place = {
        "location_hierarchy": {
            "nearest": {"id": "87031", "name": "Laverton RAAF"},
            "nearby": [{"id": station, "name": station} for station in nearby],
        }
    }
    session = _LatestListSession()

    result = await validate_observation_stations(NewApiClient(session), place)

    assert list(result) == ["87031", *nearby]
    assert all(candidate.availability == "available" for candidate in result.values())
    assert all(len(batch) <= 10 for batch in session.requested)


def test_additional_stations_keep_nearest_and_original_metadata(place):
    original = deepcopy(place)
    additional = {
        "location_hierarchy": {
            "nearest": {"id": "87031", "name": "Laverton", "distance": 100},
            "nearby": [{"id": "456", "name": "Renamed"}, {"id": "87185"}],
        }
    }

    merged = with_additional_stations(place, additional)

    candidates = observation_stations(merged)
    assert list(candidates) == ["123", "456", "789", "87031", "87185"]
    assert candidates["456"]["name"] == "Alternative"
    assert merged["location_hierarchy"]["nearest"]["id"] == "00123"
    assert place == original
