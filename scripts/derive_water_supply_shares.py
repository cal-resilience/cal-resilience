#!/usr/bin/env python
"""Derive a ``water_supply_sources.yaml`` entry for a PWSID from the eAR.

Sub-sprint A1 of proposal 0008 (#108). Prints a provenance-tagged, review-ready
YAML entry from the SWRCB electronic Annual Report produced-water split. A human
reviews it (esp. the flagged `purchased` / `surface_unresolved` fractions, which
A2/A3 will resolve) before pasting into `config/water_supply_sources.yaml`.

    conda run -n cal-resilience python scripts/derive_water_supply_shares.py \
        --pwsid CA3410020 --name "City of Sacramento" --surface-basin FOL

Without `--surface-basin`, the surface fraction is left unassessed and flagged
(the A3/NLDI resolver is not yet wired). `--years` overrides the default 5-year
eAR window.
"""

from __future__ import annotations

import argparse
import sys

import yaml

from cal_resilience.water_supply.share_derivation import DEFAULT_YEARS, derive_shares


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--pwsid", required=True, help="7-char PWSID, e.g. CA3410020")
    p.add_argument("--name", help="Utility name for the entry.")
    p.add_argument("--surface-basin", help="Noah-MP GageID for the surface fraction (A3 stand-in).")
    p.add_argument("--years", type=int, nargs="*", default=list(DEFAULT_YEARS))
    args = p.parse_args()

    resolver = (lambda _pwsid: args.surface_basin) if args.surface_basin else None
    derived = derive_shares(
        args.pwsid,
        utility_name=args.name,
        years=tuple(args.years),
        surface_basin_resolver=resolver,
    )
    if derived is None:
        print(f"# no eAR produced-water record for {args.pwsid}", file=sys.stderr)
        return 1

    print(
        f"# derived {args.pwsid}: modelled={derived.modelled_fraction:.2f} "
        f"unassessed={derived.unassessed_fraction:.2f} (eAR {min(args.years)}-{max(args.years)})"
    )
    for note in derived.notes:
        print(f"# NOTE: {note}")
    print(
        yaml.safe_dump(
            {args.pwsid: derived.as_yaml_entry()}, sort_keys=False, default_flow_style=False
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
