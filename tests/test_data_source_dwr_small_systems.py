"""Unit tests for :class:`DwrSmallSystemsSource` (v0.3 sub-SABL fallback).

Builds a tiny offline GeoParquet with the real i07 schema (``PWSID``,
``WATER_SYSTEM_NAME``, ``COUNTY``, ``POPULATION``, ``SERVICE_CONNECTIONS``,
``FINAL_SAFER_STATUS``) and exercises the point-in-polygon match, the
**overlap disambiguation** (smallest-area wins — i07 polygons overlap, unlike
SABL), the opt-in nearest fallback, and the no-match path — all offline.
"""

from __future__ import annotations

from pathlib import Path

import pytest

geopandas = pytest.importorskip("geopandas")
shapely_geometry = pytest.importorskip("shapely.geometry")
from shapely.geometry import box  # noqa: E402

from cal_resilience.data_sources._dwr_small_systems import DwrSmallSystemsSource  # noqa: E402


def _make_layer(path: Path) -> None:
    # Three systems: a disjoint one (CA9990001), and two OVERLAPPING ones — a
    # big enclosing polygon (CA9990002) and a small one (CA9990003) nested
    # inside it. A point in the overlap must resolve to the smaller (specific).
    gdf = geopandas.GeoDataFrame(
        {
            "PWSID": ["CA9990001", "CA9990002", "CA9990003"],
            "WATER_SYSTEM_NAME": ["LONE PINE MWC", "BIG VALLEY CSD", "NESTED MHP"],
            "COUNTY": ["Inyo", "Lake", "Lake"],
            "POPULATION": [120, 4000, 45],
            "SERVICE_CONNECTIONS": [40, 1200, 15],
            "FINAL_SAFER_STATUS": ["Not At-Risk", "At-Risk", "Potentially At-Risk"],
            "geometry": [
                box(-118.10, 36.60, -118.00, 36.70),  # disjoint, far east
                box(-122.90, 39.00, -122.70, 39.20),  # big enclosing
                box(-122.85, 39.05, -122.80, 39.10),  # small, nested inside big
            ],
        },
        crs="EPSG:4326",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(path)


@pytest.fixture()
def source(tmp_path: Path) -> DwrSmallSystemsSource:
    layer = tmp_path / "i07_small_systems.geoparquet"
    _make_layer(layer)
    return DwrSmallSystemsSource(layer_path=layer, allow_live_query=False)


def test_point_in_polygon_match(source: DwrSmallSystemsSource) -> None:
    feat = source.find_small_system(lat=36.65, lon=-118.05)
    assert feat is not None
    assert feat.pwsid == "CA9990001"
    assert feat.matched_by == "contains"
    assert feat.county == "Inyo"
    assert feat.population == 120
    assert feat.service_connections == 40
    assert feat.safer_status == "Not At-Risk"


def test_overlap_resolves_to_smallest_system(source: DwrSmallSystemsSource) -> None:
    # A point inside BOTH the big enclosing polygon and the small nested one.
    feat = source.find_small_system(lat=39.075, lon=-122.825)
    assert feat is not None
    assert feat.pwsid == "CA9990003"  # the smaller, more-specific system wins
    assert feat.matched_by == "contains"


def test_point_only_in_big_polygon(source: DwrSmallSystemsSource) -> None:
    # Inside the big polygon but outside the nested small one -> the big one.
    feat = source.find_small_system(lat=39.15, lon=-122.75)
    assert feat is not None
    assert feat.pwsid == "CA9990002"


def test_no_match_by_default(source: DwrSmallSystemsSource) -> None:
    # nearest_fallback defaults OFF (i07 is already a fallback tier).
    assert source.find_small_system(lat=0.0, lon=0.0) is None


def test_nearest_fallback_opt_in_flags_reduced_confidence(tmp_path: Path) -> None:
    layer = tmp_path / "i07_small_systems.geoparquet"
    _make_layer(layer)
    src = DwrSmallSystemsSource(layer_path=layer, allow_live_query=False, nearest_fallback=True)
    feat = src.find_small_system(lat=36.65, lon=-117.90)  # just east of CA9990001
    assert feat is not None
    assert feat.pwsid == "CA9990001"
    assert feat.matched_by == "nearest"


def test_is_available_offline(source: DwrSmallSystemsSource) -> None:
    assert source.is_available() is True


def test_describe_serialisable(source: DwrSmallSystemsSource) -> None:
    import json

    d = source.describe()
    assert d["source_metadata_key"] == "dwr_small_systems"
    json.dumps(d)


def test_registered_in_registry() -> None:
    from cal_resilience.data_sources import get_class

    assert get_class("dwr_small_systems") is DwrSmallSystemsSource
