"""Unit tests for the pure tiling logic in scripts/build_portfolio_dem.py.

These exercise the bbox / pixel-size / county-grouping helpers only —
no HTTP to USGS 3DEP, no ``gdalbuildvrt`` subprocess. The side-effecting
steps (``_fetch_tile`` / ``_build_vrt``) are deliberately untested here.

``scripts/`` is not an importable package, so we load the module by path.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from cal_resilience.portfolio.schema import Facility

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "build_portfolio_dem.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_portfolio_dem", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Register before exec so dataclass field-type resolution can find the
    # module in sys.modules (dataclasses looks it up during class creation).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bpd = _load_module()


def _facility(bldg_id: str, county: str, lat: float | None, lon: float | None) -> Facility:
    return Facility(
        bldg_id=bldg_id,
        bldg_name=f"Facility {bldg_id}",
        address="1 Test St",
        city="Testville",
        county=county,
        latitude=lat,
        longitude=lon,
    )


@pytest.fixture()
def mixed_portfolio() -> list[Facility]:
    """Two tidal counties (Los Angeles, San Diego) + one non-tidal (Fresno)."""
    return [
        # Los Angeles — two facilities spanning a small box.
        _facility("LA-1", "Los Angeles", 33.90, -118.40),
        _facility("LA-2", "Los Angeles", 34.05, -118.25),
        # San Diego — single facility.
        _facility("SD-1", "San Diego", 32.72, -117.16),
        # Fresno — non-tidal, must be excluded entirely.
        _facility("FR-1", "Fresno", 36.75, -119.77),
    ]


# --------------------------------------------------------------------------- #
# tidal_facilities / plan_county_tiles: only tidal counties get tiles
# --------------------------------------------------------------------------- #
def test_non_tidal_county_excluded(mixed_portfolio: list[Facility]) -> None:
    kept = bpd.tidal_facilities(mixed_portfolio)
    counties = {f.county for f in kept}
    assert counties == {"Los Angeles", "San Diego"}
    assert "Fresno" not in counties


def test_ungeocoded_facility_dropped() -> None:
    facilities = [
        _facility("LA-1", "Los Angeles", 34.0, -118.3),
        _facility("LA-NOGEO", "Los Angeles", None, None),
    ]
    kept = bpd.tidal_facilities(facilities)
    assert [f.bldg_id for f in kept] == ["LA-1"]


def test_county_matching_is_case_and_whitespace_insensitive() -> None:
    facilities = [_facility("X", "  los angeles ", 34.0, -118.3)]
    kept = bpd.tidal_facilities(facilities)
    assert len(kept) == 1


def test_plan_one_tile_per_tidal_county(mixed_portfolio: list[Facility]) -> None:
    tiles = bpd.plan_county_tiles(mixed_portfolio)
    # Only the two tidal counties, sorted by name.
    assert [t.county for t in tiles] == ["Los Angeles", "San Diego"]
    n_by_county = {t.county: t.n_facilities for t in tiles}
    assert n_by_county == {"Los Angeles": 2, "San Diego": 1}


def test_plan_empty_when_no_tidal_facilities() -> None:
    tiles = bpd.plan_county_tiles([_facility("FR-1", "Fresno", 36.75, -119.77)])
    assert tiles == []


# --------------------------------------------------------------------------- #
# facilities_bbox: bounds the facilities plus the buffer
# --------------------------------------------------------------------------- #
def test_bbox_bounds_facilities_plus_buffer() -> None:
    facilities = [
        _facility("A", "Los Angeles", 33.90, -118.40),
        _facility("B", "Los Angeles", 34.05, -118.25),
    ]
    buf = 0.02
    bbox = bpd.facilities_bbox(facilities, buffer_deg=buf)
    # Longitudes: min -118.40, max -118.25; latitudes: min 33.90, max 34.05.
    assert bbox.xmin == pytest.approx(-118.40 - buf)
    assert bbox.xmax == pytest.approx(-118.25 + buf)
    assert bbox.ymin == pytest.approx(33.90 - buf)
    assert bbox.ymax == pytest.approx(34.05 + buf)
    # Every facility lies strictly inside the buffered box.
    for f in facilities:
        assert bbox.xmin < f.longitude < bbox.xmax
        assert bbox.ymin < f.latitude < bbox.ymax


def test_bbox_single_facility_is_symmetric_square() -> None:
    bbox = bpd.facilities_bbox([_facility("S", "San Diego", 32.72, -117.16)], buffer_deg=0.02)
    assert bbox.xmax - bbox.xmin == pytest.approx(0.04)
    assert bbox.ymax - bbox.ymin == pytest.approx(0.04)


def test_bbox_empty_raises() -> None:
    with pytest.raises(ValueError, match="at least one facility"):
        bpd.facilities_bbox([])


# --------------------------------------------------------------------------- #
# pixel_size: resolution + cap
# --------------------------------------------------------------------------- #
def test_pixel_size_at_one_arcsec() -> None:
    # A 0.1deg x 0.05deg box at 1 arc-second = 0.1*3600 x 0.05*3600 = 360 x 180.
    bbox = bpd.BBox(xmin=-118.0, ymin=34.0, xmax=-117.9, ymax=34.05)
    w, h = bpd.pixel_size(bbox, resolution_arcsec=1.0, max_px=4000)
    assert (w, h) == (360, 180)


def test_pixel_size_respects_cap() -> None:
    # A 2deg span at 1 arc-second wants 7200 px but is capped to max_px.
    bbox = bpd.BBox(xmin=-120.0, ymin=34.0, xmax=-118.0, ymax=36.0)
    w, h = bpd.pixel_size(bbox, resolution_arcsec=1.0, max_px=4000)
    assert w == 4000
    assert h == 4000


def test_pixel_size_coarser_resolution_fewer_pixels() -> None:
    # Same 0.1deg span at 3 arc-seconds -> 0.1*3600/3 = 120 px.
    bbox = bpd.BBox(xmin=-118.0, ymin=34.0, xmax=-117.9, ymax=34.1)
    w, h = bpd.pixel_size(bbox, resolution_arcsec=3.0, max_px=4000)
    assert w == 120
    assert h == 120


def test_pixel_size_floor_of_one() -> None:
    # A degenerate tiny box still yields at least 1x1.
    bbox = bpd.BBox(xmin=-118.0, ymin=34.0, xmax=-118.0, ymax=34.0)
    w, h = bpd.pixel_size(bbox, resolution_arcsec=1.0, max_px=4000)
    assert (w, h) == (1, 1)


def test_pixel_size_rejects_bad_params() -> None:
    bbox = bpd.BBox(xmin=-118.0, ymin=34.0, xmax=-117.9, ymax=34.1)
    with pytest.raises(ValueError, match="resolution_arcsec must be positive"):
        bpd.pixel_size(bbox, resolution_arcsec=0.0)
    with pytest.raises(ValueError, match="max_px must be >= 1"):
        bpd.pixel_size(bbox, max_px=0)


# --------------------------------------------------------------------------- #
# plan_county_tiles honors resolution/cap; export_url is well-formed
# --------------------------------------------------------------------------- #
def test_plan_tiles_apply_cap(mixed_portfolio: list[Facility]) -> None:
    tiles = bpd.plan_county_tiles(mixed_portfolio, resolution_arcsec=0.1, max_px=500)
    for tile in tiles:
        assert tile.width_px <= 500
        assert tile.height_px <= 500


def test_export_url_contains_bbox_and_size() -> None:
    tile = bpd.CountyTile(
        county="San Diego",
        bbox=bpd.BBox(xmin=-117.2, ymin=32.7, xmax=-117.1, ymax=32.75),
        width_px=360,
        height_px=180,
        n_facilities=1,
    )
    url = bpd.export_url(tile)
    assert "bbox=-117.2,32.7,-117.1,32.75" in url
    assert "size=360,180" in url
    assert "format=tiff" in url


def test_county_slug() -> None:
    assert bpd._county_slug("San Luis Obispo") == "san_luis_obispo"
    assert bpd._county_slug("  Los Angeles ") == "los_angeles"
