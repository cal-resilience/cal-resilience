"""Water-supply not-assessed reason taxonomy (#279 / #347)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cal_resilience.data_sources._water_supply_sources import WaterSupplySources
from cal_resilience.water_supply import na_reasons


def _sabl(**kw) -> SimpleNamespace:
    base = dict(
        state_classification=None, federal_classification=None, population=None, owner_type=None
    )
    base.update(kw)
    return SimpleNamespace(**base)


# --- the taxonomy itself ---------------------------------------------------- #
def test_every_code_has_a_label_and_a_group() -> None:
    for code, text in na_reasons.NA_REASONS.items():
        assert text and text[0].isupper(), code
        assert na_reasons.group(code) in na_reasons.NA_GROUPS


def test_groundwater_outside_basins_is_a_method_boundary() -> None:
    # Wells with no B118 basin under the service area have no SGMA band to
    # give: not modelled, unlike an unidentified basin (mapping in progress).
    assert na_reasons.group("groundwater_outside_basins") == "not_modelled"
    assert na_reasons.group("no_b118_basin") == "mapping_in_progress"


def test_register_entries_are_absent_from_the_ledger() -> None:
    both = sorted(set(na_reasons.load_register()) & set(na_reasons.load_ledger()))
    assert not both, f"PWSIDs in both the register and the reject ledger: {both}"


def test_unknown_code_raises() -> None:
    with pytest.raises(KeyError):
        na_reasons.label("no_such_reason")


# --- the shipped register + generated ledger -------------------------------- #
def test_register_and_ledger_load_with_valid_categories() -> None:
    reg = na_reasons.load_register()
    led = na_reasons.load_ledger()
    assert reg, "register should carry the #279 Stage 2 holds"
    assert all(e["category"] in na_reasons.NA_REASONS for e in {**reg, **led}.values())


def test_register_never_overlaps_curated() -> None:
    curated = set(WaterSupplySources().pwsids())
    both = sorted(curated & set(na_reasons.load_register()))
    assert not both, f"PWSIDs both curated and in the not-assessable register: {both}"


# --- automatic classification ----------------------------------------------- #
def test_recycled_water_boundary_is_suspect() -> None:
    assert na_reasons.is_suspect_match(_sabl(state_classification="Recycled Water"))


@pytest.mark.parametrize("pop", [0, 1])
def test_zero_population_boundary_is_suspect(pop: int) -> None:
    assert na_reasons.is_suspect_match(_sabl(population=pop))


def test_unknown_population_is_not_suspect() -> None:
    assert not na_reasons.is_suspect_match(_sabl(population=None))
    assert not na_reasons.is_suspect_match(_sabl(population=25))


def test_state_run_transient_is_not_excluded() -> None:
    """Decision 4 (amended): a state park on its own TNC system is real supply."""
    s = _sabl(federal_classification="TRANSIENT NON-COMMUNITY", owner_type="S ")
    assert not na_reasons.is_nonstate_transient(s)


@pytest.mark.parametrize("owner", ["P ", "L", "F", None])
def test_nonstate_transient_is_excluded(owner) -> None:
    s = _sabl(federal_classification="TRANSIENT NON-COMMUNITY", owner_type=owner)
    assert na_reasons.is_nonstate_transient(s)


# --- precedence: register > suspect > non-state transient > ledger > fallback - #
@pytest.fixture()
def fake_files(monkeypatch):
    reg = {"CA0000001": {"category": "pending_review", "note": "held"}}
    led = {
        "CA0000001": {"category": "no_b118_basin", "basis": "x"},
        "CA0000002": {"category": "wholesale_unresolved", "basis": "UWMP sweep"},
        "CA0000003": {"category": "surface_no_gage", "basis": "x"},
    }
    monkeypatch.setattr(na_reasons, "load_register", lambda: reg)
    monkeypatch.setattr(na_reasons, "load_ledger", lambda: led)


def test_register_beats_everything(fake_files) -> None:
    code, note = na_reasons.classify_uncurated(
        "CA0000001", _sabl(state_classification="Recycled Water")
    )
    assert (code, note) == ("pending_review", "held")


def test_suspect_beats_ledger(fake_files) -> None:
    code, _ = na_reasons.classify_uncurated("CA0000002", _sabl(population=0))
    assert code == "suspect_match"


def test_transient_beats_ledger(fake_files) -> None:
    s = _sabl(federal_classification="TRANSIENT NON-COMMUNITY", owner_type="P")
    assert na_reasons.classify_uncurated("CA0000003", s)[0] == "transient_noncommunity"


def test_ledger_used_for_an_ordinary_match(fake_files) -> None:
    assert na_reasons.classify_uncurated("CA0000002", _sabl()) == (
        "wholesale_unresolved",
        "UWMP sweep",
    )


def test_fallback_is_not_yet_curated(fake_files) -> None:
    assert na_reasons.classify_uncurated("CA0000099", _sabl())[0] == "not_yet_curated"


# --- a curated mix that is entirely unassessable ---------------------------- #
def _src(basin, share, kind="import"):
    return SimpleNamespace(basin=basin, share=share, kind=kind)


@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        ([_src("SWP", 0.7), _src("purchased", 0.3)], "imports_only"),
        ([_src("SWP", 0.3), _src("purchased", 0.7)], "wholesale_unresolved"),
        ([_src("surface_unresolved", 0.6), _src("SWP", 0.4)], "surface_no_gage"),
        ([_src("non_potable", 0.8), _src("SWP", 0.2)], "nonpotable_or_other"),
    ],
)
def test_unassessed_mix_reason_is_the_dominant_share(sources, expected) -> None:
    def named(label):
        return label == "SWP"

    assert na_reasons.classify_unassessed_mix(sources, named) == expected
