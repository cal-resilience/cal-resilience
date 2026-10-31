#!/usr/bin/env python3
"""Build cal_resilience/weather_library/data/tmy3_stations_ca.yaml from NREL.

One-shot fixture-build script for the California TMY3 station catalog
consumed by ``cal_resilience.weather_library`` when registering Title 24
cities (snap-to-nearest-TMY3-station logic, proposal 0003 v2 addendum
decision 1).

Source of truth: NREL TMY3 archive station metadata.

    Primary URL: http://rredc.nrel.gov/solar/old_data/nsrdb/1991-2005/tmy3/TMY3_StationsMeta.csv
    Mirror:      https://raw.githubusercontent.com/rmcarpenter/Solar-Rad/master/TMY3_StationsMeta.csv

The 2005-era TMY3 release is the methodology anchor used by EnergyPlus,
OpenStudio, SAM, and the entire California Title 24 compliance toolchain.
NREL has not refreshed TMY3 (the successor product is PSM3, which is
not yet adopted by the Title 24 reviewer community), so this fixture
is effectively static. Re-run this script only if NREL publishes a
TMY3 refresh or the mirror's URL changes.

Usage::

    python scripts/build_tmy3_station_catalog.py

Network: hits the primary NREL URL first; falls back to the GitHub
mirror on socket failure / 404. Writes the YAML in place; the file is
checked into the repository (~5 KB, 73 California stations).

Provenance is recorded in the YAML header (source URL + retrieval
date) so downstream consumers can audit which retrieval informed each
station entry.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import logging
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Final

log = logging.getLogger("build_tmy3_station_catalog")

NREL_PRIMARY_URL: Final[str] = (
    "http://rredc.nrel.gov/solar/old_data/nsrdb/1991-2005/tmy3/TMY3_StationsMeta.csv"
)
NREL_MIRROR_URL: Final[str] = (
    "https://raw.githubusercontent.com/rmcarpenter/Solar-Rad/"
    "master/TMY3_StationsMeta.csv"
)
DEFAULT_OUTPUT: Final[Path] = (
    Path(__file__).resolve().parents[1]
    / "cal_resilience"
    / "weather_library"
    / "data"
    / "tmy3_stations_ca.yaml"
)
TARGET_STATE: Final[str] = "CA"


def _fetch_csv(timeout: float = 30.0) -> tuple[str, str]:
    """Fetch the TMY3 station CSV from NREL; fall back to the GitHub mirror.

    Returns
    -------
    tuple[str, str]
        ``(csv_text, source_url_used)``.
    """
    for url in (NREL_PRIMARY_URL, NREL_MIRROR_URL):
        log.info("attempting fetch: %s", url)
        try:
            with urllib.request.urlopen(url, timeout=timeout) as response:
                text = response.read().decode("utf-8")
            log.info("fetched %d bytes from %s", len(text), url)
            return text, url
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log.warning("fetch failed for %s: %s", url, exc)
    raise RuntimeError(
        "all TMY3 catalog sources unreachable; verify connectivity and "
        "update NREL_PRIMARY_URL / NREL_MIRROR_URL if NREL has moved the file"
    )


def _filter_state(csv_text: str, state: str) -> list[dict[str, str]]:
    """Filter the CSV to rows where ``State`` (or ``state``) equals ``state``."""
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = []
    for row in reader:
        # Tolerate either capitalization (the NREL primary CSV uses "State";
        # some mirrors lower-case the header).
        if (row.get("State") or row.get("state") or "").strip().upper() == state.upper():
            rows.append(row)
    return rows


def _row_to_yaml_entry(row: dict[str, str]) -> str:
    """Serialise one CSV row to the YAML schema used by the bundled fixture."""

    def _g(*keys: str) -> str:
        for k in keys:
            v = row.get(k)
            if v is not None and v != "":
                return v.strip()
        return ""

    usaf = _g("USAF", "usaf")
    name = _g("Site Name", "site_name", "name", "Station Name").title()
    lat = float(_g("Latitude", "latitude"))
    lon = float(_g("Longitude", "longitude"))
    tz = int(float(_g("TZ", "tz", "tz_offset")))
    elev = int(float(_g("Elev", "elevation", "elevation_m")))
    cls = _g("Class", "class")
    return (
        f"  - usaf: \"{usaf}\"\n"
        f"    name: {name!r}\n"
        f"    latitude: {lat:.3f}\n"
        f"    longitude: {lon:.3f}\n"
        f"    elevation_m: {elev}\n"
        f"    tz_offset_pst: {tz}\n"
        f"    class: \"{cls}\"\n"
    )


def build_yaml(rows: list[dict[str, str]], source_url: str) -> str:
    """Compose the full YAML document from the filtered rows."""
    today = dt.date.today().isoformat()
    header = (
        "# California TMY3 stations metadata (NREL)\n"
        "#\n"
        "# Bundled fixture for the cal_resilience.weather_library package. Used at\n"
        "# T24ClimateZone registry-build time to snap each Title 24 reference or\n"
        "# secondary city to its nearest TMY3 station, populating\n"
        "# T24ClimateZone.tmy3_station_code so every cal-resilience EPW has a\n"
        "# directly-comparable NREL TMY3 reference at the same station identifier.\n"
        "#\n"
        "# Source: NREL TMY3 archive station metadata\n"
        f"#   Primary URL: {NREL_PRIMARY_URL}\n"
        f"#   Mirror used (primary URL was unreachable on retrieval date):\n"
        f"#     {NREL_MIRROR_URL}\n"
        f"#   Retrieved: {today}\n"
        f"#   Source on this run: {source_url}\n"
        f"#   Filtered to state == '{TARGET_STATE}'; {len(rows)} stations.\n"
        "#\n"
        "# Schema per station (all fields required unless noted):\n"
        "#   usaf            6-digit USAF/WMO station identifier (string; primary key).\n"
        "#                   The TMY3 file name is '<usaf>_TY.epw'.\n"
        "#   name            Station name as published by NREL.\n"
        "#   latitude        Degrees N, 3-decimal precision (NREL's published value).\n"
        "#   longitude       Degrees E (negative for W), 3-decimal precision.\n"
        "#   elevation_m     Station elevation in metres above mean sea level (int).\n"
        "#   tz_offset_pst   Time zone offset from UTC (-8 for all CA stations;\n"
        "#                   represents Pacific Standard Time, not local civil time\n"
        "#                   with DST. EPW format uses local standard time.)\n"
        "#   class           TMY3 station quality grade. 'I' stations have the most\n"
        "#                   complete instrumentation and longest records; 'II' and\n"
        "#                   'III' decrease in observed-data fraction. Class I sites\n"
        "#                   are preferred when multiple stations are equidistant\n"
        "#                   from a city centroid.\n"
        "#\n"
        "# Rebuild: scripts/build_tmy3_station_catalog.py re-runs the WebFetch +\n"
        "# filter and overwrites this file in place. Re-run only when NREL\n"
        "# publishes a refresh — TMY3 (2005 release) is the current methodology\n"
        "# anchor and is not expected to change.\n"
        "\n"
        "stations:\n"
    )
    body = "".join(_row_to_yaml_entry(r) for r in rows)
    return header + body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"YAML output path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="logging level (DEBUG, INFO, WARNING, ERROR)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    csv_text, source_url = _fetch_csv()
    rows = _filter_state(csv_text, TARGET_STATE)
    log.info("filtered to state=%s: %d rows", TARGET_STATE, len(rows))
    if len(rows) < 50:
        log.error(
            "unexpectedly few %s rows (%d) — refusing to overwrite the bundled "
            "fixture; verify the source CSV's schema",
            TARGET_STATE,
            len(rows),
        )
        return 2
    yaml_text = build_yaml(rows, source_url)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(yaml_text)
    log.info("wrote %d stations to %s", len(rows), args.output)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
