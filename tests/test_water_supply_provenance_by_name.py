"""B2 provenance must be selected by indicator NAME, not by list position.

`extract_water_supply` read `hr.indicator_results[-1].source_metadata`. That was
the B2 runoff indicator only while it happened to be the last one appended.
Issue #161 added April-1 SWE after it and #162 added soil moisture, so `[-1]`
silently began returning a provenance dict carrying `per_basin_median_percentile`
and `snow_fed_basins` -- not `modelled_basins`, `kge_band` or
`b1_conditional_band`.

Measured on the shipped statewide artefact: those three fields were empty in
**26,206 of 26,206 rows**. `water_supply_drought.md` states the score "must be
read alongside `modelled_fraction`", so the memo's central defence was
unverifiable against the deliverable it describes.

The defect is positional indexing into a list that other code appends to. These
tests pin the name-based selection and, specifically, that adding a further
indicator cannot break it again.
"""

from __future__ import annotations

import pytest

from cal_resilience.hazards.base import HazardResult, IndicatorResult
from cal_resilience.scoring.leed_v5 import (
    GROUNDWATER_INDICATOR_NAME,
    RUNOFF_INDICATOR_NAME,
    SOIL_MOISTURE_INDICATOR_NAME,
    SWE_INDICATOR_NAME,
    WATER_SUPPLY_HAZARD_ID,
    extract_water_supply,
)

B2_META = {
    "modelled_fraction": 0.8759,
    "unassessed_fraction": 0.1241,
    "modelled_basins": [{"basin": "MKM", "share": 0.8759}],
    "kge_band": "good",
    "b1_conditional_band": "medium",
    "pwsid": "CA1910139",
    "sabl_verified": True,
}
SWE_META = {"per_basin_median_percentile": 16, "snow_fed_basins": ["MKM"]}
SOIL_META = {"soil_moisture_percentile": 22}


def _indicator(name: str, meta: dict) -> IndicatorResult:
    return IndicatorResult(
        indicator_name=name,
        horizon_id="end_century",
        value="low",
        units="class",
        source_metadata=meta,
        ensemble=None,
    )


def _result(indicators: list[IndicatorResult]) -> list[HazardResult]:
    return [
        HazardResult(
            hazard_id=WATER_SUPPLY_HAZARD_ID,
            facility_bldg_id="F-1",
            current_score="low",
            service_life_score="low",
            indicator_results=indicators,
            risk_class=1,
            notes="",
        )
    ]


class TestProvenanceSurvivesIndicatorOrder:
    def test_b2_fields_present_when_b2_is_last(self) -> None:
        out = extract_water_supply(_result([_indicator(RUNOFF_INDICATOR_NAME, B2_META)]))
        assert out["modelled_fraction"] == pytest.approx(0.8759)
        assert out["kge_band"] == "good"

    def test_b2_fields_survive_a_later_swe_indicator(self) -> None:
        """The #161 regression, reproduced. Before the fix this returned the
        SWE dict and every B2 field went blank."""
        out = extract_water_supply(
            _result(
                [
                    _indicator(RUNOFF_INDICATOR_NAME, B2_META),
                    _indicator(SWE_INDICATOR_NAME, SWE_META),
                ]
            )
        )
        assert out["modelled_fraction"] == pytest.approx(0.8759)
        assert out["kge_band"] == "good"

    def test_b2_fields_survive_swe_and_soil_moisture(self) -> None:
        """The #161 + #162 shipped state."""
        out = extract_water_supply(
            _result(
                [
                    _indicator(RUNOFF_INDICATOR_NAME, B2_META),
                    _indicator(SWE_INDICATOR_NAME, SWE_META),
                    _indicator(SOIL_MOISTURE_INDICATOR_NAME, SOIL_META),
                ]
            )
        )
        assert out["modelled_fraction"] == pytest.approx(0.8759)
        assert out["kge_band"] == "good"
        # The dict key is b1_band; the CSV column it feeds is
        # b1_conditional_band. Asserting the dict key here.
        assert out["b1_band"] == "medium"

    def test_a_hypothetical_future_indicator_cannot_break_it(self) -> None:
        """The actual guarantee. A name this module has never heard of, appended
        last, must not displace B2 -- otherwise the next indicator someone adds
        reintroduces exactly this bug."""
        out = extract_water_supply(
            _result(
                [
                    _indicator(RUNOFF_INDICATOR_NAME, B2_META),
                    _indicator("some_future_indicator_2027", {"unrelated": 1}),
                ]
            )
        )
        assert out["modelled_fraction"] == pytest.approx(0.8759)

    def test_order_within_the_list_does_not_matter(self) -> None:
        out = extract_water_supply(
            _result(
                [
                    _indicator(SOIL_MOISTURE_INDICATOR_NAME, SOIL_META),
                    _indicator(SWE_INDICATOR_NAME, SWE_META),
                    _indicator(RUNOFF_INDICATOR_NAME, B2_META),
                ]
            )
        )
        assert out["modelled_fraction"] == pytest.approx(0.8759)


class TestGroundwaterPathStillWorks:
    def test_groundwater_only_facility_keeps_its_provenance(self) -> None:
        """81% of scored facilities take the groundwater path, not B2. Selecting
        B2 by name must not blank them."""
        gw = {"groundwater_sources": [{"basin_number": "5-022.01", "share": 1.0, "band": "high"}]}
        out = extract_water_supply(_result([_indicator(GROUNDWATER_INDICATOR_NAME, gw)]))
        assert out["groundwater_basins"] != "—"


class TestNamesMatchTheHazardModule:
    def test_the_mirrored_constants_have_not_drifted(self) -> None:
        """These names are duplicated rather than imported (scoring must not
        depend on hazards). The duplication is only safe if pinned."""
        from cal_resilience.hazards import water_supply as ws

        assert RUNOFF_INDICATOR_NAME == ws.INDICATOR_NAME
        assert GROUNDWATER_INDICATOR_NAME == ws.GROUNDWATER_INDICATOR
        assert SWE_INDICATOR_NAME == ws.SWE_INDICATOR_NAME
        assert SOIL_MOISTURE_INDICATOR_NAME == ws.SOIL_MOISTURE_INDICATOR_NAME
