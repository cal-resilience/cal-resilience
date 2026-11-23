#!/usr/bin/env python
"""Cap dew point at dry bulb and diffuse at global radiation in written EPWs.

    python scripts/clamp_epw_consistency.py <epw or folder> [...]

Applies :func:`cal_resilience.weather_library.epw.clamp_dew_point_and_diffuse`,
the rule the EPW writer now applies before writing, to files written before
it did. Only the dew point and diffuse fields of affected hours change; a
clamped field takes the dry-bulb or global field's text, which is what the
writer would have written. Files are rewritten in place. Prints the hours
changed per file and a total.
"""

from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path

import numpy as np

from cal_resilience.weather_library.epw import clamp_dew_point_and_diffuse

HEADER_LINES = 8
DRY, DEW, GHI, DHI = 6, 7, 13, 15


def clamp_file(path: Path) -> tuple[int, int]:
    lines = path.read_text().splitlines()
    rows = [line.split(",") for line in lines[HEADER_LINES:]]
    col = lambda i: np.array([float(r[i]) for r in rows])  # noqa: E731
    dew, dhi, n_dew, n_dhi = clamp_dew_point_and_diffuse(col(DRY), col(DEW), col(GHI), col(DHI))
    if not (n_dew or n_dhi):
        return 0, 0
    for r, d, h in zip(rows, dew, dhi, strict=True):
        if d != float(r[DEW]):
            r[DEW] = r[DRY]
        if h != float(r[DHI]):
            r[DHI] = r[GHI]
    text = "\n".join(lines[:HEADER_LINES] + [",".join(r) for r in rows]) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)
    return n_dew, n_dhi


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+", type=Path)
    args = ap.parse_args()
    files = sorted(f for p in args.paths for f in ([p] if p.is_file() else p.rglob("*.epw")))
    tot_dew = tot_dhi = changed = 0
    for f in files:
        n_dew, n_dhi = clamp_file(f)
        if n_dew or n_dhi:
            changed += 1
            print(f"{f}: dew point {n_dew} h, diffuse {n_dhi} h")
        tot_dew += n_dew
        tot_dhi += n_dhi
    print(f"{changed} of {len(files)} files changed; dew point {tot_dew} h, diffuse {tot_dhi} h")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
