"""Tests for the EPQS elevation prefetch (#226).

The failure mode this guards against is not a crash. A prefetch that warms the
wrong points, or double-counts duplicates as cache hits, reports success and
leaves the assessment falling back to exactly the live lookups it was built to
remove -- eight hours of serial waiting, invisible until the wall-clock is wrong.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cal_resilience.data_sources.opc_slr import (
    EPQS_MAX_ATTEMPTS,
    ElevationWarmReport,
    OpcSlrSource,
    epqs_cache_key,
)


@pytest.fixture
def source(tmp_path: Path) -> OpcSlrSource:
    # dem_path=None forces the EPQS path regardless of what is on the box.
    return OpcSlrSource(dem_path=None, epqs_cache_path=tmp_path / "epqs.json")


class TestCacheKey:
    def test_it_rounds_to_five_places(self) -> None:
        assert epqs_cache_key(33.8958879, -118.225032) == "33.89589,-118.22503"

    def test_points_within_a_metre_share_a_key(self) -> None:
        """The cache is a screening cache; sub-metre distinctions would only
        multiply requests to a service that is already the bottleneck."""
        assert epqs_cache_key(33.895889, -118.225031) == epqs_cache_key(33.895887, -118.225034)

    def test_int_and_float_agree(self) -> None:
        assert epqs_cache_key(34, -118) == epqs_cache_key(34.0, -118.0)


class TestWarmReport:
    def test_duplicates_are_not_counted_as_cache_hits(self) -> None:
        """A live run reported 'already cached: 2' against a cache file that did
        not exist. Both were duplicate coordinates. Conflating the two makes the
        report claim coverage it has not got."""
        r = ElevationWarmReport(requested=14, distinct=12, already_cached=0, fetched=12)
        assert r.duplicates == 2
        assert r.already_cached == 0
        assert r.coverage == 1.0

    def test_coverage_is_over_distinct_points(self) -> None:
        r = ElevationWarmReport(requested=100, distinct=10, already_cached=4, fetched=1)
        assert r.coverage == pytest.approx(0.5)

    def test_empty_is_complete_not_undefined(self) -> None:
        assert ElevationWarmReport(0, 0, 0, 0).coverage == 1.0


class TestWarmElevationCache:
    def test_it_fetches_each_distinct_point_once(self, source, monkeypatch) -> None:
        calls: list[tuple[float, float]] = []

        def fake(lat, lon, *, save=True):
            calls.append((lat, lon))
            return 42.0

        monkeypatch.setattr(source, "_elevation_via_epqs", fake)
        # Three offered points, two distinct: the repeat differs below the
        # key's precision.
        report = source.warm_elevation_cache(
            [(34.0, -118.0), (34.000001, -118.000001), (37.8, -122.3)]
        )
        assert len(calls) == 2
        assert report.requested == 3
        assert report.distinct == 2
        assert report.duplicates == 1
        assert report.fetched == 2

    def test_cached_points_are_not_refetched(self, source, monkeypatch) -> None:
        source._epqs_cache = {epqs_cache_key(34.0, -118.0): 12.0}
        called = []
        monkeypatch.setattr(source, "_elevation_via_epqs", lambda *a, **k: called.append(a) or 1.0)
        report = source.warm_elevation_cache([(34.0, -118.0)])
        assert called == []
        assert report.already_cached == 1 and report.fetched == 0

    def test_one_failure_does_not_abort_the_rest(self, source, monkeypatch) -> None:
        """The whole point of a statewide prefetch is that it survives the ~7%.
        Raising would lose the other 2,469 points' work."""

        def flaky(lat, lon, *, save=True):
            if lon == -118.0:
                raise RuntimeError("EPQS lookup failed")
            return 5.0

        monkeypatch.setattr(source, "_elevation_via_epqs", flaky)
        report = source.warm_elevation_cache([(34.0, -118.0), (37.8, -122.3)])
        assert report.fetched == 1
        assert list(report.failures) == [epqs_cache_key(34.0, -118.0)]
        assert report.coverage == pytest.approx(0.5)

    def test_results_are_persisted(self, source, monkeypatch) -> None:
        monkeypatch.setattr(source, "_elevation_via_epqs", lambda lat, lon, *, save=True: 99.0)
        source.warm_elevation_cache([(34.0, -118.0)])
        on_disk = json.loads(Path(source._epqs_cache_path).read_text())
        assert on_disk == {epqs_cache_key(34.0, -118.0): 99.0}

    def test_a_failed_point_is_not_written_to_the_cache(self, source, monkeypatch) -> None:
        """Otherwise a re-run would treat the failure as resolved and the
        facility would keep a wrong elevation forever."""

        def always_fails(lat, lon, *, save=True):
            raise RuntimeError("nope")

        monkeypatch.setattr(source, "_elevation_via_epqs", always_fails)
        source.warm_elevation_cache([(34.0, -118.0)])
        assert json.loads(Path(source._epqs_cache_path).read_text()) == {}


class TestRetry:
    def test_it_retries_transient_failures(self, source, monkeypatch) -> None:
        """The 29/420 timeouts all succeeded on a later attempt; a single
        attempt reports a gap that is not there."""
        import urllib.request

        attempts = {"n": 0}

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"value": 70.5}'

        def flaky(req, timeout=None):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise TimeoutError("The read operation timed out.")
            return _Resp()

        monkeypatch.setattr(urllib.request, "urlopen", flaky)
        monkeypatch.setattr("time.sleep", lambda s: None)
        assert source._elevation_via_epqs(34.0, -118.0) == pytest.approx(70.5)
        assert attempts["n"] == 3

    def test_it_gives_up_after_the_cap_and_names_the_point(self, source, monkeypatch) -> None:
        import urllib.request

        attempts = {"n": 0}

        def always_times_out(req, timeout=None):
            attempts["n"] += 1
            raise TimeoutError("The read operation timed out.")

        monkeypatch.setattr(urllib.request, "urlopen", always_times_out)
        monkeypatch.setattr("time.sleep", lambda s: None)
        with pytest.raises(RuntimeError, match=r"lat=34\.0, lon=-118\.0"):
            source._elevation_via_epqs(34.0, -118.0)
        assert attempts["n"] == EPQS_MAX_ATTEMPTS


class TestGateAgreement:
    def test_the_prefetch_gate_is_the_hazard_gate(self) -> None:
        """The prefetch must select exactly the points the assessment will
        query. If these two sets are ever spelled separately they can drift,
        and the symptom is a warm-looking cache that misses on every read."""
        src = Path(__file__).resolve().parents[1] / "scripts" / "prefetch_epqs.py"
        text = src.read_text()
        assert "from cal_resilience.hazards.sea_level_rise import CA_TIDAL_COUNTIES" in text
        # No local re-listing of counties.
        assert "Del Norte" not in text
        # ...and the primary gate is the connectivity layer, as in
        # SeaLevelRiseHazard._coastal_gate. Warming the county set when the
        # assessment uses the layer would warm 3,639 points to the
        # assessment's 203 -- wasteful rather than wrong, but it means the two
        # are no longer demonstrably the same gate.
        assert "is_tidally_connected" in text
        assert 'get_source("tidal_connectivity")' in text
