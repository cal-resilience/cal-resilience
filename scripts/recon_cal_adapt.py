#!/usr/bin/env python3
"""Single reconnaissance fetch of Cal-Adapt data for one Central Valley point.

Prints:
  * xarray Dataset/DataArray repr (dims, coords, variable list)
  * the units on tasmax (K / C / F?)
  * the ensemble / simulation dimension name and member count
  * the spatial resolution of the returned cells
  * any obvious NaN handling issues

Serves as the ground truth for all downstream adapter fixes.

Writes a small JSON report to ``data/interim/recon_cal_adapt.json`` so the
results can be inspected independently of stdout.
"""

from __future__ import annotations

import json
import logging
import pathlib

import numpy as np

from cal_resilience.data_sources.cal_adapt import CalAdaptSource

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("recon")

# Sacramento Superior Court — Gordon D. Schaber courthouse (Central Valley).
LAT = 38.58
LON = -121.49

report: dict[str, object] = {}


def main() -> None:
    source = CalAdaptSource(cache_dir=None)
    log.info(
        "fetching tasmax @ (%.3f, %.3f), SSP3-7.0, 2050 single year, LOCA2-Hybrid daily", LAT, LON
    )
    da = source.fetch_point(
        variable="tasmax",
        lat=LAT,
        lon=LON,
        scenario="ssp3-7.0",
        start_year=2050,
        end_year=2050,
        timescale="daily",
        downscaling_method="Statistical",
    )

    print("\n=== xarray repr ===")
    print(da)
    report["repr"] = str(da)

    print("\n=== type & class ===")
    print(type(da).__name__, type(da).__module__)
    report["type"] = f"{type(da).__module__}.{type(da).__name__}"

    print("\n=== dims & shape ===")
    print("dims:", da.dims)
    print("shape:", da.shape)
    print("sizes:", dict(da.sizes))
    report["dims"] = list(da.dims)
    report["sizes"] = {k: int(v) for k, v in dict(da.sizes).items()}

    print("\n=== coords ===")
    for name, coord in da.coords.items():
        vals = coord.values
        if vals.ndim == 0:
            preview = repr(vals.tolist())
        else:
            n = min(vals.size, 6)
            preview = np.array2string(vals[:n], precision=4, separator=", ")
            if vals.size > n:
                preview += f"  …  (+{vals.size - n} more)"
        print(f"  {name}  dims={coord.dims}  dtype={coord.dtype}  size={vals.size}")
        print(f"    preview: {preview}")
    report["coords"] = {}
    for name, coord in da.coords.items():
        vals = coord.values
        preview = None
        if vals.ndim == 0:
            preview = [str(vals.tolist())]
        elif vals.ndim == 1 and vals.size <= 20:
            preview = [str(x) for x in vals.tolist()]
        report["coords"][name] = {
            "dims": list(coord.dims),
            "dtype": str(coord.dtype),
            "size": int(vals.size),
            "preview": preview,
        }

    print("\n=== attrs (first 10) ===")
    for i, (k, v) in enumerate(list(da.attrs.items())[:10]):
        print(f"  {k}: {v}")
    report["attrs"] = {k: str(v) for k, v in da.attrs.items()}

    print("\n=== units ===")
    units = da.attrs.get("units", "<MISSING>")
    print("units:", units)
    report["units"] = str(units)

    # Find the ensemble/simulation dim
    print("\n=== ensemble dim detection ===")
    ens_dim_candidates = [d for d in da.dims if d in {"simulation", "member_id", "model", "gcm"}]
    print("candidate ensemble dims:", ens_dim_candidates)
    report["ensemble_dim_candidates"] = ens_dim_candidates
    if ens_dim_candidates:
        dim = ens_dim_candidates[0]
        n_members = da.sizes[dim]
        print(f"ensemble dim: {dim!r}, size = {n_members}")
        try:
            labels = [str(x) for x in da.coords[dim].values]
            print(f"members ({len(labels)}):")
            for lab in labels:
                print(f"  - {lab}")
            report["ensemble_dim"] = dim
            report["ensemble_members"] = labels
        except KeyError:
            print(f"(dim {dim!r} has no coordinate labels)")
            report["ensemble_members"] = None

    # Spatial resolution: look at latitude/longitude/x/y dims
    print("\n=== spatial resolution ===")
    for sdim in ("x", "y", "lat", "lon", "latitude", "longitude"):
        if sdim in da.coords:
            coord = da.coords[sdim].values
            if coord.ndim == 1 and coord.size > 1:
                d = np.diff(coord)
                print(
                    f"  {sdim}: n={coord.size}, range=({coord.min():.4f}, {coord.max():.4f}), "
                    f"median_spacing={np.median(d):.4f}"
                )
    spatial = {}
    for sdim in ("x", "y", "lat", "lon", "latitude", "longitude"):
        if sdim in da.coords:
            coord = da.coords[sdim].values
            info = {"size": int(coord.size)}
            if coord.size >= 1:
                info["min"] = float(np.asarray(coord).min())
                info["max"] = float(np.asarray(coord).max())
            if coord.size > 1:
                info["median_spacing"] = float(np.median(np.diff(coord)))
            spatial[sdim] = info
    report["spatial"] = spatial

    # NaNs
    print("\n=== NaN summary ===")
    try:
        arr = np.asarray(da.values)
        total = arr.size
        n_nan = int(np.isnan(arr).sum())
        print(f"  values: total={total} nan={n_nan} ({n_nan/total:.2%})")
        report["nan"] = {"total": int(total), "nan": n_nan, "fraction": n_nan / total}
    except Exception as exc:
        print(f"  (could not load values: {exc})")
        report["nan"] = {"error": repr(exc)}

    # Write JSON report
    out = pathlib.Path("data/interim/recon_cal_adapt.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str))
    print(f"\nWrote JSON report to {out}")


if __name__ == "__main__":
    main()
