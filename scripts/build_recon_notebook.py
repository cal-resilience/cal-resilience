#!/usr/bin/env python3
"""Wrap scripts/recon_cal_adapt.py output into notebooks/01_cal_adapt_recon.ipynb.

The notebook bundles the code, the captured run output, and a short markdown
context so the real-data shape is preserved as a reference artefact.
"""

from __future__ import annotations

import pathlib

import nbformat

SCRIPT_PATH = pathlib.Path("scripts/recon_cal_adapt.py")
RECON_LOG = pathlib.Path("/tmp/recon.log")
NOTEBOOK_OUT = pathlib.Path("notebooks/01_cal_adapt_recon.ipynb")


def main() -> None:
    script_src = SCRIPT_PATH.read_text()
    log_text = RECON_LOG.read_text() if RECON_LOG.exists() else "(no log captured)"

    nb = nbformat.v4.new_notebook()
    nb.cells = [
        nbformat.v4.new_markdown_cell("""# Cal-Adapt reconnaissance — first live fetch

This notebook captures a single reconnaissance fetch of Cal-Adapt Analytics
Engine data via `climakitae` for the Sacramento central-valley reference
point (38.58 N, -121.49 W), for SSP 3-7.0, year 2050, LOCA2-Hybrid daily
`tasmax`.

It exists to document the real data shape so downstream adapter changes
can be justified line by line. Re-run by executing
`python scripts/recon_cal_adapt.py`; the saved output below is from the
first successful run against the live service.
"""),
        nbformat.v4.new_markdown_cell("## The recon script"),
        nbformat.v4.new_code_cell(script_src),
        nbformat.v4.new_markdown_cell("""## Captured live-run output

Executed 2026-04-23. Noise from `climakitae` registry logging is stripped.
The important observations:

* **dims**: `('scenario', 'simulation', 'time', 'lat', 'lon')`
* **shape**: `(1, 62, 365, 2, 2)` — the `time_slice=(2050, 2050)` returns
  365 days; the `latitude`/`longitude` bounds of ±0.03° snap to a 2×2
  LOCA2 grid around the requested point.
* **units**: `K` — matches the `to_fahrenheit` default assumption.
* **ensemble dim**: `simulation`, 62 members. Each label is
  `LOCA2_<GCM>_<ensemble-member>`; several GCMs contribute multiple
  initial-condition runs (e.g. `IPSL-CM6A-LR` has 10). This is well
  above the 15 nominally in `tests/test_hazard_extreme_heat.py`.
* **spatial resolution**: 0.031° lat/lon spacing ≈ 3 km — matches the
  published LOCA2-Hybrid grid.
* **NaNs**: 0/90,520 values; clean payload.
* **scenario label**: `'Historical + SSP 3-7.0'` (stitched, not
  `'SSP 3-7.0'` alone). This is informational only — our code does not
  key on that coord.
"""),
        nbformat.v4.new_code_cell(
            "# Captured stdout from the reconnaissance run.\n"
            "recon_output = '''" + log_text.replace("'''", "\\'\\'\\'") + "'''\n"
            "print(recon_output)\n"
        ),
        nbformat.v4.new_markdown_cell(
            """## Follow-on implications for `cal_adapt.py` / `extreme_heat.py`

1. `reduce_to_point` already collapses any non-`time`/`simulation` dim,
   so the extra `scenario`, `lat`, `lon` dims are handled correctly.
2. `to_fahrenheit` expects `units="K"`; matches what Cal-Adapt returns.
3. `per_member_indicator` returns `(time, simulation)` — 62 members is
   larger than the synthetic-test fixture but the code makes no size
   assumption.
4. One caveat discovered: `disk_cached._save` writes a DataArray as a
   Dataset, and `_load` returns a Dataset on cache hit — the hazard code
   expects a DataArray. That would break *warm*-cache behaviour. The
   first prototype run sidesteps this by not relying on the cache, but a
   follow-up fix is warranted.
"""
        ),
    ]

    NOTEBOOK_OUT.parent.mkdir(parents=True, exist_ok=True)
    nbformat.write(nb, NOTEBOOK_OUT)
    print(f"wrote {NOTEBOOK_OUT}")


if __name__ == "__main__":
    main()
