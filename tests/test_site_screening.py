"""Point-based site-selection ranking (v0.1.5 prototype).

Covers ``cal_resilience.analytics.site_screening`` — the high-risk-flag-count
ranking (a tally, not a composite score), the ``rank_by`` single-hazard
override, the ``service_life`` / ``current`` score basis, and the console/CSV
renderers — plus a CLI smoke of ``screen-sites`` with the pipeline mocked.
"""

from __future__ import annotations

import csv

import pytest
from typer.testing import CliRunner

from cal_resilience.analytics import site_screening
from cal_resilience.cli import app
from cal_resilience.hazards.base import HazardResult, IndicatorResult
from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment
from cal_resilience.portfolio.schema import Facility


def _facility(name: str, county: str = "c") -> Facility:
    return Facility(
        bldg_id=name,
        bldg_name=name,
        address="a",
        city="c",
        county=county,
        latitude=38.0,
        longitude=-121.0,
    )


def _hresult(
    hazard_id: str,
    level: str,
    *,
    bldg_id: str,
    horizon_invariant: bool = False,
    coastal_connectivity: str | None = None,
) -> HazardResult:
    """A minimal HazardResult carrying the ``source_metadata`` flags the ranking
    reads: ``horizon_invariant`` (static vs projected) and ``coastal_connectivity``
    (the SLR county gate)."""
    meta: dict = {}
    if horizon_invariant:
        meta["horizon_invariant"] = True
    if coastal_connectivity is not None:
        meta["coastal_connectivity"] = coastal_connectivity
    ir = IndicatorResult(
        indicator_name=hazard_id, horizon_id="h", value=level, units="class", source_metadata=meta
    )
    return HazardResult(
        hazard_id=hazard_id,
        facility_bldg_id=bldg_id,
        current_score=level,  # type: ignore[arg-type]
        service_life_score=level,  # type: ignore[arg-type]
        indicator_results=[ir],
        risk_class=1,
    )


def _assessment(candidates: list[tuple[str, dict[str, str]]]) -> PortfolioAssessment:
    """Build a synthetic PortfolioAssessment from (name, {hazard: level}) pairs.

    Each level is written to both the ``service_life`` and ``current`` LEED
    columns so the score-basis tests can override one independently. No
    ``hazard_results`` are attached, so every hazard defaults to *projecting*
    (the conservative "show both horizons" choice) — the static-hazard tests
    supply their own ``hazard_results`` via :func:`_hresult`.
    """
    facilities = []
    for name, scores in candidates:
        fac = _facility(name)
        leed_row = {h: {"service_life": lvl, "current": lvl} for h, lvl in scores.items()}
        facilities.append(FacilityAssessment(facility=fac, hazard_results=[], leed_row=leed_row))
    return PortfolioAssessment(facilities=facilities, scenario="ssp3-7.0", horizons=[])


# --------------------------------------------------------------------------- #
# rank_candidates
# --------------------------------------------------------------------------- #
class TestRankCandidates:
    def test_default_ranks_by_high_flag_count(self) -> None:
        assessment = _assessment(
            [
                ("B", {"wildfire": "high", "flooding": "high", "drought": "high"}),  # 3 high
                ("A", {"wildfire": "low", "flooding": "high", "drought": "low"}),  # 1 high
                ("C", {"wildfire": "high", "flooding": "high", "drought": "low"}),  # 2 high
            ]
        )
        ranked = site_screening.rank_candidates(assessment)
        assert [r.name for r in ranked] == ["A", "C", "B"]
        assert [r.rank for r in ranked] == [1, 2, 3]
        assert [r.n_high for r in ranked] == [1, 2, 3]

    def test_medium_count_breaks_high_ties(self) -> None:
        assessment = _assessment(
            [
                ("X", {"a": "high", "b": "medium", "c": "medium"}),  # 1 high, 2 med
                ("Y", {"a": "high", "b": "low", "c": "low"}),  # 1 high, 0 med
            ]
        )
        ranked = site_screening.rank_candidates(assessment)
        assert [r.name for r in ranked] == ["Y", "X"]  # fewer mediums ranks better

    def test_rank_by_single_hazard(self) -> None:
        assessment = _assessment(
            [
                ("B", {"wildfire": "high", "flooding": "low"}),
                ("A", {"wildfire": "low", "flooding": "high"}),
                ("C", {"wildfire": "medium", "flooding": "medium"}),
            ]
        )
        ranked = site_screening.rank_candidates(assessment, rank_by="wildfire")
        assert [r.name for r in ranked] == ["A", "C", "B"]  # low < medium < high on wildfire

    def test_rank_by_unknown_hazard_raises(self) -> None:
        assessment = _assessment([("A", {"wildfire": "low"})])
        with pytest.raises(ValueError, match="not among the assessed hazards"):
            site_screening.rank_candidates(assessment, rank_by="earthquake")

    def test_score_key_current_vs_service_life(self) -> None:
        fac = Facility(
            bldg_id="A",
            bldg_name="A",
            address="a",
            city="c",
            county="c",
            latitude=1.0,
            longitude=2.0,
        )
        leed_row = {"wildfire": {"service_life": "high", "current": "low"}}
        assessment = PortfolioAssessment(
            facilities=[FacilityAssessment(facility=fac, hazard_results=[], leed_row=leed_row)],
            scenario="ssp3-7.0",
            horizons=[],
        )
        assert site_screening.rank_candidates(assessment)[0].n_high == 1  # service_life default
        assert site_screening.rank_candidates(assessment, score_key="current")[0].n_high == 0

    def test_both_horizons_are_captured(self) -> None:
        fac = Facility(
            bldg_id="A",
            bldg_name="A",
            address="a",
            city="c",
            county="c",
            latitude=1.0,
            longitude=2.0,
        )
        leed_row = {"wildfire": {"service_life": "high", "current": "low"}}
        assessment = PortfolioAssessment(
            facilities=[FacilityAssessment(facility=fac, hazard_results=[], leed_row=leed_row)],
            scenario="ssp3-7.0",
            horizons=[],
        )
        (r,) = site_screening.rank_candidates(assessment)
        assert r.score("wildfire", "current") == "low"
        assert r.score("wildfire", "service_life") == "high"

    def test_empty_leed_row_is_zero_flags(self) -> None:
        assessment = _assessment([("A", {})])
        (r,) = site_screening.rank_candidates(assessment)
        assert r.n_high == 0 and r.hazard_scores == {}


# --------------------------------------------------------------------------- #
# renderers
# --------------------------------------------------------------------------- #
def test_render_table_has_header_and_row_per_candidate() -> None:
    assessment = _assessment([("A", {"wildfire": "high"}), ("B", {"wildfire": "low"})])
    table = site_screening.render_table(site_screening.rank_candidates(assessment))
    lines = table.splitlines()
    assert lines[0].split()[:4] == ["rank", "candidate", "#high", "#med"]
    assert "wildfire" in lines[0]
    data_lines = [ln for ln in lines[1:] if ln and not ln.startswith("key:")]
    assert len(data_lines) == 2  # header + 2 candidate rows
    assert any("→" in line for line in data_lines)  # cells show current→service_life
    assert "key:" in table  # legend explaining the notation


def test_write_csv_roundtrip(tmp_path) -> None:
    assessment = _assessment(
        [
            ("A", {"wildfire": "high", "flooding": "low"}),
            ("B", {"wildfire": "low", "flooding": "low"}),
        ]
    )
    out = site_screening.write_csv(
        site_screening.rank_candidates(assessment), tmp_path / "rank.csv"
    )
    rows = list(csv.DictReader(out.open()))
    assert [r["candidate"] for r in rows] == ["B", "A"]  # B (0 high) ranks first
    assert rows[0]["rank"] == "1"
    assert rows[1]["n_high"] == "1"
    # Both horizons present as a column pair per hazard, plus a projects flag.
    assert rows[0]["wildfire_service_life"] == "low" and rows[1]["wildfire_service_life"] == "high"
    assert "wildfire_current" in rows[0] and "flooding_current" in rows[0]
    assert rows[0]["wildfire_projects"] == "yes"  # no hazard_results → projecting default


def test_write_csv_marks_static_and_unassessed(tmp_path) -> None:
    fac = _facility("A")
    eq = _hresult("earthquake", "high", bldg_id="A", horizon_invariant=True)
    leed = {"earthquake": {"current": "high", "service_life": "high"}}
    ranked = site_screening.rank_candidates(
        _one(fac, [eq], leed, failures=[("A", "wildfire_smoke", "stub")])
    )
    out = site_screening.write_csv(ranked, tmp_path / "rank.csv")
    row = next(iter(csv.DictReader(out.open())))
    assert row["earthquake_projects"] == "no"  # static current-day layer
    assert row["wildfire_smoke_current"] == site_screening.UNASSESSED_DISPLAY
    assert row["wildfire_smoke_projects"] == ""  # unassessed → no projection flag


# --------------------------------------------------------------------------- #
# Gap 1 — static hazards show a single value, not a misleading a→b arrow
# --------------------------------------------------------------------------- #
def _one(fac: Facility, hresults: list[HazardResult], leed_row, failures=None):
    return PortfolioAssessment(
        facilities=[FacilityAssessment(facility=fac, hazard_results=hresults, leed_row=leed_row)],
        scenario="ssp3-7.0",
        horizons=[],
        failures=failures or [],
    )


class TestStaticVsProjected:
    def test_static_hazard_shows_single_value(self) -> None:
        fac = _facility("A")
        eq = _hresult("earthquake", "high", bldg_id="A", horizon_invariant=True)
        leed = {"earthquake": {"current": "high", "service_life": "high"}}
        (r,) = site_screening.rank_candidates(_one(fac, [eq], leed))
        assert r.projects["earthquake"] is False
        assert r.display("earthquake") == "high"  # no arrow
        table = site_screening.render_table([r])
        assert "high→high" not in table

    def test_projecting_hazard_shows_arrow(self) -> None:
        fac = _facility("A")
        dr = _hresult("drought", "high", bldg_id="A")  # no horizon_invariant flag
        leed = {"drought": {"current": "low", "service_life": "high"}}
        (r,) = site_screening.rank_candidates(_one(fac, [dr], leed))
        assert r.projects["drought"] is True
        assert r.display("drought") == "low→high"


# --------------------------------------------------------------------------- #
# Gap 2 — a not-yet-implemented stub hazard is named, not silently dropped
# --------------------------------------------------------------------------- #
class TestUnassessedStub:
    def test_stub_hazard_reported_not_counted(self) -> None:
        fac = _facility("A")
        wf = _hresult("wildfire", "high", bldg_id="A", horizon_invariant=True)
        leed = {"wildfire": {"current": "high", "service_life": "high"}}
        assessment = _one(fac, [wf], leed, failures=[("A", "wildfire_smoke", "stub")])
        (r,) = site_screening.rank_candidates(assessment)
        assert "wildfire_smoke" in r.unassessed
        assert r.display("wildfire_smoke") == site_screening.UNASSESSED_DISPLAY
        assert "wildfire_smoke" in site_screening.hazard_ids([r])  # still a named column
        assert r.n_high == 1  # wildfire counted; the stub is not
        notes = site_screening.unassessed_notes([r])
        assert any("wildfire_smoke" in n and "implemented" in n for n in notes)


# --------------------------------------------------------------------------- #
# Gap 3 — SLR is "not assessed" when the county is unknown, not a false low
# --------------------------------------------------------------------------- #
class TestSlrCountyGate:
    def test_not_assessed_when_county_unknown(self) -> None:
        fac = _facility("coastal", county="(coordinate candidate)")
        slr = _hresult(
            "sea_level_rise",
            "low",
            bldg_id="coastal",
            horizon_invariant=True,
            coastal_connectivity="not_tidal_county",
        )
        leed = {"sea_level_rise": {"current": "low", "service_life": "low"}}
        (r,) = site_screening.rank_candidates(_one(fac, [slr], leed))
        assert "sea_level_rise" in r.unassessed
        assert "county" in r.unassessed["sea_level_rise"]
        assert r.display("sea_level_rise") == site_screening.UNASSESSED_DISPLAY

    def test_stays_assessed_for_resolved_inland_county(self) -> None:
        # A real inland county (Fresno) genuinely is not_exposed — keep the low.
        fac = _facility("inland", county="Fresno")
        slr = _hresult(
            "sea_level_rise",
            "low",
            bldg_id="inland",
            horizon_invariant=True,
            coastal_connectivity="not_tidal_county",
        )
        leed = {"sea_level_rise": {"current": "low", "service_life": "low"}}
        (r,) = site_screening.rank_candidates(_one(fac, [slr], leed))
        assert "sea_level_rise" not in r.unassessed
        assert r.display("sea_level_rise") == "low"  # static, genuine not_exposed


# --------------------------------------------------------------------------- #
# CLI smoke — pipeline mocked, no Cal-Adapt access
# --------------------------------------------------------------------------- #
class _FakePipeline:
    def __init__(self, cfg) -> None:
        self.cfg = cfg

    def assess_portfolio(self, portfolio, *, scenario=None, hazards=None):
        # One canned candidate result, ignoring the input portfolio.
        return _assessment([("LA candidate", {"wildfire": "high", "flooding": "medium"})])


def test_cli_screen_sites_single_candidate(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("cal_resilience.cli.Pipeline", _FakePipeline)
    out_csv = tmp_path / "rank.csv"
    result = CliRunner().invoke(
        app,
        [
            "screen-sites",
            "--lat",
            "34.05",
            "--lon",
            "-118.24",
            "--name",
            "LA candidate",
            "-o",
            str(out_csv),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Candidate ranking by high-risk-flag count" in result.output
    assert "LA candidate" in result.output
    assert out_csv.exists()


class _StubReportingPipeline:
    def __init__(self, cfg) -> None:
        self.cfg = cfg

    def assess_portfolio(self, portfolio, *, scenario=None, hazards=None):
        fac = _facility("LA candidate")
        wf = _hresult("wildfire", "high", bldg_id="LA candidate", horizon_invariant=True)
        leed = {"wildfire": {"current": "high", "service_life": "high"}}
        return _one(fac, [wf], leed, failures=[("LA candidate", "wildfire_smoke", "stub")])


def test_cli_reports_unassessed_hazard(monkeypatch) -> None:
    monkeypatch.setattr("cal_resilience.cli.Pipeline", _StubReportingPipeline)
    result = CliRunner().invoke(
        app, ["screen-sites", "--lat", "34.05", "--lon", "-118.24", "--name", "LA candidate"]
    )
    assert result.exit_code == 0, result.output
    assert "not assessed:" in result.output
    assert "wildfire_smoke" in result.output


def test_cli_requires_input(monkeypatch) -> None:
    monkeypatch.setattr("cal_resilience.cli.Pipeline", _FakePipeline)
    result = CliRunner().invoke(app, ["screen-sites"])
    assert result.exit_code != 0  # neither --candidates nor --lat/--lon
