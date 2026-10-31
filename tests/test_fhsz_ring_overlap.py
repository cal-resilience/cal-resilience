"""Overlapping FHSZ polygons count once in the ring exposure score.

The statewide layer combines the SRA and LRA releases, and in places their
polygons cover the same land. Summing per-polygon intersection areas counted
that land twice, so a building whose near field was entirely Very High could
score 1.9 on a measure defined in [0, 1]. Each piece of land now counts once,
under its worst class, matching ``CalFireFhszSource.classify``.
"""

from __future__ import annotations

import geopandas as gpd
import pytest
from shapely.geometry import Point, box

from cal_resilience.data_sources.calfire_fhsz import CalFireFhszSource

# A point in the Central Valley; the test layers are built around it in metres.
LAT, LON = 38.5, -121.5
WEIGHTS = {"very_high": 1.0, "high": 0.5, "moderate": 0.2}
DISC = [{"id": "disc_0_500m", "inner_km": 0.0, "outer_km": 0.5, "weight": 1.0}]


def _source(tmp_path, polygons: list[tuple[str, object]]) -> CalFireFhszSource:
    """A source over ``polygons``, given as (HAZ_CLASS, geometry in EPSG:3310)."""
    gdf = gpd.GeoDataFrame(
        {"HAZ_CLASS": [c for c, _ in polygons]},
        geometry=[g for _, g in polygons],
        crs="EPSG:3310",
    ).to_crs("EPSG:4326")
    path = tmp_path / "fhsz.geoparquet"
    gdf.to_parquet(path)
    return CalFireFhszSource(layer_path=path, land_mask_path=None)


def _centre():
    return gpd.GeoSeries([Point(LON, LAT)], crs="EPSG:4326").to_crs("EPSG:3310").iloc[0]


def _score(src: CalFireFhszSource) -> dict:
    return src.multi_ring_exposure(
        LAT, LON, rings=DISC, class_weights=WEIGHTS, max_search_km=1.0, clip_to_land_mask=False
    )


def test_a_repeated_polygon_counts_once(tmp_path) -> None:
    """Two copies of a Very High polygon covering the disc score 1, not 2."""
    cover = _centre().buffer(2000)
    out = _score(_source(tmp_path, [("Very High", cover), ("Very High", cover)]))
    assert out["score"] == pytest.approx(1.0, abs=1e-9)
    fractions = out["per_ring"][0]["area_fractions"]
    assert fractions["very_high"] == pytest.approx(1.0, abs=1e-9)
    assert fractions["non_classified"] == pytest.approx(0.0, abs=1e-9)


def test_overlapping_classes_give_the_land_to_the_worst(tmp_path) -> None:
    """Moderate under Very High: the shared land is Very High, the rest Moderate."""
    c = _centre()
    very_high = box(c.x - 2000, c.y - 2000, c.x, c.y + 2000)  # west half of the disc
    moderate = c.buffer(2000)  # the whole disc
    out = _score(_source(tmp_path, [("Moderate", moderate), ("Very High", very_high)]))
    fractions = out["per_ring"][0]["area_fractions"]
    assert fractions["very_high"] == pytest.approx(0.5, abs=1e-6)
    assert fractions["moderate"] == pytest.approx(0.5, abs=1e-6)
    assert sum(fractions.values()) == pytest.approx(1.0, abs=1e-9)
    assert out["score"] == pytest.approx(0.5 * 1.0 + 0.5 * 0.2, abs=1e-6)


def test_disjoint_polygons_are_unchanged(tmp_path) -> None:
    """Without overlap, the fractions are the plain area shares."""
    c = _centre()
    west = box(c.x - 2000, c.y - 2000, c.x, c.y + 2000)
    east = box(c.x, c.y - 2000, c.x + 2000, c.y + 2000)
    out = _score(_source(tmp_path, [("High", west), ("Moderate", east)]))
    fractions = out["per_ring"][0]["area_fractions"]
    assert fractions["high"] == pytest.approx(0.5, abs=1e-6)
    assert fractions["moderate"] == pytest.approx(0.5, abs=1e-6)
    assert out["score"] == pytest.approx(0.5 * 0.5 + 0.5 * 0.2, abs=1e-6)
