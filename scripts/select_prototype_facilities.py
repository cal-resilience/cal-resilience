#!/usr/bin/env python3
"""Load a property-list workbook, geocode it, and pick a prototype facility set.

The prototype set is eight facilities: five selected for California
climate-regime diversity (run 001) plus three picked specifically to
exercise the wildfire hazard module (run 002).

Usage::

    python scripts/select_prototype_facilities.py /path/to/property_list.xlsx
    python scripts/select_prototype_facilities.py list.xlsx --property-type Office \\
        --prefer socal_high_fhsz=SITE-06

Writes:

* ``data/interim/portfolio_geocoded.parquet`` — the full geocoded portfolio
* ``data/interim/prototype_facility_selection.json`` — ordered list of selected ``bldg_id``s

The eight profiles (in order):

1. Cool coastal Bay Area — San Francisco
2. Central Valley inland hot — Sacramento (else Fresno / Stockton / Modesto)
3. Southern California coastal / urban — Los Angeles County
4. Inland desert — Riverside / San Bernardino / Imperial
5. Sierra foothills / North Coast — Placer / El Dorado / Shasta / Humboldt
6. North Bay (wildfire-relevant) — Sonoma / Napa / Lake / Mendocino
7. Sierra foothill (wildfire-relevant) — Mariposa / Tuolumne / Calaveras / El Dorado
8. SoCal high-FHSZ — San Diego / San Bernardino mountains

Each profile takes the first geocoded facility in its county list. Pass
``--prefer PROFILE=BLDG_ID`` to pin a specific facility to a profile, and
``--property-type`` to restrict every profile to one property type.
"""

from __future__ import annotations

import argparse
import json
import logging
import pathlib

from dotenv import load_dotenv

from cal_resilience.portfolio.geocoder import NominatimGeocoder, geocode_portfolio
from cal_resilience.portfolio.loader import load_property_list
from cal_resilience.portfolio.schema import Portfolio

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("select_prototype")

# Each profile is (profile_id, county-priority list). The picker takes the
# first geocoded facility in the county list unless ``--prefer`` pins a
# specific facility to the profile — e.g. a wildfire slot wants a site in
# a very_high FHSZ, not whichever facility the county sort happens to
# reach first.

# Climate-regime profiles (carried forward from the five-facility run).
CLIMATE_PROFILES: list[tuple[str, list[str]]] = [
    ("cool_coastal_bay", ["San Francisco"]),
    ("central_valley_hot", ["Sacramento", "Fresno", "San Joaquin", "Stanislaus"]),
    ("socal_coastal_urban", ["Los Angeles"]),
    ("inland_desert", ["Riverside", "San Bernardino", "Imperial"]),
    ("sierra_or_north_coast", ["Placer", "El Dorado", "Shasta", "Humboldt"]),
]

# Wildfire-relevant additions for prototype run 002.
WILDFIRE_PROFILES: list[tuple[str, list[str]]] = [
    ("north_bay_wildfire", ["Sonoma", "Napa", "Lake", "Mendocino"]),
    ("sierra_foothill_wildfire", ["El Dorado", "Mariposa", "Calaveras", "Tuolumne"]),
    ("socal_high_fhsz", ["San Diego", "San Bernardino"]),
]

PROFILES: list[tuple[str, list[str]]] = [*CLIMATE_PROFILES, *WILDFIRE_PROFILES]


def pick(
    portfolio: Portfolio,
    counties: list[str],
    property_type: str | None,
    *,
    preferred_bldg_ids: list[str] | None = None,
    skip_bldg_ids: set[str] | None = None,
):
    """Return first geocoded facility matching county list + property type, else None.

    ``preferred_bldg_ids`` short-circuits the county scan when the prototype
    needs a specific facility (e.g. one with a known FHSZ classification).
    Falls through to the first facility in the county list if no preferred
    id is geocoded.
    """
    skip = skip_bldg_ids or set()
    for bid in preferred_bldg_ids or []:
        for f in portfolio:
            if f.bldg_id == bid and f.has_coordinates and bid not in skip:
                return f
    for county in counties:
        for f in portfolio:
            if f.bldg_id in skip:
                continue
            if f.county.strip().lower() != county.lower():
                continue
            if property_type and (f.property_type or "").lower() != property_type.lower():
                continue
            if not f.has_coordinates:
                continue
            return f
    # Fallback: relax property-type requirement.
    for county in counties:
        for f in portfolio:
            if f.bldg_id in skip:
                continue
            if f.county.strip().lower() != county.lower():
                continue
            if not f.has_coordinates:
                continue
            return f
    return None


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workbook", type=pathlib.Path, help="Property-list workbook (.xlsx)")
    parser.add_argument(
        "--property-type",
        default=None,
        help="Restrict every profile to one property type (default: any type)",
    )
    parser.add_argument(
        "--prefer",
        action="append",
        default=[],
        metavar="PROFILE=BLDG_ID",
        help="Pin a facility to a profile; repeat for several profiles or fallbacks",
    )
    return parser.parse_args()


def _preferred_by_profile(pairs: list[str]) -> dict[str, list[str]]:
    known = {profile_id for profile_id, _ in PROFILES}
    preferred: dict[str, list[str]] = {}
    for pair in pairs:
        profile_id, sep, bldg_id = pair.partition("=")
        if not sep or not bldg_id or profile_id not in known:
            raise SystemExit(f"--prefer expects PROFILE=BLDG_ID with a known profile, got {pair!r}")
        preferred.setdefault(profile_id, []).append(bldg_id)
    return preferred


def main() -> None:
    load_dotenv(".env.local")
    args = _parse_args()
    preferred_by_profile = _preferred_by_profile(args.prefer)
    workbook = args.workbook.expanduser()
    log.info("loading portfolio from %s", workbook)
    portfolio = load_property_list(workbook)
    log.info("parsed %d facilities", len(portfolio))

    cache_path = pathlib.Path("data/interim/geocode_cache.parquet")
    geocoder = NominatimGeocoder(user_agent="cal-resilience-prototype")
    geocoded = geocode_portfolio(portfolio, geocoder, cache_path=cache_path)
    geocoded_path = pathlib.Path("data/interim/portfolio_geocoded.parquet")
    geocoded.to_parquet(geocoded_path)
    log.info("wrote geocoded portfolio to %s", geocoded_path)

    selections = []
    swaps = []
    chosen_ids: set[str] = set()
    for profile_id, counties in PROFILES:
        facility = pick(
            geocoded,
            counties,
            args.property_type,
            preferred_bldg_ids=preferred_by_profile.get(profile_id),
            skip_bldg_ids=chosen_ids,
        )
        if facility is None:
            log.error("profile %s had no matching geocoded facility", profile_id)
            continue
        chosen_ids.add(facility.bldg_id)
        primary = counties[0]
        if facility.county.lower() != primary.lower():
            swaps.append((profile_id, primary, facility.county))
        selections.append(
            {
                "profile": profile_id,
                "bldg_id": facility.bldg_id,
                "bldg_name": facility.bldg_name,
                "address": facility.full_address,
                "county": facility.county,
                "property_type": facility.property_type,
                "construction_year": facility.construction_year,
                "latitude": facility.latitude,
                "longitude": facility.longitude,
                "geocoding_source": facility.geocoding_source,
                "geocoding_confidence": facility.geocoding_confidence,
            }
        )

    out = pathlib.Path("data/interim/prototype_facility_selection.json")
    out.write_text(json.dumps({"selections": selections, "swaps": swaps}, indent=2))
    print(json.dumps({"selections": selections, "swaps": swaps}, indent=2))
    print(f"\nWrote {len(selections)} facilities to {out}")


if __name__ == "__main__":
    main()
