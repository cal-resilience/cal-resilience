#!/usr/bin/env python
"""Inspect a Noah-MP ``Summarized_Basins_*.nc`` file over anonymous S3.

Reconnaissance / verification utility for the v0.3 water-supply-drought track
(proposal 0007). It lazy-opens one realization's basin-aggregated hydrology
file and dumps the ground-truth facts the downstream adapter + the
``config/water_supply_sources.yaml`` mapping depend on:

* the exact GageID string set (the canonical basin identifiers),
* the ``Calibrated`` / ``KGE`` attribute or variable structure + indexing,
* coordinate / dimension names and sizes,
* units for the indicator variables (SNEQV, RNFRATE, SOIL_M_Top_Layer).

It streams metadata + the small coordinate/skill arrays via ``h5netcdf`` over
an fsspec S3 file object — it does NOT download the ~940 MB payload.

Run under the project env so PROJ / xarray resolve correctly::

    conda run -n cal-resilience python scripts/inspect_noah_mp_basins.py \
        --out ../working/noah_mp_summarized_basins_inspection.md

Output is written to the maintainer working directory (gitignored), not the
public repo.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import numpy as np
import xarray as xr

S3_ROOT = "wrf-cmip6-noversioning/ben_temp/d03_3km/CEC/2_NOAH_MP_SIMULATIONS/GCMs"

# Indicator variables the v0.3 hazard consumes; we report their units/dtype.
INDICATOR_VARS = [
    "SNEQV",
    "SNEQV_m3",
    "RNFRATE",
    "RNFRATE_m3_s",
    "SOIL_M_Top_Layer",
    "SOIL_M_Integrated",
    "RAINRATE",
    "ACCET_Rate",
    "prec",
]


def _summarized_basins_key(gcm: str, scenario: str, forcing: str, realization: str) -> str:
    return (
        f"{S3_ROOT}/{forcing}/{gcm}/{scenario}/{realization}/"
        f"Processed_Runoff_Output/Summarized_Basins_{realization}.nc"
    )


def _open(key: str) -> xr.Dataset:
    import s3fs

    fs = s3fs.S3FileSystem(anon=True)
    fobj = fs.open(key, "rb")
    # h5netcdf accepts a file-like object and reads HDF5 metadata + small
    # arrays lazily over the range-request-capable fsspec file.
    return xr.open_dataset(fobj, engine="h5netcdf")


def _coord_or_var(ds: xr.Dataset, *candidates: str) -> str | None:
    for name in candidates:
        if name in ds.variables or name in ds.coords or name in ds.dims:
            return name
    return None


def _stringify(values: Any) -> list[str]:
    out: list[str] = []
    for v in np.asarray(values).ravel().tolist():
        if isinstance(v, bytes):
            out.append(v.decode("utf-8", "replace").strip())
        else:
            out.append(str(v).strip())
    return out


def inspect(gcm: str, scenario: str, forcing: str, realization: str) -> dict[str, Any]:
    key = _summarized_basins_key(gcm, scenario, forcing, realization)
    report: dict[str, Any] = {"s3_key": key, "gcm": gcm, "scenario": scenario, "forcing": forcing}
    ds = _open(key)
    try:
        report["dims"] = {d: int(s) for d, s in ds.sizes.items()}
        report["n_variables"] = len(ds.data_vars)
        report["variables"] = sorted(map(str, ds.data_vars))
        report["global_attrs"] = {k: _attr_repr(v) for k, v in ds.attrs.items()}

        gage_name = _coord_or_var(ds, "GageID", "gage_id", "gage", "basin", "GAGE_ID")
        report["gage_dim_or_var"] = gage_name
        if gage_name is not None and gage_name in ds.variables:
            gages = _stringify(ds[gage_name].values)
            report["n_gages"] = len(gages)
            report["gage_ids"] = gages
        elif gage_name is not None and gage_name in ds.dims:
            report["n_gages"] = int(ds.sizes[gage_name])
            report["gage_ids"] = None  # dim without labels — coords missing
            report["note_gage"] = f"'{gage_name}' is a dim without a coordinate variable"

        report["kge"] = _describe_skill(ds, gage_name)
        report["indicator_units"] = _describe_vars(ds, INDICATOR_VARS)
    finally:
        ds.close()
    return report


def _attr_repr(v: Any) -> Any:
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, np.ndarray):
        arr = _stringify(v) if v.dtype.kind in {"S", "U", "O"} else v.tolist()
        return arr if len(arr) <= 12 else {"len": len(arr), "head": arr[:6]}
    if isinstance(v, (np.integer, np.floating)):
        return v.item()
    return v


def _describe_skill(ds: xr.Dataset, gage_name: str | None) -> dict[str, Any]:
    """Locate the KGE / Calibrated skill info — could be a data variable
    indexed by gage, a coordinate, or a global attribute. Report whichever."""
    out: dict[str, Any] = {}
    for cand in ("KGE", "kge", "Kling_Gupta", "Calibrated", "calibrated", "CALIBRATED"):
        if cand in ds.variables:
            var = ds[cand]
            vals = np.asarray(var.values)
            out[cand] = {
                "location": "data_var",
                "dims": list(map(str, var.dims)),
                "dtype": str(var.dtype),
                "indexed_by_gage": gage_name in var.dims if gage_name else None,
                "n": int(vals.size),
                "sample": _sample(vals),
            }
        elif cand in ds.attrs:
            out[cand] = {"location": "global_attr", "value": _attr_repr(ds.attrs[cand])}
    if not out:
        out["_note"] = "no KGE/Calibrated variable or global attr found by common names"
    return out


def _describe_vars(ds: xr.Dataset, names: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for n in names:
        if n in ds.variables:
            var = ds[n]
            out[n] = {
                "dims": list(map(str, var.dims)),
                "dtype": str(var.dtype),
                "units": str(var.attrs.get("units", "")),
                "long_name": str(var.attrs.get("long_name", var.attrs.get("description", ""))),
            }
    return out


def _sample(vals: np.ndarray) -> Any:
    flat = np.asarray(vals).ravel()
    if flat.dtype.kind in {"f", "i"}:
        finite = flat[np.isfinite(flat.astype(float))] if flat.dtype.kind == "f" else flat
        if finite.size == 0:
            return None
        return {
            "min": float(np.min(finite)),
            "median": float(np.median(finite)),
            "max": float(np.max(finite)),
            "head": finite[:5].tolist(),
        }
    return _stringify(flat[:8])


def _render_md(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# Noah-MP `Summarized_Basins` inspection")
    lines.append("")
    lines.append(f"- **S3 key**: `{report['s3_key']}`")
    lines.append(
        f"- **forcing / GCM / scenario**: {report['forcing']} / {report['gcm']} / {report['scenario']}"
    )
    lines.append(f"- **dims**: {report.get('dims')}")
    lines.append(f"- **n variables**: {report.get('n_variables')}")
    lines.append(
        f"- **gage dim/var**: `{report.get('gage_dim_or_var')}`  (n={report.get('n_gages')})"
    )
    lines.append("")
    lines.append("## KGE / Calibrated skill metadata")
    lines.append("```json")
    lines.append(json.dumps(report.get("kge", {}), indent=2))
    lines.append("```")
    lines.append("")
    lines.append("## Indicator variable units")
    lines.append("```json")
    lines.append(json.dumps(report.get("indicator_units", {}), indent=2))
    lines.append("```")
    lines.append("")
    gages = report.get("gage_ids")
    if gages:
        lines.append(f"## GageIDs ({len(gages)})")
        lines.append("")
        for i, g in enumerate(gages):
            lines.append(f"{i:>3}. `{g}`")
        lines.append("")
    lines.append("## All variables")
    lines.append("")
    lines.append(", ".join(f"`{v}`" for v in report.get("variables", [])))
    lines.append("")
    lines.append("## Global attributes")
    lines.append("```json")
    lines.append(json.dumps(report.get("global_attrs", {}), indent=2, default=str))
    lines.append("```")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gcm", default="ACCESS-CM2")
    ap.add_argument("--scenario", default="historical")
    ap.add_argument("--forcing", default="LOCA2")
    ap.add_argument("--realization", default="r1i1p1f1")
    ap.add_argument("--out", default=None, help="Markdown output path (working dir).")
    ap.add_argument("--json", default=None, help="Optional JSON output path.")
    args = ap.parse_args()

    report = inspect(args.gcm, args.scenario, args.forcing, args.realization)
    md = _render_md(report)
    if args.out:
        with open(args.out, "w") as fh:
            fh.write(md)
        print(f"wrote {args.out}")
    else:
        print(md)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(report, fh, indent=2, default=str)
        print(f"wrote {args.json}")
    # Console one-liners for a quick read
    print(
        f"\nSUMMARY: n_gages={report.get('n_gages')} "
        f"n_vars={report.get('n_variables')} "
        f"gage_var={report.get('gage_dim_or_var')} "
        f"kge_keys={list(report.get('kge', {}).keys())}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
