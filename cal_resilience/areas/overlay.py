"""Pattern B/C shares per tract (``tract_surface.md`` §6; proposal 0012 PR 7a).

A tract gets the **share of its population and of its land area in each hazard
class**, not a class. The shares are reported and never scored: no guidance
says what share of a tract in a zone makes it "high" (§6).

1. **Dissolve with precedence.** Zones are clipped to tiles (:data:`TILE_M`)
   and, tile by tile, each class keeps only what no higher class holds, so
   overlapping zones are never counted twice. Land in no zone is the overlay's
   remainder class.
2. **Blocks.** Each 2020 block's polygon is intersected with the class parts in
   EPSG:3310 (equal-area): ``frac`` is the share of the block in each class.
3. **Tracts.** Population shares weight ``frac`` by block ``POP20``, area
   shares by block ``ALAND20``, the convention of the Pattern A weights
   (``areas/weights.py``). A tract without residents takes its area shares as
   population shares, flagged ``weighting_used = area_no_population``; a tract
   with neither land nor residents has no shares (``none``).

Overlays (7a, 7b):

- **FHSZ** (``wildfire``): very high > high > moderate; land in no zone is
  ``non_classified``, the facility class (``data_sources/calfire_fhsz.py``).
  The layer mixes vintages (``config/sources.yaml`` ``calfire_fhsz``): the
  2024 SRA maps class all three, the 2011 LRA layer maps very high only. So in
  local responsibility areas ``non_classified`` includes land that newer LRA
  maps class high or moderate, exactly as for a building there.
- **Tsunami** (``tsunami``): the CGS emergency-planning layer pairs each mapped
  county with a hazard polygon and an outside polygon that together tile it.
  ``in_hazard_area`` > ``outside_hazard_area``; land in no polygon (a county
  CGS did not map) is ``unmapped``, never read as outside the hazard.
- **Flood** (``flooding``), from three NFHL layers: SFHA ``sfha_coastal_v``
  (V, VE) > ``sfha_riverine_a`` (every A zone), the facility indicators'
  split > ``undetermined_d`` (zone D: studied, hazard undetermined) >
  ``mapped_outside_sfha`` (inside an effective FIRM panel, printed or not);
  land outside every panel is ``unmapped``. The memo's ``nfhl_mapped_share``
  is one minus the ``unmapped`` share. Moderate (0.2%-annual-chance) zones
  are not separated: like the facility hazard, they are outside the SFHA.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from cal_resilience.areas.weights import AREA_CRS

#: Dissolve tile edge (m, EPSG:3310). Keeps every intersection local and cheap.
TILE_M = 20_000.0

WEIGHTING_AREA_FALLBACK = "area_no_population"
WEIGHTING_POP = "pop"
WEIGHTING_NONE = "none"

SHARE_COLUMNS = (
    "tract_geoid",
    "hazard_id",
    "overlay_id",
    "class",
    "pop_share",
    "area_share",
    "weighting_used",
)


@dataclass(frozen=True)
class Overlay:
    """A class layer: its classes in precedence order (worst first) and the
    class of land in no polygon."""

    overlay_id: str
    hazard_id: str
    #: the ``config/sources.yaml`` ids it reads
    source_ids: tuple[str, ...]
    classes: tuple[str, ...]
    remainder: str
    #: {source id: raw layer} -> GeoDataFrame with ``class`` and geometry
    zones: Callable

    @property
    def all_classes(self) -> tuple[str, ...]:
        return (*self.classes, self.remainder)

    def layers(self, layer) -> dict:
        """``layer`` as ``{source id: layer}``; a bare layer for a one-source overlay."""
        if isinstance(layer, Mapping):
            missing = set(self.source_ids) - set(layer)
            if missing:
                raise ValueError(f"{self.overlay_id}: missing layers {sorted(missing)}")
            return dict(layer)
        if len(self.source_ids) != 1:
            raise ValueError(f"{self.overlay_id} reads {self.source_ids}: pass a mapping")
        return {self.source_ids[0]: layer}


def _one(fn):
    """A one-source overlay's ``zones``: takes ``{source id: layer}`` or the layer."""
    return lambda layers: fn(next(iter(layers.values())) if isinstance(layers, Mapping) else layers)


def _flood_zones(layers):
    """SFHA V and A zones (the facility indicators' split, ``hazards/flooding.py``),
    zone D, and the FIRM panel footprints as studied land outside both."""
    import geopandas as gpd

    from cal_resilience.hazards.flooding import classify_zone

    sfha = layers["fema_nfhl"].to_crs("EPSG:4326")
    va = [classify_zone(z) for z in sfha["FLD_ZONE"].astype(str)]
    cls = np.array(
        ["sfha_coastal_v" if v else "sfha_riverine_a" if a else "" for v, a in va], dtype=object
    )
    frames = [
        sfha.assign(**{"class": cls})[cls != ""][["class", "geometry"]],
        layers["fema_nfhl_zone_d"].to_crs("EPSG:4326").assign(**{"class": "undetermined_d"}),
        layers["fema_firm_panels"].to_crs("EPSG:4326").assign(**{"class": "mapped_outside_sfha"}),
    ]
    return gpd.GeoDataFrame(
        pd.concat([f[["class", "geometry"]] for f in frames], ignore_index=True),
        geometry="geometry",
        crs="EPSG:4326",
    )


def _fhsz_zones(gdf):
    from cal_resilience.data_sources.calfire_fhsz import _CLASS_NORMALISATION

    col = next(c for c in ("HAZ_CLASS", "HAZARD_CLASS", "FHSZ", "haz_class") if c in gdf.columns)
    cls = gdf[col].astype(str).str.strip().str.lower().map(_CLASS_NORMALISATION)
    return gdf.assign(**{"class": cls})[cls.notna()][["class", "geometry"]]


def _tsunami_zones(gdf):
    ev = gdf["Evacuate"].astype(str)
    cls = np.select(
        [ev.str.startswith("Yes"), ev.str.startswith("No")],
        ["in_hazard_area", "outside_hazard_area"],
        default="",
    )
    return gdf.assign(**{"class": cls})[cls != ""][["class", "geometry"]]


FHSZ = Overlay(
    "fhsz",
    "wildfire",
    ("calfire_fhsz",),
    ("very_high", "high", "moderate"),
    "non_classified",
    _one(_fhsz_zones),
)
TSUNAMI = Overlay(
    "tsunami",
    "tsunami",
    ("cgs_tsunami",),
    ("in_hazard_area", "outside_hazard_area"),
    "unmapped",
    _one(_tsunami_zones),
)
FLOOD = Overlay(
    "nfhl",
    "flooding",
    ("fema_nfhl", "fema_nfhl_zone_d", "fema_firm_panels"),
    ("sfha_coastal_v", "sfha_riverine_a", "undetermined_d", "mapped_outside_sfha"),
    "unmapped",
    _flood_zones,
)
OVERLAYS = {o.overlay_id: o for o in (FHSZ, TSUNAMI, FLOOD)}


def dissolve(zones, classes: tuple[str, ...], tile_m: float = TILE_M):
    """Disjoint class parts (EPSG:3310): per tile, each class minus every higher one."""
    import geopandas as gpd
    import shapely

    z = zones.to_crs(AREA_CRS)
    if z.empty:
        return gpd.GeoDataFrame({"class": []}, geometry=[], crs=AREA_CRS)
    geoms = shapely.make_valid(z.geometry.to_numpy())
    cls = z["class"].to_numpy()
    minx, miny, maxx, maxy = shapely.total_bounds(geoms)
    xs = np.arange(np.floor(minx / tile_m) * tile_m, maxx, tile_m)
    ys = np.arange(np.floor(miny / tile_m) * tile_m, maxy, tile_m)
    gx, gy = (a.ravel() for a in np.meshgrid(xs, ys))
    tiles = shapely.box(gx, gy, gx + tile_m, gy + tile_m)
    tree = shapely.STRtree(geoms)
    ti, gi = tree.query(tiles, predicate="intersects")
    out_cls, out_geom = [], []
    order = pd.Series(gi).groupby(ti).apply(np.asarray)
    for t, members in order.items():
        box = tiles[t]
        taken = None
        for c in classes:
            sel = members[cls[members] == c]
            if not sel.size:
                continue
            g = shapely.intersection(shapely.union_all(geoms[sel]), box)
            if taken is not None:
                g = shapely.difference(g, taken)
            if shapely.is_empty(g) or shapely.area(g) <= 0:
                continue
            taken = g if taken is None else shapely.union(taken, g)
            out_cls.append(c)
            out_geom.append(g)
    return gpd.GeoDataFrame({"class": out_cls}, geometry=out_geom, crs=AREA_CRS)


def block_fractions(blocks, parts, remainder: str) -> pd.DataFrame:
    """``GEOID20, class, frac``: the share of each block's polygon in each class.

    ``frac`` sums to 1 per block, the remainder class taking what no part
    covers. A degenerate block (no area) goes whole to the class holding its
    representative point.
    """
    import shapely

    b = blocks.to_crs(AREA_CRS).reset_index(drop=True)
    bg = shapely.make_valid(b.geometry.to_numpy())
    area = shapely.area(bg)
    pg = parts.geometry.to_numpy()
    pc = parts["class"].to_numpy()
    tree = shapely.STRtree(pg)
    bi, pi = tree.query(bg, predicate="intersects")
    bi, pi = bi.astype(np.int64), pi.astype(np.int64)
    inter = shapely.area(shapely.intersection(bg[bi], pg[pi]))
    ok = area[bi] > 0
    hit = pd.DataFrame({"block": bi[ok], "class": pc[pi[ok]], "frac": inter[ok] / area[bi[ok]]})
    # nan-ok: intersection areas of valid polygons are finite; filtered to > 0.
    hit = hit[hit.frac > 0].groupby(["block", "class"], as_index=False).frac.sum()
    # rounding at shared edges can push a block's total a hair past 1
    total = hit.groupby("block").frac.transform("sum")
    hit["frac"] = np.where(total > 1, hit.frac / total, hit.frac)

    # nan-ok: fractions are finite; a block with no hit is reindexed to 0 below.
    covered = hit.groupby("block").frac.sum().reindex(range(len(b)), fill_value=0.0)
    rest = pd.DataFrame(
        {"block": covered.index, "class": remainder, "frac": np.clip(1 - covered.to_numpy(), 0, 1)}
    )
    rest = rest[(rest.frac > 0) & (area[rest.block] > 0)]

    degenerate = np.flatnonzero(area <= 0)
    deg = []
    if degenerate.size:
        pts = shapely.point_on_surface(bg[degenerate])
        di, dp = tree.query(pts, predicate="within")
        cls = pd.Series(remainder, index=degenerate, dtype=object)
        cls.loc[degenerate[di]] = pc[dp]
        deg = [pd.DataFrame({"block": cls.index, "class": cls.to_numpy(), "frac": 1.0})]
    out = pd.concat([hit, rest, *deg], ignore_index=True)
    out["GEOID20"] = b["GEOID20"].to_numpy()[out.block]
    return out[["GEOID20", "class", "frac"]]


def tract_shares(blocks, fractions: pd.DataFrame, overlay: Overlay) -> pd.DataFrame:
    """One row per tract and class (every class, zeros included): population
    and area shares, and the weighting used."""
    attrs = blocks.set_index("GEOID20")[["tract_geoid", "POP20", "ALAND20"]]
    f = fractions.join(attrs, on="GEOID20")
    f["pop"] = f.frac * f.POP20
    f["land"] = f.frac * f.ALAND20
    # nan-ok: POP20 and ALAND20 are census counts, never NaN; fractions are finite.
    by = f.groupby(["tract_geoid", "class"])[["pop", "land"]].sum()
    tracts = sorted(attrs.tract_geoid.unique())
    full = pd.MultiIndex.from_product(
        [tracts, list(overlay.all_classes)], names=["tract_geoid", "class"]
    )
    by = by.reindex(full, fill_value=0.0)
    # nan-ok: census counts, never NaN; a zero total is handled as no residents / no land.
    tot = attrs.groupby("tract_geoid")[["POP20", "ALAND20"]].sum()
    pop_tot = tot.POP20.reindex(by.index.get_level_values(0)).to_numpy()
    land_tot = tot.ALAND20.reindex(by.index.get_level_values(0)).to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        area_share = np.where(land_tot > 0, by.land.to_numpy() / land_tot, np.nan)
        pop_share = np.where(pop_tot > 0, by["pop"].to_numpy() / pop_tot, area_share)
    used = np.where(
        pop_tot > 0, WEIGHTING_POP, np.where(land_tot > 0, WEIGHTING_AREA_FALLBACK, WEIGHTING_NONE)
    )
    out = by.reset_index()[["tract_geoid", "class"]]
    out.insert(1, "hazard_id", overlay.hazard_id)
    out.insert(2, "overlay_id", overlay.overlay_id)
    out["pop_share"] = pop_share
    out["area_share"] = area_share
    out["weighting_used"] = used
    return out[list(SHARE_COLUMNS)]


def overlay_shares(blocks, layer, overlay: Overlay, tile_m: float = TILE_M) -> pd.DataFrame:
    """Shares for every tract with a block in ``blocks``, from the raw layer
    (or ``{source id: layer}`` for an overlay reading several)."""
    parts = dissolve(overlay.zones(overlay.layers(layer)), overlay.classes, tile_m)
    return tract_shares(blocks, block_fractions(blocks, parts, overlay.remainder), overlay)
