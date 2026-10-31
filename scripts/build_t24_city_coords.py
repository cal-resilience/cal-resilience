#!/usr/bin/env python3
"""Build cal_resilience/weather_library/data/t24_cities_ca.yaml from Mapbox.

One-shot fixture-build script for the Title 24 64-city manifest consumed
by ``cal_resilience.weather_library`` registry build-out (steps 4 and 5
of the v0.1.x EPW track). Encodes the proposal 0003 v2 city table
(``docs/proposals/0003-future-weather-library-and-site-screening.md``
lines 36-60) inline as the canonical scope, geocodes each city via
Mapbox bounded to California, and writes a YAML manifest with provenance.

The YAML output is the durable record. Mapbox is only consulted at
build time — no runtime dependency on Mapbox in the cal_resilience
package itself.

Usage::

    export MAPBOX_ACCESS_TOKEN=<token>
    python scripts/build_t24_city_coords.py

Re-run: only when the proposal 0003 v2 city table changes (city
added, removed, or renamed) or when a known-bad city centroid needs
to be reconciled. The output is deterministic enough for a re-run to
either reproduce identical YAML or surface a real drift in Mapbox's
geocoding response.

Each manifest entry carries:

    zone_id, city_name, tier ('reference' | 'secondary'),
    latitude, longitude (Mapbox forward-geocode result, bounded to CA),
    mapbox_place_name (full returned place_name for audit),
    mapbox_relevance (0..1; <0.8 flagged in stderr for manual review)

Cities Mapbox returns with relevance < 0.5, or that resolve outside
California's [32.0, 42.5] x [-125.0, -113.0] bounding box, abort the
build — the manifest should not commit incorrect coordinates.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Final

log = logging.getLogger("build_t24_city_coords")

DEFAULT_OUTPUT: Final[Path] = (
    Path(__file__).resolve().parents[1]
    / "cal_resilience"
    / "weather_library"
    / "data"
    / "t24_cities_ca.yaml"
)

# California bounding box used for Mapbox `bbox=` parameter and post-
# geocode sanity-check.
CA_BBOX: Final[tuple[float, float, float, float]] = (-124.5, 32.5, -114.0, 42.0)

MAPBOX_FORWARD_URL_TEMPLATE: Final[str] = (
    "https://api.mapbox.com/geocoding/v5/mapbox.places/{query}.json"
)

# Manual coordinate overrides for cities where Mapbox cannot resolve a
# stable centroid. Source must be cited (USGS GNIS, hand-verified Google
# Maps, etc.) so the override is auditable. Keys are (zone_id, city_name)
# tuples; values are (lat, lon, source) triples.
COORD_OVERRIDES: Final[dict[tuple[int, str], tuple[float, float, str]]] = {
    # Hetch Hetchy Reservoir is inside Yosemite NP in Tuolumne County.
    # Mapbox parses any "Yosemite" qualifier as a street name in San
    # Marcos (San Diego County) at relevance 1.0 — a confident wrong
    # answer that no relevance threshold catches. Known centroid from
    # USGS GNIS feature ID 252608 (Hetch Hetchy Reservoir).
    (16, "Hetch Hetchy"): (
        37.9463,
        -119.7868,
        "USGS GNIS feature ID 252608 (Hetch Hetchy Reservoir, Tuolumne Co.)",
    ),
    # LAX is the CZ 6 reference per CEC. Mapbox resolves the query
    # "Los Angeles International Airport, Los Angeles, CA" to "Carthay
    # Circle, Los Angeles" at relevance 0.717 — a neighborhood 14.7 km
    # north of the actual airport. Use the LAWA airport reference point
    # so the CZ 6 reference snaps to TMY3 station 722950 (LAX) instead
    # of 722885 (Santa Monica Muni).
    (6, "LAX"): (
        33.9425,
        -118.4081,
        "LAWA airport reference point (Los Angeles International, USAF 722950)",
    ),
    # LA Civic Center is the CZ 9 reference per CEC and means downtown
    # LA Civic Center (around Los Angeles City Hall, 200 N Spring St).
    # Mapbox resolves to "West Los Angeles Civic Center" — a satellite
    # civic-services campus 18.8 km west of downtown. Use the published
    # City Hall coordinate.
    (9, "LA Civic Center"): (
        34.0540,
        -118.2453,
        "Los Angeles City Hall published coordinate (downtown LA Civic Center)",
    ),
}

# Per-zone bounding boxes used as a sanity check against confidently-wrong
# Mapbox geocodes (the Hetch Hetchy case: query "Hetch Hetchy Reservoir,
# Yosemite, CA" resolves with relevance 1.0 to "Yosemite St, San Marcos,
# CA 92078" — a real place 500 mi off the expected centroid).
#
# Bounds are the empirical city-cluster extent per zone plus 0.5 deg in
# every direction. The buffer is generous enough that no real Mapbox
# result for a Title 24 city should ever fall outside its zone, but
# tight enough to flag a 5-deg-class confident-wrong-answer at build
# time. (lon_min, lat_min, lon_max, lat_max).
ZONE_BBOX: Final[dict[int, tuple[float, float, float, float]]] = {
    1: (-125.0, 38.5, -122.5, 42.5),    # Northern Coast
    2: (-124.2, 37.5, -121.5, 40.2),    # Hilly Coastal Range
    3: (-123.2, 36.8, -121.4, 38.9),    # Bay Area
    4: (-123.0, 35.0, -120.5, 38.2),    # Central Coast Range
    5: (-121.4, 34.0, -119.8, 36.0),    # Central Coast
    6: (-120.5, 33.2, -117.7, 35.0),    # South Coast
    7: (-118.0, 32.0, -116.4, 34.0),    # Southernmost Coast
    8: (-118.9, 33.0, -117.0, 34.5),    # South Coast Inland
    9: (-119.0, 33.4, -117.1, 34.8),    # LA Inland Valley
    10: (-118.2, 32.2, -116.4, 34.7),   # SoCal Interior Valleys
    11: (-123.0, 38.3, -120.3, 40.9),   # North Sacramento Valley
    12: (-122.8, 36.7, -119.9, 38.7),   # Sacramento / SJ Valley
    13: (-120.5, 34.8, -118.3, 37.5),   # South SJ Valley
    14: (-119.0, 33.5, -115.4, 36.5),   # High Desert
    15: (-116.5, 32.2, -113.9, 35.5),   # Low Desert
    16: (-123.2, 35.5, -117.5, 42.5),   # Mountain (Bishop to Mt Shasta to Hetch Hetchy)
}

# Canonical Title 24 city table from proposal 0003 v2 lines 40-57.
# Tuple shape: (zone_id, tier, city_name, mapbox_query_override_or_None).
# The override is used when the raw city name is ambiguous (LAX is an
# airport code, not a city; LA Civic Center is a specific location;
# Long Beach appears in two zones).
CITY_TABLE: Final[list[tuple[int, str, str, str | None]]] = [
    # CZ 1 — Northern Coast
    (1, "reference", "Eureka", "Eureka, CA"),
    (1, "secondary", "Scotia", "Scotia, CA"),
    (1, "secondary", "Klamath", "Klamath, CA"),
    (1, "secondary", "Fort Bragg", "Fort Bragg, CA"),
    # CZ 2 — Hilly Coastal Range
    (2, "reference", "Napa", "Napa, CA"),
    (2, "secondary", "Ukiah", "Ukiah, CA"),
    (2, "secondary", "Willits", "Willits, CA"),
    (2, "secondary", "San Rafael", "San Rafael, CA"),
    # CZ 3 — Bay Area (two reference cities per CEC)
    (3, "reference", "Oakland", "Oakland, CA"),
    (3, "reference", "San Francisco", "San Francisco, CA"),
    (3, "secondary", "Half Moon Bay", "Half Moon Bay, CA"),
    (3, "secondary", "Redwood City", "Redwood City, CA"),
    # CZ 4 — Central Coast Range
    (4, "reference", "San Jose", "San Jose, CA"),
    (4, "secondary", "Gilroy", "Gilroy, CA"),
    (4, "secondary", "Sunnyvale", "Sunnyvale, CA"),
    (4, "secondary", "Paso Robles", "Paso Robles, CA"),
    # CZ 5 — Central Coast
    (5, "reference", "Santa Maria", "Santa Maria, CA"),
    (5, "secondary", "San Luis Obispo", "San Luis Obispo, CA"),
    (5, "secondary", "Lompoc", "Lompoc, CA"),
    (5, "secondary", "Pismo Beach", "Pismo Beach, CA"),
    # CZ 6 — South Coast (LAX is the canonical CEC reference for this zone)
    (6, "reference", "LAX", "Los Angeles International Airport, Los Angeles, CA"),
    (6, "secondary", "Santa Barbara", "Santa Barbara, CA"),
    (6, "secondary", "Long Beach", "Long Beach, CA"),
    (6, "secondary", "Torrance", "Torrance, CA"),
    # CZ 7 — Southernmost Coast
    (7, "reference", "San Diego", "San Diego, CA"),
    (7, "secondary", "Oceanside", "Oceanside, CA"),
    (7, "secondary", "Chula Vista", "Chula Vista, CA"),
    (7, "secondary", "La Mesa", "La Mesa, CA"),
    # CZ 8 — South Coast Inland (Long Beach is CZ 8 reference too per CEC)
    (8, "reference", "Long Beach", "Long Beach, CA"),
    (8, "secondary", "Anaheim", "Anaheim, CA"),
    (8, "secondary", "Tustin", "Tustin, CA"),
    (8, "secondary", "El Toro", "El Toro, Irvine, CA"),  # former MCAS area
    # CZ 9 — LA Inland Valley
    (9, "reference", "LA Civic Center", "Los Angeles Civic Center, Los Angeles, CA"),
    (9, "secondary", "Pasadena", "Pasadena, CA"),
    (9, "secondary", "Burbank", "Burbank, CA"),
    (9, "secondary", "Pomona", "Pomona, CA"),
    # CZ 10 — SoCal Interior Valleys
    (10, "reference", "Riverside", "Riverside, CA"),
    (10, "secondary", "Redlands", "Redlands, CA"),
    (10, "secondary", "El Cajon", "El Cajon, CA"),
    (10, "secondary", "San Bernardino", "San Bernardino, CA"),
    # CZ 11 — North Sacramento Valley
    (11, "reference", "Red Bluff", "Red Bluff, CA"),
    (11, "secondary", "Auburn", "Auburn, CA"),
    (11, "secondary", "Grass Valley", "Grass Valley, CA"),
    (11, "secondary", "Marysville", "Marysville, CA"),
    # CZ 12 — Sacramento/SJ Valley
    (12, "reference", "Stockton", "Stockton, CA"),
    (12, "secondary", "Merced", "Merced, CA"),
    (12, "secondary", "Concord", "Concord, CA"),
    (12, "secondary", "Lafayette", "Lafayette, CA"),
    # CZ 13 — South Sacramento Valley
    (13, "reference", "Fresno", "Fresno, CA"),
    (13, "secondary", "Bakersfield", "Bakersfield, CA"),
    (13, "secondary", "Visalia", "Visalia, CA"),
    (13, "secondary", "Porterville", "Porterville, CA"),
    # CZ 14 — High Desert
    (14, "reference", "Barstow", "Barstow, CA"),
    (14, "secondary", "Trona", "Trona, CA"),
    (14, "secondary", "Palmdale", "Palmdale, CA"),
    (14, "secondary", "Twentynine Palms", "Twentynine Palms, CA"),
    # CZ 15 — Low Desert
    (15, "reference", "Brawley", "Brawley, CA"),
    (15, "secondary", "Blythe", "Blythe, CA"),
    (15, "secondary", "El Centro", "El Centro, CA"),
    (15, "secondary", "Needles", "Needles, CA"),
    # CZ 16 — Mountain
    (16, "reference", "Bishop", "Bishop, CA"),
    (16, "secondary", "Sierra City", "Sierra City, CA"),
    (16, "secondary", "Mount Shasta", "Mount Shasta, CA"),
    (16, "secondary", "Hetch Hetchy", "Hetch Hetchy Reservoir, Yosemite, CA"),
]

# Sanity-check thresholds
MIN_RELEVANCE_HARD: Final[float] = 0.5  # abort the build below this
MIN_RELEVANCE_SOFT: Final[float] = 0.8  # warn below this


def _mapbox_geocode(
    query: str, token: str, *, timeout: float = 15.0
) -> dict:
    """Forward-geocode ``query`` via Mapbox, bounded to California."""
    bbox = ",".join(f"{c}" for c in CA_BBOX)
    params = {
        "access_token": token,
        "country": "us",
        "bbox": bbox,
        "limit": "1",
        "types": "place,locality,neighborhood,address,poi",
    }
    url = MAPBOX_FORWARD_URL_TEMPLATE.format(
        query=urllib.parse.quote(query, safe="")
    ) + "?" + urllib.parse.urlencode(params)
    log.debug("GET %s", url.replace(token, "<redacted>"))
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _check_zone_bbox(
    zone_id: int, city_name: str, lat: float, lon: float, source: str
) -> None:
    """Raise if the resolved (lat, lon) sits outside the per-zone bounding box.

    Catches the Hetch-Hetchy-class failure mode: Mapbox returns a
    confident wrong answer that no relevance threshold would catch,
    because the wrong place_name is real. Per-zone bounding boxes are
    generous (climate-zone scale) but tight enough to reject
    cross-state or cross-region confusion.
    """
    bbox = ZONE_BBOX.get(zone_id)
    if bbox is None:
        return
    lon_min, lat_min, lon_max, lat_max = bbox
    if not (lon_min <= lon <= lon_max and lat_min <= lat <= lat_max):
        raise RuntimeError(
            f"CZ {zone_id} {city_name!r} resolved to ({lat:.4f}, {lon:.4f}) "
            f"which is outside the CZ {zone_id} bounding box {bbox} "
            f"(source: {source}). Add a COORD_OVERRIDES entry with the "
            f"correct centroid from a citable source (USGS GNIS, etc.) "
            f"to bypass Mapbox for this city."
        )


def _geocode_city(
    zone_id: int, tier: str, city_name: str, query: str, token: str
) -> dict:
    """Geocode one city, validate, return a YAML-ready dict.

    If (zone_id, city_name) is in COORD_OVERRIDES, the override is used
    in place of a Mapbox lookup and recorded with the override's source
    citation in place of mapbox_place_name.
    """
    override = COORD_OVERRIDES.get((zone_id, city_name))
    if override is not None:
        lat, lon, source = override
        log.info(
            "using COORD_OVERRIDE for [CZ %d %s] %s: (%.4f, %.4f) source=%s",
            zone_id,
            tier,
            city_name,
            lat,
            lon,
            source,
        )
        _check_zone_bbox(zone_id, city_name, lat, lon, source=f"override: {source}")
        return {
            "zone_id": zone_id,
            "city_name": city_name,
            "tier": tier,
            "latitude": round(float(lat), 5),
            "longitude": round(float(lon), 5),
            "mapbox_place_name": f"[override] {source}",
            "mapbox_relevance": 1.0,
        }

    log.info("geocoding [CZ %d %s] %s via query %r", zone_id, tier, city_name, query)
    response = _mapbox_geocode(query, token)
    features = response.get("features", [])
    if not features:
        raise RuntimeError(
            f"Mapbox returned zero features for CZ {zone_id} {city_name!r} "
            f"(query {query!r}); cannot proceed without coordinates"
        )
    feature = features[0]
    place_name = feature.get("place_name", "<no place_name>")
    relevance = float(feature.get("relevance", 0.0))
    lon, lat = feature["center"]

    if not (CA_BBOX[0] <= lon <= CA_BBOX[2] and CA_BBOX[1] <= lat <= CA_BBOX[3]):
        raise RuntimeError(
            f"CZ {zone_id} {city_name!r} resolved to "
            f"({lat:.4f}, {lon:.4f}) which is outside the California "
            f"bounding box {CA_BBOX}; Mapbox query was {query!r}, "
            f"returned place_name was {place_name!r}"
        )
    if relevance < MIN_RELEVANCE_HARD:
        raise RuntimeError(
            f"CZ {zone_id} {city_name!r}: Mapbox relevance {relevance} "
            f"< hard floor {MIN_RELEVANCE_HARD}; refusing to commit "
            f"a low-confidence centroid. Query was {query!r}, returned "
            f"place_name was {place_name!r}"
        )
    _check_zone_bbox(
        zone_id, city_name, lat, lon, source=f"Mapbox place_name={place_name!r}"
    )
    if relevance < MIN_RELEVANCE_SOFT:
        log.warning(
            "  CZ %d %s: low relevance %.2f (place_name=%r) — review before commit",
            zone_id,
            city_name,
            relevance,
            place_name,
        )

    return {
        "zone_id": zone_id,
        "city_name": city_name,
        "tier": tier,
        "latitude": round(float(lat), 5),
        "longitude": round(float(lon), 5),
        "mapbox_place_name": place_name,
        "mapbox_relevance": round(relevance, 3),
    }


def build_yaml(rows: list[dict]) -> str:
    """Compose the YAML document from the geocoded rows."""
    today = dt.date.today().isoformat()
    header = (
        "# Title 24 64-city manifest (CEC Building Climate Zones guide)\n"
        "#\n"
        "# Bundled fixture for the cal_resilience.weather_library package.\n"
        "# Each row carries a Title 24 climate zone reference or secondary\n"
        "# city per proposal 0003 v2 lines 40-57\n"
        "# (docs/proposals/0003-future-weather-library-and-site-screening.md)\n"
        "# with city centroid coordinates from Mapbox forward geocoding.\n"
        "#\n"
        "# Source: Mapbox Geocoding API v5\n"
        "#   Endpoint: https://api.mapbox.com/geocoding/v5/mapbox.places/\n"
        "#   Bounded to California bbox (-124.5, 32.5, -114.0, 42.0)\n"
        "#   Country filter: us\n"
        "#   Types: place, locality, neighborhood, address, poi\n"
        "#   Limit: 1 (highest-relevance result)\n"
        "#   Retrieved: " + today + "\n"
        "#   Rows: " + str(len(rows)) + " (16 zones x 4 cities, but CZ 3 has 4 = 2 ref + 2 sec)\n"
        "#\n"
        "# Schema per row:\n"
        "#   zone_id             Title 24 climate zone (1..16)\n"
        "#   city_name           Canonical name as it appears in proposal 0003 v2\n"
        "#   tier                'reference' or 'secondary' per the CEC guide\n"
        "#   latitude, longitude City centroid from Mapbox forward geocoding (5dp)\n"
        "#   mapbox_place_name   Full place_name string Mapbox returned (audit)\n"
        "#   mapbox_relevance    Mapbox confidence score (0..1); >= 0.8 acceptable\n"
        "#\n"
        "# Rebuild: scripts/build_t24_city_coords.py re-runs the geocoding\n"
        "# and overwrites this file. Hard-fails if any city resolves with\n"
        "# relevance < 0.5 or outside the California bounding box.\n"
        "\n"
        "cities:\n"
    )
    body = ""
    for r in rows:
        body += (
            f"  - zone_id: {r['zone_id']}\n"
            f"    city_name: {json.dumps(r['city_name'])}\n"
            f"    tier: {r['tier']}\n"
            f"    latitude: {r['latitude']}\n"
            f"    longitude: {r['longitude']}\n"
            f"    mapbox_place_name: {json.dumps(r['mapbox_place_name'])}\n"
            f"    mapbox_relevance: {r['mapbox_relevance']}\n"
        )
    return header + body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Geocode + validate but do not write the YAML",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    token = os.environ.get("MAPBOX_ACCESS_TOKEN") or os.environ.get("MAPBOX_TOKEN")
    if not token:
        log.error(
            "MAPBOX_ACCESS_TOKEN (or MAPBOX_TOKEN) env var not set; cannot geocode"
        )
        return 2

    rows: list[dict] = []
    for zone_id, tier, city_name, query in CITY_TABLE:
        rows.append(_geocode_city(zone_id, tier, city_name, query, token))

    log.info("geocoded %d cities; building YAML", len(rows))
    yaml_text = build_yaml(rows)

    if args.dry_run:
        sys.stdout.write(yaml_text)
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(yaml_text)
    log.info("wrote %d cities to %s", len(rows), args.output)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
