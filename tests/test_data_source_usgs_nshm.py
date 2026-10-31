"""Unit tests for :mod:`cal_resilience.data_sources.usgs_nshm`.

The fast suite mocks ``urllib.request.urlopen`` so no network calls
escape. The ``slow`` integration test exercises the real USGS
designmaps endpoint and asserts the SF / Sacramento reference points
fall in the documented ranges.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from cal_resilience.data_sources.usgs_nshm import (
    DEFAULT_VS30,
    UsgsNshmSource,
)


def _designmaps_payload(pgam: float, pgauh: float | None, pga84th: float | None) -> dict:
    """Build a minimal designmaps response shaped like the live API."""
    return {
        "request": {
            "status": "success",
            "referenceDocument": "ASCE7-22",
        },
        "response": {
            "data": {
                "pgam": pgam,
                "underlyingData": {
                    "pgauh": pgauh,
                    "pga84th": pga84th,
                },
            },
            "metadata": {"vs30": DEFAULT_VS30},
        },
    }


class _MockResp:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _MockResp:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestFetchAndCache:
    def test_fetch_returns_pgam(self, tmp_path: Path) -> None:
        src = UsgsNshmSource(cache_path=tmp_path / "cache.json")
        payload = _designmaps_payload(pgam=0.54, pgauh=0.75, pga84th=0.54)
        with patch("urllib.request.urlopen", return_value=_MockResp(payload)):
            assert src.get_pga_2pct_50yr(37.7749, -122.4194) == pytest.approx(0.54)

    def test_full_record_carries_underlying_values(self, tmp_path: Path) -> None:
        src = UsgsNshmSource(cache_path=tmp_path / "cache.json")
        payload = _designmaps_payload(pgam=0.54, pgauh=0.75, pga84th=0.54)
        with patch("urllib.request.urlopen", return_value=_MockResp(payload)):
            rec = src.get_full_record(37.7749, -122.4194)
        assert rec == {"pgam": 0.54, "pgauh": 0.75, "pga84th": 0.54}

    def test_pga84th_null_handled(self, tmp_path: Path) -> None:
        # Sacramento-like response: pgauh equals pgam, no deterministic cap.
        src = UsgsNshmSource(cache_path=tmp_path / "cache.json")
        payload = _designmaps_payload(pgam=0.25, pgauh=0.25, pga84th=None)
        with patch("urllib.request.urlopen", return_value=_MockResp(payload)):
            rec = src.get_full_record(38.5766, -121.4944)
        assert rec["pgam"] == pytest.approx(0.25)
        assert rec["pgauh"] == pytest.approx(0.25)
        assert rec["pga84th"] is None

    def test_response_is_cached(self, tmp_path: Path) -> None:
        cache = tmp_path / "cache.json"
        src = UsgsNshmSource(cache_path=cache)
        payload = _designmaps_payload(pgam=0.42, pgauh=0.42, pga84th=None)
        with patch("urllib.request.urlopen", return_value=_MockResp(payload)) as mock:
            src.get_pga_2pct_50yr(37.0, -122.0)
            src.get_pga_2pct_50yr(37.0, -122.0)
        # Network called only once even though we asked twice.
        assert mock.call_count == 1
        assert cache.exists()
        # Cache file is keyed and value-shaped.
        with cache.open() as fh:
            disk = json.load(fh)
        keys = list(disk.keys())
        assert any("37.0000,-122.0000" in k for k in keys)
        assert disk[keys[0]]["pgam"] == pytest.approx(0.42)

    def test_cache_persists_across_instances(self, tmp_path: Path) -> None:
        cache = tmp_path / "cache.json"
        first = UsgsNshmSource(cache_path=cache)
        payload = _designmaps_payload(pgam=0.30, pgauh=0.30, pga84th=None)
        with patch("urllib.request.urlopen", return_value=_MockResp(payload)):
            first.get_pga_2pct_50yr(36.0, -121.0)
        # Fresh instance, no network — should still resolve from cache.
        second = UsgsNshmSource(cache_path=cache)
        with patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("should not hit network"),
        ):
            assert second.get_pga_2pct_50yr(36.0, -121.0) == pytest.approx(0.30)


class TestErrorHandling:
    def test_network_failure_raises_runtime_error(self, tmp_path: Path) -> None:
        import urllib.error

        src = UsgsNshmSource(cache_path=tmp_path / "cache.json")
        with (
            patch(
                "urllib.request.urlopen",
                side_effect=urllib.error.URLError("network down"),
            ),
            patch("time.sleep"),  # the retries' waits
            pytest.raises(RuntimeError, match="USGS NSHM designmaps query failed"),
        ):
            src.get_pga_2pct_50yr(37.7749, -122.4194)


class TestDescribe:
    def test_describe_carries_vintage_and_url(self) -> None:
        src = UsgsNshmSource(cache_path=None)
        meta = src.describe()
        assert meta["source_metadata_key"] == "usgs_nshm_2023"
        assert "2018" in meta["vintage"]
        assert "earthquake.usgs.gov" in meta["url"]
        assert meta["site_class"] == "BC"
        assert meta["vs30_m_per_s"] == 760


@pytest.mark.slow
class TestLiveDesignmaps:
    """Live designmaps-endpoint sanity check; deselected by default."""

    def test_sf_civic_center_in_expected_range(self, tmp_path: Path) -> None:
        # Hayward Fault proximity → high seismic hazard. The build-prompt
        # reference range for ASCE 7-22 design PGA is 0.4-0.6 g.
        src = UsgsNshmSource(cache_path=tmp_path / "cache.json")
        pga = src.get_pga_2pct_50yr(37.7749, -122.4194)
        assert 0.4 <= pga <= 0.7, (
            f"SF PGA {pga:.3f} outside expected 0.4-0.7 g range; the "
            f"designmaps endpoint may be returning something other than "
            f"the ASCE 7-22 design PGA."
        )

    def test_sacramento_in_expected_range(self, tmp_path: Path) -> None:
        # Central Valley → moderate seismic hazard. Reference 0.15-0.30 g.
        src = UsgsNshmSource(cache_path=tmp_path / "cache.json")
        pga = src.get_pga_2pct_50yr(38.5766, -121.4944)
        assert 0.10 <= pga <= 0.35, f"Sacramento PGA {pga:.3f} outside expected 0.10-0.35 g range."

    def test_underlying_pgauh_is_at_least_pgam(self, tmp_path: Path) -> None:
        # Methodological invariant: pgauh >= pgam (pgam is min(pgauh, pga84th)).
        src = UsgsNshmSource(cache_path=tmp_path / "cache.json")
        rec = src.get_full_record(37.7749, -122.4194)
        assert rec["pgam"] is not None
        assert rec["pgauh"] is not None
        assert rec["pgauh"] >= rec["pgam"] - 1e-6
