#!/usr/bin/env python
"""Build the water-supply REJECT LEDGER (#279 Stage 0 / #347).

Every utility a state facility can match has been through a source sweep -- the
UWMP statewide sweep or the eAR small-system sweep -- and each uncurated one
failed promotion for a specific reason. Those reasons lived only in the sweep
CSVs, so at scoring time all of them collapsed into one "not assessed". This
writes them to ``config/water_supply_unmapped_reasons.yaml`` as stable
``na_reasons`` codes the hazard can surface on the map.

Classification is by the sweep's *dominant* source category:

  UWMP statewide sweep (precedence -- UWMP is the primary path)
    groundwater           -> no_b118_basin      (centroid outside every B118 basin)
    surface_unresolved    -> surface_no_gage    (no Noah-MP gage)
    wholesale_unresolved  -> wholesale_unresolved
    import                -> imports_only
    modelled              -> not_yet_curated    (resolved, awaiting promotion)
    recycled / other      -> nonpotable_or_other
  eAR small-system sweep
    groundwater -> no_b118_basin, surface -> surface_no_gage,
    purchased -> wholesale_unresolved, no_ear_data -> no_source_data,
    non_potable / recycled -> nonpotable_or_other

PWSIDs already curated (``water_supply_sources*.yaml``) or decided in the
register (``water_supply_not_assessable.yaml``) are excluded. The ledger records
CURRENT state: re-run after a curation batch, and after re-running the sweeps
against a new SABL vintage (#277).

    python scripts/build_unmapped_reasons.py \\
        --statewide <working>/statewide_coverage.csv \\
        --small <working>/small_system_coverage.csv
"""

from __future__ import annotations

import argparse
import collections
import re
from pathlib import Path

import pandas as pd
import yaml

from cal_resilience.data_sources._water_supply_sources import WaterSupplySources
from cal_resilience.water_supply import na_reasons

STATEWIDE_CATS = (
    "modelled",
    "groundwater",
    "import",
    "surface_unresolved",
    "wholesale_unresolved",
    "recycled",
    "other",
)
STATEWIDE_MAP = {
    "groundwater": "no_b118_basin",
    "surface_unresolved": "surface_no_gage",
    "wholesale_unresolved": "wholesale_unresolved",
    "import": "imports_only",
    "modelled": "not_yet_curated",
    "recycled": "nonpotable_or_other",
    "other": "nonpotable_or_other",
}
PWSID_RE = re.compile(r"^CA\d{7}$")

SMALL_MAP = {
    "groundwater": "no_b118_basin",
    "surface": "surface_no_gage",
    "purchased": "wholesale_unresolved",
    "no_ear_data": "no_source_data",
    "non_potable": "nonpotable_or_other",
    "recycled": "nonpotable_or_other",
}

HEADER = """\
# Water-supply REJECT LEDGER -- GENERATED, do not hand-edit.
# Built by scripts/build_unmapped_reasons.py from the UWMP statewide and eAR
# small-system source sweeps (#279 Stage 0). For each utility with NO curated
# source mix, the CURRENT reason it is not assessed, as a stable
# cal_resilience.water_supply.na_reasons code. Human decisions belong in
# config/water_supply_not_assessable.yaml (which takes precedence), not here.
# Re-run after each curation batch and after a SABL-vintage sweep refresh (#277).
"""


def build(statewide: Path, small: Path) -> dict[str, dict]:
    curated = set(WaterSupplySources().pwsids())
    register = set(na_reasons.load_register())
    skip = curated | register

    out: dict[str, dict] = {}
    malformed: list[str] = []
    sw = pd.read_csv(statewide)
    sw["dominant"] = sw[list(STATEWIDE_CATS)].fillna(0).idxmax(axis=1)
    for row in sw.itertuples():
        p = str(row.pwsid)
        if not PWSID_RE.match(p):
            malformed.append(f"statewide:{p!r}")
            continue
        if p in skip:
            continue
        out[p] = {
            "category": STATEWIDE_MAP[row.dominant],
            "basis": f"UWMP sweep: dominant={row.dominant}",
        }
    ss = pd.read_csv(small)
    for row in ss.itertuples():
        p = str(row.pwsid)
        if not PWSID_RE.match(p):
            malformed.append(f"small:{p!r}")
            continue
        if p in skip or p in out:  # UWMP takes precedence
            continue
        out[p] = {
            "category": SMALL_MAP[row.dominant],
            "basis": f"eAR sweep: dominant={row.dominant}",
        }
    for entry in out.values():
        na_reasons.label(entry["category"])  # fail fast on an unmapped code
    if malformed:
        print(f"skipped {len(malformed)} malformed PWSID row(s): {malformed[:10]}")
    return dict(sorted(out.items()))


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--statewide", type=Path, required=True, help="UWMP statewide_coverage.csv")
    ap.add_argument("--small", type=Path, required=True, help="eAR small_system_coverage.csv")
    ap.add_argument("--out", type=Path, default=na_reasons.LEDGER_PATH)
    args = ap.parse_args()

    ledger = build(args.statewide, args.small)
    body = yaml.safe_dump(ledger, sort_keys=True, default_flow_style=None, width=120)
    args.out.write_text(HEADER + body)
    counts = collections.Counter(e["category"] for e in ledger.values())
    print(f"wrote {args.out}: {len(ledger)} uncurated utilities")
    for code, n in counts.most_common():
        print(f"  {n:5d}  {code:22s} {na_reasons.label(code)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
