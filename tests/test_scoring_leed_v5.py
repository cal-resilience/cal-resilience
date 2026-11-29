"""Tests for the LEED v5 scoring module and Excel writer."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.hazards.base import HazardResult
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.excel_writer import build_leed_workbook
from cal_resilience.scoring.leed_v5 import (
    CLASS_1_COLUMN_KEYS,
    LEED_COLUMN_KEYS,
    PLACEHOLDER_COLUMN_KEYS,
    PLACEHOLDER_VALUE,
    apply_adaptive_capacity,
    assess_to_leed_row,
    load_sensitivity_defaults,
    lookup_sensitivity,
)


@pytest.fixture()
def cfg() -> AppConfig:
    return load_config()


@pytest.fixture()
def sensitivity_defaults() -> dict:
    return load_sensitivity_defaults()


@pytest.fixture()
def sacramento_courthouse() -> Facility:
    return Facility(
        bldg_id="SAC-001",
        bldg_name="Downtown Sacramento Building",
        address="100 First St",
        city="Sacramento",
        county="Sacramento",
        property_type="Courthouse",
        construction_year=2005,  # modern; keeps AC = high
        latitude=38.58,
        longitude=-121.49,
    )


@pytest.fixture()
def old_jail() -> Facility:
    return Facility(
        bldg_id="JAIL-001",
        bldg_name="Old Jail",
        address="1 Jail Way",
        city="Anywhere",
        county="Anywhere",
        property_type="Jail",
        construction_year=1920,
        latitude=37.0,
        longitude=-122.0,
    )


@pytest.fixture()
def modular() -> Facility:
    return Facility(
        bldg_id="MOD-001",
        bldg_name="Modular",
        address="1 Modular Rd",
        city="Anywhere",
        county="Anywhere",
        property_type="Modular",
        construction_year=2010,
        latitude=37.0,
        longitude=-122.0,
    )


# --------------------------------------------------------------------------- #
# Sensitivity lookup
# --------------------------------------------------------------------------- #
class TestSensitivity:
    def test_courthouse_heat_is_high(self, sensitivity_defaults: dict) -> None:
        assert lookup_sensitivity(sensitivity_defaults, "Courthouse", "extreme_heat") == "high"

    def test_parking_lot_default_is_low(self, sensitivity_defaults: dict) -> None:
        assert lookup_sensitivity(sensitivity_defaults, "Parking Lot", "drought") == "low"

    def test_unknown_property_uses_toplevel_default(self, sensitivity_defaults: dict) -> None:
        assert lookup_sensitivity(sensitivity_defaults, None, "anything") == "medium"


# --------------------------------------------------------------------------- #
# Adaptive capacity heuristic
# --------------------------------------------------------------------------- #
class TestAdaptiveCapacity:
    def test_modern_courthouse_stays_high(
        self, cfg: AppConfig, sacramento_courthouse: Facility
    ) -> None:
        ac = apply_adaptive_capacity(
            cfg.thresholds.adaptive_capacity_heuristic, sacramento_courthouse
        )
        assert ac == "high"

    def test_pre_1950_building_is_low(self, cfg: AppConfig, old_jail: Facility) -> None:
        ac = apply_adaptive_capacity(cfg.thresholds.adaptive_capacity_heuristic, old_jail)
        assert ac == "low"

    def test_modular_is_low(self, cfg: AppConfig, modular: Facility) -> None:
        ac = apply_adaptive_capacity(cfg.thresholds.adaptive_capacity_heuristic, modular)
        assert ac == "low"


# --------------------------------------------------------------------------- #
# Row assembly
# --------------------------------------------------------------------------- #
def _mock_result(hazard_id: str, current: str, service_life: str) -> HazardResult:
    return HazardResult(
        hazard_id=hazard_id,
        facility_bldg_id="dummy",
        current_score=current,  # type: ignore[arg-type]
        service_life_score=service_life,  # type: ignore[arg-type]
        indicator_results=[],
        risk_class=1,
    )


class TestAssessToLeedRow:
    """v0.1: columns 5-7 emit the placeholder pending Tier 2 data."""

    def test_row_has_all_columns(self, cfg: AppConfig, sacramento_courthouse: Facility) -> None:
        results = [
            _mock_result("extreme_heat", "medium", "high"),
            _mock_result("flooding", "low", "low"),
        ]
        rows = assess_to_leed_row(sacramento_courthouse, results)
        for hid, row in rows.items():
            native_keys = set(LEED_COLUMN_KEYS)
            assert native_keys.issubset(set(row))
            # Class 1 columns are categorical scores.
            for key in CLASS_1_COLUMN_KEYS:
                assert row[key] in {"NA", "low", "medium", "high"}, f"{hid}.{key}={row[key]}"
            # Class 2 columns are placeholders.
            for key in PLACEHOLDER_COLUMN_KEYS:
                assert row[key] == PLACEHOLDER_VALUE, f"{hid}.{key}={row[key]}"

    def test_columns_5_7_are_placeholders_for_every_facility(
        self,
        cfg: AppConfig,
        sacramento_courthouse: Facility,
        old_jail: Facility,
        modular: Facility,
    ) -> None:
        """Sensitivity / Adaptive Capacity / Potential Impact return the
        placeholder regardless of facility era or property type — that's
        the whole point of the v0.1 scope refactor."""
        results = [_mock_result("extreme_heat", "high", "high")]
        for f in (sacramento_courthouse, old_jail, modular):
            row = assess_to_leed_row(f, results)["extreme_heat"]
            assert row["sensitivity"] == PLACEHOLDER_VALUE
            assert row["adaptive_capacity"] == PLACEHOLDER_VALUE
            assert row["potential_impact"] == PLACEHOLDER_VALUE

    def test_risk_equals_service_life_no_modification(
        self, cfg: AppConfig, sacramento_courthouse: Facility, old_jail: Facility
    ) -> None:
        """v0.1 risk = service_life. No sensitivity floor, no
        adaptive-capacity downgrade. Both a modern courthouse and a pre-
        1950 jail with the same service_life return the same risk."""
        results = [_mock_result("extreme_heat", "low", "high")]
        modern = assess_to_leed_row(sacramento_courthouse, results)["extreme_heat"]
        old = assess_to_leed_row(old_jail, results)["extreme_heat"]
        assert modern["risk"] == "high"
        assert old["risk"] == "high"
        assert modern["risk"] == modern["service_life"]
        assert old["risk"] == old["service_life"]

    def test_class_1_columns_unaffected(
        self, cfg: AppConfig, sacramento_courthouse: Facility
    ) -> None:
        """current / service_life / exposure / risk reflect the hazard
        result regardless of the facility's era or property type."""
        results = [
            _mock_result("extreme_heat", "medium", "high"),
            _mock_result("wildfire", "low", "low"),
        ]
        rows = assess_to_leed_row(sacramento_courthouse, results)
        eh = rows["extreme_heat"]
        assert eh["current"] == "medium"
        assert eh["service_life"] == "high"
        assert eh["exposure"] == "medium"
        assert eh["risk"] == "high"
        wf = rows["wildfire"]
        assert wf["current"] == "low"
        assert wf["service_life"] == "low"
        assert wf["exposure"] == "low"
        assert wf["risk"] == "low"

    def test_heuristic_arg_is_accepted_but_ignored(
        self, cfg: AppConfig, sacramento_courthouse: Facility
    ) -> None:
        """Backward compatibility: the deprecated adaptive_capacity_heuristic
        argument is still accepted but does not affect the output."""
        results = [_mock_result("extreme_heat", "medium", "high")]
        with_arg = assess_to_leed_row(
            sacramento_courthouse,
            results,
            cfg.thresholds.adaptive_capacity_heuristic,
        )
        without_arg = assess_to_leed_row(sacramento_courthouse, results)
        assert with_arg == without_arg


# --------------------------------------------------------------------------- #
# Excel writer
# --------------------------------------------------------------------------- #
class TestBuildLeedWorkbook:
    def test_minimal_three_facility_workbook(
        self,
        cfg: AppConfig,
        sacramento_courthouse: Facility,
        old_jail: Facility,
        modular: Facility,
        tmp_path: Path,
    ) -> None:
        facilities = [sacramento_courthouse, old_jail, modular]
        portfolio_results = []
        for f in facilities:
            results = [
                _mock_result("extreme_heat", "medium", "high"),
                _mock_result("flooding", "low", "medium"),
            ]
            leed_row = assess_to_leed_row(f, results)
            portfolio_results.append((f, results, leed_row))

        wb = build_leed_workbook(portfolio_results, cfg.hazards, template_path=None)
        out = tmp_path / "assessment.xlsx"
        wb.save(out)

        # Reload and check the structure
        loaded = openpyxl.load_workbook(out)
        assert "Portfolio Summary" in loaded.sheetnames
        # Three per-facility sheets, whatever their names end up being
        non_summary = [
            n for n in loaded.sheetnames if n not in {"Portfolio Summary", "Ensemble Brackets"}
        ]
        assert len(non_summary) == 3

        summary = loaded["Portfolio Summary"]
        assert summary["A1"].value == "Portfolio Climate Risk Summary"

    def test_facility_sheet_exposes_eht_in_header(
        self,
        cfg: AppConfig,
        sacramento_courthouse: Facility,
        tmp_path: Path,
    ) -> None:
        """The per-facility sheet must surface the Extreme Heat Threshold.

        Prototype run 001 flagged that users could not tell what the
        ``high`` service-life score was anchored to; this test locks in
        that the EHT lives near the top of each sheet.
        """
        from cal_resilience.hazards.base import IndicatorResult

        result = HazardResult(
            hazard_id="extreme_heat",
            facility_bldg_id=sacramento_courthouse.bldg_id,
            current_score="medium",
            service_life_score="high",
            indicator_results=[
                IndicatorResult(
                    indicator_name="days_above_threshold",
                    horizon_id="baseline",
                    value=7.3,
                    units="days_per_year",
                    source_metadata={"eht_f": 101.9},
                )
            ],
            risk_class=1,
            notes="EHT=101.9 °F (98th percentile of 1961-1990 tasmax)",
        )
        leed_row = assess_to_leed_row(sacramento_courthouse, [result])
        wb = build_leed_workbook(
            [(sacramento_courthouse, [result], leed_row)], cfg.hazards, template_path=None
        )
        out = tmp_path / "facility.xlsx"
        wb.save(out)

        loaded = openpyxl.load_workbook(out)
        sheet_name = next(
            n for n in loaded.sheetnames if n not in {"Portfolio Summary", "Ensemble Brackets"}
        )
        ws = loaded[sheet_name]

        # The sheet shows the header banner.
        assert ws["A1"].value == "LEED v5 Climate Resilience Assessment"

        # Every "About this facility" row should be <label, value> in A/B.
        header_cells = {
            ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value
            for r in range(3, 20)
            if ws.cell(row=r, column=1).value
        }
        assert header_cells.get("Building ID") == sacramento_courthouse.bldg_id
        assert header_cells.get("County") == sacramento_courthouse.county
        eht_label = next(k for k in header_cells if k and "Extreme Heat Threshold" in k)
        assert "101.9" in header_cells[eht_label]
        assert "°F" in header_cells[eht_label]

    def test_placeholder_columns_render_distinctively(
        self,
        cfg: AppConfig,
        sacramento_courthouse: Facility,
        tmp_path: Path,
    ) -> None:
        """Sensitivity / Adaptive Capacity / Potential Impact cells must
        render with the placeholder string and italic-grey font so a
        reader visually distinguishes them from low/medium/high scores."""
        results = [_mock_result("extreme_heat", "medium", "high")]
        leed_row = assess_to_leed_row(sacramento_courthouse, results)
        wb = build_leed_workbook(
            [(sacramento_courthouse, results, leed_row)], cfg.hazards, template_path=None
        )
        out = tmp_path / "placeholder.xlsx"
        wb.save(out)

        loaded = openpyxl.load_workbook(out)
        sheet_name = next(
            n for n in loaded.sheetnames if n not in {"Portfolio Summary", "Ensemble Brackets"}
        )
        ws = loaded[sheet_name]

        # Find the column index for each LEED key and the row for extreme_heat.
        header_row = next(r for r in range(1, 50) if ws.cell(row=r, column=1).value == "Hazard")
        col_idx = {ws.cell(row=header_row, column=j).value: j for j in range(1, ws.max_column + 1)}
        eh_row = next(
            r
            for r in range(header_row + 1, ws.max_row + 1)
            if ws.cell(row=r, column=1).value
            and "Extreme Heat" in str(ws.cell(row=r, column=1).value)
        )

        for placeholder_key in PLACEHOLDER_COLUMN_KEYS:
            j = col_idx[placeholder_key]
            cell = ws.cell(row=eh_row, column=j)
            assert cell.value == PLACEHOLDER_VALUE, f"{placeholder_key}={cell.value!r}"
            # Italic font is the visual signal for placeholder cells.
            assert cell.font.italic is True, f"{placeholder_key} not italic"

    def test_minimal_sheet_renders_overlay_range_column(
        self,
        cfg: AppConfig,
        sacramento_courthouse: Facility,
        tmp_path: Path,
    ) -> None:
        """The 5/95 'very likely range' overlay column must appear on the
        minimal stand-alone sheet between the primary likely-range
        bracket and the agreement column. Pattern A hazards (drought
        and the cold/heat/wind triad) populate it with a category
        triplet; deterministic-categorical hazards render '—'."""
        # Build a HazardResult with overlay scores populated -- mimics
        # what the live drought / extreme_heat hazards now emit.
        ensemble_hr = HazardResult(
            hazard_id="extreme_heat",
            facility_bldg_id=sacramento_courthouse.bldg_id,
            current_score="medium",
            service_life_score="high",
            indicator_results=[],
            risk_class=1,
            current_score_p17="low",
            current_score_p83="medium",
            service_life_score_p17="medium",
            service_life_score_p83="high",
            current_score_p5="low",
            current_score_p95="high",
            service_life_score_p5="medium",
            service_life_score_p95="high",
            ensemble_agreement={},
        )
        # A deterministic-categorical hazard with no overlay populated
        # -- p5/p95 stay None and the cell renders '—'.
        det_hr = _mock_result("wildfire", "high", "high")

        results = [ensemble_hr, det_hr]
        leed_row = assess_to_leed_row(sacramento_courthouse, results)
        wb = build_leed_workbook(
            [(sacramento_courthouse, results, leed_row)],
            cfg.hazards,
            template_path=None,
        )
        out = tmp_path / "overlay.xlsx"
        wb.save(out)

        loaded = openpyxl.load_workbook(out)
        sheet_name = next(
            n for n in loaded.sheetnames if n not in {"Portfolio Summary", "Ensemble Brackets"}
        )
        ws = loaded[sheet_name]

        header_row = next(r for r in range(1, 50) if ws.cell(row=r, column=1).value == "Hazard")
        col_idx = {ws.cell(row=header_row, column=j).value: j for j in range(1, ws.max_column + 1)}

        # Both the primary and overlay range columns are present, with
        # overlay between primary and agreement.
        assert "ensemble_range" in col_idx
        assert "overlay_range" in col_idx
        assert "ensemble_agreement" in col_idx
        assert col_idx["ensemble_range"] < col_idx["overlay_range"] < col_idx["ensemble_agreement"]

        # Extreme heat (Pattern A) renders the populated overlay triplet.
        eh_row = next(
            r
            for r in range(header_row + 1, ws.max_row + 1)
            if ws.cell(row=r, column=1).value
            and "Extreme Heat" in str(ws.cell(row=r, column=1).value)
        )
        eh_overlay = ws.cell(row=eh_row, column=col_idx["overlay_range"]).value
        assert eh_overlay == "[medium, high, high]", f"got {eh_overlay!r}"

        # Wildfire (deterministic-categorical) renders the em-dash placeholder.
        wf_row = next(
            r
            for r in range(header_row + 1, ws.max_row + 1)
            if ws.cell(row=r, column=1).value and "Wildfire" in str(ws.cell(row=r, column=1).value)
        )
        wf_overlay = ws.cell(row=wf_row, column=col_idx["overlay_range"]).value
        assert wf_overlay == "—", f"got {wf_overlay!r}"

    def test_ensemble_brackets_sheet_is_written_at_index_1(
        self,
        cfg: AppConfig,
        sacramento_courthouse: Facility,
        old_jail: Facility,
        tmp_path: Path,
    ) -> None:
        """The cross-portfolio Ensemble Brackets sheet must be present
        immediately after Portfolio Summary, carry one row per
        (facility, hazard) cross-product, and surface both the primary
        and overlay brackets even in template mode where the per-facility
        sheets do not."""
        facilities = [sacramento_courthouse, old_jail]
        portfolio_results = []
        for f in facilities:
            # Pattern A hazard with overlay populated.
            eh = HazardResult(
                hazard_id="extreme_heat",
                facility_bldg_id=f.bldg_id,
                current_score="medium",
                service_life_score="high",
                indicator_results=[],
                risk_class=1,
                current_score_p17="low",
                current_score_p83="medium",
                service_life_score_p17="medium",
                service_life_score_p83="high",
                current_score_p5="low",
                current_score_p95="high",
                service_life_score_p5="medium",
                service_life_score_p95="high",
                ensemble_agreement={},
            )
            # Deterministic-categorical hazard -- no overlay.
            wf = _mock_result("wildfire", "low", "low")
            leed_row = assess_to_leed_row(f, [eh, wf])
            portfolio_results.append((f, [eh, wf], leed_row))

        wb = build_leed_workbook(portfolio_results, cfg.hazards, template_path=None)
        out = tmp_path / "brackets.xlsx"
        wb.save(out)

        loaded = openpyxl.load_workbook(out)
        # The new sheet exists and sits immediately after Portfolio Summary.
        assert "Ensemble Brackets" in loaded.sheetnames
        assert loaded.sheetnames.index("Ensemble Brackets") == 1
        assert loaded.sheetnames.index("Portfolio Summary") == 0

        ws = loaded["Ensemble Brackets"]
        # Header row at row 4 (rows 1-3 are title + caption).
        header_row = next(r for r in range(1, 10) if ws.cell(row=r, column=1).value == "bldg_id")
        col_idx = {ws.cell(row=header_row, column=j).value: j for j in range(1, ws.max_column + 1)}
        for h in (
            "bldg_id",
            "bldg_name",
            "hazard",
            "service_life",
            "ensemble_range",
            "overlay_range",
            "ensemble_agreement",
        ):
            assert h in col_idx, f"missing column {h!r}"

        # One row per (facility, hazard) cross-product = 2 facilities x 2 hazards.
        data_rows = [
            r for r in range(header_row + 1, ws.max_row + 1) if ws.cell(row=r, column=1).value
        ]
        assert len(data_rows) == 4

        # Pattern A row carries the populated overlay triplet; deterministic
        # row carries the em-dash placeholder.
        rows_by_bldg_hazard = {
            (
                ws.cell(row=r, column=col_idx["bldg_id"]).value,
                str(ws.cell(row=r, column=col_idx["hazard"]).value),
            ): r
            for r in data_rows
        }
        sac_eh = rows_by_bldg_hazard[(sacramento_courthouse.bldg_id, "Extreme Heat")]
        assert ws.cell(row=sac_eh, column=col_idx["overlay_range"]).value == "[medium, high, high]"
        sac_wf = rows_by_bldg_hazard[(sacramento_courthouse.bldg_id, "Wildfire")]
        assert ws.cell(row=sac_wf, column=col_idx["overlay_range"]).value == "—"
