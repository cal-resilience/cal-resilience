"""LOCA2-Hybrid cells as polygons (``tract_surface.md`` sections 1-3).

A cell is the 1/32-degree box whose edges fall on multiples of 1/32 degree,
indexed ``(cell_i, cell_j) = (floor(lat * 32), floor(lon * 32))``: exactly
:func:`cal_resilience.data_sources.cal_adapt.snap_to_loca2_cell`, so a cell here
is the same cell the facility pipeline samples. Cell ``(i, j)`` spans latitude
``[i/32, (i+1)/32)`` and longitude ``[j/32, (j+1)/32)``.
"""

from __future__ import annotations

import math

import numpy as np

from cal_resilience.data_sources.cal_adapt import LOCA2_GRID_DIVISIONS_PER_DEGREE

N = LOCA2_GRID_DIVISIONS_PER_DEGREE

#: Densify cell edges to this step (degrees) before projecting, so a projected
#: cell keeps its true curved outline and adjacent cells still tile exactly
#: (shared edges get identical vertices).
SEGMENT_DEG = 0.005


def cell_index(lat: float, lon: float) -> tuple[int, int]:
    """The ``(cell_i, cell_j)`` containing a coordinate (same as the facility path)."""
    return math.floor(lat * N), math.floor(lon * N)


def cell_bounds(cell_i: int, cell_j: int) -> tuple[float, float, float, float]:
    """``(lon_min, lat_min, lon_max, lat_max)`` of a cell."""
    return cell_j / N, cell_i / N, (cell_j + 1) / N, (cell_i + 1) / N


def cell_ranges(
    minx: np.ndarray, miny: np.ndarray, maxx: np.ndarray, maxy: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Inclusive cell-index ranges ``(i0, i1, j0, j1)`` a set of bounds can touch.

    A bound lying exactly on a cell edge belongs to the cell below or left of
    it (a polygon that only *touches* an edge does not enter the next cell).
    """
    i0 = np.floor(miny * N).astype(np.int64)
    j0 = np.floor(minx * N).astype(np.int64)
    i1 = np.maximum(np.ceil(maxy * N).astype(np.int64) - 1, i0)
    j1 = np.maximum(np.ceil(maxx * N).astype(np.int64) - 1, j0)
    return i0, i1, j0, j1


def cell_polygons(cells, crs: str = "EPSG:4269"):
    """GeoDataFrame of cell boxes for an iterable of ``(cell_i, cell_j)``.

    Edges are densified (:data:`SEGMENT_DEG`) so the boxes keep their outline
    when projected to EPSG:3310 for area work.
    """
    import geopandas as gpd
    import shapely

    pairs = np.asarray(list(cells), dtype=np.int64).reshape(-1, 2)
    ci, cj = pairs[:, 0], pairs[:, 1]
    boxes = shapely.box(cj / N, ci / N, (cj + 1) / N, (ci + 1) / N)
    boxes = shapely.segmentize(boxes, SEGMENT_DEG)
    return gpd.GeoDataFrame(
        {
            "cell_i": ci,
            "cell_j": cj,
            "center_lat": (ci + 0.5) / N,
            "center_lon": (cj + 0.5) / N,
        },
        geometry=boxes,
        crs=crs,
    )
