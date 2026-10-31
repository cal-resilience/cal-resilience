"""Tests for the CDEC imported-water context adapter (v0.4, R9 #106)."""

from __future__ import annotations

import pytest

from cal_resilience.data_sources._cdec import IMPORT_CONTEXT_STATIONS, CdecSource


class _StubCdec(CdecSource):
    def __init__(self, records):
        super().__init__()
        self._records = records

    def _get(self, url):  # type: ignore[override]
        return self._records


_RECS = [
    {
        "stationId": "ORO",
        "date": "2024-1-1 00:00",
        "value": "2704000",
        "units": "AF",
        "sensorType": "STORAGE",
    },
    {
        "stationId": "ORO",
        "date": "2024-2-1 00:00",
        "value": None,
        "units": "AF",
        "sensorType": "STORAGE",
    },
    {
        "stationId": "ORO",
        "date": "2024-3-1 00:00",
        "value": "3110000",
        "units": "AF",
        "sensorType": "STORAGE",
    },
]


@pytest.fixture()
def cdec() -> _StubCdec:
    return _StubCdec(_RECS)


def test_timeseries_parses(cdec: _StubCdec) -> None:
    ts = cdec.timeseries("ORO", start="2024-01-01", end="2024-03-01")
    assert len(ts) == 3
    assert ts[0].value == pytest.approx(2704000.0)
    assert ts[0].units == "AF" and ts[0].sensor_type == "STORAGE"
    assert ts[1].value is None  # null reading preserved


def test_latest_storage_skips_nulls(cdec: _StubCdec) -> None:
    r = cdec.latest_storage("ORO", start="2024-01-01", end="2024-03-01")
    assert r is not None
    assert r.date == "2024-3-1 00:00" and r.value == pytest.approx(3110000.0)


def test_latest_storage_none_when_empty() -> None:
    r = _StubCdec([]).latest_storage("ORO", start="2024-01-01", end="2024-03-01")
    assert r is None


def test_import_context_stations_cover_swp_cvp() -> None:
    assert IMPORT_CONTEXT_STATIONS["ORO"] == ("Lake Oroville", "SWP")
    assert "CVP" in IMPORT_CONTEXT_STATIONS["SHA"][1]


def test_live_disabled_raises() -> None:
    with pytest.raises(RuntimeError, match="live query is disabled"):
        CdecSource(allow_live_query=False).timeseries("ORO", start="2024-01-01", end="2024-02-01")


def test_describe_serialisable(cdec: _StubCdec) -> None:
    import json

    json.dumps(cdec.describe())
