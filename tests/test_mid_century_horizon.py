"""The mid-century horizon (2031-2060) is scored and published like the other two.

Every hazard has always computed its indicators at mid-century; until this
change only 1961-1990 and 2070-2099 were turned into categories. Now every
horizon's categories live on ``HazardResult.horizon_scores``, scored with the
same bands (ensemble_handling.md, "Horizons"), and the summary CSV and GeoJSON
carry the mid-century category, likely range, agreement and governing metric.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from cal_resilience import load_config
from cal_resilience.hazards.base import (
    NOT_SCORED,
    HazardResult,
    HorizonScore,
    IndicatorResult,
    invariant_horizon_scores,
)
from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.leed_v5 import MID_CENTURY_COLUMN_KEYS, assess_to_leed_row

GOLDEN = Path(__file__).parent / "fixtures" / "refactor_golden"


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _ens(name, horizon, p17, p50, p83):
    return IndicatorResult(
        indicator_name=name,
        horizon_id=horizon,
        value=p50,
        units="days_per_year",
        source_metadata={},
        ensemble=(p17, p50, p83),
        p17=p17,
        p50=p50,
        p83=p83,
    )


def _heat() -> HazardResult:
    """Low now, medium at mid-century (on the absolute indicator), high by 2070-2099."""
    irs = [
        _ens("days_above_threshold", "baseline", 7.0, 7.3, 7.5),
        _ens("days_above_95f", "baseline", 1.0, 2.0, 3.0),
        _ens("days_above_threshold", "mid_century", 10.0, 12.0, 14.0),
        _ens("days_above_95f", "mid_century", 12.0, 18.0, 33.0),
        _ens("days_above_threshold", "end_century", 38.0, 44.5, 49.0),
        _ens("days_above_95f", "end_century", 20.0, 25.0, 30.0),
    ]
    return HazardResult(
        hazard_id="extreme_heat",
        facility_bldg_id="T",
        current_score="low",
        service_life_score="high",
        indicator_results=irs,
        risk_class=1,
        horizon_scores={
            "baseline": HorizonScore("low", "low", "low", agreement="robust"),
            "mid_century": HorizonScore("low", "medium", "high", agreement="contested"),
            "end_century": HorizonScore("high", "high", "high", agreement="robust"),
        },
    )


def _facility() -> Facility:
    return Facility(bldg_id="T", bldg_name="t", address="1", city="c", county="c")


def test_the_row_carries_the_mid_century_category_range_agreement_and_metric(cfg) -> None:
    row = assess_to_leed_row(_facility(), [_heat()], thresholds=cfg.thresholds)["extreme_heat"]
    assert row["mid_century"] == "medium"
    assert row["mid_century_range"] == "[low, medium, high]"
    assert row["mid_century_agreement"] == "contested"
    # The indicator that set the MID-CENTURY category, not the 2070-2099 one.
    assert row["mid_century_governing_metric"] == "days_above_95f"
    assert row["mid_century_governing_value"] == "18"
    assert row["mid_century_governing_likely_range"] == "12 to 33"
    # The 2070-2099 columns are untouched.
    assert row["service_life"] == "high"
    assert row["governing_metric"] == "days_above_threshold"


def test_a_result_without_mid_century_reads_na_not_a_guess(cfg) -> None:
    """A run that did not assess the horizon, or a hazard that scored nothing."""
    hr = HazardResult(
        hazard_id="extreme_heat",
        facility_bldg_id="T",
        current_score="NA",
        service_life_score="NA",
        indicator_results=[],
        risk_class=1,
    )
    assert hr.score_at("mid_century") == NOT_SCORED
    row = assess_to_leed_row(_facility(), [hr], thresholds=cfg.thresholds)["extreme_heat"]
    assert row["mid_century"] == "NA"
    assert row["mid_century_range"] == "—"
    assert row["mid_century_agreement"] == "na"
    assert row["mid_century_governing_metric"] == "—"


def test_a_horizon_invariant_overlay_carries_its_category_to_mid_century(cfg) -> None:
    horizons = cfg.default_horizon_specs()
    irs = [
        IndicatorResult(
            indicator_name="fema_flood_zone",
            horizon_id=h.id,
            value="AE",
            units="class",
            source_metadata={"deterministic_categorical": True},
        )
        for h in horizons
    ]
    hr = HazardResult(
        hazard_id="flooding",
        facility_bldg_id="T",
        current_score="high",
        service_life_score="high",
        indicator_results=irs,
        risk_class=1,
        horizon_scores=invariant_horizon_scores(horizons, "high"),
    )
    row = assess_to_leed_row(_facility(), [hr], thresholds=cfg.thresholds)["flooding"]
    assert row["mid_century"] == "high"
    assert row["mid_century_range"] == "[high, high, high]"
    assert row["mid_century_agreement"] == "robust (deterministic)"


def test_the_summary_csv_and_geojson_publish_mid_century(cfg, tmp_path) -> None:
    f = _facility().model_copy(update={"latitude": 38.5, "longitude": -121.5})
    hr = _heat()
    fa = FacilityAssessment(
        facility=f,
        hazard_results=[hr],
        leed_row=assess_to_leed_row(f, [hr], thresholds=cfg.thresholds),
    )
    pa = PortfolioAssessment(facilities=[fa], scenario="ssp370", horizons=[])

    with pa.to_summary_csv(tmp_path / "s.csv").open() as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
        header = reader.fieldnames
    # Appended after every existing column, so positional readers are unaffected.
    assert header[-len(MID_CENTURY_COLUMN_KEYS) :] == MID_CENTURY_COLUMN_KEYS
    assert header.index("not_assessed_code") == len(header) - len(MID_CENTURY_COLUMN_KEYS) - 1
    assert rows[0]["mid_century"] == "medium"
    assert rows[0]["mid_century_governing_metric"] == "days_above_95f"

    props = json.loads(pa.to_geojson(tmp_path / "m.geojson").read_text())["features"][0][
        "properties"
    ]
    assert props["mid_century_extreme_heat"] == "medium"
    assert props["risk_extreme_heat"] == "high"


@pytest.mark.parametrize("name", ["extreme_heat", "extreme_cold", "high_wind", "drought"])
def test_the_pattern_a_hazards_score_every_horizon_consistently(name) -> None:
    """On the golden cases, the first and last horizon scores ARE the
    current and service-life fields, and every horizon (mid-century included)
    has a category and an agreement flag."""
    cases = json.loads((GOLDEN / f"{name}.json").read_text())
    for case, r in cases.items():
        hs = r["horizon_scores"]
        assert set(hs) == {"baseline", "mid_century", "end_century"}, case
        for hid, prefix in (("baseline", "current_score"), ("end_century", "service_life_score")):
            assert hs[hid]["p50"] == r[prefix], case
            for p in ("p17", "p83", "p5", "p95"):
                assert hs[hid][p] == r[f"{prefix}_{p}"], (case, hid, p)
        for hid in hs:
            assert hs[hid]["agreement"] == r["ensemble_agreement"][hid], (case, hid)


def test_sea_level_rise_scores_mid_century_on_the_2050_value(cfg) -> None:
    """Mid-century reads OPC 2050 (High), 2070-2099 reads 2100
    (sea_level_rise.md): a site exposed by 2100 but not by 2050."""
    from tests.test_hazard_sea_level_rise import _build_slr_hazard, _MockOpc

    coastal = Facility(
        bldg_id="C",
        bldg_name="c",
        address="1",
        city="Alameda",
        county="Alameda",
        latitude=37.77,
        longitude=-122.28,
    )
    hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=7.0))
    result = hazard.assess(coastal, cfg.default_horizon_specs())
    by_2050 = next(
        ir
        for ir in result.indicator_results
        if ir.horizon_id == "mid_century" and ir.source_metadata.get("applicable_for_horizon")
    )
    assert by_2050.indicator_name == "exposure_at_2050"
    assert result.score_at("mid_century").p50 == hazard.classify("exposure_at_2050", by_2050.value)
    assert result.score_at("end_century").p50 == result.service_life_score == "high"
    assert result.score_at("baseline").p50 == result.current_score
    # Low at mid-century although 2100 is exposed: the 2050 value is named as
    # what set it, not "no metric" because the 2100 value sits above it.
    assert result.score_at("mid_century").p50 == "low"
    row = assess_to_leed_row(coastal, [result], thresholds=cfg.thresholds)["sea_level_rise"]
    assert row["mid_century_governing_metric"] == "exposure_at_2050"
    assert row["mid_century_governing_value"] == "not_exposed"
