"""Unit tests for the helper functions in ``cal_resilience.scoring.excel_writer``.

The end-to-end ``build_leed_workbook`` smoke is covered by
``tests/test_scoring_leed_v5.py::TestBuildLeedWorkbook``. This file
covers the smaller helpers that don't get direct exercise there:

* ``_safe_sheet_title`` — Excel sheet-name sanitisation + collision
  disambiguation,
* ``_collect_location_thresholds`` — extreme-heat threshold
  extraction from indicator metadata,
* ``_write_wildfire_near_field_diagnostic`` — the per-tier detail
  table that surfaces when wildfire's ``near_field_exposure_500m``
  indicator carries ``near_field_per_tier`` metadata.
"""

from __future__ import annotations

import pytest
from openpyxl import Workbook

from cal_resilience.hazards.base import HazardResult, IndicatorResult
from cal_resilience.scoring.excel_writer import (
    PLACEHOLDER_FILL,
    PLACEHOLDER_FONT,
    SCORE_FILLS,
    _collect_location_thresholds,
    _safe_sheet_title,
    _write_wildfire_near_field_diagnostic,
)

# ---------------------------------------------------------------------------
# _safe_sheet_title — Excel sheet-name sanitisation
# ---------------------------------------------------------------------------


def test_safe_sheet_title_passes_simple_string_through() -> None:
    used: set[str] = set()
    assert _safe_sheet_title("Sacramento", used) == "Sacramento"
    assert "Sacramento" in used


def test_safe_sheet_title_strips_invalid_excel_characters() -> None:
    used: set[str] = set()
    # Excel disallows: [ ] : * ? / \ and treats spaces awkwardly in some contexts.
    title = _safe_sheet_title("Sac/[fac*]?:", used)
    assert "/" not in title
    assert "[" not in title and "]" not in title
    assert "*" not in title and "?" not in title
    assert ":" not in title


def test_safe_sheet_title_truncates_to_28_chars_for_collision_room() -> None:
    """Titles get truncated to 28 chars so the ``_2`` / ``_3`` suffix fits."""
    used: set[str] = set()
    long_title = "X" * 50
    title = _safe_sheet_title(long_title, used)
    assert len(title) <= 28


def test_safe_sheet_title_disambiguates_collisions() -> None:
    used: set[str] = set()
    a = _safe_sheet_title("SITE-07", used)
    b = _safe_sheet_title("SITE-07", used)
    c = _safe_sheet_title("SITE-07", used)
    assert a == "SITE-07"
    assert b == "SITE-07_2"
    assert c == "SITE-07_3"
    assert {a, b, c} == used


def test_safe_sheet_title_falls_back_to_sheet_for_empty_input() -> None:
    used: set[str] = set()
    # Pure-invalid input collapses to the empty string after the filter, so
    # the fallback "Sheet" name is used.
    title = _safe_sheet_title(r"[]:*?/\ ", used)
    assert title == "Sheet"


def test_safe_sheet_title_collision_with_excel_31_char_limit() -> None:
    """The disambiguator must respect Excel's 31-char hard limit."""
    used: set[str] = set()
    long_title = "Y" * 30
    a = _safe_sheet_title(long_title, used)
    b = _safe_sheet_title(long_title, used)
    assert len(a) <= 31
    assert len(b) <= 31


# ---------------------------------------------------------------------------
# _collect_location_thresholds — extreme heat threshold extraction
# ---------------------------------------------------------------------------


def _make_extreme_heat_result(*, eht_f: float | None) -> HazardResult:
    """Build a tiny extreme_heat HazardResult carrying the EHT in metadata."""
    metadata = {"eht_f": eht_f} if eht_f is not None else {}
    return HazardResult(
        hazard_id="extreme_heat",
        facility_bldg_id="TEST-001",
        current_score="medium",
        service_life_score="high",
        indicator_results=[
            IndicatorResult(
                indicator_name="days_above_threshold",
                horizon_id="baseline",
                value=7.3,
                units="days_per_year",
                source_metadata=metadata,
            )
        ],
        risk_class=1,
    )


def test_collect_thresholds_extracts_extreme_heat_eht() -> None:
    rows = _collect_location_thresholds([_make_extreme_heat_result(eht_f=101.9)])
    assert len(rows) == 1
    label, value = rows[0]
    assert "Extreme Heat Threshold" in label
    assert "101.9" in value
    assert "°F" in value


def test_collect_thresholds_returns_empty_when_no_extreme_heat() -> None:
    rows = _collect_location_thresholds(
        [
            HazardResult(
                hazard_id="flooding",
                facility_bldg_id="TEST-001",
                current_score="low",
                service_life_score="medium",
                indicator_results=[],
                risk_class=1,
            )
        ]
    )
    assert rows == []


def test_collect_thresholds_returns_empty_when_eht_missing() -> None:
    """Extreme heat result with no eht_f in metadata - silently dropped."""
    rows = _collect_location_thresholds([_make_extreme_heat_result(eht_f=None)])
    assert rows == []


def test_collect_thresholds_picks_first_eht_when_multiple_indicators() -> None:
    """A hazard may have multiple indicators - extract from first one with eht_f."""
    result = HazardResult(
        hazard_id="extreme_heat",
        facility_bldg_id="TEST-001",
        current_score="medium",
        service_life_score="high",
        indicator_results=[
            IndicatorResult(
                indicator_name="other_indicator",
                horizon_id="baseline",
                value=0.0,
                units=None,
                source_metadata={},  # no eht_f here
            ),
            IndicatorResult(
                indicator_name="days_above_threshold",
                horizon_id="baseline",
                value=7.3,
                units="days_per_year",
                source_metadata={"eht_f": 95.5},
            ),
        ],
        risk_class=1,
    )
    rows = _collect_location_thresholds([result])
    assert len(rows) == 1
    assert "95.5" in rows[0][1]


# ---------------------------------------------------------------------------
# _write_wildfire_near_field_diagnostic — per-tier detail table
# ---------------------------------------------------------------------------


def _make_wildfire_with_near_field(per_ring: list[dict]) -> HazardResult:
    return HazardResult(
        hazard_id="wildfire",
        facility_bldg_id="TEST-001",
        current_score="medium",
        service_life_score="medium",
        indicator_results=[
            IndicatorResult(
                indicator_name="near_field_exposure_500m",
                horizon_id="baseline",
                value=0.42,
                units="score",
                source_metadata={"near_field_per_tier": per_ring},
            )
        ],
        risk_class=1,
    )


def test_wildfire_diagnostic_skipped_when_no_wildfire_result() -> None:
    """No wildfire hazard in the list - the diagnostic block isn't written."""
    wb = Workbook()
    ws = wb.active
    other = HazardResult(
        hazard_id="extreme_heat",
        facility_bldg_id="TEST-001",
        current_score="low",
        service_life_score="low",
        indicator_results=[],
        risk_class=1,
    )
    _write_wildfire_near_field_diagnostic(ws, [other], start_row=20)
    # Nothing should have been written at row 20.
    assert ws.cell(row=20, column=1).value is None


def test_wildfire_diagnostic_skipped_when_no_near_field_metadata() -> None:
    """Wildfire result without near_field_per_tier metadata - skip silently."""
    wb = Workbook()
    ws = wb.active
    wf = HazardResult(
        hazard_id="wildfire",
        facility_bldg_id="TEST-001",
        current_score="low",
        service_life_score="low",
        indicator_results=[
            IndicatorResult(
                indicator_name="fhsz_class",
                horizon_id="baseline",
                value="moderate",
                units=None,
                source_metadata={},  # no near_field_per_tier
            )
        ],
        risk_class=1,
    )
    _write_wildfire_near_field_diagnostic(ws, [wf], start_row=20)
    assert ws.cell(row=20, column=1).value is None


def test_wildfire_diagnostic_writes_per_tier_table() -> None:
    per_ring = [
        {
            "id": "ring_0_1km",
            "inner_km": 0.0,
            "outer_km": 1.0,
            "weight": 0.5,
            "area_fractions": {
                "very_high": 0.10,
                "high": 0.20,
                "moderate": 0.30,
                "non_classified": 0.40,
            },
            "ring_contribution": 0.123,
        },
        {
            "id": "ring_1_5km",
            "inner_km": 1.0,
            "outer_km": 5.0,
            "weight": 0.5,
            "area_fractions": {
                "very_high": 0.05,
                "high": 0.10,
                "moderate": 0.25,
                "non_classified": 0.60,
            },
            "ring_contribution": 0.087,
        },
    ]
    wb = Workbook()
    ws = wb.active

    _write_wildfire_near_field_diagnostic(
        ws, [_make_wildfire_with_near_field(per_ring)], start_row=20
    )

    # Title at start_row.
    assert "Wildfire exposure detail" in str(ws.cell(row=20, column=1).value)

    # Note row (start_row + 1) cites the score.
    note = str(ws.cell(row=21, column=1).value)
    assert "0.420" in note or "0.42" in note  # the formatted score

    # Header row at start_row + 3.
    header_row = 23
    assert ws.cell(row=header_row, column=1).value == "tier"
    assert ws.cell(row=header_row, column=2).value == "inner_m"
    assert ws.cell(row=header_row, column=4).value == "weight"
    assert ws.cell(row=header_row, column=9).value == "tier_contribution"

    # First data row.
    first_data_row = header_row + 1
    assert ws.cell(row=first_data_row, column=1).value == "ring_0_1km"
    assert ws.cell(row=first_data_row, column=2).value == 0.0
    assert ws.cell(row=first_data_row, column=3).value == 1000.0  # metres
    assert ws.cell(row=first_data_row, column=5).value == pytest.approx(0.10)
    assert ws.cell(row=first_data_row, column=8).value == pytest.approx(0.40)
    assert ws.cell(row=first_data_row, column=9).value == pytest.approx(0.123)

    # Second data row.
    second_data_row = first_data_row + 1
    assert ws.cell(row=second_data_row, column=1).value == "ring_1_5km"


def test_wildfire_diagnostic_handles_missing_area_fractions() -> None:
    """Defensive: if a ring lacks area_fractions, default to 0.0 per class."""
    per_ring = [
        {
            "id": "ring_0_1km",
            "inner_km": 0.0,
            "outer_km": 1.0,
            "weight": 1.0,
            "area_fractions": None,  # absent
            "ring_contribution": 0.0,
        }
    ]
    wb = Workbook()
    ws = wb.active
    _write_wildfire_near_field_diagnostic(
        ws, [_make_wildfire_with_near_field(per_ring)], start_row=20
    )
    first_data_row = 24  # title + note + blank + header + 1 data row
    # All four class fractions default to 0.0 when area_fractions is None.
    assert ws.cell(row=first_data_row, column=5).value == 0.0
    assert ws.cell(row=first_data_row, column=6).value == 0.0
    assert ws.cell(row=first_data_row, column=7).value == 0.0
    assert ws.cell(row=first_data_row, column=8).value == 0.0


# ---------------------------------------------------------------------------
# Module-level constants — sanity
# ---------------------------------------------------------------------------


def test_score_fills_cover_all_categories() -> None:
    assert set(SCORE_FILLS) == {"NA", "low", "medium", "high"}


def test_placeholder_fill_and_font_are_distinct_from_score_fills() -> None:
    """Placeholder cells must look different from low/medium/high cells."""
    assert PLACEHOLDER_FILL is not SCORE_FILLS["low"]
    assert PLACEHOLDER_FONT.italic is True
