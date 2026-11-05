"""Sea-level-rise shares per tract (``tract_surface.md`` §6; proposal 0012 PR 7c).

The share of each tract's residents and land that NOAA's **ocean-connected**
inundation extent first reaches at each level from 1 to 10 ft above mean higher
high water (MHHW). Reported, never scored, like every Pattern B/C share
(``areas/overlay.py``).

This is not the facility method. A building is scored by comparing its
elevation with an OPC 2024 projection plus a surge buffer, behind a
connectivity gate on the 10 ft extent (``sea_level_rise.md``). A tract gets the
extents themselves, one per level, with no projection attached: which level a
horizon reaches is the reader's scenario choice, not the framework's.

**Classes, in precedence.** A pixel's class is the lowest level whose extent
holds it: ``first_connected_1ft`` ... ``first_connected_10ft``; land outside the
10 ft extent is ``not_connected_10ft``. The share reached at *k* ft or lower is
the sum of the classes up to *k*. NOAA's levels nest (each extent holds the one
below it), and the minimum taken per pixel keeps the classes disjoint even
where they would not.

**Today's water is not land.** The 0 ft extent (today's MHHW) holds open water,
tidal channels and tidal flats, and every higher extent holds it too. Census
block polygons include some of that water, so block fractions are taken over
the block's area *outside* the 0 ft extent; residents and land are not spread
over the bay. A block lying almost wholly inside it (:data:`TODAY_SHARE_MIN`)
has no such area and goes whole to ``below_mhhw_today``.

**Rasters, sampled per pixel.** The extents are ~3 m 8-bit rasters (1 =
connected, 255 = not), one per NOAA region and level, on one grid per region.
Each region is read in windows; only windows the 10 ft extent touches are read
at the lower levels. Blocks are rasterized onto each window, so a pixel counts
toward the block holding its centre. A block's expected pixel count is its
polygon area over the pixel area, both in the raster's geographic CRS, so the
part of a block outside a region's raster reads as not connected.

**Overlapping regions.** NOAA's regions overlap (Delta and SFBay share Solano
and Contra Costa), and in the overlap both rasters hold the same pixels. Per
block, the cumulative fraction at each level is the maximum over regions, so
the overlap is not counted twice. A block straddling a seam with no overlap is
undercounted by the part in the other region; blocks are small and seams few.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

from cal_resilience.areas.overlay import Overlay, tract_shares
from cal_resilience.data_sources.tidal_connectivity import NODATA, REGIONS

DEFAULT_LAYER_DIR = Path("data/interim/noaa_slr")

FILENAME = "CA_{region}_connectRaster_{level}_0.tif"

#: Feet above MHHW. 0 is today's extent; 1-10 are the reported levels.
LEVELS_FT: tuple[int, ...] = tuple(range(11))

#: The value NOAA writes for a connected pixel.
CONNECTED = 1

#: A block whose area is at least this share inside today's MHHW extent has no
#: land above it to take fractions over (pixel rounding keeps it off 1.0).
TODAY_SHARE_MIN = 0.99

#: Window edge in pixels (~5.5 km at NOAA's ~2.7 m): four 512-pixel tiles.
WINDOW = 2048

BELOW_TODAY = "below_mhhw_today"
REMAINDER = "not_connected_10ft"
LEVEL_CLASSES = tuple(f"first_connected_{k}ft" for k in LEVELS_FT[1:])

SLR = Overlay(
    overlay_id="slr",
    hazard_id="sea_level_rise",
    source_ids=("noaa_slr_connected", "noaa_slr_levels"),
    classes=(BELOW_TODAY, *LEVEL_CLASSES),
    remainder=REMAINDER,
    zones=None,
)


def layer_files(
    layer_dir: Path = DEFAULT_LAYER_DIR, regions: tuple[str, ...] = REGIONS
) -> dict[str, list[Path]]:
    """``{region: [path per level, 0..10 ft]}``; raises naming any missing file."""
    layer_dir = Path(layer_dir)
    files = {
        r: [layer_dir / FILENAME.format(region=r, level=k) for k in LEVELS_FT] for r in regions
    }
    missing = [p.name for paths in files.values() for p in paths if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"{len(missing)} NOAA connected-extent rasters missing under {layer_dir}, e.g. "
            f"{missing[0]}; run 'python scripts/acquire_data.py noaa_slr_connected "
            f"noaa_slr_levels'"
        )
    return files


def _region_cumulative(geoms, paths: list[Path], window: int) -> np.ndarray:
    """``(n_blocks, levels)``: the share of each block's polygon (raster CRS)
    inside the extent at each level or lower, from one region's rasters."""
    import rasterio
    import shapely
    from rasterio.features import rasterize
    from rasterio.windows import Window
    from rasterio.windows import bounds as window_bounds
    from rasterio.windows import transform as window_transform

    n, nl = len(geoms), len(paths)
    counts = np.zeros(n * nl, dtype=np.int64)
    tree = shapely.STRtree(geoms)
    srcs = [rasterio.open(p) for p in paths]
    try:
        top = srcs[-1]
        pixel = abs(top.transform.a * top.transform.e)
        for row in range(0, top.height, window):
            for col in range(0, top.width, window):
                win = Window(col, row, min(window, top.width - col), min(window, top.height - row))
                hi = top.read(1, window=win)
                if not (hi == CONNECTED).any():
                    continue
                box = shapely.box(*window_bounds(win, top.transform))
                idx = tree.query(box, predicate="intersects").astype(np.int64)
                if not idx.size:
                    continue
                level = np.full(hi.shape, NODATA, dtype=np.uint8)
                level[hi == CONNECTED] = nl - 1
                for k in range(nl - 2, -1, -1):
                    level[srcs[k].read(1, window=win) == CONNECTED] = k
                block = rasterize(
                    zip(geoms[idx], idx + 1, strict=True),
                    out_shape=hi.shape,
                    transform=window_transform(win, top.transform),
                    fill=0,
                    dtype="int32",
                )
                sel = (level != NODATA) & (block > 0)
                key = (block[sel].astype(np.int64) - 1) * nl + level[sel]
                counts += np.bincount(key, minlength=n * nl)
    finally:
        for s in srcs:
            s.close()
    expected = shapely.area(geoms) / pixel
    with np.errstate(invalid="ignore", divide="ignore"):
        cum = counts.reshape(n, nl).cumsum(axis=1) / expected[:, None]
    return np.clip(np.nan_to_num(cum, nan=0.0), 0.0, 1.0)


def block_cumulative(
    blocks,
    layer_dir: Path = DEFAULT_LAYER_DIR,
    window: int = WINDOW,
    regions: tuple[str, ...] = REGIONS,
) -> np.ndarray:
    """``(n_blocks, 11)``: each block's share inside the extent at 0..10 ft,
    the maximum over NOAA regions (row order of ``blocks``)."""
    import rasterio
    import shapely

    os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    files = layer_files(layer_dir, regions)
    out = np.zeros((len(blocks), len(LEVELS_FT)))
    for paths in files.values():
        with rasterio.open(paths[-1]) as top:
            crs, bounds = top.crs, shapely.box(*top.bounds)
        geoms = shapely.make_valid(blocks.to_crs(crs).geometry.to_numpy())
        inside = np.flatnonzero(shapely.intersects(geoms, bounds))
        if inside.size:
            out[inside] = np.maximum(out[inside], _region_cumulative(geoms[inside], paths, window))
    return out


def block_fractions(blocks, cumulative: np.ndarray) -> pd.DataFrame:
    """``GEOID20, class, frac`` from :func:`block_cumulative`: fractions of the
    block's area outside today's extent, summing to 1 per block."""
    cum = np.maximum.accumulate(cumulative, axis=1)
    today = cum[:, 0]
    above = 1.0 - today
    water = today >= TODAY_SHARE_MIN
    with np.errstate(invalid="ignore", divide="ignore"):
        steps = np.diff(cum, axis=1) / above[:, None]
        rest = (1.0 - cum[:, -1]) / above
    classes = [*LEVEL_CLASSES, REMAINDER]
    frac = np.column_stack([steps, rest])
    frac[water] = 0.0
    geoid = blocks["GEOID20"].to_numpy()
    rows, cols = np.nonzero(frac > 0)
    out = pd.DataFrame(
        {"GEOID20": geoid[rows], "class": np.asarray(classes)[cols], "frac": frac[rows, cols]}
    )
    wet = pd.DataFrame({"GEOID20": geoid[water], "class": BELOW_TODAY, "frac": 1.0})
    return pd.concat([out, wet], ignore_index=True)


def slr_shares(
    blocks,
    layer_dir: Path = DEFAULT_LAYER_DIR,
    window: int = WINDOW,
    regions: tuple[str, ...] = REGIONS,
) -> pd.DataFrame:
    """Shares for every tract with a block in ``blocks`` (``SHARE_COLUMNS``)."""
    b = blocks.reset_index(drop=True)
    cum = block_cumulative(b, layer_dir, window, regions)
    return tract_shares(b, block_fractions(b, cum), SLR)
