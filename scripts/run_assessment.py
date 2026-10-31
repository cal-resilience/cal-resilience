#!/usr/bin/env python3
"""Thin wrapper around the ``assess`` CLI command."""

from __future__ import annotations

from cal_resilience.cli import app


def main() -> None:
    import sys

    if len(sys.argv) < 2 or sys.argv[1] != "assess":
        sys.argv = [sys.argv[0], "assess", *sys.argv[1:]]
    app()


if __name__ == "__main__":
    main()
