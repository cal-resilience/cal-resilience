"""The Indicator Bands sheet lists only bands that can set a category.

config/thresholds.yaml also holds bands for planned or reported indicators
(hectares_burned, smoke_days, the snowpack companion ...). Listed in the
workbook legend they read as scored, so the sheet leaves them out.
"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

from cal_resilience.config import load_config
from cal_resilience.scoring.excel_writer import (
    NOT_SCORED_THRESHOLD_BLOCKS,
    _write_indicator_bands_sheet,
)

REPO = Path(__file__).resolve().parents[1]


def _rows() -> set[tuple[str, str]]:
    cfg = load_config(REPO / "config")
    wb = Workbook()
    _write_indicator_bands_sheet(wb, cfg.thresholds, cfg.hazards)
    ws = wb["Indicator Bands"]
    leed_to_id = {h.leed_name: hid for hid, h in cfg.hazards.hazards.items()}
    return {
        (leed_to_id.get(r[0], r[0]), r[1])
        for r in ws.iter_rows(min_row=5, values_only=True)
        if r[1] is not None
    }


def _hazard_sources() -> str:
    return "".join(p.read_text() for p in (REPO / "cal_resilience" / "hazards").glob("*.py"))


class TestIndicatorBandsSheet:
    def test_unscored_blocks_are_left_out(self) -> None:
        rows = _rows()
        for pair in NOT_SCORED_THRESHOLD_BLOCKS:
            assert pair not in rows, pair

    def test_scored_indicators_are_listed(self) -> None:
        rows = _rows()
        for pair in [
            ("drought", "spei_drought_fraction_12mo"),
            ("wildfire", "fhsz_class"),
            ("wildfire", "near_field_exposure_500m"),
            ("wildfire", "compound_fire_weather_days"),
            ("flooding", "fema_sfha_coastal_vve"),
            ("flooding", "fema_sfha_riverine_ae"),
            ("high_wind", "annual_max_daily_wind"),
            ("water_supply_drought", "annual_runoff_deficit"),
            ("water_supply_drought", "groundwater_sustainability"),
        ]:
            assert pair in rows, pair

    def test_every_listed_band_names_an_indicator_the_code_emits(self) -> None:
        # Catches a new threshold block for an indicator no assessor computes:
        # it must be added to NOT_SCORED_THRESHOLD_BLOCKS or implemented.
        src = _hazard_sources()
        missing = sorted(ind for _, ind in _rows() if f'"{ind}"' not in src)
        assert missing == []

    def test_the_skip_list_names_real_blocks(self) -> None:
        # A stale entry would hide nothing and mislead the reader of the list.
        th = load_config(REPO / "config").thresholds.thresholds
        for hazard_id, indicator in NOT_SCORED_THRESHOLD_BLOCKS:
            assert indicator in (th.get(hazard_id) or {}), (hazard_id, indicator)
