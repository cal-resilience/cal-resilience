"""Tests for the bundled California TMY3 station catalog.

Covers the loader (YAML parse + Pydantic validation), the haversine
helper, and the nearest-station snap logic. Also pins the five
in-registry WBAN codes against the catalog: if either the bundled
catalog or the climate_zones registry drifts, this test surfaces it
at CI time.
"""

from __future__ import annotations

import math

import pytest

from cal_resilience.weather_library import (
    TMY3Station,
    haversine_km,
    iter_all_cities,
    load_ca_tmy3_stations,
    nearest_tmy3_station,
)

# ---------------------------------------------------------------------------
# Catalog load + shape
# ---------------------------------------------------------------------------


def test_catalog_loads_with_expected_row_count() -> None:
    """The bundled NREL TMY3 archive has 73 California stations."""
    stations = load_ca_tmy3_stations()
    assert len(stations) == 73


def test_catalog_returns_tuple_for_immutability() -> None:
    stations = load_ca_tmy3_stations()
    assert isinstance(stations, tuple)


def test_every_station_is_validated_tmy3station() -> None:
    for s in load_ca_tmy3_stations():
        assert isinstance(s, TMY3Station)


def test_every_station_inside_california_bounds() -> None:
    """All California stations: 32.0 <= lat <= 42.5, -125.0 <= lon <= -113.0."""
    for s in load_ca_tmy3_stations():
        assert 32.0 <= s.latitude <= 42.5
        assert -125.0 <= s.longitude <= -113.0


def test_classes_are_only_i_ii_iii() -> None:
    classes = {s.class_ for s in load_ca_tmy3_stations()}
    assert classes <= {"I", "II", "III"}


def test_usaf_codes_are_six_digit_strings() -> None:
    for s in load_ca_tmy3_stations():
        assert len(s.usaf) == 6
        assert s.usaf.isdigit()


def test_usaf_codes_are_unique() -> None:
    codes = [s.usaf for s in load_ca_tmy3_stations()]
    assert len(set(codes)) == len(codes)


# ---------------------------------------------------------------------------
# Haversine helper
# ---------------------------------------------------------------------------


def test_haversine_self_distance_is_zero() -> None:
    assert haversine_km(37.7, -122.4, 37.7, -122.4) == pytest.approx(0.0, abs=1e-9)


def test_haversine_known_distance_sf_to_la() -> None:
    """SFO (37.617, -122.4) to LAX (33.933, -118.4) ~ 543 km (great-circle)."""
    d = haversine_km(37.617, -122.4, 33.933, -118.4)
    assert d == pytest.approx(543.0, rel=0.02)


def test_haversine_is_symmetric() -> None:
    a = haversine_km(37.7, -122.4, 34.0, -118.2)
    b = haversine_km(34.0, -118.2, 37.7, -122.4)
    assert math.isclose(a, b)


# ---------------------------------------------------------------------------
# Nearest-station snap
# ---------------------------------------------------------------------------


def test_nearest_station_at_oakland_is_oak() -> None:
    """Oakland Intl is right at (37.717, -122.217) per the catalog."""
    s = nearest_tmy3_station(37.7214, -122.2208)
    assert s is not None
    assert s.usaf == "724930"


def test_nearest_station_at_lax_is_lax_when_class_i_filtered() -> None:
    """Class-I filter still resolves LAX area to LAX itself (Class I)."""
    s = nearest_tmy3_station(33.9425, -118.4081, prefer_class=("I",))
    assert s is not None
    assert s.usaf == "722950"


def test_nearest_station_respects_max_km_cutoff() -> None:
    """A point in the middle of the Pacific has no station within 100 km."""
    s = nearest_tmy3_station(36.0, -127.0, max_km=100.0)
    assert s is None


def test_nearest_station_returns_none_when_no_class_matches() -> None:
    s = nearest_tmy3_station(37.0, -122.0, prefer_class=())
    assert s is None


# ---------------------------------------------------------------------------
# Cross-verification: the 5 currently-registered WBAN codes match the catalog
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "zone_id, slot, expected_usaf",
    [
        # CZ index, list slot, expected USAF — post-step-4 16 CEC references
        # + Burbank secondary in CZ 9.
        (1, 0, "725945"),  # Eureka -> Arcata
        (2, 0, "724955"),  # Napa
        (3, 0, "724930"),  # Oakland
        (3, 1, "724940"),  # San Francisco (CZ 3 has two references)
        (4, 0, "724945"),  # San Jose
        (5, 0, "723940"),  # Santa Maria
        (6, 0, "722950"),  # LAX
        (7, 0, "722900"),  # San Diego
        (8, 0, "722970"),  # Long Beach
        (9, 0, "722956"),  # LA Civic Center -> Jack Northrop / Hawthorne
        (9, 1, "722880"),  # Burbank (secondary, pre-staged for step 5)
        (10, 0, "722869"),  # Riverside
        (11, 0, "725910"),  # Red Bluff
        (12, 0, "724920"),  # Stockton
        (12, 1, "724830"),  # Sacramento (extension — state-facility coverage outside CEC scope)
        (13, 0, "723890"),  # Fresno
        (14, 0, "723815"),  # Barstow -> Daggett
        (15, 0, "747185"),  # Brawley -> Imperial
        (16, 0, "724800"),  # Bishop
    ],
)
def test_registered_tmy3_codes_resolve_in_catalog(
    zone_id: int, slot: int, expected_usaf: str
) -> None:
    """Each registered city's tmy3_station_code must (a) match the WBAN
    pinned here and (b) exist in the bundled California TMY3 catalog.
    """
    catalog_codes = {s.usaf for s in load_ca_tmy3_stations()}
    assert expected_usaf in catalog_codes

    from cal_resilience.weather_library import T24_ZONES_V0_1

    city = T24_ZONES_V0_1[zone_id][slot]
    assert city.tmy3_station_code == expected_usaf, (
        f"CZ {zone_id} slot {slot} ({city.city_name}) has "
        f"tmy3_station_code={city.tmy3_station_code} but expected {expected_usaf}"
    )

    # Belt-and-suspenders: every registered city's tmy3_station_code must
    # also resolve. Catches drift if a new city is added without updating
    # this parameter list.
    for c in iter_all_cities():
        if c.tmy3_station_code is None:
            continue
        assert c.tmy3_station_code in catalog_codes, (
            f"{c.zone_label} {c.city_name} declares tmy3_station_code="
            f"{c.tmy3_station_code} but no such station exists in the "
            f"bundled California TMY3 catalog"
        )


def test_registered_cities_snap_to_their_recorded_tmy3_station() -> None:
    """For each registered city, the nearest TMY3 station (no class filter)
    must match the hardcoded tmy3_station_code in the registry. Catches
    drift between the registry's recorded WBAN and what the catalog says
    is actually nearest to the city's lat/lon.

    A Class-only filter is NOT applied here because the registered codes
    were chosen for being the canonical Title-24 reference stations,
    which span Class I/II/III.
    """
    for city in iter_all_cities():
        if city.tmy3_station_code is None:
            continue
        nearest = nearest_tmy3_station(city.latitude, city.longitude)
        assert nearest is not None
        assert nearest.usaf == city.tmy3_station_code, (
            f"{city.zone_label} {city.city_name} at "
            f"({city.latitude}, {city.longitude}) snaps to "
            f"USAF={nearest.usaf} ({nearest.name}) but registry records "
            f"tmy3_station_code={city.tmy3_station_code}"
        )
