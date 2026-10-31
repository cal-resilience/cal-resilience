"""Tests for the bundled CEC HDD/CDD fixture and the
``validate_hdd_cdd_for_city`` wrapper.

The 64-row fixture is the canonical published Heating/Cooling Degree-Day
target set for the same Title 24 city manifest defined in
t24_cities_ca.yaml. These tests pin:

* Shape (64 entries, 16 zones x 4 cities, 17 reference + 47 secondary).
* Name alignment with the t24_cities_ca.yaml manifest (every fixture
  city has a corresponding row in t24_cities_ca.yaml at the same zone).
* The 4 ``suspect_duplicate`` flags that mark known PEC PDF errata.
* Exact reference-city HDD/CDD values per the PEC table extraction.
* lookup_cec_target ``None`` behavior for suspect rows; strict variant
  still returns them.
* validate_hdd_cdd_for_city skips comparison for suspect rows and
  delegates correctly for ``ok`` rows.
"""

from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd
import pytest

from cal_resilience.weather_library import (
    CecCityDegreeDays,
    load_ca_t24_cities,
    load_cec_hdd_cdd,
    lookup_cec_target,
    lookup_cec_target_strict,
    validate_hdd_cdd_for_city,
)

# ---------------------------------------------------------------------------
# Fixture shape
# ---------------------------------------------------------------------------


def test_fixture_has_64_entries() -> None:
    entries = load_cec_hdd_cdd()
    assert len(entries) == 64


def test_each_zone_has_four_entries() -> None:
    counts = Counter(e.zone_id for e in load_cec_hdd_cdd())
    assert set(counts) == set(range(1, 17))
    assert all(n == 4 for n in counts.values())


def test_tier_split_is_17_reference_plus_47_secondary() -> None:
    """CZ 3 has 2 reference cities (Oakland + SFO) per the PEC guide;
    every other zone has 1, totalling 17 references and 47 secondaries."""
    tier_counts = Counter(e.tier for e in load_cec_hdd_cdd())
    assert tier_counts["reference"] == 17
    assert tier_counts["secondary"] == 47


def test_cz3_has_two_reference_cities() -> None:
    refs = [e for e in load_cec_hdd_cdd() if e.zone_id == 3 and e.tier == "reference"]
    names = {e.city_name for e in refs}
    assert names == {"Oakland", "San Francisco"}


def test_all_cdd_values_recorded_at_base_65_f() -> None:
    """The fixture homogenizes everything to base 65 F per the value
    magnitudes — the PEC PDF's ``base 80F`` footnote on zones 1-3 is
    a typo. This test pins that decision."""
    for entry in load_cec_hdd_cdd():
        assert entry.base_f == 65.0, f"{entry.zone_id} {entry.city_name}: base_f={entry.base_f}"


# ---------------------------------------------------------------------------
# Manifest alignment with t24_cities_ca.yaml
# ---------------------------------------------------------------------------


def test_every_cec_city_appears_in_t24_manifest() -> None:
    """The CEC fixture is keyed on the same (zone_id, city_name) tuples
    as t24_cities_ca.yaml — a drift here would break
    validate_hdd_cdd_for_city silently for the renamed city."""
    t24_pairs = {(c.zone_id, c.city_name) for c in load_ca_t24_cities()}
    cec_pairs = {(e.zone_id, e.city_name) for e in load_cec_hdd_cdd()}
    missing = cec_pairs - t24_pairs
    assert not missing, f"CEC entries with no t24_cities row: {sorted(missing)}"


def test_long_beach_appears_in_both_cz6_and_cz8() -> None:
    """The PEC table lists Long Beach in both CZ 6 (secondary) and
    CZ 8 (reference) with the same HDD/CDD — same city in two zones,
    not a data error."""
    entries = [e for e in load_cec_hdd_cdd() if e.city_name == "Long Beach"]
    zones = {e.zone_id for e in entries}
    assert zones == {6, 8}
    by_zone = {e.zone_id: e for e in entries}
    assert by_zone[6].hdd_f == by_zone[8].hdd_f == 1430
    assert by_zone[6].cdd_f == by_zone[8].cdd_f == 1201
    assert by_zone[6].tier == "secondary"
    assert by_zone[8].tier == "reference"


# ---------------------------------------------------------------------------
# Suspect-duplicate flags
# ---------------------------------------------------------------------------


# Suspect assignment after TMY3/TMYx/NOAA cross-validation. Five
# duplicate-pair suspects + one standalone outlier (Lompoc).
SUSPECT_DUPLICATES = {
    (5, "Santa Maria"): "zone 2 Napa",
    (5, "San Luis Obispo"): "zone 2 Ukiah",
    (12, "Merced"): "zone 13 Bakersfield",
    (13, "Fresno"): "zone 12 Stockton",
    (13, "Bakersfield"): "zone 12 Merced",
}
SUSPECT_OUTLIERS = {(5, "Lompoc")}


def test_five_suspect_duplicates_are_flagged() -> None:
    flagged = {
        (e.zone_id, e.city_name): e.duplicate_of
        for e in load_cec_hdd_cdd()
        if e.data_quality == "suspect_duplicate"
    }
    assert flagged == SUSPECT_DUPLICATES


def test_lompoc_is_the_lone_suspect_outlier() -> None:
    """Lompoc CDD 332 is climatologically implausible for a foggy cool
    coastal site (real CDD ~5-15) and has no duplicate partner."""
    outliers = {
        (e.zone_id, e.city_name) for e in load_cec_hdd_cdd() if e.data_quality == "suspect_outlier"
    }
    assert outliers == SUSPECT_OUTLIERS


def test_suspect_partners_share_identical_hdd_cdd() -> None:
    """Each suspect_duplicate entry must share its (HDD, CDD) pair
    with the partner city it points at. Pins the diagnostic and will
    fire if anyone edits one side of the pair without the other."""
    by_key = {(e.zone_id, e.city_name): e for e in load_cec_hdd_cdd()}
    pairs = [
        ((5, "Santa Maria"), (2, "Napa")),
        ((5, "San Luis Obispo"), (2, "Ukiah")),
        ((12, "Merced"), (13, "Bakersfield")),
        ((13, "Fresno"), (12, "Stockton")),
        ((13, "Bakersfield"), (12, "Merced")),
    ]
    for left, right in pairs:
        assert by_key[left].hdd_f == by_key[right].hdd_f
        assert by_key[left].cdd_f == by_key[right].cdd_f


# ---------------------------------------------------------------------------
# Pinned reference-city values
# ---------------------------------------------------------------------------


# (zone_id, city_name, hdd_f, cdd_f) from the PEC PDF page-1-of-zone tables.
# Pinning these guards against PDF-extraction-rerun drift.
REFERENCE_TARGETS = [
    (1, "Eureka", 4496, 0),
    (2, "Napa", 2844, 456),
    (3, "Oakland", 2909, 128),
    (3, "San Francisco", 3042, 108),
    (4, "San Jose", 2335, 574),
    (5, "Santa Maria", 2844, 456),  # flagged suspect_duplicate; value pinned
    (6, "LAX", 1458, 727),
    (7, "San Diego", 1256, 984),
    (8, "Long Beach", 1430, 1201),
    (9, "LA Civic Center", 1154, 1537),
    (10, "Riverside", 1678, 1456),
    (11, "Red Bluff", 2688, 1904),
    (12, "Stockton", 2702, 1470),
    (13, "Fresno", 2702, 1470),  # flagged suspect_duplicate; value pinned
    (14, "Barstow", 2581, 4239),
    (15, "Brawley", 1106, 6565),
    (16, "Bishop", 4313, 1037),
]


@pytest.mark.parametrize(("zone_id", "city_name", "hdd_f", "cdd_f"), REFERENCE_TARGETS)
def test_reference_city_values_match_pec_extraction(
    zone_id: int, city_name: str, hdd_f: float, cdd_f: float
) -> None:
    entry = lookup_cec_target_strict(zone_id, city_name)
    assert isinstance(entry, CecCityDegreeDays)
    assert entry.hdd_f == hdd_f
    assert entry.cdd_f == cdd_f


# ---------------------------------------------------------------------------
# lookup_cec_target behavior
# ---------------------------------------------------------------------------


def test_lookup_returns_entry_for_ok_row() -> None:
    entry = lookup_cec_target(1, "Eureka")
    assert entry is not None
    assert entry.hdd_f == 4496
    assert entry.cdd_f == 0


def test_lookup_returns_none_for_suspect_duplicate_row() -> None:
    """Per fixture design, suspect rows are hidden from the safe
    accessor so callers don't compare against PDF errata. Tests both
    a flipped-from-original-direction entry (Fresno: now suspect) and
    a newly-added entry (Santa Maria) to pin the re-flagging."""
    assert lookup_cec_target(13, "Fresno") is None
    assert lookup_cec_target(5, "Santa Maria") is None


def test_lookup_returns_none_for_suspect_outlier_row() -> None:
    """suspect_outlier is also skipped by the safe accessor."""
    assert lookup_cec_target(5, "Lompoc") is None


def test_lookup_returns_entry_for_re_unflagged_row() -> None:
    """Napa and Stockton were re-classified from suspect to ok after
    cross-validation — they should now resolve through the safe
    accessor."""
    napa = lookup_cec_target(2, "Napa")
    stockton = lookup_cec_target(12, "Stockton")
    assert napa is not None and napa.cdd_f == 456
    assert stockton is not None and stockton.cdd_f == 1470


def test_lookup_strict_returns_suspect_row() -> None:
    """The strict accessor still surfaces flagged rows for callers
    that want to inspect them (e.g. audit reports)."""
    entry = lookup_cec_target_strict(5, "Santa Maria")
    assert entry.data_quality == "suspect_duplicate"
    assert entry.duplicate_of == "zone 2 Napa"
    lompoc = lookup_cec_target_strict(5, "Lompoc")
    assert lompoc.data_quality == "suspect_outlier"
    assert lompoc.duplicate_of is None


def test_lookup_strict_raises_for_missing_city() -> None:
    with pytest.raises(KeyError, match="zone 1 city 'NotARealCity'"):
        lookup_cec_target_strict(1, "NotARealCity")


def test_lookup_returns_none_for_missing_city_when_not_strict() -> None:
    assert lookup_cec_target_strict(1, "NotARealCity", strict=False) is None


# ---------------------------------------------------------------------------
# validate_hdd_cdd_for_city wrapper
# ---------------------------------------------------------------------------


def _constant_tmy_f(temperature_f: float) -> pd.DataFrame:
    """8760 hourly rows at a constant dry-bulb (in Fahrenheit)."""
    return pd.DataFrame(
        {
            "Air Temperature at 2m": np.full(8760, temperature_f, dtype=float),
        }
    )


def test_for_city_returns_skipped_comparison_for_suspect_entry() -> None:
    """A suspect entry must skip the comparison: both per-metric pass
    fields are None and ``ok`` is True (nothing to fail). Covers both
    suspect_duplicate (Santa Maria) and suspect_outlier (Lompoc)."""
    df = _constant_tmy_f(65.0)  # HDD=CDD=0
    for zone_id, city in [(5, "Santa Maria"), (5, "Lompoc")]:
        result = validate_hdd_cdd_for_city(df, zone_id=zone_id, city_name=city)
        assert result.expected_hdd_f is None, city
        assert result.expected_cdd_f is None, city
        assert result.hdd_pass is None, city
        assert result.cdd_pass is None, city
        assert result.ok is True, city


def test_for_city_returns_skipped_comparison_for_missing_city() -> None:
    df = _constant_tmy_f(65.0)
    result = validate_hdd_cdd_for_city(df, zone_id=1, city_name="NotInFixture")
    assert result.expected_hdd_f is None
    assert result.expected_cdd_f is None


def test_for_city_passes_when_synthesised_tmy_matches_target() -> None:
    """Hand-craft a TMY whose computed HDD/CDD lands within 15% of an
    ok target. For Eureka (HDD 4496, CDD 0) a constant 52.7 F gives
    HDD = (65 - 52.7) * 365 = 4489.5, CDD = 0 — both within tolerance."""
    df = _constant_tmy_f(52.7)
    result = validate_hdd_cdd_for_city(df, zone_id=1, city_name="Eureka")
    assert result.expected_hdd_f == 4496
    assert result.expected_cdd_f == 0
    assert result.hdd_pass is True
    # CDD expected == 0 and computed == 0 — exact pass
    assert result.cdd_pass is True
    assert result.ok is True


def test_for_city_fails_when_tmy_diverges_from_target() -> None:
    """A constant 80 F clearly fails the Eureka HDD/CDD targets."""
    df = _constant_tmy_f(80.0)  # HDD=0, CDD=(80-65)*365=5475
    result = validate_hdd_cdd_for_city(df, zone_id=1, city_name="Eureka")
    assert result.hdd_pass is False  # computed 0 vs expected 4496
    # Eureka CDD expected == 0, but computed is non-zero -> ratio inf,
    # fails the zero-target special case
    assert result.cdd_pass is False
    assert result.ok is False
