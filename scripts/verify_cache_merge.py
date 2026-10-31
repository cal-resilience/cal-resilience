#!/usr/bin/env python
"""Verify a Cal-Adapt cache after merging one cache tree into another.

Merging a COLD scratch cache into the warm one turns a throwaway measurement
into real progress -- Caltrans' 481 cells are a third of statewide's 1,514. But
a partial or corrupted rsync is the worst possible outcome: the prefetch would
treat a truncated file as present, the assessment would read it, and the failure
would surface as wrong numbers rather than an error.

This checks three things, cheapest first, and does no network I/O:

1. **Presence** -- for every (cell, spec) the portfolio needs, is the file
   there? Uses ``CalAdaptSource.cell_cache_path``, the same function the
   prefetch and the assessment use, so this cannot disagree with them about
   where a file should live.
2. **Plausibility** -- is it big enough to be real? A truncated rsync leaves
   short files, and "exists" is not "complete".
3. **Readability** -- does a sample actually open, and carry the expected
   dimensions? This is the only check that would catch a file that is the right
   size but corrupt.

Usage::

    python scripts/verify_cache_merge.py --portfolio spi --agency Caltrans
    python scripts/verify_cache_merge.py --portfolio data/interim/full_spi_statewide.parquet --sample 40
"""

from __future__ import annotations

import argparse
import logging
import pathlib
import random

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("verify_cache")

#: Below this a NetCDF file cannot hold a decade of daily data for ~50
#: simulations. Deliberately loose -- the point is to catch a truncated
#: transfer, not to police the exact size.
MIN_PLAUSIBLE_BYTES = 4096


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--portfolio", required=True, help="Parquet path, or 'spi' with --agency.")
    ap.add_argument("--agency")
    ap.add_argument("--cache-dir", type=pathlib.Path, default=None)
    ap.add_argument("--sample", type=int, default=25, help="Files to open and validate.")
    ap.add_argument("--seed", type=int, default=0, help="Sampling seed, so runs are comparable.")
    args = ap.parse_args()

    import pandas as pd

    from cal_resilience.data_sources import load_builtin_data_sources
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell
    from cal_resilience.data_sources.registry import get_source

    load_builtin_data_sources()
    src = get_source("cal_adapt")
    if args.cache_dir is not None:
        src._cache_dir = args.cache_dir

    # The spec set the prefetch warms. Loaded from the prefetch module rather
    # than restated: a local copy would drift, and this check would then
    # cheerfully verify the wrong files. scripts/ is not a package, hence
    # importlib rather than a plain import.
    import importlib.util

    _spec = importlib.util.spec_from_file_location(
        "_prefetch_cal_adapt", pathlib.Path(__file__).resolve().parent / "prefetch_cal_adapt.py"
    )
    assert _spec and _spec.loader
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    HAZARD_VARIABLES = _mod.HAZARD_VARIABLES
    _build_fetch_specs = _mod._build_fetch_specs
    _cache_path_for_spec = _mod._cache_path_for_spec

    # resolve_portfolio, NOT load_dgs_spi_portfolio: the runners resolve their
    # agency through it, and it is BANNER-aware. Calling the loader directly
    # uses substring matching, and "Caltrans" -- the exact string the runner
    # accepts -- resolved to ZERO facilities. This script's entire premise is
    # that it cannot disagree with the prefetch about what to check; bypassing
    # the resolver was that mistake, in the one place it matters most.
    from cal_resilience.portfolio.resolve import resolve_portfolio

    if args.portfolio == "spi":
        if not args.agency:
            log.error("--portfolio spi requires --agency")
            return 2
        pf = resolve_portfolio("spi", agency=args.agency)
        pts = [(f.latitude, f.longitude) for f in pf.facilities if f.has_coordinates]
    else:
        pf_path = pathlib.Path(args.portfolio)
        if not pf_path.exists():
            # The statewide parquet is BUILT by the runner at step 6, so it does
            # not exist before the first statewide run. Say that, rather than
            # letting pandas raise a bare FileNotFoundError from four frames
            # down -- the reader cannot tell a typo from a not-built-yet file.
            log.error(
                "portfolio %s does not exist. If this is the statewide parquet, "
                "the runner builds it at step 6 -- it will not be there before "
                "the first statewide run. Build it with "
                "'python -m cal_resilience.cli portfolio --portfolio spi -o %s', "
                "or verify a per-agency scope instead.",
                pf_path,
                pf_path,
            )
            return 2
        df = pd.read_parquet(pf_path).dropna(subset=["latitude", "longitude"])
        pts = list(zip(df.latitude.astype(float), df.longitude.astype(float), strict=True))

    # An empty portfolio is a bad invocation, never a clean cache. Reporting
    # "COVERAGE: complete" over zero facilities is a vacuous truth that reads
    # as success -- and it did exactly that for AGENCY=Caltrans, the case this
    # script was written to check.
    if not pts:
        log.error(
            "no geocoded facilities matched (portfolio=%r agency=%r). "
            "Refusing to report on an empty set -- a verifier that says "
            "'complete' over nothing is worse than one that fails.",
            args.portfolio,
            args.agency,
        )
        return 2

    cells = {snap_to_loca2_cell(la, lo) for la, lo in pts}
    variables = tuple(sorted({v for vs in HAZARD_VARIABLES.values() for v in vs}))

    # _build_fetch_specs, not a hand-written cross product. A first cut assumed
    # variables x 3 horizons = 15 specs per cell and spelled the scenario
    # "ssp370". The prefetch builds 24 -- the 9 extra are drought's extended
    # SPEI calibration ranges -- and spells it "ssp3-7.0". Both errors made real
    # cached files look absent: a verified-complete Caltrans cache reported 32.7%
    # coverage. Deriving the spec set is the only way this cannot drift.
    specs = _build_fetch_specs(variables, include_drought=True)

    log.info(
        "%d facilities -> %d distinct cells; %d specs per cell",
        len(pts),
        len(cells),
        len(specs),
    )

    present: list[pathlib.Path] = []
    missing = 0
    short: list[pathlib.Path] = []
    for cell_i, cell_j in sorted(cells):
        for _label, var, scenario, y0, y1 in specs:
            if True:
                p = _cache_path_for_spec(var, scenario, y0, y1, cell_i, cell_j)
                if not p.exists():
                    missing += 1
                elif p.stat().st_size < MIN_PLAUSIBLE_BYTES:
                    short.append(p)
                else:
                    present.append(p)

    total = len(present) + missing + len(short)
    print(f"\n{'=' * 70}\nCal-Adapt cache verification\n{'=' * 70}")
    print(f"  cache dir ............... {src._cache_dir}")
    print(f"  (cell, spec) expected ... {total}")
    print(
        f"  present ................. {len(present)}  ({len(present) / max(total, 1) * 100:.1f}%)"
    )
    print(f"  missing ................. {missing}")
    print(f"  suspiciously small ...... {len(short)}")
    for p in short[:5]:
        print(f"      {p} ({p.stat().st_size} bytes)")

    # Readability: the only check that catches right-size-but-corrupt.
    bad: list[tuple[pathlib.Path, str]] = []
    checked = 0
    if present:
        import xarray as xr

        rng = random.Random(args.seed)
        for p in rng.sample(present, min(args.sample, len(present))):
            checked += 1
            try:
                with xr.open_dataset(p) as ds:
                    if not ds.sizes:
                        bad.append((p, "opened but carries no dimensions"))
            except Exception as exc:
                bad.append((p, f"{type(exc).__name__}: {exc}"))

    print(f"  opened and validated .... {checked - len(bad)} / {checked}")
    for p, why in bad[:5]:
        print(f"      UNREADABLE {p}: {why}")

    # Two different verdicts, deliberately not merged. A missing file is a
    # planning fact -- the prefetch will fetch it. A corrupt one is a defect,
    # because the prefetch counts it as present and the assessment reads
    # whatever it holds. Reporting them together would let the serious case
    # hide behind the routine one.
    corrupt = bool(short or bad)
    print()
    if corrupt:
        print("  INTEGRITY: FAILED.")
        print(f"    {len(short)} truncated, {len(bad)} unreadable. These will NOT be")
        print("    refetched -- the prefetch treats them as present. Delete them and")
        print("    re-run the prefetch, or re-do the merge.")
    else:
        print("  INTEGRITY: OK -- nothing truncated, everything sampled opened cleanly.")

    if missing:
        pct = missing / max(total, 1) * 100
        print(f"  COVERAGE: {missing} of {total} ({pct:.1f}%) not yet cached.")
        print("    Expected unless this portfolio has been fully prefetched; the")
        print("    prefetch will fetch exactly these.")
    else:
        print("  COVERAGE: complete -- every expected file is on disk.")
    # Missing files alone are not a failure -- a portfolio the cache was never
    # warmed for will legitimately miss. Corruption is a failure.
    return 0 if not short and not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
