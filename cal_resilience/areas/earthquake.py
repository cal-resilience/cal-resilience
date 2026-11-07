"""Earthquake ground shaking per tract (``tract_surface.md`` §6, D9; proposal 0012 PR 7d).

The tract value is the **uniform-hazard PGA at 2% in 50 years** (``pgauh``,
about a 2,475-year return period) from the USGS **2018** NSHM gridded hazard
curves for site class BC (Vs30 760 m/s, 0.05 deg; Rukstales and Petersen
2019), the model behind the building values (``earthquake_indicator_choice.md``,
*Model vintage*). It is not the capped ASCE ``pgam`` buildings are scored on,
and is higher near major faults where the cap applies. Like every Pattern B/C
output it is reported, never scored.

1. **Curves to a value per grid node.** Each node's curve (annual frequency of
   exceedance against PGA) is interpolated log-log at the frequency
   ``-ln(1 - 0.02) / 50``. A node whose curve does not bracket it is NaN.
2. **Nodes to a surface.** ``ln(pgauh)`` is interpolated bilinearly between
   nodes. At the 2,148 building sites cached from the ASCE 7-22 service this
   reproduces the service's ``pgauh`` to within its 0.01 g rounding;
   nearest-node values differ by up to 0.2 g.
3. **Surface to blocks.** The surface is sampled on a fine grid
   (:data:`PIXEL_DEG`) and each census block takes the mean of the pixels whose
   centres it holds, and the share of them in each band; a block holding no
   pixel centre takes the value at its representative point.
4. **Blocks to tracts.** ``pgauh_g`` weights block values by ``POP20``,
   ``pgauh_g_area`` by ``ALAND20``, the Pattern A convention; the spread is
   the minimum and maximum over the blocks carrying weight. Band shares go
   through ``areas/overlay.py``'s ``tract_shares`` like every overlay, in the
   building bands (``config/thresholds.yaml`` ``earthquake.pga_2pct_50yr``),
   applied unchanged so a tract and its buildings read on one scale.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from cal_resilience.areas.overlay import (
    WEIGHTING_AREA_FALLBACK,
    WEIGHTING_NONE,
    WEIGHTING_POP,
    Overlay,
    tract_shares,
)

CURVES_PATH = Path("data/interim/usgs_nshm_2018/US_2018_nshmp_hazard_curves_BC_Vs30_760_pga.csv")

#: 2% probability of exceedance in 50 years, as an annual frequency (Poisson).
AFE_2PCT_50YR = -np.log(1 - 0.02) / 50

#: Sampling grid for blocks (deg): about 250 m, a twentieth of the node spacing.
PIXEL_DEG = 0.0025

#: Nodes read around California (deg): lon, lat bounds with a node of margin.
CA_BOUNDS = (-124.6, 32.4, -114.0, 42.1)

#: The building bands (g), from ``config/thresholds.yaml``.
DEFAULT_BANDS = (0.10, 0.40)

VALUE_COLUMNS = (
    "tract_geoid",
    "hazard_id",
    "pgauh_g",
    "pgauh_g_area",
    "spread_min_g",
    "spread_max_g",
    "spread_min_g_area",
    "spread_max_g_area",
    "weighting_used",
)


def band_classes(bands: tuple[float, float] = DEFAULT_BANDS) -> tuple[str, str, str]:
    """Class names, worst first: ``pga_ge_0.40g``, ``pga_0.10_0.40g``, ``pga_lt_0.10g``."""
    lo, hi = bands
    return (f"pga_ge_{hi:.2f}g", f"pga_{lo:.2f}_{hi:.2f}g", f"pga_lt_{lo:.2f}g")


def overlay(bands: tuple[float, float] = DEFAULT_BANDS) -> Overlay:
    """The band-share overlay (``tract_shares.csv``, overlay ``nshm_pga``)."""
    high, mid, low = band_classes(bands)
    return Overlay(
        overlay_id="nshm_pga",
        hazard_id="earthquake",
        source_ids=("usgs_nshm_2018_curves",),
        classes=(high, mid),
        remainder=low,
        zones=None,
    )


def read_curves(path: Path = CURVES_PATH, bounds=CA_BOUNDS) -> pd.DataFrame:
    """The hazard-curve CSV (``lon, lat`` then one AFE column per PGA in g),
    cut to ``bounds`` (``None``: every node); nodes with no curve (outside the
    model) are dropped."""
    df = pd.read_csv(path)
    if bounds is not None:
        x0, y0, x1, y1 = bounds
        df = df[df.lon.between(x0, x1) & df.lat.between(y0, y1)]
    return df.dropna(subset=df.columns[2:]).reset_index(drop=True)


def uniform_hazard(curves: pd.DataFrame, afe: float = AFE_2PCT_50YR) -> np.ndarray:
    """PGA (g) at annual frequency ``afe`` per node, log-log between the two
    curve points bracketing it; NaN where the curve does not bracket it."""
    gm = np.log(np.asarray(curves.columns[2:], dtype=float))
    with np.errstate(divide="ignore"):
        la = np.log(curves.iloc[:, 2:].to_numpy(dtype=float))
    target = np.log(afe)
    # frequencies fall as PGA rises: i is the last point at or above the target
    # nan-ok: read_curves drops nodes with a missing value; a zero frequency is -inf.
    i = (la >= target).sum(axis=1) - 1
    ok = (i >= 0) & (i < gm.size - 1)
    i = np.clip(i, 0, gm.size - 2)
    r = np.arange(len(curves))
    with np.errstate(invalid="ignore", divide="ignore"):
        t = (target - la[r, i]) / (la[r, i + 1] - la[r, i])
    out = np.exp(gm[i] + t * (gm[i + 1] - gm[i]))
    out[~ok] = np.nan
    return out


@dataclass(frozen=True)
class Surface:
    """``ln(pgauh)`` on the node grid (ascending ``lats`` and ``lons``)."""

    lats: np.ndarray
    lons: np.ndarray
    ln_pga: np.ndarray

    @classmethod
    def from_curves(cls, curves: pd.DataFrame, afe: float = AFE_2PCT_50YR) -> Surface:
        nodes = curves[["lon", "lat"]].round(4).assign(pga=uniform_hazard(curves, afe))
        grid = nodes.pivot(index="lat", columns="lon", values="pga").sort_index().sort_index(axis=1)
        return cls(grid.index.to_numpy(), grid.columns.to_numpy(), np.log(grid.to_numpy()))

    def at(self, lon, lat) -> np.ndarray:
        """PGA (g), log-bilinear between nodes; NaN outside the grid or next
        to a node without a value."""
        from scipy.interpolate import RegularGridInterpolator

        f = RegularGridInterpolator(
            (self.lats, self.lons), self.ln_pga, bounds_error=False, fill_value=np.nan
        )
        pts = np.column_stack([np.ravel(lat), np.ravel(lon)])
        return np.exp(f(pts)).reshape(np.shape(lon))


def block_values(
    blocks, surface: Surface, bands=DEFAULT_BANDS, pixel: float = PIXEL_DEG
) -> pd.DataFrame:
    """Per block (row order kept): ``pga`` (mean over its pixels) and
    ``frac_<class>`` for each band class."""
    import shapely
    from rasterio.features import rasterize
    from rasterio.transform import from_origin

    b = blocks.to_crs(4269)
    geoms = shapely.make_valid(b.geometry.to_numpy())
    n = len(geoms)
    x0, y0, x1, y1 = shapely.total_bounds(geoms)
    x0, y1 = np.floor(x0 / pixel) * pixel, np.ceil(y1 / pixel) * pixel
    w, h = int(np.ceil((x1 - x0) / pixel)) + 1, int(np.ceil((y1 - y0) / pixel)) + 1
    ids = rasterize(
        zip(geoms, np.arange(1, n + 1), strict=True),
        out_shape=(h, w),
        transform=from_origin(x0, y1, pixel, pixel),
        fill=0,
        dtype="int32",
    )
    rows, cols = np.nonzero(ids)
    owner = ids[rows, cols].astype(np.int64) - 1
    pga = surface.at(x0 + (cols + 0.5) * pixel, y1 - (rows + 0.5) * pixel)
    good = ~np.isnan(pga)
    owner, pga = owner[good], pga[good]
    count = np.bincount(owner, minlength=n)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = np.bincount(owner, weights=pga, minlength=n) / count
    band = np.digitize(pga, bands)  # 0 low, 1 mid, 2 high
    frac = np.stack([np.bincount(owner[band == k], minlength=n) for k in (2, 1, 0)], 1)
    with np.errstate(invalid="ignore", divide="ignore"):
        frac = frac / count[:, None]

    small = np.flatnonzero(count == 0)
    if small.size:
        pts = shapely.point_on_surface(geoms[small])
        v = surface.at(shapely.get_x(pts), shapely.get_y(pts))
        mean[small] = v
        k = np.digitize(v, bands)
        frac[small] = np.stack([k == 2, k == 1, k == 0], 1).astype(float)
        frac[small[np.isnan(v)]] = np.nan
    out = pd.DataFrame({"GEOID20": b["GEOID20"].to_numpy(), "pga": mean})
    for j, c in enumerate(band_classes(bands)):
        out[f"frac_{c}"] = frac[:, j]
    return out


def _fractions_long(values: pd.DataFrame, bands) -> pd.DataFrame:
    """``GEOID20, class, frac`` for ``tract_shares``; blocks with no value drop out."""
    parts = []
    for c in band_classes(bands):
        f = values[["GEOID20"]].assign(**{"class": c, "frac": values[f"frac_{c}"]})
        parts.append(f[f.frac > 0])
    return pd.concat(parts, ignore_index=True)


def tract_values(blocks, values: pd.DataFrame) -> pd.DataFrame:
    """Weighted ``pgauh`` per tract (``VALUE_COLUMNS``)."""
    v = values.assign(
        tract_geoid=blocks["tract_geoid"].to_numpy(),
        pop=blocks["POP20"].to_numpy(dtype=float),
        land=blocks["ALAND20"].to_numpy(dtype=float),
    )
    v = v[v.pga.notna()]
    rows = []
    for tract, g in v.groupby("tract_geoid"):
        row = {"tract_geoid": tract, "hazard_id": "earthquake"}
        for col, suffix in (("pop", ""), ("land", "_area")):
            on = g[g[col] > 0]
            if on.empty:
                row |= {f"pgauh_g{suffix}": np.nan}
                row |= {f"spread_min_g{suffix}": np.nan, f"spread_max_g{suffix}": np.nan}
                continue
            row[f"pgauh_g{suffix}"] = float(np.average(on.pga, weights=on[col]))
            row[f"spread_min_g{suffix}"] = float(on.pga.min())
            row[f"spread_max_g{suffix}"] = float(on.pga.max())
        rows.append(row)
    out = pd.DataFrame(rows, columns=[c for c in VALUE_COLUMNS if c != "weighting_used"])
    tracts = sorted(blocks["tract_geoid"].unique())
    out = out.set_index("tract_geoid").reindex(tracts).reset_index()
    out["hazard_id"] = "earthquake"
    has_pop = out.pgauh_g.notna().to_numpy()
    has_land = out.pgauh_g_area.notna().to_numpy()
    # like the shares: a tract without residents reads its area values
    for a, b_ in (
        ("pgauh_g", "pgauh_g_area"),
        ("spread_min_g", "spread_min_g_area"),
        ("spread_max_g", "spread_max_g_area"),
    ):
        out[a] = np.where(has_pop, out[a], out[b_])
    out["weighting_used"] = np.where(
        has_pop, WEIGHTING_POP, np.where(has_land, WEIGHTING_AREA_FALLBACK, WEIGHTING_NONE)
    )
    return out[list(VALUE_COLUMNS)]


def earthquake_tracts(
    blocks,
    curves_path: Path = CURVES_PATH,
    bands=DEFAULT_BANDS,
    pixel: float = PIXEL_DEG,
    bounds=CA_BOUNDS,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(shares, values)`` for every tract with a block in ``blocks``."""
    b = blocks.reset_index(drop=True)
    surface = Surface.from_curves(read_curves(curves_path, bounds))
    values = block_values(b, surface, bands, pixel)
    shares = tract_shares(b, _fractions_long(values, bands), overlay(bands))
    return shares, tract_values(b, values)
