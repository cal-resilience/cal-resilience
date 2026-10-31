"""Unit tests for ``cal_resilience.weather_library.climate_zones``.

Locks in the v0.1 five-zone Title 24 registry: zone identity,
representative-station coordinates within California, and the
``file_slug`` formatter that drives EPW filenames. The five zones
are static reference data; these tests guard against silent
edits.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cal_resilience.weather_library.climate_zones import (
    T24_ZONES_V0_1,
    T24ClimateZone,
    get_zone,
)

# ---------------------------------------------------------------------------
# Registry shape
# ---------------------------------------------------------------------------


def test_registry_covers_all_sixteen_t24_zones() -> None:
    """Post-step-4 the registry holds all 16 Title 24 climate zones."""
    assert set(T24_ZONES_V0_1) == set(range(1, 17))


def test_registry_entry_total_is_sixty_five() -> None:
    """Post-step-5: full CEC 64-city scope + 1 Sacramento extension.

    17 references (16 CEC + CZ 3's extra SF) +
    47 secondaries (CEC scope, including Burbank in CZ 9) +
    1 extension (Sacramento in CZ 12) = 65 entries.
    """
    total = sum(len(v) for v in T24_ZONES_V0_1.values())
    assert total == 65
    refs = [c for v in T24_ZONES_V0_1.values() for c in v if c.tier == "reference"]
    assert len(refs) == 17
    secs = [c for v in T24_ZONES_V0_1.values() for c in v if c.tier == "secondary"]
    assert len(secs) == 47
    exts = [c for v in T24_ZONES_V0_1.values() for c in v if c.tier == "extension"]
    assert len(exts) == 1


def test_sacramento_is_cz12_extension() -> None:
    """Sacramento is not in the CEC canonical 64-city scope but is
    registered as a CZ 12 extension because it hosts a large share of
    California state-government facilities. Snaps to USAF 724830
    (Sacramento Executive, Class I) — the same station the v0.1
    prototype used.
    """
    cz12 = T24_ZONES_V0_1[12]
    sac = next((c for c in cz12 if c.city_name == "Sacramento"), None)
    assert sac is not None, "Sacramento should be registered as a CZ 12 extension"
    assert sac.tier == "extension"
    assert sac.tmy3_station_code == "724830"
    assert sac.station_iata == "SAC"


def test_cz3_has_two_reference_cities() -> None:
    """Per CEC Building Climate Zones guide, CZ 3 references are both
    Oakland and San Francisco."""
    cz3 = T24_ZONES_V0_1[3]
    refs = [c for c in cz3 if c.tier == "reference"]
    assert len(refs) == 2
    assert {r.city_name for r in refs} == {"Oakland", "San Francisco"}


def test_cz9_has_burbank_as_pre_staged_secondary() -> None:
    """Burbank was a v0.1 prototype 'reference' that the CEC guide
    classes as secondary. Step 4 demoted it to secondary so step 5's
    secondary expansion lands cleanly.
    """
    cz9 = T24_ZONES_V0_1[9]
    burbank = next((c for c in cz9 if c.city_name == "Burbank"), None)
    assert burbank is not None
    assert burbank.tier == "secondary"


@pytest.mark.parametrize(
    ("zone_id", "city"),
    [
        (1, "Eureka"),
        (2, "Napa"),
        (3, "Oakland"),  # CZ 3 first ref; San Francisco covered by a separate test
        (4, "San Jose"),
        (5, "Santa Maria"),
        (6, "LAX"),
        (7, "San Diego"),
        (8, "Long Beach"),
        (9, "LA Civic Center"),
        (10, "Riverside"),
        (11, "Red Bluff"),
        (12, "Stockton"),
        (13, "Fresno"),
        (14, "Barstow"),
        (15, "Brawley"),
        (16, "Bishop"),
    ],
)
def test_registry_reference_city_per_zone(zone_id: int, city: str) -> None:
    """The 16 CEC reference cities are stable at known zone-id slots
    (with Oakland representing CZ 3's slot-0; San Francisco is the
    second CZ 3 reference covered separately)."""
    z = T24_ZONES_V0_1[zone_id][0]
    assert z.city_name == city
    assert z.zone_id == zone_id
    assert z.state == "CA"
    assert z.zone_label == f"CZ {zone_id}"
    assert z.tier == "reference"


def test_iata_codes_are_three_uppercase_letters_when_present() -> None:
    """IATA codes are optional (some TMY3 sites are AWOS / military with
    no IATA), but every populated value must be a 3-letter uppercase
    code."""
    for z in [c for cities in T24_ZONES_V0_1.values() for c in cities]:
        if z.station_iata is None:
            continue
        assert len(z.station_iata) == 3
        assert z.station_iata.isupper()


def test_all_zones_inside_california_bounds() -> None:
    """Latitude must be in California's 32-42.5 N band, longitude in -125--113 W."""
    for z in [c for cities in T24_ZONES_V0_1.values() for c in cities]:
        assert 32.0 <= z.latitude <= 42.5
        assert -125.0 <= z.longitude <= -113.0


def test_shared_tmy3_stations_serve_multiple_cities() -> None:
    """After step 5 multiple cities snap to the same TMY3 station (e.g.
    Eureka + Scotia both anchor on Arcata; Ukiah + Willits + Fort Bragg
    all anchor on Ukiah Muni). That is the natural consequence of
    nearest-station snapping and is expected; pin a few known cases so
    a regression that re-disambiguates them surfaces here.
    """
    all_cities = [c for cities in T24_ZONES_V0_1.values() for c in cities]
    by_station: dict[str, list[str]] = {}
    for c in all_cities:
        if c.tmy3_station_code:
            by_station.setdefault(c.tmy3_station_code, []).append(c.city_name)
    # Arcata (725945) serves Eureka + Scotia
    assert {"Eureka", "Scotia"} <= set(by_station["725945"])
    # Ukiah Muni (725905) serves Ukiah, Willits, Fort Bragg
    assert {"Ukiah", "Willits", "Fort Bragg"} <= set(by_station["725905"])
    # Concord (724936) serves Concord + Lafayette (both in CZ 12)
    assert {"Concord", "Lafayette"} <= set(by_station["724936"])


def test_highest_elevation_entries_are_in_mountain_zones() -> None:
    """Mountain zones (CZ 11, 16) carry the highest-elevation registry
    entries via shared snaps to Blue Canyon (1609 m) and Bishop (1250 m).
    Specifically the top-3 entries by elevation should all sit in CZ 11
    or CZ 16."""
    by_elev = sorted(
        [c for cities in T24_ZONES_V0_1.values() for c in cities],
        key=lambda z: z.elevation_m,
        reverse=True,
    )
    top3 = by_elev[:3]
    assert all(
        c.zone_id in (11, 16) for c in top3
    ), f"top-3 entries by elevation: {[(c.zone_id, c.city_name, c.elevation_m) for c in top3]}"
    assert top3[0].elevation_m >= 1500


# ---------------------------------------------------------------------------
# T24ClimateZone.file_slug
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("zone_id", "expected"),
    [
        (1, "cz01_eureka"),
        (3, "cz03_oakland"),
        (9, "cz09_la_civic_center"),
        (12, "cz12_stockton"),
        (13, "cz13_fresno"),
        (16, "cz16_bishop"),
    ],
)
def test_file_slug_formatting(zone_id: int, expected: str) -> None:
    z = T24_ZONES_V0_1[zone_id][0]
    assert z.file_slug == expected


def test_file_slug_normalises_hyphenated_city_names() -> None:
    z = T24ClimateZone(
        zone_id=1,
        zone_label="CZ 1",
        city_name="Crescent-City",
        station_name="Test",
        station_iata="CRS",
        latitude=41.78,
        longitude=-124.24,
        elevation_m=18.0,
    )
    assert z.file_slug == "cz01_crescent_city"


# ---------------------------------------------------------------------------
# T24ClimateZone validation
# ---------------------------------------------------------------------------


def test_t24_climate_zone_is_frozen() -> None:
    z = T24_ZONES_V0_1[3][0]
    with pytest.raises(ValidationError):  # frozen=True surfaces as ValidationError in pydantic v2
        z.city_name = "Sausalito"  # type: ignore[misc]


@pytest.mark.parametrize("bad_zone_id", [0, 17, -1, 100])
def test_t24_climate_zone_zone_id_out_of_range(bad_zone_id: int) -> None:
    with pytest.raises(ValidationError):
        T24ClimateZone(
            zone_id=bad_zone_id,
            zone_label="CZ X",
            city_name="x",
            station_name="x",
            station_iata="XYZ",
            latitude=37.0,
            longitude=-122.0,
            elevation_m=0.0,
        )


@pytest.mark.parametrize(
    ("lat", "lon"),
    [(31.5, -120.0), (43.0, -120.0), (37.0, -126.0), (37.0, -112.0)],
)
def test_t24_climate_zone_outside_california_bounds_rejected(lat: float, lon: float) -> None:
    with pytest.raises(ValidationError):
        T24ClimateZone(
            zone_id=1,
            zone_label="CZ 1",
            city_name="x",
            station_name="x",
            station_iata="XYZ",
            latitude=lat,
            longitude=lon,
            elevation_m=0.0,
        )


# ---------------------------------------------------------------------------
# get_zone
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("zone_id", list(range(1, 17)))
def test_get_zone_returns_registered_zones(zone_id: int) -> None:
    """All 16 Title 24 zones are registered post-step-4."""
    assert get_zone(zone_id) is T24_ZONES_V0_1[zone_id][0]


@pytest.mark.parametrize("missing_zone", [0, 17, 99])
def test_get_zone_raises_on_out_of_range_zone_id(missing_zone: int) -> None:
    """Zone ids outside 1..16 are not Title 24 zones."""
    with pytest.raises(KeyError, match=f"CZ{missing_zone}"):
        get_zone(missing_zone)


# ---------------------------------------------------------------------------
# WRF sampling-coordinate decoupling (issue #48)
# ---------------------------------------------------------------------------
def _find(city_name: str) -> T24ClimateZone:
    for cities in T24_ZONES_V0_1.values():
        for c in cities:
            if c.city_name == city_name:
                return c
    raise AssertionError(f"{city_name} not in catalog")


def test_wrf_sample_falls_back_to_station_when_unset() -> None:
    """A site with no sample_* override samples WRF at its station coords —
    unchanged v0.1 behavior for reference airports / valley sites."""
    eureka = _find("Eureka")
    assert eureka.sample_latitude is None
    assert eureka.wrf_sample_latitude == eureka.latitude
    assert eureka.wrf_sample_longitude == eureka.longitude
    assert eureka.wrf_sample_elevation_m == eureka.elevation_m


def test_wrf_sample_resolves_to_town_when_set() -> None:
    """A flagged site samples WRF at the true town, decoupled from the
    snapped TMY3 station in latitude/longitude."""
    gv = _find("Grass Valley")
    # station (bias anchor) stays Blue Canyon at 1609 m ...
    assert (gv.latitude, gv.longitude, gv.elevation_m) == (39.3, -120.717, 1609.0)
    # ... but WRF is sampled at the town, ~870 m lower.
    assert gv.wrf_sample_latitude == pytest.approx(39.2191)
    assert gv.wrf_sample_longitude == pytest.approx(-121.0621)
    assert gv.wrf_sample_elevation_m == pytest.approx(738.1)
    assert gv.wrf_sample_elevation_m != gv.elevation_m
    assert gv.sample_coord_source  # provenance recorded


@pytest.mark.parametrize(
    "city",
    [
        "Red Bluff",
        "Auburn",
        "Grass Valley",
        "Marysville",
        "Bishop",
        "Sierra City",
        "Mount Shasta",
        "Hetch Hetchy",
    ],
)
def test_all_cz11_cz16_sites_carry_auditable_sample_coords(city: str) -> None:
    z = _find(city)
    assert z.sample_latitude is not None and z.sample_longitude is not None
    assert z.sample_elevation_m is not None
    assert z.sample_coord_source  # non-empty provenance


def test_grass_valley_and_sierra_city_no_longer_share_a_sampling_point() -> None:
    """The two shared the identical Blue Canyon station point (byte-identical
    baselines, issue #48); re-sampling at their true towns separates them."""
    gv = _find("Grass Valley")
    sc = _find("Sierra City")
    # Same station coordinate (the bug's origin) ...
    assert (gv.latitude, gv.longitude) == (sc.latitude, sc.longitude)
    # ... distinct sampling coordinates after the fix.
    assert (gv.wrf_sample_latitude, gv.wrf_sample_longitude) != (
        sc.wrf_sample_latitude,
        sc.wrf_sample_longitude,
    )
