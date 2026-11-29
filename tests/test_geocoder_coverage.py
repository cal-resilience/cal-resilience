"""Supplementary coverage tests for :mod:`cal_resilience.portfolio.geocoder`.

These exercise the branches not touched by ``test_portfolio_geocoder.py``:
the :class:`NominatimGeocoder` request path, the self-rate-limit sleep in
both HTTP geocoders, the Mapbox transport-error handling, the on-disk cache
reload, the ``entry is None`` skip in the manual-coordinates loader, the
cache-hit branch of :func:`geocode_portfolio`, and the rich progress-bar
rendering path.

Everything is mocked; no test here makes a network call.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from cal_resilience.portfolio.geocoder import (
    GeocodeCache,
    MapboxGeocoder,
    NominatimGeocoder,
    geocode_portfolio,
    load_manual_coordinates,
)
from cal_resilience.portfolio.schema import Facility, Portfolio


class _FakeLocation:
    """Stand-in for a geopy ``Location`` object."""

    def __init__(self, lat: float, lon: float, raw: dict) -> None:
        self.latitude = lat
        self.longitude = lon
        self.raw = raw


def _make_nominatim(monkeypatch: pytest.MonkeyPatch) -> NominatimGeocoder:
    """Build a NominatimGeocoder with a mock geopy client (no network)."""
    geocoder = NominatimGeocoder(min_delay_seconds=0)
    geocoder._client = MagicMock()  # type: ignore[attr-defined]
    return geocoder


class TestNominatimGeocoder:
    def test_construction_sets_provider_and_client(self) -> None:
        # geopy is installed in the env, so the lazy import + client
        # construction path (the __init__ body) runs for real.
        geocoder = NominatimGeocoder(user_agent="unit-test", min_delay_seconds=0)
        assert geocoder.provider_name == "nominatim"
        assert geocoder._client is not None  # type: ignore[attr-defined]

    def test_geocode_returns_lat_lon_importance(self, monkeypatch: pytest.MonkeyPatch) -> None:
        geocoder = _make_nominatim(monkeypatch)
        geocoder._client.geocode.return_value = _FakeLocation(  # type: ignore[attr-defined]
            37.42, -122.08, {"importance": 0.77}
        )
        result = geocoder.geocode("1600 Amphitheatre Pkwy")
        assert result is not None
        lat, lon, conf = result.latitude, result.longitude, result.confidence
        assert lat == pytest.approx(37.42)
        assert lon == pytest.approx(-122.08)
        assert conf == pytest.approx(0.77)

    def test_geocode_missing_importance_defaults_to_half(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        geocoder = _make_nominatim(monkeypatch)
        geocoder._client.geocode.return_value = _FakeLocation(  # type: ignore[attr-defined]
            1.0, 2.0, {}
        )
        result = geocoder.geocode("no-importance address")
        assert result is not None
        assert (result.latitude, result.longitude, result.confidence) == (1.0, 2.0, 0.5)
        # No addresstype and no place_rank -> no granularity signal to report.
        assert result.precision == "unknown"

    def test_geocode_no_match_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        geocoder = _make_nominatim(monkeypatch)
        geocoder._client.geocode.return_value = None  # type: ignore[attr-defined]
        assert geocoder.geocode("nowhere at all") is None

    def test_geocode_transient_error_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        geocoder = _make_nominatim(monkeypatch)
        geocoder._client.geocode.side_effect = RuntimeError(  # type: ignore[attr-defined]
            "upstream 503"
        )
        # geopy wraps many transient failures; the method must swallow them.
        assert geocoder.geocode("flaky address") is None
        # The finally: clause still records the call time.
        assert geocoder._last_call_time > 0.0  # type: ignore[attr-defined]

    def test_geocode_respects_rate_limit_delay(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import cal_resilience.portfolio.geocoder as geocoder_mod

        geocoder = NominatimGeocoder(min_delay_seconds=100.0)
        geocoder._client = MagicMock()  # type: ignore[attr-defined]
        geocoder._client.geocode.return_value = _FakeLocation(  # type: ignore[attr-defined]
            5.0, 6.0, {"importance": 0.4}
        )
        # Pretend a call just happened so the next one is inside the window.
        geocoder._last_call_time = __import__("time").monotonic()  # type: ignore[attr-defined]
        slept: list[float] = []
        monkeypatch.setattr(geocoder_mod.time, "sleep", lambda s: slept.append(s))
        result = geocoder.geocode("1 Rate Limit Rd")
        assert result is not None
        assert (result.latitude, result.longitude, result.confidence) == (5.0, 6.0, 0.4)
        # The self-rate-limiter must have slept for roughly the remaining window.
        assert slept and slept[0] > 0.0


class TestMapboxRateLimitAndErrors:
    def test_geocode_respects_rate_limit_delay(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import cal_resilience.portfolio.geocoder as geocoder_mod

        payload = {"features": [{"center": [-121.0, 38.0], "relevance": 0.9}]}
        body = io.BytesIO(json.dumps(payload).encode("utf-8"))
        fake_response = MagicMock()
        fake_response.__enter__ = MagicMock(return_value=MagicMock(read=body.read))
        fake_response.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout=None: fake_response)

        geocoder = MapboxGeocoder(token="fake", min_delay_seconds=100.0)
        geocoder._last_call_time = __import__("time").monotonic()  # type: ignore[attr-defined]
        slept: list[float] = []
        monkeypatch.setattr(geocoder_mod.time, "sleep", lambda s: slept.append(s))
        result = geocoder.geocode("100 First St, Sacramento, CA")
        assert result is not None
        assert (result.latitude, result.longitude, result.confidence) == (38.0, -121.0, 0.9)
        assert slept and slept[0] > 0.0

    def test_geocode_url_error_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import urllib.error

        def boom(url, timeout=None):
            raise urllib.error.URLError("connection refused")

        monkeypatch.setattr("urllib.request.urlopen", boom)
        geocoder = MapboxGeocoder(token="fake", min_delay_seconds=0)
        assert geocoder.geocode("unreachable") is None

    def test_geocode_bad_json_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        body = io.BytesIO(b"this is not json")
        fake_response = MagicMock()
        fake_response.__enter__ = MagicMock(return_value=MagicMock(read=body.read))
        fake_response.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout=None: fake_response)
        geocoder = MapboxGeocoder(token="fake", min_delay_seconds=0)
        assert geocoder.geocode("garbage response") is None


class TestGeocodeCacheReload:
    def test_load_reads_existing_parquet(self, tmp_path: Path) -> None:
        path = tmp_path / "cache.parquet"
        first = GeocodeCache(path)
        first.put("1 Main St, Town, CA", 37.0, -122.0, 0.8, "nominatim")
        first.save()
        assert path.exists()
        # A fresh instance must repopulate from disk (the _load parquet branch).
        second = GeocodeCache(path)
        hit = second.get("1 Main St, Town, CA")
        assert hit is not None
        assert (hit[0].latitude, hit[0].longitude, hit[0].confidence) == (37.0, -122.0, 0.8)
        assert hit[1] == "nominatim"

    def test_save_is_noop_when_path_is_none(self) -> None:
        # A cache with no path is an in-memory scratch cache; save() must
        # return without touching disk.
        cache = GeocodeCache(None)
        cache.put("in-memory only", 1.0, 2.0, 0.5, "test")
        cache.save()  # must not raise
        hit = cache.get("in-memory only")
        assert hit is not None
        assert (hit[0].latitude, hit[0].longitude, hit[0].confidence) == (1.0, 2.0, 0.5)
        assert hit[1] == "test"


class TestManualCoordinatesNoneEntry:
    def test_none_entry_is_skipped(self, tmp_path: Path) -> None:
        p = tmp_path / "manual.yaml"
        # ``EMPTY-1:`` with no value parses to None and must be skipped
        # without raising, alongside a valid neighbour.
        p.write_text(
            "facilities:\n" "  EMPTY-1:\n" "  GOOD-1:\n" "    lat: 40.0\n" "    lon: -120.0\n"
        )
        got = load_manual_coordinates(p)
        assert "EMPTY-1" not in got
        assert got["GOOD-1"] == {"lat": 40.0, "lon": -120.0}


class _StaticGeocoder:
    provider_name = "static_mock"

    def __init__(self, mapping: dict[str, tuple[float, float, float] | None]) -> None:
        self._mapping = mapping
        self.calls: list[str] = []

    def geocode(self, address: str) -> tuple[float, float, float] | None:
        self.calls.append(address)
        return self._mapping.get(address)


@pytest.fixture()
def one_facility() -> Portfolio:
    return Portfolio(
        facilities=[
            Facility(
                bldg_id="CCC-1",
                bldg_name="Cache hit",
                address="3 Gamma Ct",
                city="Gammadale",
                county="Contra Costa",
            ),
        ]
    )


class TestGeocodePortfolioCacheHit:
    def test_cache_hit_short_circuits_geocoder(
        self, one_facility: Portfolio, tmp_path: Path
    ) -> None:
        cache_path = tmp_path / "cache.parquet"
        address = one_facility.facilities[0].full_address
        # Pre-seed the on-disk cache so the facility resolves from it.
        seed = GeocodeCache(cache_path)
        seed.put(address, 36.5, -121.9, 0.66, "prewarmed")
        seed.save()

        geocoder = _StaticGeocoder({})  # would return None if ever called
        result = geocode_portfolio(
            one_facility,
            geocoder,
            cache_path=cache_path,
            manual_coordinates_path=None,
            progress=False,
        )
        f = next(iter(result))
        assert f.latitude == pytest.approx(36.5)
        assert f.longitude == pytest.approx(-121.9)
        assert f.geocoding_confidence == pytest.approx(0.66)
        assert f.geocoding_source == "prewarmed"
        # Cache hit means the geocoder was never invoked.
        assert geocoder.calls == []


class TestGeocodePortfolioProgressBar:
    def test_rich_progress_path_runs(self, one_facility: Portfolio, tmp_path: Path) -> None:
        # progress=True + rich installed exercises the Progress() rendering
        # block rather than the plain for-loop.
        geocoder = _StaticGeocoder({one_facility.facilities[0].full_address: (35.0, -120.0, 0.5)})
        result = geocode_portfolio(
            one_facility,
            geocoder,
            cache_path=tmp_path / "cache.parquet",
            manual_coordinates_path=None,
            progress=True,
        )
        f = next(iter(result))
        assert f.latitude == pytest.approx(35.0)
        assert f.geocoding_source == "static_mock"
