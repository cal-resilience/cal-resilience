"""Curation-integrity checks for the water-supply source map (#279 Wave A).

The loader validates *structure* -- shares sum to 1.0, ``kind`` is canonical --
but cannot catch a well-formed *wrong* entry: a typo'd GageID or basin number
degrades silently to ``NA`` at scoring time, and a plausible-looking wrong mix
surfaces only as an implausible band. These checks run against the effective
config (the primary file merged with its batch tiers) so bad curation fails CI
instead of shipping.

* every modelled source is a real Noah-MP GageID (``config/noah_mp_gage_reference.yaml``)
* every GageID in the curated crosswalk is real
* ``modelled`` implies ``kind: surface`` (groundwater / imports are never B2-modelled)
* groundwater basins are B118-formatted (or the documented ``groundwater``
  sentinel for "no B118 basin at the service-area centroid")
* groundwater basins exist in the DWR SGMA layer (skipped when the gitignored
  cache is absent, e.g. in CI)
* a small hand-verified holdout is pinned: changing one of these mixes must be a
  deliberate edit to this file, not a side effect of a batch re-derivation
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from cal_resilience.data_sources._water_supply_sources import WaterSupplySources
from cal_resilience.water_supply.share_resolution import CuratedBasins

GAGE_REFERENCE = Path("config/noah_mp_gage_reference.yaml")
SGMA_CACHE = Path("data/interim/dwr_sgma/sgma_basins.geoparquet")
B118 = re.compile(r"^\d{1,2}-\d{3}(\.\d{2})?$")
NO_BASIN_SENTINEL = "groundwater"


@pytest.fixture(scope="module")
def sources() -> WaterSupplySources:
    return WaterSupplySources()  # default path: primary + batch tiers


@pytest.fixture(scope="module")
def gage_ids() -> set[str]:
    ref = yaml.safe_load(GAGE_REFERENCE.read_text())
    ids = {str(k) for k in ref["gages"]}
    assert len(ids) == 142, "Noah-MP gage reference should list 142 basins"
    return ids


def _all_sources(src: WaterSupplySources):
    for pwsid in src.pwsids():
        mapping = src.lookup(pwsid)
        assert mapping is not None
        for s in mapping.sources:
            yield pwsid, s


def test_modelled_sources_are_noah_mp_gages(
    sources: WaterSupplySources, gage_ids: set[str]
) -> None:
    bad = sorted(
        {(p, s.basin) for p, s in _all_sources(sources) if s.modelled and s.basin not in gage_ids}
    )
    assert not bad, f"modelled sources pointing at unknown GageIDs: {bad[:10]}"


def test_curated_crosswalk_ids_are_noah_mp_gages(gage_ids: set[str]) -> None:
    cb = CuratedBasins.load()
    used = {g for gages in cb.surface.values() for g in gages} | set(cb.sellers.values())
    assert not (used - gage_ids), f"crosswalk GageIDs not in reference: {sorted(used - gage_ids)}"


def test_modelled_implies_surface(sources: WaterSupplySources) -> None:
    bad = sorted(
        {(p, s.kind) for p, s in _all_sources(sources) if s.modelled and s.kind != "surface"}
    )
    assert not bad, f"non-surface sources marked modelled: {bad[:10]}"


def test_groundwater_basins_are_b118_or_sentinel(sources: WaterSupplySources) -> None:
    bad = sorted(
        {
            (p, s.basin)
            for p, s in _all_sources(sources)
            if s.kind == "groundwater" and s.basin != NO_BASIN_SENTINEL and not B118.match(s.basin)
        }
    )
    assert not bad, f"malformed groundwater basin numbers: {bad[:10]}"


@pytest.mark.skipif(not SGMA_CACHE.exists(), reason="DWR SGMA cache not built (gitignored)")
def test_groundwater_basins_exist_in_sgma(sources: WaterSupplySources) -> None:
    import geopandas as gpd

    sgma = set(gpd.read_parquet(SGMA_CACHE)["Basin_Subbasin_Number"].astype(str))
    used = {
        s.basin
        for _, s in _all_sources(sources)
        if s.kind == "groundwater" and s.basin != NO_BASIN_SENTINEL
    }
    assert not (used - sgma), f"groundwater basins absent from SGMA: {sorted(used - sgma)[:10]}"


# Hand-verified holdout: (basin, share, modelled) per PWSID. Each is documented in
# the entry's own caveat / the curation PR. Edit deliberately.
HOLDOUT: dict[str, set[tuple[str, float, bool]]] = {
    # SFPUC City Distribution -- Hetch Hetchy / Tuolumne
    "CA3810011": {("TLG", 0.97, True), ("SF Bay Area local", 0.03, False)},
    # City of Sacramento -- American River @ Folsom
    "CA3410020": {("FOL", 1.0, True)},
    # LADWP -- local Owens reaches modelled; aqueduct/Colorado/SWP not
    "CA1910067": {
        ("MtnBishop", 0.2, True),
        ("MtnBigPine", 0.2, True),
        ("Colorado", 0.3, False),
        ("SWP", 0.3, False),
    },
    # UC Davis -- 2023 CCR: 59% Sacramento River surface, 41% deep groundwater (#289)
    "CA5710009": {("SHA", 0.59, True), ("5-021.67", 0.41, False)},
}


@pytest.mark.parametrize("pwsid", sorted(HOLDOUT))
def test_holdout_mix_unchanged(sources: WaterSupplySources, pwsid: str) -> None:
    mapping = sources.lookup(pwsid)
    assert mapping is not None, f"holdout {pwsid} missing from config"
    got = {(s.basin, round(s.share, 4), s.modelled) for s in mapping.sources}
    assert got == HOLDOUT[pwsid]
