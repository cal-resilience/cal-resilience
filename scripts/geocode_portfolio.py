#!/usr/bin/env python3
"""Thin wrapper around the ``geocode`` CLI command.

Exists as a separate script so batch-job users can ``python
scripts/geocode_portfolio.py --input ... --output ...`` without installing
the ``cal-resilience`` console script entry point.
"""

from __future__ import annotations

from cal_resilience.cli import app


def main() -> None:
    # Explicitly route to the geocode subcommand by injecting it into argv.
    import sys

    if len(sys.argv) < 2 or sys.argv[1] != "geocode":
        sys.argv = [sys.argv[0], "geocode", *sys.argv[1:]]
    app()


if __name__ == "__main__":
    main()
