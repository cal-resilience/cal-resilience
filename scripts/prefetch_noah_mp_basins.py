#!/usr/bin/env python
"""Bulk-prefetch the Noah-MP ``Summarized_Basins_*.nc`` files (v0.3 water supply).

Unlike the LOCA2-Hybrid per-cell Zarr prefetch (``prefetch_cal_adapt.py``), the
Noah-MP basin product is a **one-shot bulk download**: one pre-aggregated
~940 MB netCDF per ``(forcing, gcm, scenario, realization)`` on the
``wrf-cmip6-noversioning`` bucket. Downloading them into the local cache lets
``NoahMpBasinsSource`` score entirely offline (no S3 round-trips, no h5netcdf
streaming) — the production path.

Cache layout written here (what the adapter's ``_local_path`` expects)::

    data/interim/noah_mp_basins/{forcing}/{gcm}/{scenario}/{realization}/Summarized_Basins.nc

Coverage: LOCA2-forced 14 GCMs x {historical, ssp245, ssp370, ssp585} +
WRF-forced 4 GCMs x ssp370. Full LOCA2 set is ~53-70 GB. Different S3 bucket
from the LOCA2-Hybrid prefetch, so there is no contention running both.

Run under the project env (PROJ/xarray)::

    conda run -n cal-resilience python scripts/prefetch_noah_mp_basins.py \
        --forcing LOCA2 --workers 6

Use ``--gcms`` / ``--scenarios`` to prefetch a subset (e.g. the pilot).
"""

from __future__ import annotations

import argparse
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from cal_resilience.data_sources._noah_mp_basins import (
    DEFAULT_CACHE_DIR,
    DEFAULT_REALIZATION,
    GCM_REALIZATIONS,
    LOCA2_GCMS,
    LOCA2_SCENARIOS,
    S3_ROOT,
    WRF_SCENARIOS,
)


def _realization_for(gcm: str, default: str) -> str:
    """Per-GCM CMIP6 realization (a few GCMs are not r1i1p1f1)."""
    return GCM_REALIZATIONS.get(gcm, default)


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("prefetch_noah_mp")


def _s3_key(forcing: str, gcm: str, scenario: str, realization: str) -> str:
    return (
        f"{S3_ROOT}/{forcing}/{gcm}/{scenario}/{realization}/"
        f"Processed_Runoff_Output/Summarized_Basins_{realization}.nc"
    )


def _local_path(cache_dir: Path, forcing: str, gcm: str, scenario: str, realization: str) -> Path:
    return cache_dir / forcing / gcm / scenario / realization / "Summarized_Basins.nc"


def _download_one(fs, key: str, dest: Path, *, overwrite: bool) -> tuple[str, str]:
    """Download one Summarized_Basins file. Returns (key, status)."""
    if dest.exists() and not overwrite:
        return key, "skip (cached)"
    try:
        if not fs.exists(key):
            return key, "MISSING on S3"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".nc.part")
        fs.get_file(key, str(tmp))
        tmp.replace(dest)  # atomic on the same filesystem
        size_mb = dest.stat().st_size / 1e6
        return key, f"ok ({size_mb:.0f} MB)"
    except Exception as exc:
        return key, f"FAILED: {exc}"


def _targets(forcing: str, gcms: list[str], scenarios: list[str]) -> list[tuple[str, str, str]]:
    return [(forcing, g, s) for g in gcms for s in scenarios]


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--forcing", choices=["LOCA2", "WRF", "both"], default="LOCA2")
    p.add_argument("--gcms", nargs="*", help="Subset of GCMs (default: all for the forcing).")
    p.add_argument("--scenarios", nargs="*", help="Subset of scenarios (default: all).")
    p.add_argument("--realization", default=DEFAULT_REALIZATION)
    p.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    p.add_argument("--workers", type=int, default=6, help="Parallel downloads (default 6).")
    p.add_argument("--overwrite", action="store_true", help="Re-download cached files.")
    p.add_argument("--dry-run", action="store_true", help="List targets without downloading.")
    args = p.parse_args()

    import s3fs

    fs = s3fs.S3FileSystem(anon=True)

    forcings = ["LOCA2", "WRF"] if args.forcing == "both" else [args.forcing]
    targets: list[tuple[str, str, str]] = []
    for forcing in forcings:
        gcms = list(args.gcms) if args.gcms else _gcms_for(forcing, fs)
        scenarios = (
            list(args.scenarios)
            if args.scenarios
            else list(LOCA2_SCENARIOS if forcing == "LOCA2" else WRF_SCENARIOS)
        )
        targets += _targets(forcing, gcms, scenarios)

    log.info(
        "prefetch plan: %d files, forcing=%s, workers=%d, cache=%s",
        len(targets),
        args.forcing,
        args.workers,
        args.cache_dir,
    )
    if args.dry_run:
        for forcing, gcm, scenario in targets:
            log.info(
                "would fetch %s",
                _s3_key(forcing, gcm, scenario, _realization_for(gcm, args.realization)),
            )
        return 0

    jobs = {
        (forcing, gcm, scenario): (
            _s3_key(forcing, gcm, scenario, _realization_for(gcm, args.realization)),
            _local_path(
                args.cache_dir, forcing, gcm, scenario, _realization_for(gcm, args.realization)
            ),
        )
        for forcing, gcm, scenario in targets
    }

    ok = skipped = failed = 0
    absent: list[str] = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {
            ex.submit(_download_one, fs, key, dest, overwrite=args.overwrite): key
            for key, dest in jobs.values()
        }
        for fut in as_completed(futs):
            key, status = fut.result()
            log.info("%-8s %s", status.split()[0], key)
            if status.startswith("ok"):
                ok += 1
            elif status.startswith("skip"):
                skipped += 1
            elif status.startswith("MISSING"):
                # NOT a failure. fs.exists() said the object is not published --
                # the CEC did not run that (GCM, scenario) combination. A
                # download error is a problem with this run; an absent object is
                # a fact about the archive, and no number of retries changes it.
                absent.append(key)
            else:
                failed += 1

    log.info(
        "done: %d downloaded, %d cached, %d absent upstream, %d failed",
        ok,
        skipped,
        len(absent),
        failed,
    )
    if absent:
        log.warning(
            "%d (GCM, scenario) combination(s) are not published in the CEC "
            "archive. The ensemble is smaller for those scenarios; every "
            "basin/scenario the assessment actually reads is unaffected unless "
            "listed below.",
            len(absent),
        )
        for key in sorted(absent):
            # GCM and scenario are the two path components that identify what
            # is missing; the rest of the key is boilerplate.
            parts = key.split("/")
            gcm = parts[-5] if len(parts) >= 5 else key
            scen = parts[-4] if len(parts) >= 4 else "?"
            log.warning("    absent: %s / %s", gcm, scen)
    # Only a genuine download failure is worth aborting a multi-hour run for.
    # Returning 1 for an unpublished object killed a statewide run 14 minutes
    # in, under `set -e`, over three ssp245/ssp585 files the run never reads.
    return 1 if failed else 0


def _gcms_for(forcing: str, fs) -> list[str]:
    if forcing == "LOCA2":
        return list(LOCA2_GCMS)
    # WRF arm (4 GCMs) enumerated from S3 (see issue R6, #96).
    entries = fs.ls(f"{S3_ROOT}/{forcing}", detail=False)
    return [e.split("/")[-1] for e in entries]


if __name__ == "__main__":
    sys.exit(main())
