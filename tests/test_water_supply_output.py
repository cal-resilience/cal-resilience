"""Tests for the water-supply B2 output surfacing (sheet + CSV + GeoJSON)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cal_resilience import load_config
from cal_resilience.hazards.base import HazardResult, IndicatorResult
from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.excel_writer import build_leed_workbook
from cal_resilience.scoring.leed_v5 import extract_water_supply

_META = {
    "pwsid": "CA1910067",
    "utility_name": "LADWP",
    "sabl_verified": True,
    "sabl_matched_by": "contains",
    "modelled_fraction": 0.40,
    "unassessed_fraction": 0.60,
    "modelled_basins": [
        {"basin": "MtnBishop", "share": 0.20},
        {"basin": "MtnBigPine", "share": 0.20},
    ],
    "unassessed_sources": [{"source": "Colorado", "share": 0.30}, {"source": "SWP", "share": 0.30}],
    "per_basin_median_deficit": {"MtnBishop": 0.48, "MtnBigPine": 0.52},
    "kge_band": "good",
    "kge_worst_basin": "MtnBigPine",
    "source_mix_caveat": "~40% Owens modelled; ~60% imports unassessed",
    "b1_conditional_band": "high",
    "b1_conditional_bracket": ["high", "high", "high"],
}


def _facility(bid: str, lat: float = 34.05, lon: float = -118.24) -> Facility:
    return Facility(
        bldg_id=bid,
        bldg_name=f"F {bid}",
        address="1",
        city="LA",
        county="Los Angeles",
        property_type="Courthouse",
        construction_year=2000,
        latitude=lat,
        longitude=lon,
    )


def _assessed_result(bid: str) -> HazardResult:
    ir = IndicatorResult.from_ensemble(
        indicator_name="annual_runoff_deficit",
        horizon_id="service",
        values=[0.20, 0.20, 0.20],
        units="fraction_of_total_supply",
        source_metadata=dict(_META),
        percentiles=(17, 50, 83),
        overlay_percentiles=(5, 95),
    )
    return HazardResult(
        hazard_id="water_supply_drought",
        facility_bldg_id=bid,
        current_score="medium",
        service_life_score="medium",
        indicator_results=[ir],
        risk_class=1,
        service_life_score_p17="medium",
        service_life_score_p83="high",
    )


def _degraded_result(bid: str) -> HazardResult:
    return HazardResult(
        hazard_id="water_supply_drought",
        facility_bldg_id=bid,
        current_score="NA",
        service_life_score="NA",
        indicator_results=[],
        risk_class=1,
        notes="Water-supply drought not assessed: no SABL service-area match.",
    )


def _portfolio() -> PortfolioAssessment:
    fa1 = FacilityAssessment(
        facility=_facility("LA-1"),
        hazard_results=[_assessed_result("LA-1")],
        leed_row={"water_supply_drought": {"risk": "medium"}},
    )
    fa2 = FacilityAssessment(
        facility=_facility("SD-1", 32.7, -117.1),
        hazard_results=[_degraded_result("SD-1")],
        leed_row={"water_supply_drought": {"risk": "NA"}},
    )
    return PortfolioAssessment(facilities=[fa1, fa2], scenario="ssp370", horizons=[])


# --------------------------------------------------------------------------- #
# extract_water_supply
# --------------------------------------------------------------------------- #
def test_extract_assessed() -> None:
    w = extract_water_supply([_assessed_result("LA-1")])
    assert w is not None and w["assessed"] is True
    assert w["pwsid"] == "CA1910067" and w["utility_name"] == "LADWP"
    assert w["modelled_basins"] == "MtnBishop:0.2, MtnBigPine:0.2"
    assert w["imports"] == "Colorado:0.3, SWP:0.3"
    assert w["b2_service_life"] == "medium"
    assert w["b2_bracket"] == "[medium, medium, high]"
    assert w["b1_band"] == "high"  # conditional reads higher than the B2 headline
    assert w["kge_band"] == "good"


def test_extract_degraded() -> None:
    w = extract_water_supply([_degraded_result("SD-1")])
    assert w is not None and w["assessed"] is False
    assert "no SABL" in w["not_assessed_reason"]
    assert w["pwsid"] is None  # SABL didn't match -> no PWSID to surface


def test_extract_degraded_unmapped_pwsid_surfaces_pwsid() -> None:
    # SABL matched but the utility is unmapped: the PWSID is the R3 worklist key
    # and must be a structured field (recovered from the reason), not only prose.
    hr = HazardResult(
        hazard_id="water_supply_drought",
        facility_bldg_id="CDCR-1",
        current_score="NA",
        service_life_score="NA",
        indicator_results=[],
        risk_class=1,
        notes="Water-supply drought not assessed: PWSID CA3610012 not in "
        "water_supply_sources.yaml (R3 #93).",
    )
    w = extract_water_supply([hr])
    assert w is not None and w["assessed"] is False
    assert w["pwsid"] == "CA3610012"


def test_extract_none_when_no_water_supply() -> None:
    # A facility with only a local-drought result -> no water-supply block.
    other = HazardResult(
        hazard_id="drought",
        facility_bldg_id="X",
        current_score="low",
        service_life_score="low",
        indicator_results=[],
        risk_class=1,
    )
    assert extract_water_supply([other]) is None


# --------------------------------------------------------------------------- #
# Workbook sheet
# --------------------------------------------------------------------------- #
def test_water_supply_sheet_written(tmp_path: Path) -> None:
    cfg = load_config()
    payload = [(fa.facility, fa.hazard_results, fa.leed_row) for fa in _portfolio().facilities]
    wb = build_leed_workbook(payload, cfg.hazards)
    assert "Water Supply" in wb.sheetnames
    ws = wb["Water Supply"]
    body = [[c.value for c in row] for row in ws.iter_rows(min_row=5)]
    la = next(r for r in body if r[0] == "LA-1")
    assert la[2] == "CA1910067" and la[3] == "LADWP"
    assert la[10] == "medium"  # B2 service_life
    # Groundwater columns (16-18, 0-indexed) are present; LADWP pilot draws no
    # groundwater so the band renders "—" and never touches the B2 score.
    assert la[17] == "—"  # groundwater band (worst-of)
    sd = next(r for r in body if r[0] == "SD-1")
    assert "no SABL" in (sd[18] or "")  # not-assessed reason column (now col 19)


def test_sheet_omitted_when_no_water_supply(tmp_path: Path) -> None:
    cfg = load_config()
    fac = _facility("Z-1")
    hr = HazardResult(
        hazard_id="drought",
        facility_bldg_id="Z-1",
        current_score="low",
        service_life_score="low",
        indicator_results=[],
        risk_class=1,
    )
    wb = build_leed_workbook([(fac, [hr], {"drought": {"risk": "low"}})], cfg.hazards)
    assert "Water Supply" not in wb.sheetnames


# --------------------------------------------------------------------------- #
# CSV + GeoJSON
# --------------------------------------------------------------------------- #
def test_water_supply_csv(tmp_path: Path) -> None:
    out = _portfolio().to_water_supply_csv(tmp_path / "ws.csv")
    text = out.read_text()
    assert "CA1910067" in text and "LADWP" in text
    assert "Colorado:0.3, SWP:0.3" in text
    assert "no SABL" in text  # the degraded facility is included


def test_geojson_water_supply_block(tmp_path: Path) -> None:
    out = _portfolio().to_geojson(tmp_path / "ws.geojson")
    fc = json.loads(out.read_text())
    la = next(f for f in fc["features"] if f["properties"]["bldg_id"] == "LA-1")
    ws = la["properties"]["water_supply"]
    assert ws["pwsid"] == "CA1910067"
    assert ws["unassessed_fraction"] == pytest.approx(0.60)
    assert ws["b1_band"] == "high"
    # Parallel groundwater block present; LADWP pilot draws no groundwater.
    assert ws["groundwater_band"] == "—"
    assert ws["groundwater_fraction"] is None
