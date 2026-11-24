#!/usr/bin/env python
"""Run every EPW through an EnergyPlus annual simulation (weather-library release gate).

    python scripts/check_epw_energyplus.py <epw or folder> [...] [--workers 8]

Each file drives EnergyPlus's one-zone example model (``1ZoneUncontrolled.idf``
from the installation's ExampleFiles, sizing periods off) for a full year. A
file passes when EnergyPlus completes and its error file has no Severe or
Fatal message and no "Feb29" warning. Exits 1 if any file fails, listing the
first EnergyPlus message for each.

Needs ``energyplus`` on PATH (EnergyPlus 9.x or later). The structural checks
in ``weather_library.validators`` run without EnergyPlus; this is the check
that a simulation actually reads the file.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EXAMPLE_IDF = "1ZoneUncontrolled.idf"
BLOCKING = re.compile(r"\*\*\s+(Severe|Fatal)\s+\*\*.*|.*Feb29 data encountered.*")


def _model(workdir: Path) -> Path:
    exe = shutil.which("energyplus")
    if exe is None:
        raise SystemExit("energyplus is not on PATH")
    root = Path(exe).resolve().parent
    src = next(
        (
            p
            for p in (
                root / "ExampleFiles" / EXAMPLE_IDF,
                root.parent / "ExampleFiles" / EXAMPLE_IDF,
            )
            if p.exists()
        ),
        None,
    )
    if src is None or not src.exists():
        raise SystemExit(f"{EXAMPLE_IDF} not found next to {exe}")
    text = re.sub(r"Yes,(\s*!- Run Simulation for Sizing Periods)", r"No,\1", src.read_text())
    out = workdir / "model.idf"
    out.write_text(text)
    return out


def check(epw: Path, model: Path, workdir: Path) -> tuple[Path, str | None]:
    """``(epw, None)`` when EnergyPlus reads the whole year cleanly, else the
    first blocking message."""
    run = Path(tempfile.mkdtemp(dir=workdir))
    # ReadVarsESO (-r) writes readvars.audit into the working directory, so
    # parallel runs sharing one directory collide; give each run its own.
    proc = subprocess.run(
        ["energyplus", "-r", "-d", str(run), "-w", str(epw.resolve()), str(model.resolve())],
        capture_output=True,
        text=True,
        cwd=run,
    )
    err = (
        (run / "eplusout.err").read_text(errors="replace")
        if (run / "eplusout.err").exists()
        else ""
    )
    hit = next((m.group(0).strip() for m in BLOCKING.finditer(err)), None)
    if proc.returncode != 0 and hit is None:
        hit = f"energyplus exited {proc.returncode}"
    shutil.rmtree(run, ignore_errors=True)
    return epw, hit


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    epws = sorted({e for p in args.paths for e in ([p] if p.is_file() else p.rglob("*.epw"))})
    if not epws:
        print("no EPW files found")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        model = _model(work)
        with ThreadPoolExecutor(args.workers) as pool:
            results = list(pool.map(lambda e: check(e, model, work), epws))
    failed = [(e, m) for e, m in results if m]
    for e, m in failed:
        print(f"FAIL {e}: {m}")
    print(f"{len(epws) - len(failed)} of {len(epws)} EPW files run cleanly in EnergyPlus")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
