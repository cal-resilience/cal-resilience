"""The workbook must bound its sheet count (#240).

The statewide run produced `statewide_default_assessment.xlsx` with **26,209
sheets** -- three summary sheets and one per facility -- at 72 MB, 39 s to open
read-only with openpyxl and impractical in Excel. Nobody pages through 26,206
tabs to find a building.

The per-facility sheet is the right shape for what the LEED workbook IS: a
per-building deliverable. So this bounds it rather than removing it, and the
requirement that matters is that the omission is STATED. A workbook silently
containing a subset looks complete, which is worse than one that is honestly
large.
"""

from __future__ import annotations

import openpyxl
import pytest

from cal_resilience.config import load_config
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.excel_writer import (
    DEFAULT_MAX_FACILITY_SHEETS,
    build_leed_workbook,
)

#: Always written. "Water Supply" is deliberately absent: that sheet is omitted
#: when no facility carries a water-supply result, which is the case for these
#: minimal fixtures. Asserting on it here would test the fixture, not the cap.
SUMMARY_SHEETS = {"Portfolio Summary", "Ensemble Brackets"}
#: Every sheet the writer may produce that is not per-facility.
ALL_SUMMARY_SHEETS = SUMMARY_SHEETS | {"Water Supply"}


def _payload(n: int):
    """n facilities with a minimal but valid leed_row."""
    out = []
    for i in range(n):
        facility = Facility(
            bldg_id=f"F-{i:04d}",
            bldg_name=f"Building {i}",
            address="1 Test Way",
            city="Testville",
            county="Los Angeles",
            latitude=34.05,
            longitude=-118.25,
        )
        out.append((facility, [], {"drought": {"risk": "high"}}))
    return out


@pytest.fixture(scope="module")
def hazards_config():
    return load_config().hazards


def _facility_sheets(wb) -> list[str]:
    return [n for n in wb.sheetnames if n not in ALL_SUMMARY_SHEETS]


class TestUnderTheCap:
    def test_every_facility_gets_a_sheet(self, hazards_config) -> None:
        wb = build_leed_workbook(_payload(5), hazards_config, max_facility_sheets=10)
        assert len(_facility_sheets(wb)) == 5

    def test_no_omission_notice_is_written(self, hazards_config) -> None:
        """The notice must not appear when nothing was omitted -- a permanent
        caveat is one nobody reads."""
        wb = build_leed_workbook(_payload(5), hazards_config, max_facility_sheets=10)
        assert wb["Portfolio Summary"]["A3"].value is None

    def test_exactly_at_the_cap_still_writes_sheets(self, hazards_config) -> None:
        """Off-by-one here silently drops every sheet for a portfolio sized
        exactly at the limit."""
        wb = build_leed_workbook(_payload(4), hazards_config, max_facility_sheets=4)
        assert len(_facility_sheets(wb)) == 4


class TestOverTheCap:
    def test_facility_sheets_are_omitted(self, hazards_config) -> None:
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=4)
        assert _facility_sheets(wb) == []

    def test_all_or_nothing_never_a_silent_subset(self, hazards_config) -> None:
        """Writing the first N would produce a workbook that looks complete and
        is not. Either every facility has a sheet or none does."""
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=4)
        assert len(_facility_sheets(wb)) in (0, 12)

    def test_the_summary_sheets_still_carry_everyone(self, hazards_config) -> None:
        """The whole justification for omitting: the data is still here."""
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=4)
        assert set(wb.sheetnames) >= SUMMARY_SHEETS
        assert "12" in str(wb["Portfolio Summary"]["A2"].value)

    def test_the_omission_is_stated_with_the_count(self, hazards_config) -> None:
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=4)
        note = wb["Portfolio Summary"]["A3"].value
        assert note and "omitted" in note.lower()
        assert "12" in note

    def test_the_notice_says_where_the_data_is(self, hazards_config) -> None:
        """A caveat that does not say what to do instead is just an apology."""
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=4)
        note = wb["Portfolio Summary"]["A3"].value
        assert "summary-csv" in note or "summary sheets" in note

    def test_the_hazard_table_is_not_overwritten_by_the_notice(self, hazards_config) -> None:
        """The notice takes a row, so the header shifts. If it did not, the
        notice would land on top of the table."""
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=4)
        ws = wb["Portfolio Summary"]
        assert ws["A5"].value == "Hazard"
        assert ws["A6"].value is not None  # first hazard row present


class TestTheCapCanBeDisabled:
    def test_none_writes_every_sheet(self, hazards_config) -> None:
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=None)
        assert len(_facility_sheets(wb)) == 12
        assert wb["Portfolio Summary"]["A3"].value is None

    def test_the_default_is_a_real_bound(self) -> None:
        """A default so high it never fires would leave the statewide case
        broken while looking fixed."""
        assert 0 < DEFAULT_MAX_FACILITY_SHEETS < 26206


class TestRoundTrip:
    def test_a_capped_workbook_opens_cleanly(self, hazards_config, tmp_path) -> None:
        wb = build_leed_workbook(_payload(12), hazards_config, max_facility_sheets=4)
        path = tmp_path / "capped.xlsx"
        wb.save(path)
        reopened = openpyxl.load_workbook(path)
        assert set(reopened.sheetnames) >= SUMMARY_SHEETS
