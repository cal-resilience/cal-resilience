#!/usr/bin/env python
"""Real-data regression for the no-behaviour-change refactor (proposal 0012, PRs 2a, 2b).

Runs the Pattern A hazards on every LOCA2 cell whose three tasmax horizons are
in the local cell cache, at the cell centre, and records each result exactly
(the same canonical form as ``scripts/make_refactor_golden.py``). ``--hazards``
picks them: extreme heat by default, or any of extreme_cold, high_wind,
drought and wildfire_compound (``all`` for every one). A cell missing another
variable's files records the cache miss, identically on both sides. Run it at
the commit before the refactor and at the refactor, on the same machine and
environment, and compare:

    python scripts/refactor_regression.py --cache-dir data/interim/cal_adapt_cache --out before.json
    # ... check out the refactor ...
    python scripts/refactor_regression.py --cache-dir data/interim/cal_adapt_cache --out after.json
    python scripts/refactor_regression.py --compare before.json after.json

Offline only: a cache miss raises rather than fetching, so both runs read the
same bytes. The pass condition is byte-identical output. A ≤ 2-ulp fallback
needs the maintainer's explicit sign-off (proposal 0012, decision D8).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent


def _golden():
    spec = importlib.util.spec_from_file_location(
        "make_refactor_golden", HERE / "make_refactor_golden.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HORIZON_FILES = (("historical", "1961_1990"), ("ssp3-7.0", "2031_2060"), ("ssp3-7.0", "2070_2099"))


def cached_cells(cache_dir: Path) -> list[tuple[int, int]]:
    base = cache_dir / "tasmax" / "statistical_daily"
    cells = []
    for d in sorted((base / "historical").glob("cell_*")):
        if all((base / scen / d.name / f"{yrs}.nc").exists() for scen, yrs in HORIZON_FILES):
            _, i, j = d.name.split("_")
            cells.append((int(i), int(j)))
    return cells


HAZARDS = ("extreme_heat", "extreme_cold", "high_wind", "drought", "wildfire_compound")


def _hazard_runner(name: str, cfg, horizons):
    """(module whose get_source to patch, facility -> result)."""
    from cal_resilience.hazards import drought, extreme_cold, extreme_heat, high_wind, wildfire

    if name == "wildfire_compound":
        return wildfire, lambda fac: wildfire.WildfireHazard(cfg)._compound_triggering(
            float(fac.latitude), float(fac.longitude), horizons
        )
    mod, cls = {
        "extreme_heat": (extreme_heat, "ExtremeHeatHazard"),
        "extreme_cold": (extreme_cold, "ExtremeColdHazard"),
        "high_wind": (high_wind, "HighWindHazard"),
        "drought": (drought, "DroughtHazard"),
    }[name]
    return mod, lambda fac: getattr(mod, cls)(cfg).assess(fac, horizons)


def run(cache_dir: Path, limit: int | None, hazards: tuple[str, ...] = ("extreme_heat",)) -> dict:
    from cal_resilience import load_config
    from cal_resilience.data_sources.cal_adapt import CalAdaptSource
    from cal_resilience.portfolio.schema import Facility

    cfg = load_config()
    horizons = cfg.default_horizon_specs()
    source = CalAdaptSource(cache_dir=cache_dir)

    def _no_live(*a, **k):
        raise RuntimeError("cache miss: the regression must read cached cells only")

    canon = _golden().canon
    out: dict = {}
    cells = cached_cells(cache_dir)[:limit]
    for name in hazards:
        mod, assess = _hazard_runner(name, cfg, horizons)
        # Keyed by cell for heat alone, so a 2a-era file still compares.
        target = out if hazards == ("extreme_heat",) else out.setdefault(name, {})
        with (
            patch.object(source, "fetch_point", _no_live),
            patch.object(mod, "get_source", return_value=source),
        ):
            for i, j in cells:
                lat, lon = (i + 0.5) / 32.0, (j + 0.5) / 32.0
                fac = Facility(
                    bldg_id=f"CELL_{i}_{j}",
                    bldg_name="-",
                    address="-",
                    city="-",
                    county="-",
                    latitude=lat,
                    longitude=lon,
                )
                try:
                    target[f"{i}_{j}"] = canon(assess(fac))
                except Exception as exc:
                    target[f"{i}_{j}"] = {"error": type(exc).__name__, "message": str(exc)}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--cache-dir", type=Path, default=Path("data/interim/cal_adapt_cache"))
    ap.add_argument("--out", type=Path)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"))
    ap.add_argument(
        "--hazards",
        default="extreme_heat",
        help=f"comma-separated, from {', '.join(HAZARDS)}; or 'all'",
    )
    args = ap.parse_args()
    if args.compare:
        a, b = (json.loads(p.read_text()) for p in args.compare)
        problems = _golden().diff(a, b)
        for p in problems[:50]:
            print(p)
        print(f"{len(a)} entries; {len(problems)} difference(s)")
        return 1 if problems else 0
    if not args.out:
        ap.error("--out is required unless --compare is given")
    hazards = HAZARDS if args.hazards == "all" else tuple(args.hazards.split(","))
    unknown = set(hazards) - set(HAZARDS)
    if unknown:
        ap.error(f"unknown hazard(s): {sorted(unknown)}")
    res = run(args.cache_dir, args.limit, hazards)
    args.out.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    per = {"extreme_heat": res} if hazards == ("extreme_heat",) else res
    for name, cells in per.items():
        errors = sum(1 for v in cells.values() if isinstance(v, dict) and "error" in v)
        print(f"{name}: {len(cells)} cells, {errors} error(s)")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
