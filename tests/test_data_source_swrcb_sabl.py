"""Unit tests for :class:`SwrcbSablSource` (v0.3 water-supply adapter).

Builds a tiny offline GeoParquet with the real SABL schema (``SABL_PWSID``,
``WATER_SY_1``, ``OWNER_TYPE``, ``BOUNDARY_T``, ``VERIFIED_S``, ``COUNTY``) and
two disjoint square service areas, then exercises the point-in-polygon match,
the nearest fallback, and the no-match path — all offline (no ArcGIS REST).
"""

from __future__ import annotations

from pathlib import Path

import pytest

geopandas = pytest.importorskip("geopandas")
shapely_geometry = pytest.importorskip("shapely.geometry")
from shapely.geometry import box  # noqa: E402

from cal_resilience.data_sources._swrcb_sabl import SwrcbSablSource  # noqa: E402


def _make_layer(path: Path) -> None:
    # Two disjoint 1x1 degree service areas well apart in lon.
    gdf = geopandas.GeoDataFrame(
        {
            "SABL_PWSID": ["CA0103009", "CA1910001"],
            "WATER_SY_1": ["City and County of San Francisco - SFPUC", "LADWP"],
            "OWNER_TYPE": ["Local government", "Local government"],
            "BOUNDARY_T": ["Verified", "Verified"],
            "VERIFIED_S": ["Verified", "Provisional"],
            "COUNTY": ["San Francisco", "Los Angeles"],
            "geometry": [box(-122.5, 37.7, -122.4, 37.8), box(-118.3, 34.0, -118.2, 34.1)],
        },
        crs="EPSG:4326",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(path)


@pytest.fixture()
def source(tmp_path: Path) -> SwrcbSablSource:
    layer = tmp_path / "sabl_polygons.geoparquet"
    _make_layer(layer)
    return SwrcbSablSource(layer_path=layer, allow_live_query=False)


def test_point_in_polygon_match(source: SwrcbSablSource) -> None:
    feat = source.find_water_system(lat=37.75, lon=-122.45)
    assert feat is not None
    assert feat.pwsid == "CA0103009"
    assert feat.matched_by == "contains"
    assert feat.is_verified is True
    assert feat.county == "San Francisco"


def test_provisional_not_verified(source: SwrcbSablSource) -> None:
    feat = source.find_water_system(lat=34.05, lon=-118.25)
    assert feat is not None
    assert feat.pwsid == "CA1910001"
    assert feat.is_verified is False  # "Provisional"


def test_nearest_fallback_flags_reduced_confidence(source: SwrcbSablSource) -> None:
    # Just outside the SF polygon's eastern edge (-122.4), about 400 m out at
    # this latitude. Within the 500 m cap, so the nearest fallback still fires
    # and still marks itself reduced-confidence.
    feat = source.find_water_system(lat=37.75, lon=-122.3955)
    assert feat is not None
    assert feat.pwsid == "CA0103009"
    assert feat.matched_by == "nearest"


def test_a_distant_nearest_match_is_capped(source: SwrcbSablSource) -> None:
    """This point is ~8.8 km east of the SF polygon. It used to resolve to
    SFPUC on the nearest fallback; under the 500 m cap it does not (#277).

    A service area is a legal billing boundary, not a continuous field: 8.8 km
    outside one does not make a facility a customer. Statewide this changed
    3,104 gap facilities and withdrew 1,495 scored bands -- a deliberate
    correctness-over-coverage trade."""
    assert source.find_water_system(lat=37.75, lon=-122.30) is None


def test_the_cap_can_be_disabled(tmp_path: Path) -> None:
    """0 means off, and proves the cap rather than a missing layer is what
    drops the distant point above."""
    layer = tmp_path / "sabl_polygons.geoparquet"
    _make_layer(layer)
    src = SwrcbSablSource(layer_path=layer, allow_live_query=False, nearest_max_distance_m=0)
    feat = src.find_water_system(lat=37.75, lon=-122.30)
    assert feat is not None
    assert feat.matched_by == "nearest"


def test_no_match_when_nearest_fallback_disabled(tmp_path: Path) -> None:
    layer = tmp_path / "sabl_polygons.geoparquet"
    _make_layer(layer)
    src = SwrcbSablSource(layer_path=layer, allow_live_query=False, nearest_fallback=False)
    assert src.find_water_system(lat=0.0, lon=0.0) is None


def test_is_available_offline(source: SwrcbSablSource) -> None:
    assert source.is_available() is True


def test_describe_serialisable(source: SwrcbSablSource) -> None:
    import json

    d = source.describe()
    assert d["source_metadata_key"] == "swrcb_sabl"
    json.dumps(d)


def test_centroid_for_returns_interior_point(source: SwrcbSablSource) -> None:
    # By PWSID identity -> an interior (lat, lon) of the service-area polygon.
    c = source.centroid_for("CA0103009")
    assert c is not None
    lat, lon = c
    assert 37.7 <= lat <= 37.8 and -122.5 <= lon <= -122.4  # inside SF box
    # Case-insensitive; unknown PWSID -> None.
    assert source.centroid_for("ca1910001") is not None
    assert source.centroid_for("CA9999999") is None
