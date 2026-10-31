"""Spatial-index helpers for the offline point-in-polygon adapters.

A linear ``gdf[gdf.contains(point)]`` scan is O(n_polygons) per query. At
statewide portfolio scale — tens of thousands of facilities resolved against
thousands of service-area / basin polygons (SABL ~4,985, DWR i07 ~4,993, SGMA
~515) — that linear scan dominates a full run (~130M containment tests for a
26k-facility default assessment). These helpers prune candidates with the
GeoDataFrame's spatial index (an R-tree, built once and cached on the frame)
before applying the exact predicate, giving identical results in ~O(log n).
"""

from __future__ import annotations


def contained_rows(gdf, point):
    """Rows of ``gdf`` whose geometry **contains** ``point`` — identical to
    ``gdf[gdf.contains(point)]`` but spatial-index accelerated.

    The index prunes to bbox/exact-intersecting candidates
    (``query(point, predicate="intersects")`` — the predicate is applied as
    ``point.intersects(polygon)``), then the exact ``polygon.contains(point)``
    (boundary excluded, matching ``GeoSeries.contains``) is applied to that small
    candidate set, so the result is identical to the linear scan — only cheaper."""
    if gdf is None or len(gdf) == 0:
        return gdf
    idx = gdf.sindex.query(point, predicate="intersects")
    if len(idx) == 0:
        return gdf.iloc[[]]
    cand = gdf.iloc[idx]
    return cand[cand.contains(point)]


def nearest_row_index(gdf, point):
    """Positional index of the geometry in ``gdf`` nearest to ``point`` (exact
    nearest via the spatial index, in the frame's CRS), or ``None`` when empty.

    Used only for the reduced-confidence "no polygon contained the point,
    here's the closest one" fallback, so the small CRS anisotropy of a
    degree-space nearest (vs a projected-metre distance) is immaterial — the
    closest polygon is the same either way at these scales."""
    if gdf is None or len(gdf) == 0:
        return None
    res = gdf.sindex.nearest(point, return_all=False)
    # sindex.nearest returns a (2, k) array: row 0 = input positions, row 1 =
    # tree positions. One input point -> take the single tree position.
    return int(res[1][0])
