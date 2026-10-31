"""Tests for cal_resilience.data_sources.dgs_spi.SpiSource."""

from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pytest
from shapely.geometry import Point

from cal_resilience.data_sources.dgs_spi import (
    DEFAULT_CACHE_TTL_SECONDS,
    SPI_FEATURESERVER_BASE,
    SpiCacheLocation,
    SpiSource,
)


def _toy_structures_gdf() -> gpd.GeoDataFrame:
    """Tiny synthetic Structure-layer GeoDataFrame for tests."""
    rows = [
        {
            "OBJECTID": 1,
            "SPI_Type": "Structure - State Owned",
            "County": "SACRAMENTO",
            "Real_Property_Number": 31,
            "Real_Property_Name": "LEGISLATIVE OFFICE BUILDING",
            "Agency": "LEGISLATURE",
            "Structure_Number": 2280,
            "Structure_Name": "LEGISLATIVE OFFICE BUILDING",
            "Address": "1020 N STREET",
            "City": "SACRAMENTO",
            "Zip_Code": 95814,
            "Structure_Type": "OFFICE (GENERAL)",
            "Unit_Type": "SQUARE FEET",
            "Qty_of_Unit": 237000,
            "Yr_Built": 1956,
            "Latitude": 38.575378,
            "Longitude": -121.494858,
            "Elevation": 21.23,
            "geometry": Point(-121.494858, 38.575378),
        },
        {
            "OBJECTID": 2,
            "SPI_Type": "Structure - State Owned",
            "County": "ALAMEDA",
            "Real_Property_Number": 100,
            "Real_Property_Name": "WILEY MANUEL COURTHOUSE",
            "Agency": "JUDICIAL COUNCIL OF CALIFORNIA",
            "Structure_Number": 12345,
            "Structure_Name": "WILEY W. MANUEL COURTHOUSE",
            "Address": "661 WASHINGTON STREET",
            "City": "OAKLAND",
            "Zip_Code": 94607,
            "Structure_Type": "COURTHOUSE",
            "Unit_Type": "SQUARE FEET",
            "Qty_of_Unit": 196277,
            "Yr_Built": 1982,
            "Latitude": 37.798,
            "Longitude": -122.273,
            "Elevation": 5.0,
            "geometry": Point(-122.273, 37.798),
        },
    ]
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


# ----------------------------------------------------------------------
# is_available / describe
# ----------------------------------------------------------------------


def test_is_available_when_live_allowed_and_no_cache(tmp_path: Path) -> None:
    cache = SpiCacheLocation(structure=tmp_path / "missing.geoparquet")
    src = SpiSource(cache=cache, allow_live_query=True)
    assert src.is_available() is True


def test_is_available_when_cache_present_even_if_live_disabled(tmp_path: Path) -> None:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_structures_gdf().to_parquet(cache_path)
    cache = SpiCacheLocation(structure=cache_path)
    src = SpiSource(cache=cache, allow_live_query=False)
    assert src.is_available() is True


def test_is_unavailable_when_no_cache_and_live_disabled(tmp_path: Path) -> None:
    cache = SpiCacheLocation(structure=tmp_path / "missing.geoparquet")
    src = SpiSource(cache=cache, allow_live_query=False)
    assert src.is_available() is False


def test_describe_returns_metadata(tmp_path: Path) -> None:
    cache = SpiCacheLocation(structure=tmp_path / "structures.geoparquet")
    src = SpiSource(cache=cache, cache_ttl_seconds=600)
    info = src.describe()
    assert info["source_metadata_key"] == "dgs_spi"
    assert info["service_url"] == SPI_FEATURESERVER_BASE
    assert info["cache_ttl_seconds"] == 600
    assert info["structure_cache"].endswith("structures.geoparquet")


# ----------------------------------------------------------------------
# Cache freshness logic
# ----------------------------------------------------------------------


def test_load_uses_fresh_cache_without_calling_live(tmp_path: Path) -> None:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_structures_gdf().to_parquet(cache_path)
    src = SpiSource(
        cache=SpiCacheLocation(structure=cache_path),
        cache_ttl_seconds=DEFAULT_CACHE_TTL_SECONDS,
    )
    with patch.object(SpiSource, "_fetch_live") as fetch:
        gdf = src.load_structures()
        fetch.assert_not_called()
    assert len(gdf) == 2
    assert "Agency" in gdf.columns


def test_load_calls_live_when_cache_missing(tmp_path: Path) -> None:
    cache_path = tmp_path / "structures.geoparquet"
    src = SpiSource(cache=SpiCacheLocation(structure=cache_path))
    with patch.object(SpiSource, "_fetch_live", return_value=_toy_structures_gdf()) as fetch:
        gdf = src.load_structures()
        fetch.assert_called_once()
    assert len(gdf) == 2
    # Cache was written for next call
    assert cache_path.exists()


def test_load_calls_live_when_cache_stale(tmp_path: Path) -> None:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_structures_gdf().to_parquet(cache_path)
    # Force the file's mtime well into the past to expire the cache
    old_time = time.time() - 30 * 24 * 60 * 60
    import os

    os.utime(cache_path, (old_time, old_time))
    src = SpiSource(
        cache=SpiCacheLocation(structure=cache_path),
        cache_ttl_seconds=7 * 24 * 60 * 60,
    )
    with patch.object(SpiSource, "_fetch_live", return_value=_toy_structures_gdf()) as fetch:
        src.load_structures()
        fetch.assert_called_once()


def test_load_refresh_true_always_calls_live(tmp_path: Path) -> None:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_structures_gdf().to_parquet(cache_path)
    src = SpiSource(cache=SpiCacheLocation(structure=cache_path))
    with patch.object(SpiSource, "_fetch_live", return_value=_toy_structures_gdf()) as fetch:
        src.load_structures(refresh=True)
        fetch.assert_called_once()


def test_load_falls_back_to_stale_cache_on_live_failure(tmp_path: Path) -> None:
    cache_path = tmp_path / "structures.geoparquet"
    _toy_structures_gdf().to_parquet(cache_path)
    old_time = time.time() - 30 * 24 * 60 * 60
    import os

    os.utime(cache_path, (old_time, old_time))
    src = SpiSource(
        cache=SpiCacheLocation(structure=cache_path),
        cache_ttl_seconds=7 * 24 * 60 * 60,
    )
    with patch.object(SpiSource, "_fetch_live", side_effect=ConnectionError("boom")):
        gdf = src.load_structures()
    # Stale cache used as fallback rather than crashing
    assert len(gdf) == 2


def test_load_raises_when_no_cache_and_live_disabled(tmp_path: Path) -> None:
    src = SpiSource(
        cache=SpiCacheLocation(structure=tmp_path / "missing.geoparquet"),
        allow_live_query=False,
    )
    with pytest.raises(RuntimeError, match="unavailable"):
        src.load_structures()


# ----------------------------------------------------------------------
# Pagination — mock requests directly
# ----------------------------------------------------------------------


def test_fetch_live_paginates_through_all_pages(tmp_path: Path) -> None:
    """SPI's max-record-count is 2000 per query; the fetch should paginate."""

    def feat(n):
        return {
            "type": "Feature",
            "properties": {"OBJECTID": n, "Real_Property_Number": 1, "Structure_Number": n},
            "geometry": {"type": "Point", "coordinates": [-122.0, 38.0]},
        }

    def fake_get(url, timeout):
        # Two batches: first 2000 features (more to come), then 137 (done).
        del timeout
        if "resultOffset=0" in url:
            return _MockResp(
                {"features": [feat(i) for i in range(2000)], "exceededTransferLimit": True}
            )
        if "resultOffset=2000" in url:
            return _MockResp(
                {
                    "features": [feat(i) for i in range(2000, 2137)],
                    "exceededTransferLimit": False,
                }
            )
        return _MockResp({"features": []})

    src = SpiSource(
        cache=SpiCacheLocation(structure=tmp_path / "out.geoparquet"),
    )
    with patch("requests.get", side_effect=fake_get):
        gdf = src.load_structures()
    assert len(gdf) == 2137


def test_fetch_live_continues_on_short_page_when_transfer_limit_exceeded(tmp_path: Path) -> None:
    """A short page (fewer than the requested count) must NOT stop pagination
    when the server still reports more data — the old len(batch)-heuristic
    would silently truncate here."""

    def feat(n):
        return {
            "type": "Feature",
            "properties": {"OBJECTID": n, "Real_Property_Number": 1, "Structure_Number": n},
            "geometry": {"type": "Point", "coordinates": [-122.0, 38.0]},
        }

    def fake_get(url, timeout):
        del timeout
        # Page 1 is SHORT (1500 < requested 2000) but signals more data.
        if "resultOffset=0" in url:
            return _MockResp(
                {"features": [feat(i) for i in range(1500)], "exceededTransferLimit": True}
            )
        # Must be reached via offset += actual 1500 (not the assumed 2000).
        if "resultOffset=1500" in url:
            return _MockResp(
                {
                    "features": [feat(i) for i in range(1500, 1800)],
                    "exceededTransferLimit": False,
                }
            )
        return _MockResp({"features": []})

    src = SpiSource(cache=SpiCacheLocation(structure=tmp_path / "out.geoparquet"))
    with patch("requests.get", side_effect=fake_get):
        gdf = src.load_structures()
    assert len(gdf) == 1800  # old code stopped at 1500 (short page) -> truncated


def test_fetch_live_reads_transfer_limit_under_properties(tmp_path: Path) -> None:
    """Some ArcGIS GeoJSON responses put exceededTransferLimit under
    `properties` rather than at the top level."""

    def feat(n):
        return {
            "type": "Feature",
            "properties": {"OBJECTID": n, "Real_Property_Number": 1, "Structure_Number": n},
            "geometry": {"type": "Point", "coordinates": [-122.0, 38.0]},
        }

    def fake_get(url, timeout):
        del timeout
        if "resultOffset=0" in url:
            return _MockResp(
                {
                    "features": [feat(i) for i in range(2000)],
                    "properties": {"exceededTransferLimit": True},
                }
            )
        if "resultOffset=2000" in url:
            return _MockResp(
                {
                    "features": [feat(i) for i in range(2000, 2100)],
                    "properties": {"exceededTransferLimit": False},
                }
            )
        return _MockResp({"features": []})

    src = SpiSource(cache=SpiCacheLocation(structure=tmp_path / "out.geoparquet"))
    with patch("requests.get", side_effect=fake_get):
        gdf = src.load_structures()
    assert len(gdf) == 2100


class _MockResp:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._payload


# ----------------------------------------------------------------------
# list_agencies()
# ----------------------------------------------------------------------


def test_list_agencies_returns_sorted_distinct_names(tmp_path: Path) -> None:
    """list_agencies() reads the cached Structure layer and returns a
    sorted, distinct list of Agency strings. Powers the
    list-agencies CLI command and the prefix-strategy resolver."""
    cache_path = tmp_path / "structures.geoparquet"
    # Build a small synthetic cache with three distinct agencies plus
    # a NaN row that should be dropped.
    gdf = _toy_structures_gdf()
    # Add a NaN-Agency row to exercise the drop-na path.
    nan_row = gdf.iloc[[0]].copy()
    nan_row.loc[:, "OBJECTID"] = 99
    nan_row.loc[:, "Agency"] = None
    gdf = gpd.GeoDataFrame(gpd.pd.concat([gdf, nan_row], ignore_index=True), geometry="geometry")
    gdf.to_parquet(cache_path)

    src = SpiSource(cache=SpiCacheLocation(structure=cache_path))
    agencies = src.list_agencies()
    assert agencies == sorted(set(agencies))
    assert "LEGISLATURE" in agencies
    assert "JUDICIAL COUNCIL OF CALIFORNIA" in agencies
    # No None / empty entries
    assert all(a for a in agencies)


def test_list_agencies_handles_missing_agency_column(tmp_path: Path) -> None:
    """If the cached Structure layer is missing the Agency column
    (defensive against schema drift), list_agencies returns []."""
    from shapely.geometry import Point

    cache_path = tmp_path / "structures.geoparquet"
    gdf = gpd.GeoDataFrame({"OBJECTID": [1], "geometry": [Point(-122, 38)]}, geometry="geometry")
    gdf.to_parquet(cache_path)

    src = SpiSource(cache=SpiCacheLocation(structure=cache_path))
    assert src.list_agencies() == []


# ----------------------------------------------------------------------
# Live integration test — opt-in via @slow
# ----------------------------------------------------------------------


@pytest.mark.slow
def test_live_fetch_returns_realistic_dataset(tmp_path: Path) -> None:
    """One opt-in slow test that does hit the live SPI service."""
    src = SpiSource(cache=SpiCacheLocation(structure=tmp_path / "structures.geoparquet"))
    gdf = src.load_structures()
    # SPI Structure layer has ~26k records; allow generous bounds in case
    # DGS adds or removes a structure between recon and CI run.
    assert 20_000 < len(gdf) < 35_000
    assert "Agency" in gdf.columns
    assert "Yr_Built" in gdf.columns
    assert "Qty_of_Unit" in gdf.columns
