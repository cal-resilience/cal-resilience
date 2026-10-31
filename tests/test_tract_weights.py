"""Tract-surface geography: LOCA2 cells and block / tract weights (proposal 0012 PR 1).

Synthetic geometry only, so CI needs no Census download. The statewide build
(scripts/build_tract_weights.py) reconciles the real layers: population sums to
39,538,223, block land to tract land, weights to 1 per tract.
"""

from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Polygon, box

from cal_resilience.areas.grid import N, cell_bounds, cell_index, cell_polygons, cell_ranges
from cal_resilience.areas.weights import block_cell_weights, tract_cell_weights
from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

# A cell near Sacramento: cell (1235, -3888) spans lat 38.59375-38.625, lon -121.5 to -121.46875.
CI, CJ = 1235, -3888
LAT0, LON0 = CI / N, CJ / N
D = 1 / N  # one cell, in degrees


class TestGrid:
    @pytest.mark.parametrize("lat,lon", [(38.6, -121.49), (34.05, -118.24), (41.75, -124.2)])
    def test_cell_index_is_the_facility_path_cell(self, lat, lon) -> None:
        assert cell_index(lat, lon) == snap_to_loca2_cell(lat, lon)

    def test_cell_bounds(self) -> None:
        lon_min, lat_min, lon_max, lat_max = cell_bounds(CI, CJ)
        assert (lat_min, lat_max) == (LAT0, LAT0 + D)
        assert (lon_min, lon_max) == (LON0, LON0 + D)

    def test_touching_an_edge_does_not_enter_the_next_cell(self) -> None:
        # A box ending exactly on the cell's top / right edge stays in one cell.
        i0, i1, j0, j1 = cell_ranges(
            np.array([LON0]), np.array([LAT0]), np.array([LON0 + D]), np.array([LAT0 + D])
        )
        assert (i0[0], i1[0], j0[0], j1[0]) == (CI, CI, CJ, CJ)

    def test_cell_polygons_are_densified_boxes(self) -> None:
        g = cell_polygons([(CI, CJ)])
        assert g.loc[0, "cell_i"] == CI and g.loc[0, "cell_j"] == CJ
        assert g.geometry.iloc[0].bounds == pytest.approx((LON0, LAT0, LON0 + D, LAT0 + D))
        assert len(g.geometry.iloc[0].exterior.coords) > 5  # densified, not 5 corners
        assert math.isclose(g.loc[0, "center_lat"], LAT0 + D / 2)


def _blocks(rows):
    return gpd.GeoDataFrame(
        [{"GEOID20": g, "tract_geoid": g[:11], "POP20": p, "ALAND20": a} for g, p, a, _ in rows],
        geometry=[geom for *_, geom in rows],
        crs="EPSG:4269",
    )


INSIDE = box(LON0 + 0.2 * D, LAT0 + 0.2 * D, LON0 + 0.4 * D, LAT0 + 0.4 * D)
# Straddles the vertical edge between cell (CI, CJ) and (CI, CJ+1), half in each.
STRADDLE = box(LON0 + 0.75 * D, LAT0 + 0.2 * D, LON0 + 1.25 * D, LAT0 + 0.4 * D)


class TestBlockWeights:
    def test_a_block_inside_one_cell_goes_wholly_to_it(self) -> None:
        bc = block_cell_weights(_blocks([("060670001001000", 100, 5000, INSIDE)]))
        assert len(bc) == 1
        r = bc.iloc[0]
        assert (r["cell_i"], r["cell_j"], r["frac"], r["pop"], r["land_m2"]) == (
            CI,
            CJ,
            1.0,
            100,
            5000,
        )

    def test_a_straddling_block_splits_by_area(self) -> None:
        bc = block_cell_weights(_blocks([("060670001001000", 100, 5000, STRADDLE)]))
        assert sorted(bc.cell_j) == [CJ, CJ + 1]
        assert bc.frac.to_numpy() == pytest.approx([0.5, 0.5], abs=1e-3)
        assert bc["pop"].sum() == pytest.approx(100)
        assert bc["land_m2"].sum() == pytest.approx(5000)

    def test_a_populated_water_block_keeps_its_residents_and_no_land(self) -> None:
        bc = block_cell_weights(_blocks([("060670001001000", 12, 0, INSIDE)]))
        assert bc["pop"].sum() == 12 and bc["land_m2"].sum() == 0

    def test_a_degenerate_straddling_polygon_does_not_lose_its_residents(self) -> None:
        # Zero-area "polygon" crossing the edge: intersects nothing with area.
        y = LAT0 + 0.3 * D
        sliver = Polygon([(LON0 + 0.75 * D, y), (LON0 + 1.25 * D, y), (LON0 + 0.75 * D, y)])
        bc = block_cell_weights(_blocks([("060670001001000", 7, 10, sliver)]))
        assert bc["pop"].sum() == 7 and bc.frac.sum() == pytest.approx(1.0)

    def test_projected_crs_is_refused(self) -> None:
        b = _blocks([("060670001001000", 1, 1, INSIDE)]).to_crs("EPSG:3310")
        with pytest.raises(ValueError, match="geographic"):
            block_cell_weights(b)


class TestTractWeights:
    def test_weights_sum_to_one_and_split_correctly(self) -> None:
        bc = block_cell_weights(
            _blocks(
                [
                    ("060670001001000", 300, 1000, INSIDE),  # cell (CI, CJ)
                    ("060670001001001", 100, 3000, STRADDLE),  # half and half
                ]
            )
        )
        t = tract_cell_weights(bc).set_index("cell_j")
        assert t["pop_weight"].sum() == pytest.approx(1.0)
        assert t["area_weight"].sum() == pytest.approx(1.0)
        # residents: 300 + 50 in the first cell, 50 in the second
        assert t.loc[CJ, "pop_weight"] == pytest.approx(350 / 400, abs=1e-3)
        # land: 1000 + 1500 in the first cell, 1500 in the second
        assert t.loc[CJ, "area_weight"] == pytest.approx(2500 / 4000, abs=1e-3)

    def test_a_tract_without_residents_has_no_population_weight(self) -> None:
        t = tract_cell_weights(block_cell_weights(_blocks([("060670001001000", 0, 800, INSIDE)])))
        assert math.isnan(t.loc[0, "pop_weight"]) and t.loc[0, "area_weight"] == 1.0

    def test_a_water_only_populated_tract_has_no_area_weight(self) -> None:
        t = tract_cell_weights(block_cell_weights(_blocks([("060670001001000", 9, 0, INSIDE)])))
        assert t.loc[0, "pop_weight"] == 1.0 and math.isnan(t.loc[0, "area_weight"])
