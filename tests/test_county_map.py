"""County choropleth join/aggregation logic (proposal 0006 capability 4).

Covers ``cal_resilience.analytics.county_map`` — the pure, network-free pieces:
county-name normalization, reducing ``distribution(by="county")`` rows to one
``%high`` cell per county for a single hazard, the boundary join (matched vs
unmatched counties), and the GeoJSON ``FeatureCollection`` export. The Census
boundary fetch and matplotlib rasterization are never exercised here — the
boundary loader is monkeypatched and no PNG is rendered.
"""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from cal_resilience.analytics import county_map, spi_summary
from cal_resilience.cli import app
from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment
from cal_resilience.portfolio.schema import Facility


def _facility(name: str, *, county: str) -> Facility:
    return Facility(
        bldg_id=name,
        bldg_name=name,
        address="a",
        city="c",
        county=county,
        organization="DSH",
        property_type="Office",
        latitude=38.0,
        longitude=-121.0,
    )


def _assessment(facilities: list[tuple[Facility, dict[str, str]]]) -> PortfolioAssessment:
    fas = []
    for fac, scores in facilities:
        leed_row = {h: {"service_life": lvl, "current": lvl} for h, lvl in scores.items()}
        fas.append(FacilityAssessment(facility=fac, hazard_results=[], leed_row=leed_row))
    return PortfolioAssessment(facilities=fas, scenario="ssp3-7.0", horizons=[])


def _sample() -> PortfolioAssessment:
    # Three counties, SPI-style upper-case names. SAN DIEGO: 2/2 high; ALAMEDA:
    # 1/2 high; PLACER: 0/1 high.
    return _assessment(
        [
            (_facility("S1", county="SAN DIEGO"), {"wildfire": "high", "drought": "low"}),
            (_facility("S2", county="SAN DIEGO"), {"wildfire": "high", "drought": "medium"}),
            (_facility("A1", county="ALAMEDA"), {"wildfire": "high", "drought": "high"}),
            (_facility("A2", county="ALAMEDA"), {"wildfire": "low", "drought": "low"}),
            (_facility("P1", county="PLACER"), {"wildfire": "medium", "drought": "high"}),
        ]
    )


# --------------------------------------------------------------------------- #
# normalize_county
# --------------------------------------------------------------------------- #
class TestNormalize:
    def test_case_whitespace_and_county_suffix(self) -> None:
        assert county_map.normalize_county("San Diego") == "SAN DIEGO"
        assert county_map.normalize_county("  san   diego  ") == "SAN DIEGO"
        assert county_map.normalize_county("San Diego County") == "SAN DIEGO"
        assert county_map.normalize_county("ALAMEDA") == "ALAMEDA"

    def test_empty(self) -> None:
        assert county_map.normalize_county("") == ""


# --------------------------------------------------------------------------- #
# county_pct_high — reduce distribution rows to per-county %high cells
# --------------------------------------------------------------------------- #
class TestCountyPctHigh:
    def test_one_cell_per_county_with_pct_high(self) -> None:
        rows = spi_summary.distribution(_sample(), by="county")
        cells = {c.county: c for c in county_map.county_pct_high(rows, "wildfire")}
        assert set(cells) == {"SAN DIEGO", "ALAMEDA", "PLACER"}
        assert cells["SAN DIEGO"].total == 2 and cells["SAN DIEGO"].n_high == 2
        assert cells["SAN DIEGO"].pct_high == pytest.approx(100.0)
        assert cells["ALAMEDA"].n_high == 1 and cells["ALAMEDA"].pct_high == pytest.approx(50.0)
        assert cells["PLACER"].n_high == 0 and cells["PLACER"].pct_high == pytest.approx(0.0)
        # Normalized join key is upper-case, suffix-free.
        assert cells["SAN DIEGO"].normalized == "SAN DIEGO"

    def test_single_hazard_never_blended(self) -> None:
        rows = spi_summary.distribution(_sample(), by="county")
        wf = county_map.county_pct_high(rows, "wildfire")
        dr = county_map.county_pct_high(rows, "drought")
        # Every cell names exactly one hazard; the two hazards give different
        # per-county results (no compositing).
        assert {c.hazard for c in wf} == {"wildfire"}
        assert {c.hazard for c in dr} == {"drought"}
        # SAN DIEGO is 100% high on wildfire but 0% high on drought — the two
        # hazards are never blended into one county value.
        wf_sd = next(c for c in wf if c.county == "SAN DIEGO")
        dr_sd = next(c for c in dr if c.county == "SAN DIEGO")
        assert wf_sd.pct_high == pytest.approx(100.0)
        assert dr_sd.pct_high == pytest.approx(0.0)

    def test_unknown_hazard_raises_and_lists_available(self) -> None:
        rows = spi_summary.distribution(_sample(), by="county")
        with pytest.raises(ValueError, match=r"nonsense.*available hazards"):
            county_map.county_pct_high(rows, "nonsense")

    def test_unknown_county_group_is_dropped(self) -> None:
        assessment = _assessment(
            [
                (_facility("X", county=""), {"wildfire": "high"}),
                (_facility("S1", county="SAN DIEGO"), {"wildfire": "high"}),
            ]
        )
        rows = spi_summary.distribution(assessment, by="county")
        cells = county_map.county_pct_high(rows, "wildfire")
        # "(unknown county)" cannot be mapped and is not returned.
        assert [c.county for c in cells] == ["SAN DIEGO"]


# --------------------------------------------------------------------------- #
# join_report — matched vs unmatched against boundary names
# --------------------------------------------------------------------------- #
def test_join_report_splits_matched_and_unmatched() -> None:
    rows = spi_summary.distribution(_sample(), by="county")
    cells = county_map.county_pct_high(rows, "wildfire")
    # Boundary layer has SAN DIEGO and ALAMEDA but not PLACER.
    boundary_norms = {"SAN DIEGO", "ALAMEDA", "NAPA"}
    report = county_map.join_report(cells, boundary_norms)
    assert {c.county for c in report.matched} == {"SAN DIEGO", "ALAMEDA"}
    assert report.unmatched_counties == ["PLACER"]


# --------------------------------------------------------------------------- #
# feature_collection — GeoJSON export, one feature per matched county
# --------------------------------------------------------------------------- #
def _geom(x: float) -> dict:
    return {"type": "Polygon", "coordinates": [[[x, 0], [x + 1, 0], [x + 1, 1], [x, 0]]]}


def test_feature_collection_one_feature_per_matched_county() -> None:
    rows = spi_summary.distribution(_sample(), by="county")
    cells = county_map.county_pct_high(rows, "wildfire")
    geometries = {"SAN DIEGO": _geom(0), "ALAMEDA": _geom(2)}  # PLACER intentionally absent
    fc = county_map.feature_collection(cells, geometries)

    assert fc["type"] == "FeatureCollection"
    # One feature per MATCHED county; unmatched PLACER is omitted.
    counties = {f["properties"]["county"] for f in fc["features"]}
    assert counties == {"SAN DIEGO", "ALAMEDA"}
    by_county = {f["properties"]["county"]: f for f in fc["features"]}
    assert by_county["SAN DIEGO"]["properties"]["pct_high"] == 100.0
    assert by_county["SAN DIEGO"]["properties"]["n_high"] == 2
    assert by_county["SAN DIEGO"]["properties"]["n_facilities"] == 2
    assert by_county["SAN DIEGO"]["properties"]["hazard"] == "wildfire"
    assert by_county["ALAMEDA"]["properties"]["pct_high"] == 50.0
    # Geometry is carried through unchanged.
    assert by_county["SAN DIEGO"]["geometry"] == _geom(0)
    # No composite/blended property leaked into the feature.
    assert "composite" not in " ".join(by_county["SAN DIEGO"]["properties"]).lower()


# --------------------------------------------------------------------------- #
# render_county_map — GeoJSON path with the boundary loader monkeypatched
# --------------------------------------------------------------------------- #
class _FakeGDF:
    """Minimal stand-in for a boundary GeoDataFrame: supports gdf["county_norm"]."""

    def __init__(self, norms: list[str]) -> None:
        self._norms = norms

    def __getitem__(self, key: str) -> list[str]:
        assert key == "county_norm"
        return list(self._norms)


def test_render_county_map_geojson_path(monkeypatch, tmp_path) -> None:
    fake_norms = ["SAN DIEGO", "ALAMEDA", "NAPA"]  # PLACER missing → unmatched
    monkeypatch.setattr(county_map, "load_ca_counties", lambda **kw: _FakeGDF(fake_norms))
    monkeypatch.setattr(
        county_map,
        "_geometries_from_gdf",
        lambda gdf: {"SAN DIEGO": _geom(0), "ALAMEDA": _geom(2)},
    )

    rows = spi_summary.distribution(_sample(), by="county")
    out = tmp_path / "county_map.geojson"
    result = county_map.render_county_map(
        rows, hazard="wildfire", horizon="service_life", output=out
    )

    assert result.format == "geojson"
    assert result.n_matched == 2
    assert result.unmatched_counties == ["PLACER"]
    assert out.exists()
    fc = json.loads(out.read_text())
    assert {f["properties"]["county"] for f in fc["features"]} == {"SAN DIEGO", "ALAMEDA"}


# --------------------------------------------------------------------------- #
# CLI smoke — pipeline + render monkeypatched, no Cal-Adapt / geopandas / network
# --------------------------------------------------------------------------- #
class _FakePipeline:
    def __init__(self, cfg) -> None:
        self.cfg = cfg

    def assess_portfolio(self, portfolio, *, scenario=None, hazards=None):
        return _sample()


def test_cli_county_map(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("cal_resilience.cli.Pipeline", _FakePipeline)

    captured: dict = {}

    def _fake_render(rows, *, hazard, horizon, output, **kw):
        captured["hazard"] = hazard
        captured["horizon"] = horizon
        return county_map.CountyMapResult(
            output=output, format="png", n_matched=3, unmatched_counties=[]
        )

    monkeypatch.setattr(county_map, "render_county_map", _fake_render)

    out = tmp_path / "map.png"
    result = CliRunner().invoke(
        app,
        [
            "analyze",
            "county-map",
            "--portfolio",
            "spi",
            "--agency",
            "DSH",
            "--hazard",
            "wildfire",
            "-o",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured["hazard"] == "wildfire"
    assert "not a composite score" in result.output
    assert "county map" in result.output.lower()


def test_cli_county_map_requires_hazard() -> None:
    result = CliRunner().invoke(
        app, ["analyze", "county-map", "--portfolio", "spi", "--agency", "DSH"]
    )
    assert result.exit_code != 0
