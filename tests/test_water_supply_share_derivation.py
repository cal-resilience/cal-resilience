"""Tests for the eAR share-derivation module (proposal 0008 A1, #108)."""

from __future__ import annotations

import pytest

from cal_resilience.data_sources._swrcb_ear import YEAR_RESOURCE_IDS, SwrcbEarSource
from cal_resilience.water_supply.share_derivation import derive_shares

_RID_TO_YEAR = {rid: y for y, rid in YEAR_RESOURCE_IDS.items()}


class _StubEar(SwrcbEarSource):
    """Serve per-year produced-water AF by TypeCode from a fixture."""

    def __init__(self, per_year: dict[str, dict[int, dict[str, float]]]):
        super().__init__()
        self._data = per_year

    def _query(self, resource_id: str, pwsid: str) -> list[dict]:  # type: ignore[override]
        year = _RID_TO_YEAR[resource_id]
        af = self._data.get(pwsid, {}).get(year, {})
        return [
            {
                "PWSID": pwsid,
                "TypeCode": code,
                "CALCULATED Quantity in AF": v,
                "Water Produced or Delivered": "Water Produced",
            }
            for code, v in af.items()
        ]


# A utility with a strong surface/purchased swing between the two years.
_FIXTURE = {
    "CA9999999": {
        2021: {"SW": 700, "GW": 200, "Purchased": 100},  # SW 0.70
        2022: {"SW": 400, "GW": 300, "Purchased": 300},  # SW 0.40 (drought)
    }
}
YEARS = (2021, 2022)


@pytest.fixture()
def ear() -> _StubEar:
    return _StubEar(_FIXTURE)


def test_surface_modelled_with_resolver(ear: _StubEar) -> None:
    d = derive_shares(
        "CA9999999",
        utility_name="Test Utility",
        ear=ear,
        years=YEARS,
        surface_basin_resolver=lambda _p: "MYBASIN",
        derived_on="2026-07-25",
    )
    assert d is not None
    bykind = {s.kind: s for s in d.sources}
    # Aggregate over 2021+2022: SW = 1100/2000 = 0.55.
    assert bykind["surface"].share == pytest.approx(0.55, abs=1e-3)
    assert bykind["surface"].basin == "MYBASIN"
    assert bykind["surface"].modelled is True
    assert d.modelled_fraction == pytest.approx(0.55, abs=1e-3)
    # GW 0.25 + purchased 0.20 unassessed.
    assert d.unassessed_fraction == pytest.approx(0.45, abs=1e-3)


def test_share_range_captures_drought_swing(ear: _StubEar) -> None:
    d = derive_shares(
        "CA9999999", ear=ear, years=YEARS, surface_basin_resolver=lambda _p: "B", derived_on="x"
    )
    surface = next(s for s in d.sources if s.kind == "surface")
    assert surface.provenance["share_range"] == [
        pytest.approx(0.40, abs=1e-3),
        pytest.approx(0.70, abs=1e-3),
    ]
    assert surface.provenance["derived_from"] == ["eAR:2021-2022", "NLDI/GageID"]
    assert surface.provenance["derived_on"] == "x"


def test_surface_unresolved_without_basin(ear: _StubEar) -> None:
    d = derive_shares("CA9999999", ear=ear, years=YEARS)  # no resolver
    surface = next(s for s in d.sources if s.kind == "surface")
    assert surface.modelled is False
    assert surface.basin == "surface_unresolved"
    assert any("basin unresolved" in n for n in d.notes)


def test_purchased_flagged_unassessed(ear: _StubEar) -> None:
    d = derive_shares("CA9999999", ear=ear, years=YEARS, surface_basin_resolver=lambda _p: "B")
    purchased = next(s for s in d.sources if s.kind == "purchased")
    assert purchased.modelled is False
    assert any("UWMP tracing pending" in n for n in d.notes)


def test_groundwater_flagged(ear: _StubEar) -> None:
    d = derive_shares("CA9999999", ear=ear, years=YEARS, surface_basin_resolver=lambda _p: "B")
    gw = next(s for s in d.sources if s.kind == "groundwater")
    assert gw.modelled is False
    assert any("GW-dependent" in n for n in d.notes)


def test_shares_sum_to_one(ear: _StubEar) -> None:
    d = derive_shares("CA9999999", ear=ear, years=YEARS, surface_basin_resolver=lambda _p: "B")
    assert sum(s.share for s in d.sources) == pytest.approx(1.0, abs=1e-6)


def test_no_production_returns_none(ear: _StubEar) -> None:
    assert derive_shares("CA0000000", ear=ear, years=YEARS) is None


def test_as_yaml_entry_shape(ear: _StubEar) -> None:
    d = derive_shares(
        "CA9999999",
        utility_name="U",
        ear=ear,
        years=YEARS,
        surface_basin_resolver=lambda _p: "B",
        derived_on="2026-07-25",
    )
    entry = d.as_yaml_entry()
    assert entry["utility_name"] == "U"
    assert all({"basin", "share", "modelled", "provenance"} <= set(s) for s in entry["sources"])
    assert "derivation_notes" in entry  # gw + purchased flags
    import yaml

    yaml.safe_dump({d.pwsid: entry})  # must be YAML-serialisable


def test_multi_gage_surface_split_equally(ear: _StubEar) -> None:
    """A multi-gage curated entry splits the surface share across every gage.

    Regression: the eAR fallback passed only the first gage, silently truncating
    systems whose curated surface supply spans two reservoirs.
    """
    d = derive_shares(
        "CA9999999",
        ear=ear,
        years=YEARS,
        surface_basin_resolver=lambda _p: ["GAGE_A", "GAGE_B"],
        derived_on="x",
    )
    assert d is not None
    surface = [s for s in d.sources if s.kind == "surface"]
    assert sorted(s.basin for s in surface) == ["GAGE_A", "GAGE_B"]
    assert all(s.modelled for s in surface)
    # SW aggregate 0.55, split in two.
    assert [s.share for s in surface] == pytest.approx([0.275, 0.275], abs=1e-3)
    assert d.modelled_fraction == pytest.approx(0.55, abs=1e-3)
    assert sum(s.share for s in d.sources) == pytest.approx(1.0)
    assert "split equally across 2 gages" in surface[0].provenance["method"]


def test_single_gage_list_behaves_like_string(ear: _StubEar) -> None:
    as_list = derive_shares(
        "CA9999999",
        ear=ear,
        years=YEARS,
        surface_basin_resolver=lambda _p: ["B"],
        derived_on="x",
    )
    as_str = derive_shares(
        "CA9999999",
        ear=ear,
        years=YEARS,
        surface_basin_resolver=lambda _p: "B",
        derived_on="x",
    )
    assert as_list is not None and as_str is not None
    assert [(s.basin, s.share, s.modelled) for s in as_list.sources] == [
        (s.basin, s.share, s.modelled) for s in as_str.sources
    ]


def test_empty_gage_list_is_unresolved(ear: _StubEar) -> None:
    d = derive_shares(
        "CA9999999",
        ear=ear,
        years=YEARS,
        surface_basin_resolver=lambda _p: [],
        derived_on="x",
    )
    assert d is not None
    surface = [s for s in d.sources if s.kind == "surface"]
    assert [s.basin for s in surface] == ["surface_unresolved"]
    assert surface[0].modelled is False
