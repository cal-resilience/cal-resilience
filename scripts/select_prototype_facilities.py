#!/usr/bin/env python3
"""Load a portfolio, geocode, and pick the prototype facility set.

The prototype set is eight facilities: the original five (selected for
California climate-regime diversity in run 001) plus three picked
specifically to exercise the wildfire hazard module (deliverable 2).

Writes:

* ``data/interim/portfolio_geocoded.parquet`` — full 423-facility geocoded portfolio
* ``data/interim/prototype_facility_selection.json`` — ordered list of selected ``bldg_id``s

The eight profiles (in order):

1. Cool coastal Bay Area — San Francisco courthouse
2. Central Valley inland hot — Sacramento (else Fresno / Stockton / Modesto)
3. Southern California coastal / urban — Los Angeles County courthouse
4. Inland desert — Riverside / San Bernardino / Imperial
5. Sierra foothills / North Coast — Placer / El Dorado / Shasta / Humboldt
6. North Bay (wildfire-relevant) — Sonoma / Napa / Lake / Mendocino
7. Sierra foothill (wildfire-relevant) — Mariposa / Tuolumne / Calaveras / El Dorado
8. SoCal high-FHSZ — San Diego / San Bernardino mountains

Note: the Tahoe pick (#5) and the Sierra-foothill pick (#7) both end up
in El Dorado-adjacent terrain; the Tahoe one (Tahoe City) is alpine and
the foothill one (Placerville Main St) is wildland-urban interface.
"""

from __future__ import annotations

import json
import logging
import os
import pathlib

from dotenv import load_dotenv

from cal_resilience.portfolio.geocoder import NominatimGeocoder, geocode_portfolio
from cal_resilience.portfolio.loader import load_property_list
from cal_resilience.portfolio.schema import Portfolio

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("select_prototype")

# Each profile is (profile_id, county-priority list, property_type,
# preferred_bldg_ids). The picker tries the preferred ids first (in
# order) and only falls back to first-courthouse-in-county if none are
# present in the geocoded set. The preferred ids let us pin specific
# facilities the prototype runs want exercised — e.g. the SoCal
# wildfire slot wants the genuinely fire-prone Juvenile Court (37-E1),
# not the downtown Hall of Justice the county-only sort happens to pick
# first.

# Climate-regime profiles (carried forward from the five-facility run).
CLIMATE_PROFILES: list[tuple[str, list[str], str, list[str]]] = [
    ("cool_coastal_bay", ["San Francisco"], "Courthouse", []),
    ("central_valley_hot", ["Sacramento", "Fresno", "San Joaquin", "Stanislaus"], "Courthouse", []),
    ("socal_coastal_urban", ["Los Angeles"], "Courthouse", []),
    ("inland_desert", ["Riverside", "San Bernardino", "Imperial"], "Courthouse", []),
    ("sierra_or_north_coast", ["Placer", "El Dorado", "Shasta", "Humboldt"], "Courthouse", []),
]

# Wildfire-relevant additions for prototype run 002.
WILDFIRE_PROFILES: list[tuple[str, list[str], str, list[str]]] = [
    ("north_bay_wildfire", ["Sonoma", "Napa", "Lake", "Mendocino"], "Courthouse", []),
    (
        "sierra_foothill_wildfire",
        ["El Dorado", "Mariposa", "Calaveras", "Tuolumne"],
        "Courthouse",
        ["09-A1"],  # Placerville Main St. (1913, very_high FHSZ)
    ),
    (
        "socal_high_fhsz",
        ["San Diego", "San Bernardino"],
        "Courthouse",
        ["37-E1"],  # SD Juvenile Court (very_high FHSZ); else falls back
    ),
]

PROFILES: list[tuple[str, list[str], str, list[str]]] = [*CLIMATE_PROFILES, *WILDFIRE_PROFILES]


def pick(
    portfolio: Portfolio,
    counties: list[str],
    property_type: str,
    *,
    preferred_bldg_ids: list[str] | None = None,
    skip_bldg_ids: set[str] | None = None,
):
    """Return first geocoded facility matching county list + property type, else None.

    ``preferred_bldg_ids`` short-circuits the county scan when the prototype
    needs a specific facility (e.g. one with a known FHSZ classification).
    Falls through to first-courthouse-in-county if no preferred id is
    geocoded.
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


def main() -> None:
    load_dotenv(".env.local")
    data_dir = pathlib.Path(os.environ["CAL_RESILIENCE_DATA_DIR"]).expanduser()
    workbook = data_dir / "17Apr2026 Property List.xlsx"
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
    for profile_id, counties, ptype, preferred in PROFILES:
        facility = pick(
            geocoded,
            counties,
            ptype,
            preferred_bldg_ids=preferred,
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
