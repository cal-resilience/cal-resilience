"""The SABL matcher prefers a potable service area (#277).

Overlapping service areas used to resolve by file order, so a recycled-water
distribution boundary drawn over a city's potable area could win and the
facility was tied to a "utility" that cannot be its drinking supply.
"""

from __future__ import annotations

from pathlib import Path

import pytest

geopandas = pytest.importorskip("geopandas")
from shapely.geometry import box  # noqa: E402

from cal_resilience.data_sources._swrcb_sabl import (  # noqa: E402
    SwrcbSablSource,
    is_nonpotable_boundary,
)
from cal_resilience.water_supply import na_reasons  # noqa: E402

LAT, LON = 37.0, -120.0


def _layer(tmp_path: Path, rows: list[dict]) -> SwrcbSablSource:
    gdf = geopandas.GeoDataFrame(rows, crs="EPSG:4326")
    path = tmp_path / "sabl_polygons.geoparquet"
    gdf.to_parquet(path)
    return SwrcbSablSource(layer_path=path, allow_live_query=False)


def _row(pwsid, geom, state_class="COMMUNITY", pop=5000):
    return {
        "SABL_PWSID": pwsid,
        "WATER_SYSTEM_NAME": pwsid,
        "STATE_CLASSIFICATION": state_class,
        "POPULATION": pop,
        "VERIFIED_STATUS": "Verified",
        "geometry": geom,
    }


BIG = box(LON - 0.05, LAT - 0.05, LON + 0.05, LAT + 0.05)
SMALL = box(LON - 0.01, LAT - 0.01, LON + 0.01, LAT + 0.01)


@pytest.mark.parametrize(
    "first",
    [
        _row("CA_RECYCLED", BIG, state_class="Recycled Water", pop=1),
        _row("CA_POP_ZERO", BIG, state_class="COMMUNITY", pop=0),
    ],
)
def test_potable_area_beats_an_overlapping_nonpotable_boundary(tmp_path, first) -> None:
    # The non-potable boundary is FIRST in file order -- the old matcher took it.
    src = _layer(tmp_path, [first, _row("CA_CITY", SMALL)])
    hit = src.find_water_system(LAT, LON)
    assert hit is not None and hit.pwsid == "CA_CITY"
    assert hit.matched_by == "contains"


def test_only_a_nonpotable_boundary_is_kept_and_reads_as_suspect(tmp_path) -> None:
    src = _layer(tmp_path, [_row("CA_RECYCLED", BIG, state_class="Recycled Water", pop=1)])
    hit = src.find_water_system(LAT, LON)
    assert hit is not None and hit.pwsid == "CA_RECYCLED"
    assert na_reasons.is_suspect_match(hit)  # labelled, not guessed


def test_potable_overlaps_keep_file_order(tmp_path) -> None:
    """Only non-potable boundaries are demoted; other overlaps are unchanged."""
    src = _layer(tmp_path, [_row("CA_A", BIG), _row("CA_B", SMALL)])
    assert src.find_water_system(LAT, LON).pwsid == "CA_A"


def test_nearest_fallback_skips_nonpotable_boundaries(tmp_path) -> None:
    # Point outside both; the recycled boundary is closer (~90 m) than the
    # potable one (~270 m), both inside the 500 m cap.
    recycled = box(LON + 0.001, LAT - 0.01, LON + 0.02, LAT + 0.01)
    potable = box(LON - 0.02, LAT - 0.01, LON - 0.003, LAT + 0.01)
    src = _layer(
        tmp_path,
        [
            _row("CA_RECYCLED", recycled, state_class="Recycled Water", pop=1),
            _row("CA_CITY", potable),
        ],
    )
    hit = src.find_water_system(LAT, LON)
    assert hit is not None and hit.pwsid == "CA_CITY" and hit.matched_by == "nearest"


def test_live_query_prefers_potable(tmp_path, monkeypatch) -> None:
    src = SwrcbSablSource(layer_path=tmp_path / "absent.geoparquet", allow_live_query=True)
    payload = {
        "features": [
            {
                "attributes": {
                    "SABL_PWSID": "CA_RECYCLED",
                    "STATE_CLASSIFICATION": "Recycled Water",
                    "POPULATION": 1,
                }
            },
            {
                "attributes": {
                    "SABL_PWSID": "CA_CITY",
                    "STATE_CLASSIFICATION": "COMMUNITY",
                    "POPULATION": 9000,
                }
            },
        ]
    }
    monkeypatch.setattr(SwrcbSablSource, "_get_json", staticmethod(lambda url: payload))
    assert src.find_water_system(LAT, LON).pwsid == "CA_CITY"


@pytest.mark.parametrize(
    ("state_class", "pop", "expected"),
    [
        ("Recycled Water", 5000, True),
        ("recycled water ", None, True),
        ("COMMUNITY", 0, True),
        ("COMMUNITY", "1", True),
        ("COMMUNITY", 25, False),
        ("COMMUNITY", None, False),
        (None, None, False),
    ],
)
def test_is_nonpotable_boundary(state_class, pop, expected) -> None:
    assert is_nonpotable_boundary(state_class, pop) is expected
