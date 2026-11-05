"""Hazard-zone shares per tract (proposal 0012 PR 7a; ``areas/overlay.py``).

Synthetic blocks and zones in EPSG:3310 (metres), so every share is exact:

    block A  [0, 1000] x [0, 1000]      tract T1, 100 residents
    block B  [1000, 2000] x [0, 1000]   tract T1, 300 residents
    block C  [0, 1000] x [2000, 3000]   tract T2, no residents
    block W  [5000, 6000] x [0, 1000]   tract T3, water only: no land, no residents

    very high  [0, 1000] x [0, 1000]    = all of A
    high       [500, 1500] x [0, 1000]  half over A (very high wins), half of B
    moderate   [0, 500] x [2000, 3000]  half of C
"""

from __future__ import annotations

import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Polygon, box

from cal_resilience.areas.overlay import (
    FHSZ,
    SHARE_COLUMNS,
    TSUNAMI,
    WEIGHTING_AREA_FALLBACK,
    WEIGHTING_NONE,
    WEIGHTING_POP,
    block_fractions,
    dissolve,
    overlay_shares,
)
from cal_resilience.areas.writers import (
    README_FILE,
    SHARES_COLUMNS,
    SHARES_FILE,
    Stamp,
    assert_one_hazard_per_column,
    readme_text,
    write_shares,
)
from cal_resilience.gridded.engine import HAZARDS

CRS = "EPSG:3310"


def _blocks() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {
            "GEOID20": ["A", "B", "C", "W"],
            "tract_geoid": ["06067000100", "06067000100", "06067000200", "06067990000"],
            "POP20": [100, 300, 0, 0],
            "ALAND20": [1e6, 1e6, 1e6, 0.0],
        },
        geometry=[
            box(0, 0, 1000, 1000),
            box(1000, 0, 2000, 1000),
            box(0, 2000, 1000, 3000),
            box(5000, 0, 6000, 1000),
        ],
        crs=CRS,
    )


def _fhsz() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"HAZ_CLASS": ["Very High", "High", "Moderate", "Unknown"], "source_layer": "SRA"},
        geometry=[
            box(0, 0, 1000, 1000),
            box(500, 0, 1500, 1000),
            box(0, 2000, 500, 3000),
            box(0, 0, 3000, 3000),  # not a class: dropped, never counted
        ],
        crs=CRS,
    )


def _share(s, tract, cls, col):
    return float(s[(s.tract_geoid == tract) & (s["class"] == cls)][col].iloc[0])


def test_precedence_counts_overlapping_zones_once_in_the_worse_class() -> None:
    s = overlay_shares(_blocks(), _fhsz(), FHSZ)
    t1 = "06067000100"
    assert _share(s, t1, "very_high", "pop_share") == pytest.approx(100 / 400)
    assert _share(s, t1, "high", "pop_share") == pytest.approx(0.5 * 300 / 400)
    assert _share(s, t1, "non_classified", "pop_share") == pytest.approx(0.5 * 300 / 400)
    assert _share(s, t1, "moderate", "pop_share") == 0.0
    assert _share(s, t1, "very_high", "area_share") == pytest.approx(0.5)
    assert _share(s, t1, "high", "area_share") == pytest.approx(0.25)
    assert set(s[s.tract_geoid == t1].weighting_used) == {WEIGHTING_POP}


def test_every_tract_has_every_class_and_the_shares_sum_to_one() -> None:
    s = overlay_shares(_blocks(), _fhsz(), FHSZ)
    assert tuple(s.columns) == SHARE_COLUMNS
    assert (s.groupby("tract_geoid").size() == len(FHSZ.all_classes)).all()
    sums = s.dropna().groupby("tract_geoid")[["pop_share", "area_share"]].sum()
    np.testing.assert_allclose(sums.to_numpy(), 1.0, rtol=0, atol=1e-12)


def test_a_tract_without_residents_takes_its_area_shares() -> None:
    s = overlay_shares(_blocks(), _fhsz(), FHSZ)
    t2 = s[s.tract_geoid == "06067000200"]
    assert set(t2.weighting_used) == {WEIGHTING_AREA_FALLBACK}
    np.testing.assert_array_equal(t2.pop_share.to_numpy(), t2.area_share.to_numpy())
    assert _share(s, "06067000200", "moderate", "area_share") == pytest.approx(0.5)


def test_a_water_tract_has_no_shares() -> None:
    s = overlay_shares(_blocks(), _fhsz(), FHSZ)
    w = s[s.tract_geoid == "06067990000"]
    assert set(w.weighting_used) == {WEIGHTING_NONE}
    assert w.pop_share.isna().all() and w.area_share.isna().all()


def test_tiling_does_not_change_the_shares() -> None:
    """Zones cut by 700 m tiles give the shares of one big tile."""
    big = overlay_shares(_blocks(), _fhsz(), FHSZ, tile_m=1e6)
    small = overlay_shares(_blocks(), _fhsz(), FHSZ, tile_m=700.0)
    pd.testing.assert_frame_equal(big, small, check_exact=False, rtol=1e-9)


def test_dissolved_parts_are_disjoint() -> None:
    parts = dissolve(FHSZ.zones(_fhsz()), FHSZ.classes, tile_m=700.0)
    by = parts.dissolve("class").geometry
    assert by["very_high"].intersection(by["high"]).area == pytest.approx(0.0, abs=1e-6)
    assert by["high"].area == pytest.approx(500 * 1000)  # the half over A went to very high


def test_a_degenerate_block_goes_whole_to_the_class_at_its_point() -> None:
    b = _blocks().iloc[:1].copy()
    b["geometry"] = [Polygon([(100, 100), (200, 200), (300, 300), (100, 100)])]  # no area
    parts = dissolve(FHSZ.zones(_fhsz()), FHSZ.classes)
    f = block_fractions(b, parts, FHSZ.remainder)
    assert f.to_dict("records") == [{"GEOID20": "A", "class": "very_high", "frac": 1.0}]


def test_tsunami_land_outside_every_polygon_is_unmapped() -> None:
    layer = gpd.GeoDataFrame(
        {"Evacuate": ["Yes, Tsunami Hazard Area", "No, Outside Hazard Area"]},
        geometry=[box(0, 0, 1000, 500), box(0, 500, 1000, 1000)],
        crs=CRS,
    )
    s = overlay_shares(_blocks(), layer, TSUNAMI)
    t1 = "06067000100"
    assert _share(s, t1, "in_hazard_area", "area_share") == pytest.approx(0.25)
    assert _share(s, t1, "outside_hazard_area", "area_share") == pytest.approx(0.25)
    assert _share(s, t1, "unmapped", "area_share") == pytest.approx(0.5)
    assert set(s.hazard_id) == {"tsunami"} and set(s.overlay_id) == {"tsunami"}


def test_a_layer_with_no_zones_leaves_everything_in_the_remainder() -> None:
    empty = gpd.GeoDataFrame({"Evacuate": []}, geometry=[], crs=CRS)
    s = overlay_shares(_blocks(), empty, TSUNAMI)
    assert _share(s, "06067000100", "unmapped", "pop_share") == 1.0


def test_the_shares_file_is_stamped_and_never_crosses_hazards(tmp_path) -> None:
    s = pd.concat(
        [
            overlay_shares(_blocks(), _fhsz(), FHSZ),
            overlay_shares(_blocks(), _fhsz()[:0].assign(Evacuate=[]), TSUNAMI),
        ]
    )
    stamp = Stamp(run_id="r1", framework_commit="abc")
    with pytest.raises(ValueError, match="sha256"):
        write_shares(tmp_path, s, stamp, {"fhsz": "f" * 64})
    path = write_shares(tmp_path, s, stamp, {"fhsz": "f" * 64, "tsunami": "t" * 64})
    df = pd.read_csv(path, dtype={"tract_geoid": str, "county_fips": str})
    assert tuple(df.columns) == SHARES_COLUMNS and path.name == SHARES_FILE
    assert_one_hazard_per_column(df.columns, (*HAZARDS, "tsunami"))
    assert set(df.run_id) == {"r1"} and set(df.county_fips) == {"067"}
    assert set(df[df.overlay_id == "tsunami"].source_sha256) == {"t" * 64}
    md = readme_text(stamp, ["a", "b", "c"], [SHARES_FILE, README_FILE], ["wildfire"])
    assert "tract_shares.csv" in md and "2011 LRA" in md


_FHSZ_CACHE = Path("data/interim/calfire_fhsz/fhsz_combined.geoparquet")
_TSUNAMI_CACHE = Path("data/interim/cgs_tsunami/tsunami_hazard_areas.geoparquet")
_BLOCKS_CACHE = Path("data/interim/census_blocks_2020/blocks.geoparquet")


@pytest.mark.slow
@pytest.mark.skipif(
    not all(p.exists() for p in (_FHSZ_CACHE, _TSUNAMI_CACHE, _BLOCKS_CACHE)),
    reason="needs the FHSZ, tsunami and census block caches",
)
def test_real_blocks_wholly_in_one_class_agree_with_the_facility_lookup() -> None:
    """Los Angeles County (``OVERLAY_XCHECK_COUNTY`` to change): for blocks
    lying wholly in one class, the facility point lookup at the block's
    representative point returns that class."""
    import shapely

    from cal_resilience.areas.census import load_blocks
    from cal_resilience.data_sources.calfire_fhsz import CalFireFhszSource
    from cal_resilience.data_sources.cgs_tsunami import CgsTsunamiSource

    county = os.environ.get("OVERLAY_XCHECK_COUNTY", "037")
    b = load_blocks(columns=["GEOID20", "tract_geoid", "POP20", "ALAND20", "geometry"])
    b = b[b.tract_geoid.str[2:5] == county].reset_index(drop=True)
    fhsz, tsunami = CalFireFhszSource(), CgsTsunamiSource()
    rng = np.random.default_rng(0)
    for overlay, path in ((FHSZ, _FHSZ_CACHE), (TSUNAMI, _TSUNAMI_CACHE)):
        layer = gpd.read_parquet(path)
        layer = layer[layer.intersects(b.to_crs(layer.crs).union_all().envelope)]
        f = block_fractions(b, dissolve(overlay.zones(layer), overlay.classes), overlay.remainder)
        whole = f[f.frac > 1 - 1e-9]
        for cls in overlay.all_classes:
            ids = whole[whole["class"] == cls].GEOID20.to_numpy()
            for g in rng.choice(ids, size=min(40, len(ids)), replace=False):
                p = shapely.point_on_surface(b[g == b.GEOID20].to_crs(4326).geometry.iloc[0])
                if overlay is FHSZ:
                    assert fhsz.classify(p.y, p.x) == cls, g
                else:
                    assert tsunami.in_hazard_area(p.y, p.x) == (cls == "in_hazard_area"), g
