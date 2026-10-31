"""Fixture-based regression test for the step 7b live integration.

The live integration script `scripts/step7b_live_integration.py` runs
BridgeTMYGenerator end-to-end against real climakitae (~100 min wall)
and emits a JSON report at
`data/notes/step7b_live_<scenario>_<city>.json`.

This test loads the committed reference report and pins:

* The methodology metadata (warming-level mapping, scenario, horizon).
* Output shape (8760 rows, structural validation passed).
* HDD/CDD values within climatologically plausible bands -- not exact
  pinning because a future climakitae upgrade or WRF re-publication
  may shift the numbers by a few percent and we don't want to fail
  for noise; but a 10x divergence would indicate a real regression.

To update the reference, re-run the script and commit the resulting
JSON. The EPW file itself is intentionally kept out of git (~1.7 MB
per city) -- it can be regenerated from the script.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REFERENCE_REPORT = (
    Path(__file__).resolve().parents[1] / "data" / "notes" / "step7b_live_ssp245_sacramento.json"
)


@pytest.fixture(scope="module")
def report() -> dict:
    if not REFERENCE_REPORT.exists():
        pytest.skip(
            f"reference report {REFERENCE_REPORT} not found; "
            f"run scripts/step7b_live_integration.py to regenerate"
        )
    return json.loads(REFERENCE_REPORT.read_text(encoding="utf-8"))


def test_methodology_metadata_matches_decision_8(report: dict) -> None:
    """Pin the SSP2-4.5 mid-century -> warming_level=1.7 C mapping at
    the artefact level. If a future Decision 8 amendment changes the
    IPCC AR6 mapping, this test will fire to remind us to refresh the
    artefact."""
    assert report["scenario"] == "ssp2-4.5"
    assert report["horizon_label"] == "mid_century"
    assert report["warming_level_c"] == 1.7
    assert report["city"] == "Sacramento"
    assert report["zone_id"] == 12


def test_all_four_wrf_simulations_were_used(report: dict) -> None:
    """The aggregation must span the canonical 4-WRF climakitae set --
    a regression to 3 sims would indicate climakitae dropped a model."""
    sims = report["simulations_used"]
    assert len(sims) == 4
    expected_models = {
        "WRF_EC-Earth3_r1i1p1f1",
        "WRF_MPI-ESM1-2-HR_r3i1p1f1",
        "WRF_TaiESM1_r1i1p1f1",
        "WRF_MIROC6_r1i1p1f1",
    }
    # climakitae appends `_historical+ssp370` in warming_level mode
    seen_models = {sim.split("_historical")[0] for sim in sims}
    assert seen_models == expected_models


def test_output_shape_and_structural_validation(report: dict) -> None:
    """8760 rows is non-negotiable; structural validation must pass."""
    assert report["aggregated_rows"] == 8760
    assert report["structural_ok"] is True
    assert report["structural_issues"] == []


def test_epw_byte_size_in_expected_band(report: dict) -> None:
    """EPW size for an 8760-row file with 35 fields per row lands
    around 1.5-2.0 MB. A drastically smaller file would signal a
    truncation; a much larger one would signal a row-count regression."""
    assert 1_400_000 <= report["epw_bytes"] <= 2_000_000


def test_hdd_cdd_daily_mean_in_climatologically_plausible_band(report: dict) -> None:
    """Sacramento mid-century SSP2-4.5 HDD/CDD bounds at base 65 F,
    NOAA daily-mean convention:

    * PEC 1961-1990 baseline (closest: Stockton) was HDD=2702, CDD=1470.
    * 1.7 C warming shifts HDD down and CDD up.
    * Reasonable bands: HDD in [1200, 2200], CDD in [1500, 2500].

    These are wide bands intended to catch order-of-magnitude
    regressions, not pin exact values. A future climakitae version
    that produces HDD=0 or CDD=10000 would still fire this test."""
    assert 1200 <= report["hdd_f_daily_mean"] <= 2200, report["hdd_f_daily_mean"]
    assert 1500 <= report["cdd_f_daily_mean"] <= 2500, report["cdd_f_daily_mean"]


def test_hourly_method_inflates_both_metrics_vs_daily(report: dict) -> None:
    """Sacramento has high diurnal swing -> hourly convention should
    produce strictly larger HDD and CDD than daily_mean. This pins the
    method= delta in compute_hdd_cdd_f for a real WRF-based TMY (not
    just synthetic data)."""
    assert report["hdd_f_hourly"] > report["hdd_f_daily_mean"]
    assert report["cdd_f_hourly"] > report["cdd_f_daily_mean"]


def test_snap_metadata_matches_t24_extension_entry(report: dict) -> None:
    """Sacramento Executive Airport (USAF 724830) is the canonical
    snap for the CZ 12 extension entry per proposal 0003 v2."""
    assert report["snap_station_usaf"] == "724830"
    assert report["latitude"] == 38.5
    assert report["longitude"] == -121.5
