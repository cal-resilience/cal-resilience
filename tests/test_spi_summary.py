"""Portfolio-level summary analytics (proposal 0006 capability 4).

Covers ``cal_resilience.analytics.spi_summary`` — per-hazard distribution
roll-ups grouped by a facility dimension (agency / county / property-type /
all), the count/percent maths, the no-composite-score invariant, and the
console/CSV renderers — plus a CLI smoke of ``analyze agency-dashboard`` with
the pipeline mocked.
"""

from __future__ import annotations

import csv

import pytest
from typer.testing import CliRunner

from cal_resilience.analytics import spi_summary
from cal_resilience.cli import app
from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment
from cal_resilience.portfolio.schema import Facility


def _facility(name: str, *, agency: str, county: str, ptype: str) -> Facility:
    return Facility(
        bldg_id=name,
        bldg_name=name,
        address="a",
        city="c",
        county=county,
        organization=agency,
        property_type=ptype,
        latitude=38.0,
        longitude=-121.0,
    )


def _assessment(
    facilities: list[tuple[Facility, dict[str, str]]],
) -> PortfolioAssessment:
    """Build a synthetic PortfolioAssessment from (Facility, {hazard: level}).

    Each level is written to both horizons so the horizon tests can override.
    """
    fas = []
    for fac, scores in facilities:
        leed_row = {h: {"service_life": lvl, "current": lvl} for h, lvl in scores.items()}
        fas.append(FacilityAssessment(facility=fac, hazard_results=[], leed_row=leed_row))
    return PortfolioAssessment(facilities=fas, scenario="ssp3-7.0", horizons=[])


def _sample() -> PortfolioAssessment:
    # Two agencies, two counties, two property types.
    return _assessment(
        [
            (
                _facility("A1", agency="DSH", county="Napa", ptype="Office"),
                {"wildfire": "high", "drought": "low"},
            ),
            (
                _facility("A2", agency="DSH", county="Napa", ptype="Jail"),
                {"wildfire": "high", "drought": "medium"},
            ),
            (
                _facility("A3", agency="DSH", county="Solano", ptype="Office"),
                {"wildfire": "low", "drought": "high"},
            ),
            (
                _facility("B1", agency="CDCR", county="Solano", ptype="Jail"),
                {"wildfire": "medium", "drought": "high"},
            ),
        ]
    )


# --------------------------------------------------------------------------- #
# distribution
# --------------------------------------------------------------------------- #
class TestDistribution:
    def test_agency_counts_and_percent(self) -> None:
        rows = spi_summary.distribution(_sample(), by="agency")
        by_key = {(r.group, r.hazard): r for r in rows}
        dsh_wf = by_key[("DSH", "wildfire")]
        assert dsh_wf.total == 3
        assert dsh_wf.count("high") == 2 and dsh_wf.count("low") == 1
        assert dsh_wf.pct("high") == pytest.approx(200 / 3)
        cdcr_wf = by_key[("CDCR", "wildfire")]
        assert cdcr_wf.total == 1 and cdcr_wf.count("medium") == 1

    def test_every_row_is_a_single_hazard_no_composite(self) -> None:
        rows = spi_summary.distribution(_sample(), by="all")
        # One group ("all"), one row per hazard, each total == portfolio size.
        assert {r.group for r in rows} == {"all"}
        assert sorted(r.hazard for r in rows) == ["drought", "wildfire"]
        assert all(r.total == 4 for r in rows)
        # No row aggregates across hazards: level counts sum to the group total.
        for r in rows:
            assert sum(r.counts.values()) == r.total

    def test_group_by_county_and_property_type(self) -> None:
        counties = {r.group for r in spi_summary.distribution(_sample(), by="county")}
        assert counties == {"Napa", "Solano"}
        types = {r.group for r in spi_summary.distribution(_sample(), by="property-type")}
        assert types == {"Office", "Jail"}

    def test_missing_hazard_counts_as_na(self) -> None:
        assessment = _assessment(
            [
                (_facility("A", agency="DSH", county="Napa", ptype="Office"), {"wildfire": "high"}),
                (_facility("B", agency="DSH", county="Napa", ptype="Office"), {"drought": "low"}),
            ]
        )
        rows = {(r.group, r.hazard): r for r in spi_summary.distribution(assessment, by="agency")}
        # B has no wildfire → counted NA, not dropped; total stays the group size.
        assert rows[("DSH", "wildfire")].total == 2
        assert rows[("DSH", "wildfire")].count("high") == 1
        assert rows[("DSH", "wildfire")].count("NA") == 1

    def test_horizon_current_vs_service_life(self) -> None:
        fac = _facility("A", agency="DSH", county="Napa", ptype="Office")
        leed = {"drought": {"current": "low", "service_life": "high"}}
        assessment = PortfolioAssessment(
            facilities=[FacilityAssessment(facility=fac, hazard_results=[], leed_row=leed)],
            scenario="ssp3-7.0",
            horizons=[],
        )
        sl = spi_summary.distribution(assessment, by="all", horizon="service_life")[0]
        cur = spi_summary.distribution(assessment, by="all", horizon="current")[0]
        assert sl.count("high") == 1 and cur.count("low") == 1

    def test_unknown_dimension_and_horizon_raise(self) -> None:
        with pytest.raises(ValueError, match="group dimension"):
            spi_summary.distribution(_sample(), by="nonsense")
        with pytest.raises(ValueError, match="horizon"):
            spi_summary.distribution(_sample(), horizon="nonsense")


# --------------------------------------------------------------------------- #
# renderers
# --------------------------------------------------------------------------- #
def test_render_table_shape() -> None:
    table = spi_summary.render_table(spi_summary.distribution(_sample(), by="agency"), by="agency")
    lines = table.splitlines()
    assert lines[0].split()[:3] == ["agency", "hazard", "n"]
    assert "%high" in lines[0]
    assert any("DSH" in ln and "wildfire" in ln for ln in lines[1:])


def test_write_csv_roundtrip(tmp_path) -> None:
    rows = spi_summary.distribution(_sample(), by="agency")
    out = spi_summary.write_csv(rows, tmp_path / "roll.csv", by="agency")
    got = list(csv.DictReader(out.open()))
    dsh_wf = next(r for r in got if r["agency"] == "DSH" and r["hazard"] == "wildfire")
    assert dsh_wf["n_facilities"] == "3" and dsh_wf["n_high"] == "2"
    assert dsh_wf["pct_high"] == "66.7"
    # No composite column — only per-hazard fields.
    assert "composite" not in " ".join(got[0].keys()).lower()


# --------------------------------------------------------------------------- #
# CLI smoke — pipeline mocked, no Cal-Adapt access
# --------------------------------------------------------------------------- #
class _FakePipeline:
    def __init__(self, cfg) -> None:
        self.cfg = cfg

    def assess_portfolio(self, portfolio, *, scenario=None, hazards=None):
        return _sample()


def test_cli_agency_dashboard(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("cal_resilience.cli.Pipeline", _FakePipeline)
    out_csv = tmp_path / "dash.csv"
    result = CliRunner().invoke(
        app,
        [
            "analyze",
            "agency-dashboard",
            "--portfolio",
            "spi",
            "--agency",
            "DSH",
            "-o",
            str(out_csv),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Per-hazard exposure by agency" in result.output
    assert "not a composite score" in result.output
    assert out_csv.exists()


def test_cli_portfolio_summary_by_county(monkeypatch) -> None:
    monkeypatch.setattr("cal_resilience.cli.Pipeline", _FakePipeline)
    result = CliRunner().invoke(
        app,
        ["analyze", "portfolio-summary", "--portfolio", "spi", "--agency", "DSH", "--by", "county"],
    )
    assert result.exit_code == 0, result.output
    assert "by county" in result.output
