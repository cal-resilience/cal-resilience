"""Tests for the cell-keyed Cal-Adapt cache (v2 layout)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from cal_resilience.data_sources.cal_adapt import (
    CalAdaptSource,
    _scenario_path_token,
    snap_to_loca2_cell,
)


def _synthetic_da(year: int = 2050) -> xr.DataArray:
    """Tiny daily-tasmax DataArray that mimics what climakitae returns."""
    times = pd.date_range(f"{year}-01-01", f"{year}-12-31", freq="D")
    data = np.full((len(times), 1, 2, 2), 290.0, dtype="float32")
    return xr.DataArray(
        data,
        dims=["time", "simulation", "y", "x"],
        coords={
            "time": times,
            "simulation": ["mock"],
            "y": [38.575, 38.605],
            "x": [-121.500, -121.470],
        },
        attrs={"units": "K"},
    )


class TestSnapToLoca2Cell:
    def test_known_point(self) -> None:
        """A known coordinate snaps to the floor(lat*32), floor(lon*32) pair."""
        # Sacramento Juvenile Courthouse
        i, j = snap_to_loca2_cell(38.546, -121.341)
        assert i == int(38.546 * 32)  # 1233
        assert j == int(-121.341 * 32) - 1  # negative floor: -3883

    def test_close_pairs_share_cell(self) -> None:
        """Two coordinates ~500 m apart snap to the same cell."""
        # 500 m ≈ 0.0045° lat; well under the 1/32° = 0.03125° cell width.
        a = snap_to_loca2_cell(37.7805, -122.4193)  # SF Civic Center
        b = snap_to_loca2_cell(37.7807, -122.4188)  # next door
        assert a == b

    def test_distinct_cells(self) -> None:
        """Coordinates one full cell apart snap to different cells."""
        a = snap_to_loca2_cell(38.5781, -121.4844)
        b = snap_to_loca2_cell(38.6094, -121.4844)  # +0.0313° lat → next cell
        assert a != b
        assert b[0] - a[0] == 1
        assert b[1] == a[1]


class TestScenarioPathToken:
    def test_lowercase_and_underscore(self) -> None:
        assert _scenario_path_token("SSP 3-7.0") == "ssp_3-7.0"
        assert _scenario_path_token("Historical Climate") == "historical_climate"


class TestCellCachePath:
    def test_layout(self, tmp_path: Path) -> None:
        src = CalAdaptSource(cache_dir=tmp_path)
        p = src.cell_cache_path(
            variable="tasmax",
            scenario="ssp3-7.0",
            start_year=2031,
            end_year=2060,
            cell_i=1233,
            cell_j=-3883,
        )
        assert p.is_relative_to(tmp_path)
        # variable / downscaling_method_timescale / scenario / cell / years
        assert "tasmax" in p.parts
        assert "statistical_daily" in p.parts
        assert "ssp3-7.0" in p.parts
        assert "cell_+01233_-03883" in p.parts
        assert p.name == "2031_2060.nc"


class TestCellCacheCollapsesNearbyCoordinates:
    def test_two_synthetic_pairs_share_one_cache_entry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two ~500 m-apart facilities trigger only one fetch + one cache file."""
        src = CalAdaptSource(cache_dir=tmp_path)
        call_count = {"n": 0}

        def fake_fetch(*args, **kwargs):
            call_count["n"] += 1
            return _synthetic_da()

        monkeypatch.setattr(src, "fetch_point", fake_fetch)

        # First call — populates the cache.
        src.fetch_point_cached(
            variable="tasmax",
            lat=37.7805,
            lon=-122.4193,
            scenario="ssp3-7.0",
            start_year=2050,
            end_year=2050,
        )
        # Second call — different lat/lon but same cell → cache hit.
        src.fetch_point_cached(
            variable="tasmax",
            lat=37.7807,
            lon=-122.4188,
            scenario="ssp3-7.0",
            start_year=2050,
            end_year=2050,
        )
        assert call_count["n"] == 1
        # Exactly one .nc file under the cache dir.
        nc_files = list(tmp_path.rglob("*.nc"))
        assert len(nc_files) == 1
        assert "cell_" in nc_files[0].parent.name

    def test_distant_coordinates_produce_separate_cache_entries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        src = CalAdaptSource(cache_dir=tmp_path)
        call_count = {"n": 0}

        def fake_fetch(*args, **kwargs):
            call_count["n"] += 1
            return _synthetic_da()

        monkeypatch.setattr(src, "fetch_point", fake_fetch)
        src.fetch_point_cached(
            variable="tasmax",
            lat=37.78,
            lon=-122.42,  # SF
            scenario="ssp3-7.0",
            start_year=2050,
            end_year=2050,
        )
        src.fetch_point_cached(
            variable="tasmax",
            lat=38.58,
            lon=-121.49,  # Sacramento, well clear of SF cell
            scenario="ssp3-7.0",
            start_year=2050,
            end_year=2050,
        )
        assert call_count["n"] == 2
        assert len(list(tmp_path.rglob("*.nc"))) == 2

    def test_cache_returns_dataarray_on_hit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cache-hit path must round-trip a DataArray, not a Dataset."""
        src = CalAdaptSource(cache_dir=tmp_path)
        monkeypatch.setattr(src, "fetch_point", lambda *a, **k: _synthetic_da())
        src.fetch_point_cached(
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp3-7.0",
            start_year=2050,
            end_year=2050,
        )
        # Second call hits the disk cache.
        result = src.fetch_point_cached(
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp3-7.0",
            start_year=2050,
            end_year=2050,
        )
        assert isinstance(result, xr.DataArray)
        assert result.attrs.get("units") == "K"


class TestCacheMisuseFallback:
    def test_cache_disabled_passes_through(self, monkeypatch: pytest.MonkeyPatch) -> None:
        src = CalAdaptSource(cache_dir=None)
        called: list[tuple] = []

        def fake_fetch(variable, lat, lon, scenario, start_year, end_year, **kwargs):
            called.append((variable, lat, lon, scenario, start_year, end_year))
            return _synthetic_da()

        monkeypatch.setattr(src, "fetch_point", fake_fetch)
        src.fetch_point_cached(
            variable="tasmax",
            lat=37.78,
            lon=-122.42,
            scenario="ssp3-7.0",
            start_year=2050,
            end_year=2050,
        )
        assert len(called) == 1
        # Calling cell_cache_path on a disabled cache should error loudly.
        with pytest.raises(RuntimeError):
            src.cell_cache_path("tasmax", "ssp3-7.0", 2050, 2050, 0, 0)
