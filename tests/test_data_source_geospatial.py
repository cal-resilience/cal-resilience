"""Unit tests for the geospatial point-in-polygon data sources.

Each test builds a deterministic fixture GeoParquet in ``tmp_path`` from
small hand-crafted polygons, then queries the source at known points. This
keeps the test fast (no network, no dependency on third-party layer files)
while still exercising the CRS handling, column-name detection, and
fallback logic that the production adapter relies on.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pytest
from shapely.geometry import Polygon

from cal_resilience.data_sources.calfire_fhsz import CalFireFhszSource
from cal_resilience.data_sources.cgs_tsunami import CgsTsunamiSource
from cal_resilience.data_sources.fema_nfhl import FemaNfhlSource


# --------------------------------------------------------------------------- #
# Fixture builders
# --------------------------------------------------------------------------- #
def _write_gpq(gdf: gpd.GeoDataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(path)
    return path


@pytest.fixture()
def fhsz_fixture(tmp_path: Path) -> Path:
    """Two overlapping FHSZ polygons: one High, one Very High.

    The Very High polygon sits inside the High polygon so we can exercise
    the worst-of-overlap rule.
    """
    high = Polygon([(-121.6, 38.5), (-121.4, 38.5), (-121.4, 38.7), (-121.6, 38.7)])
    very_high = Polygon([(-121.55, 38.55), (-121.45, 38.55), (-121.45, 38.65), (-121.55, 38.65)])
    gdf = gpd.GeoDataFrame(
        {"HAZ_CLASS": ["High", "Very High"]},
        geometry=[high, very_high],
        crs="EPSG:4326",
    )
    return _write_gpq(gdf, tmp_path / "fhsz.geoparquet")


@pytest.fixture()
def nfhl_fixture(tmp_path: Path) -> Path:
    ae = Polygon([(-121.5, 38.55), (-121.45, 38.55), (-121.45, 38.6), (-121.5, 38.6)])
    x = Polygon([(-121.4, 38.5), (-121.3, 38.5), (-121.3, 38.6), (-121.4, 38.6)])
    gdf = gpd.GeoDataFrame({"FLD_ZONE": ["AE", "X"]}, geometry=[ae, x], crs="EPSG:4326")
    return _write_gpq(gdf, tmp_path / "nfhl.geoparquet")


@pytest.fixture()
def tsunami_fixture(tmp_path: Path) -> Path:
    coastal = Polygon([(-122.52, 37.70), (-122.48, 37.70), (-122.48, 37.80), (-122.52, 37.80)])
    gdf = gpd.GeoDataFrame({"hazard": [True]}, geometry=[coastal], crs="EPSG:4326")
    return _write_gpq(gdf, tmp_path / "tsunami.geoparquet")


# --------------------------------------------------------------------------- #
# CAL FIRE FHSZ
# --------------------------------------------------------------------------- #
class TestCalFireFhsz:
    def test_point_in_very_high(self, fhsz_fixture: Path) -> None:
        src = CalFireFhszSource(layer_path=fhsz_fixture)
        assert src.classify(lat=38.60, lon=-121.50) == "very_high"

    def test_point_in_high_only(self, fhsz_fixture: Path) -> None:
        # just inside the outer polygon, outside the inner one
        src = CalFireFhszSource(layer_path=fhsz_fixture)
        assert src.classify(lat=38.51, lon=-121.58) == "high"

    def test_point_outside_all_polygons(self, fhsz_fixture: Path) -> None:
        src = CalFireFhszSource(layer_path=fhsz_fixture)
        assert src.classify(lat=35.0, lon=-120.0) == "non_classified"

    def test_describe_and_availability(self, fhsz_fixture: Path) -> None:
        src = CalFireFhszSource(layer_path=fhsz_fixture)
        assert src.is_available()
        meta = src.describe()
        assert meta["source_metadata_key"] == "calfire_fhsz"
        assert meta["vintage"] == 2024

    def test_missing_layer_raises(self, tmp_path: Path) -> None:
        src = CalFireFhszSource(layer_path=tmp_path / "nope.geoparquet")
        assert not src.is_available()
        with pytest.raises(FileNotFoundError):
            src.classify(lat=38.5, lon=-121.5)


# --------------------------------------------------------------------------- #
# FEMA NFHL
# --------------------------------------------------------------------------- #
class TestFemaNfhl:
    def test_offline_point_in_ae_zone(self, nfhl_fixture: Path) -> None:
        src = FemaNfhlSource(layer_path=nfhl_fixture, allow_live_query=False)
        assert src.classify(lat=38.58, lon=-121.48) == "AE"

    def test_offline_point_in_x_zone(self, nfhl_fixture: Path) -> None:
        src = FemaNfhlSource(layer_path=nfhl_fixture, allow_live_query=False)
        assert src.classify(lat=38.55, lon=-121.35) == "X"

    def test_offline_point_outside_returns_x(self, nfhl_fixture: Path) -> None:
        src = FemaNfhlSource(layer_path=nfhl_fixture, allow_live_query=False)
        # Far from all polygons; NFHL treats unmapped areas as X-equivalent.
        assert src.classify(lat=34.0, lon=-118.0) == "X"

    def test_live_query_intersect(self, tmp_path: Path) -> None:
        """When offline layer is missing and live query is allowed, the
        adapter should hit the REST service and parse the first feature.
        """
        fake_response = {
            "features": [{"attributes": {"FLD_ZONE": "VE"}}],
        }
        src = FemaNfhlSource(layer_path=tmp_path / "missing.geoparquet", allow_live_query=True)

        class _FakeResp:
            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                pass

            def read(self) -> bytes:  # not used; json.load reads via .read()
                return b""

        # json.load calls .read() on the file-like; give it a StringIO wrapper.
        import io
        import json

        def _fake_urlopen(url: str, timeout: int = 30) -> io.StringIO:
            return io.StringIO(json.dumps(fake_response))

        with patch("urllib.request.urlopen", _fake_urlopen):
            assert src.classify(lat=37.8, lon=-122.5) == "VE"

    def test_live_query_failure_raises(self, tmp_path: Path) -> None:
        """A transient live-query failure must raise, not silently score the
        facility as zone X (=> flood low). Issue #33."""
        src = FemaNfhlSource(layer_path=tmp_path / "missing.geoparquet", allow_live_query=True)
        with (
            patch("urllib.request.urlopen", side_effect=OSError("network down")),
            pytest.raises(RuntimeError, match="FEMA NFHL live query failed"),
        ):
            src.classify(lat=37.8, lon=-122.5)


# --------------------------------------------------------------------------- #
# CGS Tsunami
# --------------------------------------------------------------------------- #
class TestCgsTsunami:
    def test_point_inside_hazard_area(self, tsunami_fixture: Path) -> None:
        src = CgsTsunamiSource(layer_path=tsunami_fixture)
        # Ocean Beach is inside our fake coastal polygon
        assert src.in_hazard_area(lat=37.75, lon=-122.50) is True

    def test_point_outside_hazard_area(self, tsunami_fixture: Path) -> None:
        src = CgsTsunamiSource(layer_path=tsunami_fixture)
        # Downtown Sacramento
        assert src.in_hazard_area(lat=38.58, lon=-121.49) is False

    def test_missing_layer_raises(self, tmp_path: Path) -> None:
        src = CgsTsunamiSource(layer_path=tmp_path / "nope.geoparquet")
        with pytest.raises(FileNotFoundError):
            src.in_hazard_area(lat=37.75, lon=-122.50)

    def test_describe(self, tsunami_fixture: Path) -> None:
        src = CgsTsunamiSource(layer_path=tsunami_fixture)
        assert src.describe()["source_metadata_key"] == "cgs_tsunami"
        assert src.is_available()
