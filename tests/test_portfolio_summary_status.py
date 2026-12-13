"""Portfolio Summary must say WHY a hazard's row looks the way it does (#252).

The statewide run wrote five identical all-NA rows:

    Hail             0 high  0 medium  0 low  26206 NA
    Hurricanes       0       0         0      26206
    Tornado Areas    0       0         0      26206
    Wildfire Smoke   0       0         0      26206
    Winter Storms    0       0         0      26206

Four are deliberate exclusions (`ca_material: false`). One -- Wildfire Smoke --
is declared material with a `cal_adapt` primary source and has no assessor,
because Cal-Adapt publishes no PM2.5 variable. A reviewer saw five rows that
looked the same and read them all as gaps. One is.
"""

from __future__ import annotations

import pytest

from cal_resilience.config import load_config
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.excel_writer import (
    STATUS_ASSESSED,
    STATUS_ASSESSED_ALL_NA,
    STATUS_EXCLUDED,
    STATUS_NOT_SCORED,
    _hazard_status,
    build_leed_workbook,
)


@pytest.fixture(scope="module")
def hazards_config():
    return load_config().hazards


class TestStatusDerivation:
    def test_a_hazard_with_results_is_assessed(self, hazards_config) -> None:
        assert _hazard_status(hazards_config, "drought", [object()]) == STATUS_ASSESSED

    def test_a_non_material_hazard_with_no_results_is_excluded(self, hazards_config) -> None:
        for hazard_id in ("hail", "hurricanes", "tornadoes", "winter_storms"):
            assert _hazard_status(hazards_config, hazard_id, []) == STATUS_EXCLUDED, hazard_id

    def test_wildfire_smoke_is_not_scored_rather_than_excluded(self, hazards_config) -> None:
        """The distinction the whole issue is about. wildfire_smoke carries
        ca_material: true AND an indicator declaration, so config alone cannot
        separate it from the four exclusions -- only the absence of results can."""
        smoke = hazards_config.hazards["wildfire_smoke"]
        assert smoke.ca_material is True, "fixture assumption: it is declared material"
        assert smoke.indicators, "fixture assumption: it declares an indicator"
        assert _hazard_status(hazards_config, "wildfire_smoke", []) == STATUS_NOT_SCORED

    def test_results_win_over_config(self, hazards_config) -> None:
        """If an excluded hazard ever did produce results, it is assessed --
        the status describes what happened, not what was intended."""
        assert _hazard_status(hazards_config, "hail", [object()]) == STATUS_ASSESSED

    def test_the_three_statuses_are_distinct(self) -> None:
        assert len({STATUS_ASSESSED, STATUS_EXCLUDED, STATUS_NOT_SCORED}) == 3

    def test_the_status_does_not_claim_unimplemented(self) -> None:
        """A hazard with no results may have been SKIPPED by the
        offline-readiness guard rather than never implemented. This writer is
        not given the skip reasons, so it must not assert the stronger claim."""
        assert "not implemented" not in STATUS_NOT_SCORED
        assert "this run" in STATUS_NOT_SCORED


class TestSheetLayout:
    def _summary(self, hazards_config):
        facility = Facility(
            bldg_id="F-1",
            bldg_name="B",
            address="1 Test Way",
            city="Testville",
            county="Los Angeles",
            latitude=34.05,
            longitude=-118.25,
        )
        payload = [(facility, [], {"drought": {"risk": "high"}})]
        return build_leed_workbook(payload, hazards_config)["Portfolio Summary"]

    def test_status_is_the_second_column(self, hazards_config) -> None:
        ws = self._summary(hazards_config)
        assert ws["A4"].value == "Hazard"
        assert ws["B4"].value == "Status"

    def test_the_counts_shifted_right_and_did_not_overwrite_status(self, hazards_config) -> None:
        """Adding a column mid-table is exactly where an off-by-one lands."""
        ws = self._summary(hazards_config)
        assert ws["C4"].value == "# high"
        assert ws["D4"].value == "# medium"
        assert ws["G4"].value == "High (robust + likely)"
        assert ws["H4"].value == "High (any member)"

    def test_every_hazard_row_carries_a_status(self, hazards_config) -> None:
        ws = self._summary(hazards_config)
        valid = {STATUS_ASSESSED, STATUS_ASSESSED_ALL_NA, STATUS_EXCLUDED, STATUS_NOT_SCORED}
        rows = 0
        for row in range(5, 5 + len(hazards_config.hazards)):
            if ws.cell(row=row, column=1).value is None:
                continue
            rows += 1
            assert ws.cell(row=row, column=2).value in valid
        assert rows == len(hazards_config.hazards)


class TestAllNaStatus:
    """A hazard whose every result is NA is not shown as plainly assessed (#84)."""

    def test_all_na_results(self, hazards_config) -> None:
        from types import SimpleNamespace

        na = SimpleNamespace(current_score="NA", service_life_score="NA")
        got = _hazard_status(hazards_config, "water_supply_drought", [na, na])
        assert got == STATUS_ASSESSED_ALL_NA

    def test_one_scored_result_is_assessed(self, hazards_config) -> None:
        from types import SimpleNamespace

        na = SimpleNamespace(current_score="NA", service_life_score="NA")
        ok = SimpleNamespace(current_score="low", service_life_score="medium")
        assert _hazard_status(hazards_config, "water_supply_drought", [na, ok]) == STATUS_ASSESSED
