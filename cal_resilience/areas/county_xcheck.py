"""V11: the store against Cal-Adapt's published county files (``tract_surface.md`` §7).

Cal-Adapt publishes LOCA2-Hybrid by county (STAC collection ``loca2-county``,
CC-BY-4.0): one NetCDF per county, variable, GCM, experiment and member, at
``s3://cadcat/loca2/ucb/netcdf/county/mon/``. Each file is **not** a county
average. It is the 1/32° grid clipped to the county's bounding box, monthly,
with every cell that touches the county kept and the rest blank (rasterio's
``all_touched``: in Sacramento, 332 of the 333 touching cells, the 333rd
overlapping by 2e-6 of its area). A month is the mean of that month's daily
values, in the daily store's own units (``K``, ``kg m-2 s-1``).

So the check is cell by cell, not a county mean: for a sample of counties,
variables, runs and years, the monthly mean of the store's daily cells must
equal the published file's cells. Both come from the same daily Zarr stores,
read by a different product and a different code path, so the differences
are float32 summation order: about 3e-7 relative on a 2026-11 Sacramento
trial. A gather that read the wrong cell, shifted the days, or changed the
units (dev#383) fails by orders of magnitude.

The gate is ``max relative difference <= REL_TOLERANCE`` on every compared
cell and month, the units equal, and no store cell blank where the file has a
value. Cells only in the file (it keeps every touching cell; the store keeps
land cells of the county's tracts) and runs Cal-Adapt does not publish by
county are reported, not gated.
"""

from __future__ import annotations

import logging
import os
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from cal_resilience.gridded.store import LOCA2_N

log = logging.getLogger(__name__)

COUNTY_URL = "https://cadcat.s3.amazonaws.com/loca2/ucb/netcdf/county/mon/{name}"
CACHE_DIR = Path("data/interim/cal_adapt_county")
#: Float32 means of up to 31 days agree to ~3e-7; 1e-5 leaves margin and still
#: catches a one-day shift (~1e-3 on tasmax) or a wrong cell. Provisional.
REL_TOLERANCE = 1e-5
#: Relative differences are taken against max(|file value|, this floor), so a
#: dry month's precipitation (~1e-9 kg m-2 s-1) does not divide by ~0.
ABS_FLOOR = {"pr": 1e-7}
DEFAULT_VARIABLES = ("tasmax", "pr")
DEFAULT_YEARS = {"historical": ("1981", "1983"), "ssp370": ("2050", "2052")}
#: At most this many counties and runs per (variable, experiment) by default.
MAX_COUNTIES = 6
RUNS_PER_ARRAY = 2


@dataclass(frozen=True)
class Sample:
    county: str  # 3-digit FIPS
    variable: str
    experiment: str
    run: str  # store run label, e.g. LOCA2_ACCESS-CM2_r1i1p1f1
    years: tuple[str, str]


def file_name(county: str, variable: str, experiment: str, run: str) -> str:
    """The published file for a store run label (``LOCA2_<GCM>_<member>``)."""
    _, gcm, member = run.split("_", 2)
    return f"06{county}_{variable}_mon_{gcm}_{experiment}_{member}.nc"


def _download(name: str, cache: Path) -> Path | None:
    """The file, fetched once into ``cache``; None when Cal-Adapt has none."""
    path = cache / name
    if path.exists():
        return path
    cache.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(COUNTY_URL.format(name=name), timeout=300) as r:
            fd, tmp = tempfile.mkstemp(dir=cache, suffix=".part")
            with os.fdopen(fd, "wb") as fh:
                while chunk := r.read(1 << 20):
                    fh.write(chunk)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            return None
        raise
    os.replace(tmp, path)
    return path


def grid_keys(lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``cell_i``/``cell_j`` of 1/32° cell-centre coordinates ``(k + 0.5) / 32``."""
    i = np.floor(np.asarray(lat, dtype=np.float64) * LOCA2_N).astype(np.int64)
    j = np.floor(np.asarray(lon, dtype=np.float64) * LOCA2_N).astype(np.int64)
    return i, j


def monthly_means(daily: xr.DataArray) -> xr.DataArray:
    """``[month, cell]``: the mean of each calendar month's days, in float64."""
    return daily.astype("float64").resample(time="MS").mean()


def compare(ours: xr.DataArray, theirs: xr.DataArray, cells: pd.DataFrame, variable: str) -> dict:
    """Store monthly means ``[time, cell]`` against a county file ``[time, lat, lon]``.

    ``cells`` are the store cells compared (``cell_idx``, ``cell_i``,
    ``cell_j``), in ``ours``'s cell order.
    """
    theirs = theirs.sel(time=ours.time)
    fi, fj = grid_keys(theirs.lat.values, theirs.lon.values)
    row = {int(k): n for n, k in enumerate(fi)}
    col = {int(k): n for n, k in enumerate(fj)}
    valid = theirs.notnull().any("time").values
    file_cells = {(int(fi[a]), int(fj[b])) for a, b in zip(*np.nonzero(valid), strict=True)}
    store_cells = list(zip(cells.cell_i.astype(int), cells.cell_j.astype(int), strict=True))
    both = [n for n, ij in enumerate(store_cells) if ij in file_cells]
    a = ours.values[:, both]
    b = np.stack(
        [theirs.values[:, row[store_cells[n][0]], col[store_cells[n][1]]] for n in both], 1
    )
    has = np.isfinite(b)
    # nan-ok: counts a boolean mask, which has no NaN.
    blank = int((has & ~np.isfinite(a)).sum())
    diff = np.abs(a - b)[has & np.isfinite(a)]
    scale = np.maximum(np.abs(b[has & np.isfinite(a)]), ABS_FLOOR.get(variable, 0.0))
    rel = diff / np.where(scale > 0, scale, 1.0)
    return {
        "cells_compared": len(both),
        "cells_file_only": len(file_cells - set(store_cells)),
        "cells_store_only": len(set(store_cells) - file_cells),
        "months": int(a.shape[0]),
        "store_blank_where_file_has_value": blank,
        "max_abs": float(diff.max()) if diff.size else float("nan"),
        "median_abs": float(np.median(diff)) if diff.size else float("nan"),
        "max_rel": float(rel.max()) if rel.size else float("nan"),
    }


def default_samples(
    store, counties: Sequence[str], variables: Sequence[str] = DEFAULT_VARIABLES
) -> list[Sample]:
    """A fixed, deterministic sample: up to :data:`MAX_COUNTIES` counties
    (evenly spread through the sorted list), the first and last run of each
    gathered array, and three years per experiment."""
    counties = sorted(set(counties))
    if len(counties) > MAX_COUNTIES:
        step = len(counties) / MAX_COUNTIES
        counties = [counties[int(k * step)] for k in range(MAX_COUNTIES)]
    gathered = {(a["variable"], a["experiment"]): a["runs"] for a in store.manifest["arrays"]}
    out = []
    for (variable, experiment), runs in gathered.items():
        if variable not in variables or experiment not in DEFAULT_YEARS:
            continue
        picks = list(dict.fromkeys([runs[0], runs[-1]]))[:RUNS_PER_ARRAY]
        for c in counties:
            for r in picks:
                out.append(Sample(c, variable, experiment, r, DEFAULT_YEARS[experiment]))
    return out


def county_cells(store, weights: pd.DataFrame, county: str) -> pd.DataFrame:
    """Store cells of the county's tracts, in store order."""
    w = weights[weights.tract_geoid.str[2:5] == county][["cell_i", "cell_j"]].drop_duplicates()
    return store.cells.merge(w, on=["cell_i", "cell_j"]).sort_values("cell_idx")


def run_xcheck(
    store,
    weights: pd.DataFrame,
    samples: Sequence[Sample],
    *,
    cache: Path = CACHE_DIR,
    fetch: Callable[[str, Path], Path | None] = _download,
) -> pd.DataFrame:
    """One row per sample: what was compared and how closely it agreed."""
    rows = []
    for s in samples:
        base = {
            "county": s.county,
            "variable": s.variable,
            "experiment": s.experiment,
            "run": s.run,
        }
        path = fetch(file_name(s.county, s.variable, s.experiment, s.run), Path(cache))
        if path is None:
            rows.append({**base, "status": "not_published"})
            continue
        cells = county_cells(store, weights, s.county)
        if cells.empty:
            rows.append({**base, "status": "no_store_cells"})
            continue
        daily = store.read(
            s.variable,
            s.experiment,
            cells.cell_idx.to_numpy(),
            time=slice(f"{s.years[0]}-01-01", f"{s.years[1]}-12-31"),
            runs=[s.run],
        ).isel(simulation=0)
        with xr.open_dataset(path) as ds:
            theirs = ds[s.variable].load()
        stats = compare(monthly_means(daily), theirs, cells, s.variable)
        units = (daily.attrs.get("units"), theirs.attrs.get("units"))
        ok = (
            units[0] == units[1]
            and stats["cells_compared"] > 0
            and stats["store_blank_where_file_has_value"] == 0
            and stats["max_rel"] <= REL_TOLERANCE
        )
        rows.append(
            {
                **base,
                "status": "pass" if ok else "fail",
                "store_units": units[0],
                "file_units": units[1],
                **stats,
            }
        )
        log.info("V11 %s %s/%s %s: %s", s.county, s.variable, s.experiment, s.run, rows[-1])
    return pd.DataFrame(rows)


def check_from_table(table: pd.DataFrame):
    """The V11 gate from :func:`run_xcheck`'s table."""
    from cal_resilience.areas.validate import Check

    compared = table[table.status.isin(["pass", "fail"])]
    detail = {
        "samples": len(table),
        "compared": len(compared),
        # nan-ok: counts a boolean mask, which has no NaN.
        "failed": int((table.status == "fail").sum()),
        # nan-ok: counts a boolean mask, which has no NaN.
        "not_published": int((table.status == "not_published").sum()),
        "max_rel": float(compared.max_rel.max()) if len(compared) else None,
        "tolerance": REL_TOLERANCE,
    }
    return Check(
        "V11 store equals Cal-Adapt county files",
        gate=True,
        passed=len(compared) > 0 and detail["failed"] == 0,
        detail=detail,
    )
