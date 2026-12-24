"""Tests for the A5 combined share resolver (proposal 0008, #112)."""

from __future__ import annotations

import pytest

from cal_resilience.data_sources._cnra_uwmp import CnraUwmpSource
from cal_resilience.water_supply.share_resolution import CuratedBasins, resolve_shares


class _StubUwmp(CnraUwmpSource):
    def __init__(self, supplies):
        super().__init__()
        self._supplies = supplies  # pwsid -> list of 6-8 rows

    def org_id_for(self, pwsid):  # type: ignore[override]
        return pwsid if pwsid in self._supplies else None

    def _records(self, resource_id, filters):  # type: ignore[override]
        # supply_mix passes ORG_ID == pwsid here (via org_id_for above).
        return self._supplies.get(filters.get("ORG_ID"), [])


def _row(cat, detail, af):
    return {
        "WATER_SUPPLY": cat,
        "ADDITIONAL_WATER_SUPPLY_DETAIL": detail,
        "ACTUAL_VOLUME_AF": af,
        "WATER_SUPPLIER_NAME": "Test",
    }


CURATED = CuratedBasins(
    surface={"CA1910067": ["MtnBishop", "MtnBigPine"], "CA3810011": ["TLG"]},
    sellers={"sfpuc regional": "TLG", "los angeles aqueduct": "MtnBishop"},
)


def test_ladwp_import_plus_curated_owens() -> None:
    # MWD import (unmodellable) + LA Aqueduct wholesale -> curated MtnBishop
    # (modelled) + local Owens surface -> curated basins (modelled).
    uwmp = _StubUwmp(
        {
            "CA1910067": [
                _row("Purchased or Imported Water", "Metropolitan Water District", 700),
                _row("Purchased or Imported Water", "Los Angeles Aqueduct", 200),
                _row("Groundwater", "San Fernando", 100),
            ]
        }
    )
    d = resolve_shares("CA1910067", uwmp=uwmp, curated=CURATED, derived_on="2026-07-25")
    assert d is not None
    bybasin = {s.basin: s for s in d.sources}
    # MWD = import, unmodelled, 0.70 of total.
    assert bybasin["Metropolitan Water District"].modelled is False
    assert bybasin["Metropolitan Water District"].share == pytest.approx(0.70, abs=1e-3)
    # LA Aqueduct wholesale -> MtnBishop, modelled, 0.20.
    assert bybasin["MtnBishop"].modelled is True
    assert bybasin["MtnBishop"].share == pytest.approx(0.20, abs=1e-3)
    # Groundwater unmodelled.
    assert bybasin["groundwater"].modelled is False
    assert d.modelled_fraction == pytest.approx(0.20, abs=1e-3)  # only the Owens aqueduct
    assert d.unassessed_fraction == pytest.approx(0.80, abs=1e-3)


def test_sfpuc_wholesale_resolves_to_hetch_hetchy() -> None:
    # SFPUC retail buys from the SFPUC Regional system -> curated TLG (modelled).
    uwmp = _StubUwmp(
        {
            "CA3810011": [
                _row("Purchased or Imported  Water", "SFPUC Regional Water System", 970),
                _row("Groundwater", "Westside", 30),
            ]
        }
    )
    d = resolve_shares("CA3810011", uwmp=uwmp, curated=CURATED, derived_on="x")
    bybasin = {s.basin: s for s in d.sources}
    assert bybasin["TLG"].modelled is True
    assert bybasin["TLG"].share == pytest.approx(0.97, abs=1e-3)
    assert d.modelled_fraction == pytest.approx(0.97, abs=1e-3)


def test_unmapped_wholesale_is_flagged_unassessed() -> None:
    uwmp = _StubUwmp(
        {"CA9999999": [_row("Purchased or Imported Water", "Some Other District", 100)]}
    )
    d = resolve_shares("CA9999999", uwmp=uwmp, curated=CURATED, derived_on="x")
    src = d.sources[0]
    assert src.modelled is False and src.kind == "wholesale_unresolved"
    assert any("unmapped" in n for n in d.notes)


def test_surface_without_curated_basin_flagged() -> None:
    uwmp = _StubUwmp({"CA8888888": [_row("Surface water", "Some River", 100)]})
    d = resolve_shares("CA8888888", uwmp=uwmp, curated=CURATED, derived_on="x")
    assert d.sources[0].basin == "surface_unresolved" and d.sources[0].modelled is False
    assert any("no curated basin" in n for n in d.notes)


def test_shares_sum_to_one() -> None:
    uwmp = _StubUwmp(
        {
            "CA1910067": [
                _row("Purchased or Imported Water", "Metropolitan", 700),
                _row("Surface water", "Owens", 300),
            ]
        }
    )
    d = resolve_shares("CA1910067", uwmp=uwmp, curated=CURATED, derived_on="x")
    assert sum(s.share for s in d.sources) == pytest.approx(1.0, abs=1e-6)


def test_shipped_curated_map_loads() -> None:
    c = CuratedBasins.load()
    assert c.surface_for("CA3810011") == ["TLG"]
    assert c.seller_basin("Los Angeles Aqueduct diversion") == "MtnBishop"


def test_phase2_surface_direct_utilities_resolve() -> None:
    # Proposal 0009 Phase 2: surface-direct utilities -> Noah-MP GageID. Spot-check
    # the careful district calls the research made.
    c = CuratedBasins.load()
    assert c.surface_for("CA5710003") == ["SHA"]  # West Sacramento -> Sacramento R
    assert c.surface_for("CA2910004") == ["YRS"]  # Nevada ID -> Yuba R
    assert c.surface_for("CA0300002") == ["MKM"]  # Amador -> upper Mokelumne (not PAR)
    assert c.surface_for("CA5500363") == ["NML"]  # Tuolumne UD -> Stanislaus (not TLG)
    assert c.surface_for("CA4010009") == ["11143500"]  # SLO -> Salinas gage
    # A coverage-gap utility (Russian River) has no surface entry -> unassessed.
    assert c.surface_for("CA4910002") == []  # Cloverdale (Russian R, no gage)


def test_phase1_named_wholesalers_resolve() -> None:
    # Proposal 0009 Phase 1: named surface wholesalers -> Noah-MP GageID.
    c = CuratedBasins.load()
    assert c.seller_basin("SFPUC") == "TLG"  # bare SFPUC detail (was unmatched)
    assert c.seller_basin("SFPUC RWS") == "TLG"
    # Seller written out in full (Mountain View UWMP 2020).
    assert c.seller_basin("San Francisco Public Utilities Commission") == "TLG"
    assert c.seller_basin("Purchases from MID") == "TLG"  # Modesto ID, Tuolumne
    assert c.seller_basin("Modesto Irrigation District") == "TLG"
    assert c.seller_basin("PCWA") == "FOL"  # Placer CWA, American -> Folsom
    # Coverage gap (no Noah-MP gage) stays unresolved, never forced.
    assert c.seller_basin("Sonoma County Water Agency") is None
