#!/usr/bin/env python3
"""Acquire and verify external geospatial data declared in config/sources.yaml.

Usage::

    # Status of every source that declares a download: block
    python scripts/acquire_data.py --status

    # Download a single source (skips files already present + verified)
    python scripts/acquire_data.py calfire_fhsz

    # Download every missing source
    python scripts/acquire_data.py --all

    # Force a re-download (ignores both existing files and recorded sha256)
    python scripts/acquire_data.py calfire_fhsz --force

The framework lives in ``cal_resilience/data_sources/_acquisition.py``.
This script is a thin presentation layer on top of it; everything that
matters happens in that module so it stays testable from the package
without going through the shell.
"""

from __future__ import annotations

import argparse
import logging
import sys

from cal_resilience.data_sources._acquisition import (
    acquirable_source_ids,
    download_dataset,
    status_summary,
)


def _emit_status_table(rows) -> None:
    try:
        from rich.console import Console
        from rich.table import Table

        console = Console()
        table = Table(title="Cal Resilience external data sources")
        table.add_column("Source ID")
        table.add_column("Vintage")
        table.add_column("Files")
        table.add_column("Processed")
        table.add_column("Overall")
        for row in rows:
            files_summary = f"{len(row['files'])} declared"
            if row["files"]:
                files_summary += " — " + ", ".join(f["status"] for f in row["files"])
            processed = (row["processed"] or {}).get("status", "—")
            overall = row["overall"]
            colour = {
                "valid": "green",
                "missing": "red",
                "stale": "yellow",
                "present_no_checksum": "cyan",
                "no_artefacts_declared": "white",
                "no_download_block": "white",
            }.get(overall, "white")
            table.add_row(
                row["source_id"],
                str(row.get("vintage") or ""),
                files_summary,
                processed,
                f"[{colour}]{overall}[/{colour}]",
            )
        console.print(table)
    except ImportError:  # pragma: no cover
        for row in rows:
            print(
                f"{row['source_id']:<20} vintage={row.get('vintage')} " f"overall={row['overall']}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "source_id",
        nargs="?",
        help="Source id to download (must appear under sources: in config/sources.yaml).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="all_sources",
        help="Download every source that declares a download: block.",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print the on-disk status of every acquirable source and exit.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-acquire from scratch: re-download files / re-run processors "
        "even if present, re-stamp the recorded sha256 when the bytes change "
        "(the supported way to adopt a new vintage), and clear any stale "
        "processor cache first so the re-page cannot mix vintages. Without "
        "--force, a changed sha256 on a downloaded file is treated as drift "
        "and raises; on a locally built (processed) artefact it is noted in "
        "data/interim/acquisition_hashes.json and config is left untouched. "
        "With CAL_RESILIENCE_READONLY_CONFIG=1 (set by the statewide runners) "
        "no hash is ever written to config/sources.yaml.",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.status:
        _emit_status_table(list(status_summary()))
        return 0

    if args.all_sources:
        if args.source_id:
            parser.error("provide either source_id or --all, not both")
        ids = acquirable_source_ids()
        if not ids:
            print("no sources have a download: block declared", file=sys.stderr)
            return 1
        failures: list[tuple[str, Exception]] = []
        for sid in ids:
            try:
                status = download_dataset(sid, force=args.force)
                print(f"[{status['overall']}] {sid}")
            except Exception as exc:  # one source failure must not sink the rest
                failures.append((sid, exc))
                print(f"[ERROR] {sid}: {exc}", file=sys.stderr)
        if failures:
            print(
                f"\n{len(failures)} of {len(ids)} sources failed; "
                "see errors above. Re-run with the source id to retry one.",
                file=sys.stderr,
            )
            return 2
        return 0

    if not args.source_id:
        parser.error("provide a source_id, --all, or --status")
    final = download_dataset(args.source_id, force=args.force)
    print(f"[{final['overall']}] {args.source_id}")
    if final["overall"] == "valid":
        print("artefacts:")
        for f in final["files"]:
            print(f"  file:      {f['path']} ({f['status']})")
        if final["processed"]:
            p = final["processed"]
            print(f"  processed: {p['path']} ({p['status']})")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
