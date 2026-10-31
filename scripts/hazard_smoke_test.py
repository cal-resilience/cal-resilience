#!/usr/bin/env python3
"""One-hazard-at-a-time live smoke test against a real SPI agency.

Purpose
-------
Unit tests mock the data sources, so they never see the class of bug that
only surfaces against live data: a live-API 500/timeout swallowed into a
"safe" default, an xarray concat that outer-joins real coordinates into an
all-NaN slice, a CRS/projection mismatch that silently mislocates a point,
or a per-facility exception that the pipeline quietly logs and moves past.

This harness runs exactly ONE hazard end-to-end against the real
facilities of ONE SPI agency (the maintainer's "one hazard at a time using
a small SPI agency" request) and reports every anomaly it can detect
statically from the results:

* exceptions (grouped by message) captured by the pipeline failure log
* facilities skipped for missing coordinates
* all-NA hazard scores (nothing classified)
* all-identical hazard scores (a stuck/constant answer — legitimate for a
  single-cell agency but worth flagging)
* None / NaN indicator values (the "100% NaN slice" failure mode)
* all-identical numeric indicator values across distinct cells (a possible
  cache-key or nearest-cell collapse)

It deliberately reuses the real ``Pipeline.assess_portfolio`` code path so
the exact production orchestration (including its exception handling) is
what gets exercised.

Environment
-----------
Run under the project conda env so PROJ_DATA is correct::

    conda run -n cal-resilience --no-capture-output \
        python scripts/hazard_smoke_test.py --agency DSH --hazard flooding

Examples
--------
Static overlays (fast — no Cal-Adapt fetch)::

    ... --agency DSH --hazard flooding
    ... --agency DSH --hazard earthquake
    ... --agency DSH --hazard landslides
    ... --agency DSH --hazard tsunami
    ... --agency DSH --hazard sea_level_rise

Cal-Adapt ensemble hazards (slow on a cold cache — dedupe cells + limit)::

    ... --agency DSH --hazard extreme_heat --dedupe-cells --limit 3

Any SPI agency banner works (DSH, UC, CDCR, CSU, Caltrans, ...); pass a
literal SPI Agency string too. Use ``--portfolio <path>`` to point at a
CSV/GeoJSON/XLSX/Parquet instead of SPI.
"""

from __future__ import annotations

import argparse
import collections
import logging
import sys
import time

from cal_resilience import load_config
from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.resolve import resolve_portfolio
from cal_resilience.portfolio.schema import Portfolio

log = logging.getLogger("hazard_smoke_test")

# Hazards that fetch the Cal-Adapt LOCA2 ensemble (Pattern A). Used only to
# decide whether cell-dedup is worth suggesting and to interpret an empty
# ensemble as an anomaly.
ENSEMBLE_HAZARDS = frozenset(
    {"extreme_heat", "extreme_cold", "drought", "high_wind", "wildfire_smoke"}
)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run one hazard end-to-end against one SPI agency and report anomalies.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--hazard",
        required=True,
        help="Hazard id to run (flooding, earthquake, landslides, tsunami, "
        "sea_level_rise, extreme_heat, extreme_cold, drought, high_wind, wildfire).",
    )
    p.add_argument(
        "--agency",
        default=None,
        help="SPI agency banner or literal string (DSH, UC, CDCR, ...). "
        "Required unless --portfolio points at a file.",
    )
    p.add_argument(
        "--portfolio",
        default="spi",
        help="Portfolio spec: 'spi' (default) or a path to a "
        ".csv/.geojson/.xlsx/.parquet file.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Assess at most N facilities (after any cell-dedup). Speeds up "
        "cold-cache Cal-Adapt hazards.",
    )
    p.add_argument(
        "--dedupe-cells",
        action="store_true",
        help="Keep only one facility per unique LOCA2 1/32° cell. For "
        "Pattern A hazards this collapses a clustered agency to its unique "
        "climate cells with no loss of coverage.",
    )
    p.add_argument(
        "--scenario",
        default=None,
        help="Override the projection scenario (default: config default_scenario).",
    )
    p.add_argument(
        "--horizons",
        default=None,
        help="Comma-separated horizon ids (default: config default_horizons).",
    )
    p.add_argument("--verbose", "-v", action="store_true", help="DEBUG logging.")
    return p.parse_args(argv)


def _dedupe_by_cell(portfolio: Portfolio) -> Portfolio:
    """Return one facility per unique LOCA2 cell (geocoded facilities only)."""
    seen: set[tuple[int, int]] = set()
    keep = []
    for f in portfolio:
        if not f.has_coordinates:
            continue
        cell = snap_to_loca2_cell(float(f.latitude), float(f.longitude))
        if cell in seen:
            continue
        seen.add(cell)
        keep.append(f)
    return Portfolio(facilities=keep, source=portfolio.source)


def _analyze(hazard_id: str, assessment) -> list[str]:
    """Return a list of human-readable anomaly strings (empty = clean)."""
    anomalies: list[str] = []
    results = [
        (fa.facility, hr)
        for fa in assessment.facilities
        for hr in fa.hazard_results
        if hr.hazard_id == hazard_id
    ]

    n_assessed = len(results)
    if n_assessed == 0:
        anomalies.append(
            "NO RESULTS: every facility failed or was skipped for this hazard "
            "(see failure/skip counts above)."
        )
        return anomalies

    # 1. Score distribution + all-NA / all-identical checks.
    current = collections.Counter(hr.current_score for _f, hr in results)
    service = collections.Counter(hr.service_life_score for _f, hr in results)
    log.info("current_score distribution:      %s", dict(current))
    log.info("service_life_score distribution: %s", dict(service))

    if set(current) == {"NA"}:
        anomalies.append(
            "ALL-NA: every facility scored NA at the current horizon — the "
            "hazard classified nothing (threshold/config or empty-data bug)."
        )
    if len(current) == 1 and n_assessed > 1:
        only = next(iter(current))
        anomalies.append(
            f"ALL-IDENTICAL current_score={only!r} across {n_assessed} "
            f"facilities. Legitimate for a single-cell/single-county agency; "
            f"suspicious for a geographically spread one."
        )

    # 2. None / NaN indicator values — the empty-ensemble ('100% NaN slice')
    #    failure mode and the categorical-lookup-returned-None mode.
    none_indicators: collections.Counter = collections.Counter()
    ensemble_empty = 0
    for _f, hr in results:
        for ir in hr.indicator_results:
            if ir.value is None:
                none_indicators[ir.indicator_name] += 1
            if hazard_id in ENSEMBLE_HAZARDS and ir.ensemble is None and ir.value is None:
                ensemble_empty += 1
    if none_indicators:
        anomalies.append(
            "NONE-VALUED INDICATORS (value is None) — possible all-NaN slice / "
            f"empty ensemble / missing lookup: {dict(none_indicators)}"
        )

    # 3. Identical numeric indicator across distinct cells (nearest-cell or
    #    cache-key collapse). Only meaningful for numeric indicators over >1 cell.
    cells = {
        snap_to_loca2_cell(float(f.latitude), float(f.longitude))
        for f, _hr in results
        if f.has_coordinates
    }
    if len(cells) > 1:
        by_indicator: dict[str, set] = collections.defaultdict(set)
        for _f, hr in results:
            for ir in hr.indicator_results:
                if isinstance(ir.value, (int, float)) and ir.value is not None:
                    by_indicator[ir.indicator_name].add(round(float(ir.value), 6))
        for name, values in by_indicator.items():
            if len(values) == 1:
                anomalies.append(
                    f"IDENTICAL numeric indicator {name!r} = {next(iter(values))} "
                    f"across {len(cells)} distinct LOCA2 cells — possible "
                    f"cache-key / nearest-cell collapse or a stuck source."
                )

    return anomalies


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    cfg = load_config()

    log.info("resolving portfolio: spec=%r agency=%r", args.portfolio, args.agency)
    portfolio = resolve_portfolio(args.portfolio, agency=args.agency)
    n_total = len(portfolio)
    n_geo = sum(1 for f in portfolio if f.has_coordinates)
    log.info("portfolio: %d facilities (%d geocoded)", n_total, n_geo)

    if args.dedupe_cells:
        portfolio = _dedupe_by_cell(portfolio)
        log.info("cell-dedup: %d unique-cell facilities", len(portfolio))

    if args.limit is not None:
        portfolio = Portfolio(facilities=portfolio.facilities[: args.limit], source=portfolio.source)
        log.info("limited to %d facilities", len(portfolio))

    horizons = args.horizons.split(",") if args.horizons else None

    pipeline = Pipeline(cfg)
    t0 = time.perf_counter()
    assessment = pipeline.assess_portfolio(
        portfolio,
        scenario=args.scenario,
        horizons=horizons,
        hazards=[args.hazard],
    )
    elapsed = time.perf_counter() - t0

    log.info(
        "=== %s: assessed=%d skipped=%d failures=%d in %.1fs ===",
        args.hazard,
        len(assessment.facilities),
        len(assessment.skipped),
        len(assessment.failures),
        elapsed,
    )

    # Group failures by reason so a systemic bug reads as one line, not N.
    fail_reasons = collections.Counter(reason for _b, _h, reason in assessment.failures)
    for reason, count in fail_reasons.most_common():
        log.warning("  FAILURE x%d: %s", count, reason)
    for bid, _h, reason in assessment.failures[:5]:
        log.warning("    e.g. %s -- %s", bid, reason)

    anomalies = _analyze(args.hazard, assessment)

    print("\n" + "=" * 72)
    print(f"SMOKE TEST RESULT — hazard={args.hazard} agency={args.agency or args.portfolio}")
    print("=" * 72)
    print(f"assessed={len(assessment.facilities)} skipped={len(assessment.skipped)} "
          f"failures={len(assessment.failures)} elapsed={elapsed:.1f}s")
    if fail_reasons:
        print("failure reasons:")
        for reason, count in fail_reasons.most_common():
            print(f"  x{count}: {reason}")
    if anomalies:
        print(f"\nANOMALIES ({len(anomalies)}):")
        for a in anomalies:
            print(f"  - {a}")
    else:
        print("\nno anomalies detected.")
    print("=" * 72)

    # Nonzero exit if anything looks wrong, so this can gate CI later.
    problem = bool(assessment.failures) or bool(anomalies)
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
