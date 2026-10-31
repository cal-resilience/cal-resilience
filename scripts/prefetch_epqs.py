#!/usr/bin/env python
"""Warm the USGS EPQS elevation cache before an assessment (#226).

``sea_level_rise`` needs a ground elevation per facility. Without a local DEM it
gets one from ``epqs.nationalmap.gov``, live, inside the assessment. On a fresh
box a 420-facility run lost **29 of 420 lookups (~7%)** to timeouts.

Measured statewide load, which is smaller than a per-facility count suggests:
26,207 geocoded facilities, 15,724 in tidal counties, but only **3,639 distinct
coordinates** -- a 4.3x collapse, because a campus is many buildings at one
address. The existing cache already deduplicates, so the live path would not
issue 26,207 requests either.

The cost is **serialisation**, not volume. EPQS latency measured 0.5-21.6 s per
point (mean ~12 s), and the assessment issues its lookups one at a time::

    2,470 uncached points x 12 s, serial ......... 8.2 h  (inside the assessment)
    same points, this script at concurrency 8 .... 1.0 h  (before it)

Eight hours of an assessment's wall-clock spent waiting on a federal web service
is the real finding, and the ~7% that time out are lost silently on top of it.

This is the fifth data dependency in this framework to be resolved live inside
the assessment rather than prefetched, after ``fema_nfhl``, ``calfire_fhsz``,
``cgs_tsunami`` and the wildfire humidity variable. The pattern's cost is always
the same shape: the run does not fail, it quietly returns less.

Two properties matter more than speed.

**It queries exactly the points the assessment will.** The county gate is
imported from the hazard, not restated here. A prefetch that warmed a different
set would report success and leave the assessment cache-missing -- the failure
mode is invisible, because a cache miss just falls back to the live path that
was supposed to have been eliminated.

**A failure is named.** Points that cannot be resolved after retries are written
to the failure CSV, so an analyst can see *which* facilities will be missing
sea_level_rise instead of inferring it from a count.

Usage::

    python scripts/prefetch_epqs.py --portfolio data/interim/validation_cdcr.parquet
    python scripts/prefetch_epqs.py --portfolio spi --agency CDCR
    python scripts/prefetch_epqs.py --portfolio spi              # statewide

Re-running is cheap and is the intended way to finish a partial warm: cached
points are never re-fetched.
"""

from __future__ import annotations

import argparse
import csv
import logging
import pathlib
import sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("prefetch_epqs")


def _load_points(portfolio: str, agency: str | None) -> list[tuple[str, float, float, str]]:
    """Return ``(bldg_id, lat, lon, county)`` for every geocoded facility."""
    if portfolio == "spi":
        from cal_resilience.portfolio.spi_loader import load_dgs_spi_portfolio

        return [
            (str(f.bldg_id), float(f.latitude), float(f.longitude), str(f.county or ""))
            for f in load_dgs_spi_portfolio(agency=agency)
            if f.has_coordinates
        ]

    import pandas as pd

    df = pd.read_parquet(portfolio).dropna(subset=["latitude", "longitude"])
    id_col = next((c for c in ("bldg_id", "building_id", "id") if c in df.columns), None)
    county_col = next((c for c in ("county", "county_name") if c in df.columns), None)
    return [
        (
            str(row[id_col]) if id_col else str(i),
            float(row["latitude"]),
            float(row["longitude"]),
            str(row[county_col]) if county_col and not pd.isna(row[county_col]) else "",
        )
        for i, row in df.iterrows()
    ]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--portfolio", required=True, help="Parquet path, or 'spi' (with --agency).")
    ap.add_argument("--agency", help="SPI agency filter; omit for statewide.")
    ap.add_argument(
        "--concurrency", type=int, default=8, help="Parallel EPQS requests (default 8)."
    )
    ap.add_argument(
        "--all-counties",
        action="store_true",
        help=(
            "Warm every facility, not just those in CA_TIDAL_COUNTIES. Only "
            "useful ahead of a change to the coastal gate; the assessment will "
            "not read the extra points."
        ),
    )
    ap.add_argument(
        "--failures-csv",
        type=pathlib.Path,
        default=pathlib.Path("reports/epqs_prefetch_failures.csv"),
        help="Where to record points that could not be resolved.",
    )
    ap.add_argument("--cache-path", type=pathlib.Path, default=None)
    args = ap.parse_args()

    # The gate is imported from the hazard, never restated: if the two sets
    # diverge, the prefetch reports success over the wrong points and the
    # assessment falls straight back to the live lookups this script exists to
    # remove. The NOAA connectivity layer is the primary gate and the county
    # allowlist the fallback, matching SeaLevelRiseHazard._coastal_gate exactly.
    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.opc_slr import (
        DEFAULT_EPQS_CACHE_PATH,
        OpcSlrSource,
        epqs_cache_key,
    )
    from cal_resilience.data_sources.registry import get_source
    from cal_resilience.hazards.sea_level_rise import CA_TIDAL_COUNTIES

    load_builtin_data_sources()
    try:
        tidal = get_source("tidal_connectivity")
    except KeyError:
        tidal = None
    use_layer = tidal is not None and tidal.is_available()

    facilities = _load_points(args.portfolio, args.agency)
    if not facilities:
        log.error("no geocoded facilities in %s", args.portfolio)
        return 1

    if args.all_counties:
        selected, gate_name = facilities, "none (--all-counties)"
    elif use_layer:
        # 94.4% of statewide tidal-county coordinates are NOT ocean-connected,
        # so this is the difference between warming 3,639 points and 203.
        selected = [f for f in facilities if tidal.is_tidally_connected(f[1], f[2])]
        gate_name = "NOAA ocean-connected extent"
    else:
        selected = [f for f in facilities if f[3].strip() in CA_TIDAL_COUNTIES]
        gate_name = "county allowlist (fallback -- connectivity layer absent)"

    gated = len(facilities) - len(selected)
    log.info(
        "%d geocoded facilities; %d pass the coastal gate [%s], %d gated out",
        len(facilities),
        len(selected),
        gate_name,
        gated,
    )
    if not selected:
        log.info("nothing to warm: no facility reaches the elevation lookup")
        return 0

    cache_path = args.cache_path or DEFAULT_EPQS_CACHE_PATH
    # dem_path=None forces the EPQS path: if a local DEM happens to be present,
    # warming the EPQS cache through it would fetch nothing and report a
    # coverage the EPQS cache does not actually have.
    source = OpcSlrSource(dem_path=None, epqs_cache_path=cache_path)

    def progress(done: int, total: int, failed: int) -> None:
        log.info("  %d/%d fetched (%d failed)", done, total, failed)

    report = source.warm_elevation_cache(
        [(lat, lon) for _, lat, lon, _ in selected],
        concurrency=args.concurrency,
        progress=progress,
    )

    print(f"\n{'=' * 68}\nEPQS elevation prefetch\n{'=' * 68}")
    print(f"  facilities in portfolio ....... {len(facilities)}")
    print(f"  coastal gate .................. {gate_name}")
    print(f"  gated out (not coastal) ....... {gated}")
    print(f"  points requiring elevation .... {report.requested}")
    print(f"  distinct coordinates .......... {report.distinct}  ({report.duplicates} shared)")
    print(f"  already cached ................ {report.already_cached}")
    print(f"  fetched this run .............. {report.fetched}")
    print(f"  unresolved .................... {len(report.failures)}")
    print(f"  cache coverage ................ {report.coverage * 100:.1f}%")
    print(f"  cache ......................... {cache_path}")

    if report.failures:
        # Map cache keys back to facilities so the CSV names buildings, not
        # coordinate strings an analyst would have to re-join by hand.
        by_key: dict[str, list[tuple[str, float, float, str]]] = {}
        for bldg_id, lat, lon, county in selected:
            by_key.setdefault(epqs_cache_key(lat, lon), []).append((bldg_id, lat, lon, county))

        args.failures_csv.parent.mkdir(parents=True, exist_ok=True)
        with args.failures_csv.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["bldg_id", "latitude", "longitude", "county", "error"])
            for key, err in sorted(report.failures.items()):
                for bldg_id, lat, lon, county in by_key.get(key, [("<unknown>", 0.0, 0.0, "")]):
                    w.writerow([bldg_id, lat, lon, county, err])
        print(f"  failures written to ........... {args.failures_csv}")
        print(
            "\n  These facilities will report sea_level_rise as unavailable. "
            "Re-run\n  this script to retry them; EPQS failures are usually transient."
        )

    # Exit 0 even with failures: a partial warm is a real improvement over none,
    # and the runners must not abort a multi-hour assessment over a handful of
    # unresolved points. The failure CSV is the signal.
    return 0


if __name__ == "__main__":
    sys.exit(main())
