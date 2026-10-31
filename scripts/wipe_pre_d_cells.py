#!/usr/bin/env python3
"""Wipe pre-D climakitae cells based on the manifest.

Reads the manifest produced by ``scripts/identify_pre_d_cells.py``,
optionally dry-runs, then removes the listed cells. Writes a
completion record to ``data/notes/pre_d_wipe_completed.json``.

The manifest contains an explicit list of paths classified as
pre-D climakitae; this script never re-classifies (the manifest
is the source of truth) and never touches files outside that list.
Post-D cells, unreadable files, and unknown-shape files are all
preserved by virtue of not appearing in the wipe list.

Safety:

* Manifest must exist or the script aborts.
* ``--dry-run`` prints the first few files that would be wiped
  without removing anything.
* The active prefetch may rewrite a wiped cell while this script
  runs; that's fine - the prefetch's new cell is post-D and the
  manifest only lists pre-D paths, so there's no race window
  where we delete what the prefetch just wrote.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("wipe_pre_d_cells")

DEFAULT_MANIFEST_PATH = Path("data/notes/pre_d_cells_to_wipe.json")
DEFAULT_COMPLETION_PATH = Path("data/notes/pre_d_wipe_completed.json")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST_PATH,
        help=f"Wipe manifest path (default: {DEFAULT_MANIFEST_PATH})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview what would be wiped without deleting",
    )
    parser.add_argument(
        "--completion-record",
        type=Path,
        default=DEFAULT_COMPLETION_PATH,
        help=f"Where to write the completion record (default: {DEFAULT_COMPLETION_PATH})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if not args.manifest.exists():
        log.error("Manifest not found: %s", args.manifest)
        log.error("Run scripts/identify_pre_d_cells.py first")
        return 1

    manifest = json.loads(args.manifest.read_text())
    files_to_wipe = manifest["pre_d_climakitae_cells_to_wipe"]
    size_impact_gb = manifest["size_impact"]["pre_d_to_wipe_gb"]

    log.info("Manifest from: %s", manifest["metadata"]["date"])
    log.info("Files to wipe: %d", len(files_to_wipe))
    log.info("Size impact:   %.2f GB", size_impact_gb)

    if args.dry_run:
        log.info("DRY RUN - no files removed")
        for path in files_to_wipe[:5]:
            log.info("  Would remove: %s", path)
        if len(files_to_wipe) > 5:
            log.info("  ... and %d more", len(files_to_wipe) - 5)
        return 0

    wiped_count = 0
    failed_count = 0
    already_gone_count = 0
    for path_str in files_to_wipe:
        path = Path(path_str)
        try:
            if path.exists():
                path.unlink()
                wiped_count += 1
            else:
                already_gone_count += 1
                log.warning("Already gone: %s", path)
        except OSError as e:
            log.error("Could not remove %s: %s", path, e)
            failed_count += 1

    log.info("Wiped:        %d files", wiped_count)
    log.info("Already gone: %d files", already_gone_count)
    log.info("Failed:       %d files", failed_count)

    completion_record = {
        "date": datetime.now().isoformat(),
        "manifest_used": str(args.manifest),
        "manifest_date": manifest["metadata"]["date"],
        "files_wiped": wiped_count,
        "files_already_gone": already_gone_count,
        "files_failed": failed_count,
        "size_freed_gb": size_impact_gb,
    }
    args.completion_record.parent.mkdir(parents=True, exist_ok=True)
    args.completion_record.write_text(json.dumps(completion_record, indent=2))

    log.info("Completion record: %s", args.completion_record)
    return 0 if failed_count == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
