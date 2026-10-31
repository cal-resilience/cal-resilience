"""Block x cell and tract x cell weights (``tract_surface.md`` section 3).

A block's 2020 population (``POP20``) and Census land area (``ALAND20``) are
split across the LOCA2 cells it touches **in proportion to the share of the
block's polygon in each cell**, measured in EPSG:3310 (California Albers,
equal-area). Population is assumed spread evenly within a block; that is the
stated assumption of the method.

Tract weights are the block shares summed by (tract, cell):

* ``pop_weight``: the tract's residents in the cell / all its residents
  (primary; NaN for a tract with no residents, which falls back to area later);
* ``area_weight``: the tract's land in the cell / all its land.

Water drops out of the area weights by construction: each block carries its
Census land area, so ocean, bays and lakes weigh nothing. Water-only blocks
with residents (houseboats) keep their population weight. No cell
is dropped here for lacking climate data; that happens at aggregation, with
the weights renormalised and the coverage reported.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from cal_resilience.areas.grid import cell_polygons, cell_ranges

#: Equal-area CRS used for every area measurement.
AREA_CRS = "EPSG:3310"

BLOCK_CELL_COLUMNS = ["GEOID20", "tract_geoid", "cell_i", "cell_j", "frac", "pop", "land_m2"]
TRACT_CELL_COLUMNS = [
    "tract_geoid",
    "cell_i",
    "cell_j",
    "pop",
    "land_m2",
    "pop_weight",
    "area_weight",
]


def block_cell_weights(blocks) -> pd.DataFrame:
    """Split each block across the LOCA2 cells it touches.

    ``blocks`` is a GeoDataFrame in a lat/lon CRS (EPSG:4269 or 4326) with
    ``GEOID20``, ``tract_geoid``, ``POP20``, ``ALAND20``. Returns one row per
    (block, cell) with ``frac`` (share of the block in the cell; sums to 1 per
    block), ``pop`` and ``land_m2``. ``frac`` is renormalised per block, so
    rounding at shared cell edges cannot create or lose people.
    """
    import geopandas as gpd
    import shapely

    if blocks.crs is None or not blocks.crs.is_geographic:
        raise ValueError("blocks must be in a geographic (lat/lon) CRS: cells are lat/lon boxes")
    b = blocks.reset_index(drop=True)
    bounds = b.geometry.bounds
    i0, i1, j0, j1 = cell_ranges(
        bounds["minx"].to_numpy(),
        bounds["miny"].to_numpy(),
        bounds["maxx"].to_numpy(),
        bounds["maxy"].to_numpy(),
    )
    single = (i0 == i1) & (j0 == j1)

    # Blocks wholly inside one cell: the whole block goes to that cell.
    one = pd.DataFrame(
        {
            "GEOID20": b.loc[single, "GEOID20"].to_numpy(),
            "tract_geoid": b.loc[single, "tract_geoid"].to_numpy(),
            "cell_i": i0[single],
            "cell_j": j0[single],
            "frac": 1.0,
        }
    )

    # Blocks crossing a cell edge: intersect with every candidate cell.
    idx = np.flatnonzero(~single)
    parts = [one]
    if idx.size:
        ni = i1[idx] - i0[idx] + 1
        nj = j1[idx] - j0[idx] + 1
        n = ni * nj
        rep = np.repeat(np.arange(idx.size), n)
        k = np.concatenate([np.arange(m) for m in n])
        ci = i0[idx][rep] + k // nj[rep]
        cj = j0[idx][rep] + k % nj[rep]

        geoms = shapely.make_valid(
            gpd.GeoSeries(b.geometry.iloc[idx].to_numpy(), crs=b.crs).to_crs(AREA_CRS).to_numpy()
        )
        uniq, inv = np.unique(np.stack([ci, cj], axis=1), axis=0, return_inverse=True)
        cells = cell_polygons(map(tuple, uniq), crs=b.crs).to_crs(AREA_CRS).geometry.to_numpy()
        inter = shapely.area(shapely.intersection(geoms[rep], cells[inv.ravel()]))
        keep = inter > 0
        multi = pd.DataFrame(
            {
                "GEOID20": b["GEOID20"].to_numpy()[idx][rep][keep],
                "tract_geoid": b["tract_geoid"].to_numpy()[idx][rep][keep],
                "cell_i": ci[keep],
                "cell_j": cj[keep],
                "frac": inter[keep],
            }
        )
        multi["frac"] = multi["frac"] / multi.groupby("GEOID20")["frac"].transform("sum")
        parts.append(multi)

        # A degenerate polygon can intersect nothing with positive area. It
        # must not vanish with its residents: give it whole to the cell holding
        # its representative point.
        lost = np.setdiff1d(b["GEOID20"].to_numpy()[idx], multi["GEOID20"].unique())
        if lost.size:
            lb = b[b["GEOID20"].isin(lost)]
            pts = shapely.point_on_surface(lb.geometry.to_numpy())
            li, _, lj, _ = cell_ranges(
                shapely.get_x(pts), shapely.get_y(pts), shapely.get_x(pts), shapely.get_y(pts)
            )
            parts.append(
                pd.DataFrame(
                    {
                        "GEOID20": lb["GEOID20"].to_numpy(),
                        "tract_geoid": lb["tract_geoid"].to_numpy(),
                        "cell_i": li,
                        "cell_j": lj,
                        "frac": 1.0,
                    }
                )
            )

    out = pd.concat(parts, ignore_index=True)
    attrs = b.set_index("GEOID20")[["POP20", "ALAND20"]]
    out["pop"] = out["frac"] * out["GEOID20"].map(attrs["POP20"]).to_numpy()
    out["land_m2"] = out["frac"] * out["GEOID20"].map(attrs["ALAND20"]).to_numpy()
    return out[BLOCK_CELL_COLUMNS]


def tract_cell_weights(block_cell: pd.DataFrame) -> pd.DataFrame:
    """Tract x cell population and land weights from block x cell shares."""
    # nan-ok: pop and land_m2 are Census counts, never NaN; a tract summing to 0
    # gets a NaN weight below, not a silent 0.
    t = block_cell.groupby(["tract_geoid", "cell_i", "cell_j"], as_index=False)[
        ["pop", "land_m2"]
    ].sum()
    tract_pop = t.groupby("tract_geoid")["pop"].transform("sum")
    tract_land = t.groupby("tract_geoid")["land_m2"].transform("sum")
    t["pop_weight"] = np.where(tract_pop > 0, t["pop"] / tract_pop.where(tract_pop > 0), np.nan)
    # A tract of populated water blocks only (houseboats) has no land: no area weight.
    t["area_weight"] = np.where(
        tract_land > 0, t["land_m2"] / tract_land.where(tract_land > 0), np.nan
    )
    return t[TRACT_CELL_COLUMNS]
