"""Apply the publication suppression list to a statewide release's files.

    python scripts/apply_publication_suppressions.py ASSETS OUT \
        [--rules config/publication_suppressions.yaml] \
        [--spi data/interim/dgs_spi/structures.geoparquet]

Writes a filtered copy of every file in ASSETS to OUT, checks that no output
still names a withheld building, and writes OUT/SHA256SUMS. Prints counts only;
the withheld ids are never written to OUT. See
cal_resilience/publication/suppressions.py for what withholding means.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cal_resilience.publication import suppressions

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("assets", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--rules", type=Path, default=ROOT / "config" / "publication_suppressions.yaml")
    ap.add_argument(
        "--spi", type=Path, default=ROOT / "data" / "interim" / "dgs_spi" / "structures.geoparquet"
    )
    args = ap.parse_args(argv)

    rules = suppressions.load_rules(args.rules)
    withheld: dict[str, str] = {}
    if rules:
        import geopandas as gpd

        withheld = suppressions.resolve(rules, gpd.read_parquet(args.spi))
    report = suppressions.apply(args.assets, args.out, withheld)
    report["rules"] = len(rules)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
