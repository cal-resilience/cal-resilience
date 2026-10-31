"""Template-mode rendering of Potential Impact (LEED column 7 → spreadsheet I).

The seven-column LEED scoring grid occupies contiguous spreadsheet columns C-I
(docs/scope.md). Sensitivity (col 5) and Adaptive Capacity (col 6) are G/H;
Potential Impact (col 7) is I. These tests lock that mapping and verify the
value actually lands in column I when a template is supplied.
"""

from __future__ import annotations

from openpyxl import Workbook

from cal_resilience import load_config
from cal_resilience.hazards.base import HazardResult
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.excel_writer import TEMPLATE_COLS, build_leed_workbook
from cal_resilience.scoring.leed_v5 import assess_to_leed_row


def test_potential_impact_maps_to_column_i() -> None:
    assert TEMPLATE_COLS["potential_impact"] == "I"


def test_potential_impact_written_in_template_mode(tmp_path) -> None:
    # A minimal stand-in for the LEED template: just the sheet the writer copies.
    tmpl = Workbook()
    tmpl.active.title = "Climate Resilience Assessment"
    template_path = tmp_path / "template.xlsx"
    tmpl.save(template_path)

    facility = Facility(
        bldg_id="X-1",
        bldg_name="X",
        address="1 St",
        city="Sacramento",
        county="Sacramento",
        latitude=38.5,
        longitude=-121.5,
    )
    result = HazardResult(
        hazard_id="earthquake",
        facility_bldg_id="X-1",
        current_score="medium",
        service_life_score="high",
        indicator_results=[],
        risk_class=1,
        potential_impact="high",
    )
    leed_row = assess_to_leed_row(facility, [result])
    wb = build_leed_workbook(
        [(facility, [result], leed_row)], load_config().hazards, template_path=template_path
    )

    # The per-facility sheet is a copy of the template; earthquake is row 20.
    ws = wb["X-1"]
    assert ws["I20"].value == "high"
