"""Tests for the bundled Title 24 64-city manifest.

Covers the loader (YAML parse + Pydantic validation), the per-zone
shape (4 cities per zone, except CZ 3 which has 2 reference + 2
secondary), the CA bounding box for every coordinate, and pins one
specific regression: Hetch Hetchy must be in Tuolumne County / Yosemite,
not the San Diego County 'Yosemite St' street that Mapbox confidently
returned for the naive query (build-time COORD_OVERRIDES catches this).
"""

from __future__ import annotations

from collections import Counter

import pytest

from cal_resilience.weather_library import (
    T24City,
    cities_by_zone,
    load_ca_t24_cities,
    reference_cities_by_zone,
)

# ---------------------------------------------------------------------------
# Manifest shape
# ---------------------------------------------------------------------------


def test_manifest_loads_with_64_cities() -> None:
    """Proposal 0003 v2 lists exactly 64 cities (16 zones x 4)."""
    cities = load_ca_t24_cities()
    assert len(cities) == 64


def test_manifest_returns_tuple_for_immutability() -> None:
    assert isinstance(load_ca_t24_cities(), tuple)


def test_every_entry_is_validated_t24city() -> None:
    for c in load_ca_t24_cities():
        assert isinstance(c, T24City)


def test_all_sixteen_zones_present_with_four_cities_each() -> None:
    counts = Counter(c.zone_id for c in load_ca_t24_cities())
    assert set(counts.keys()) == set(range(1, 17))
    for zone_id, n in counts.items():
        assert n == 4, f"CZ {zone_id} has {n} cities, expected 4"


def test_cz3_has_two_reference_cities_per_cec_guide() -> None:
    """CZ 3 (Bay Area) lists Oakland AND San Francisco as references."""
    zone_3 = cities_by_zone(3)
    refs = [c for c in zone_3 if c.tier == "reference"]
    secs = [c for c in zone_3 if c.tier == "secondary"]
    assert len(refs) == 2
    assert {r.city_name for r in refs} == {"Oakland", "San Francisco"}
    assert len(secs) == 2
    assert {s.city_name for s in secs} == {"Half Moon Bay", "Redwood City"}


@pytest.mark.parametrize("zone_id", [z for z in range(1, 17) if z != 3])
def test_other_zones_have_one_reference_three_secondaries(zone_id: int) -> None:
    """All zones except CZ 3 have 1 reference + 3 secondary."""
    refs = reference_cities_by_zone(zone_id)
    secs = [c for c in cities_by_zone(zone_id) if c.tier == "secondary"]
    assert len(refs) == 1, f"CZ {zone_id}: expected 1 reference city, got {len(refs)}"
    assert len(secs) == 3, f"CZ {zone_id}: expected 3 secondary cities, got {len(secs)}"


# ---------------------------------------------------------------------------
# Coordinate sanity
# ---------------------------------------------------------------------------


def test_every_city_inside_california_bbox() -> None:
    for c in load_ca_t24_cities():
        assert 32.0 <= c.latitude <= 42.5, f"{c.city_name} lat {c.latitude} out of CA"
        assert -125.0 <= c.longitude <= -113.0, f"{c.city_name} lon {c.longitude} out of CA"


def test_every_city_has_acceptable_mapbox_relevance() -> None:
    """Build script aborts below 0.5; assert all rows are at least 0.7."""
    for c in load_ca_t24_cities():
        assert c.mapbox_relevance >= 0.7, (
            f"{c.city_name} has relevance {c.mapbox_relevance} — "
            f"build script should have flagged this"
        )


# ---------------------------------------------------------------------------
# Specific regressions
# ---------------------------------------------------------------------------


def test_hetch_hetchy_resolves_to_yosemite_not_san_marcos() -> None:
    """Regression for the Mapbox-confidently-wrong build failure where
    'Hetch Hetchy Reservoir, Yosemite, CA' resolved with relevance 1.0
    to 'Yosemite St, San Marcos, CA 92078' (San Diego County, 500 mi
    south of the actual Hetch Hetchy Reservoir in Tuolumne County /
    Yosemite NP). Fixed via build-time COORD_OVERRIDES entry.
    """
    cities = load_ca_t24_cities()
    hh = next((c for c in cities if c.city_name == "Hetch Hetchy"), None)
    assert hh is not None, "Hetch Hetchy missing from manifest"
    assert hh.zone_id == 16
    assert hh.tier == "secondary"
    # Hetch Hetchy Reservoir centroid per USGS GNIS feature ID 252608
    assert (
        37.5 < hh.latitude < 38.5
    ), f"Hetch Hetchy lat={hh.latitude}; expected ~37.95 (Tuolumne County)"
    assert -120.5 < hh.longitude < -119.5, f"Hetch Hetchy lon={hh.longitude}; expected ~-119.79"
    # Override marker (instead of a Mapbox place_name) so the regression
    # cause stays auditable from the manifest itself.
    assert hh.mapbox_place_name.startswith("[override]"), (
        f"Hetch Hetchy mapbox_place_name={hh.mapbox_place_name!r} — expected "
        f"override marker so the Mapbox-bypass is auditable"
    )


@pytest.mark.parametrize(
    "city_name, expected_zone",
    [
        ("Eureka", 1),
        ("Napa", 2),
        ("Oakland", 3),
        ("San Francisco", 3),
        ("San Jose", 4),
        ("Santa Maria", 5),
        ("LAX", 6),
        ("San Diego", 7),
        ("LA Civic Center", 9),
        ("Riverside", 10),
        ("Red Bluff", 11),
        ("Stockton", 12),
        ("Fresno", 13),
        ("Barstow", 14),
        ("Brawley", 15),
        ("Bishop", 16),
    ],
)
def test_each_reference_city_present_at_expected_zone(city_name: str, expected_zone: int) -> None:
    cities = {(c.zone_id, c.city_name) for c in load_ca_t24_cities()}
    assert (expected_zone, city_name) in cities
