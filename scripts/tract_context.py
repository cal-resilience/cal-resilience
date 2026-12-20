#!/usr/bin/env python
"""Vulnerability context per tract (proposal 0012 PR 9; ``areas/context.py``).

    python scripts/tract_context.py <out_dir> --run-id tract-run-001

Joins every lens in ``config/area_context.yaml`` onto the 2020 tracts,
unchanged, and writes ``tract_context.csv`` and ``tract_context_sources.csv``
into ``out_dir``, plus ``tract_context_hpi.csv`` and its notice for HPI 3.0,
which is under its publisher's own terms. Fetch the lens files first with
``python scripts/acquire_data.py <source_id>`` (their sha256s are pinned in
``config/sources.yaml``). Fails if a lens lists an ID that is not a 2020 tract.
Run it before ``scripts/aggregate_tracts.py`` on the same ``out_dir`` and the
README lists it.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--run-id", default="local")
    ap.add_argument("--county", help="3-digit county FIPS, e.g. 067")
    args = ap.parse_args()

    from cal_resilience.areas import context
    from cal_resilience.areas.census import load_tracts
    from cal_resilience.areas.writers import Stamp, framework_commit, write_context

    tracts = load_tracts().GEOID
    lenses = context.load_lenses()
    frames, shas = {}, {}
    for lens in lenses:
        path = context.source_path(lens)
        frames[lens.lens_id] = context.read_lens(lens, path)
        shas[lens.lens_id] = _sha256(path)
    table = context.context_table(tracts, lenses, frames)
    if args.county:
        table = table[table.tract_geoid.str[2:5] == args.county.zfill(3)]
    stamp = Stamp(run_id=args.run_id, framework_commit=framework_commit(), inputs=shas)
    paths = write_context(args.out_dir, table, context.provenance(lenses, shas), stamp, lenses)
    for lens in lenses:
        print(
            f"{lens.lens_id}: {int(table[lens.listed_column].sum())} of {len(table)} tracts listed"
        )
    for p in paths.values():
        print(f"wrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
