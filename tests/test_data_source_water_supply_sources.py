"""Unit tests for :class:`WaterSupplySources` (v0.3 B2 source mapping)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cal_resilience.data_sources._water_supply_sources import (
    WaterSupplySources,
)

REAL_YAML = Path("config/water_supply_sources.yaml")


def _write(path: Path, body: str) -> WaterSupplySources:
    path.write_text(body)
    return WaterSupplySources(path=path)


# --------------------------------------------------------------------------- #
# The shipped pilot YAML
# --------------------------------------------------------------------------- #
def test_pilot_yaml_loads_and_validates() -> None:
    src = WaterSupplySources(path=REAL_YAML)
    # The three hand-curated canonical pilots are present alongside the promoted
    # statewide groundwater-primary batch (every entry validates on load — shares
    # sum to 1.0, kinds canonical — or WaterSupplySources() would have raised).
    assert {"CA3810011", "CA1910067", "CA3410020"} <= set(src.pwsids())
    assert len(src.pwsids()) > 200  # statewide groundwater-primary batch promoted


def test_sfpuc_effectively_single_source() -> None:
    m = WaterSupplySources(path=REAL_YAML).lookup("CA3810011")
    assert m is not None
    assert m.modelled_fraction == pytest.approx(0.97)
    assert m.unassessed_fraction == pytest.approx(0.03)
    assert [s.basin for s in m.modelled_sources] == ["TLG"]


def test_ladwp_multi_source_with_large_unassessed_fraction() -> None:
    m = WaterSupplySources(path=REAL_YAML).lookup("CA1910067")
    assert m is not None
    # Owens (two Mtn* reaches) modelled at 0.40; Colorado + SWP imports at 0.60.
    assert m.modelled_fraction == pytest.approx(0.40)
    assert m.unassessed_fraction == pytest.approx(0.60)
    assert {s.basin for s in m.modelled_sources} == {"MtnBishop", "MtnBigPine"}
    assert {s.basin for s in m.unassessed_sources} == {"Colorado", "SWP"}


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def test_shares_must_sum_to_one(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="sum to"):
        _write(
            tmp_path / "bad.yaml",
            "CA9999999:\n"
            "  utility_name: Bad\n"
            "  sources:\n"
            "    - {basin: TLG, share: 0.5, modelled: true}\n"
            "    - {basin: SWP, share: 0.3, modelled: false}\n",
        )


def test_share_out_of_range_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="out of"):
        _write(
            tmp_path / "bad.yaml",
            "CA9999999:\n"
            "  utility_name: Bad\n"
            "  sources:\n"
            "    - {basin: TLG, share: 1.4, modelled: true}\n",
        )


def test_empty_sources_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least one source"):
        _write(tmp_path / "bad.yaml", "CA9999999:\n  utility_name: Bad\n  sources: []\n")


def test_lookup_miss_returns_none() -> None:
    assert WaterSupplySources(path=REAL_YAML).lookup("CA0000000") is None


def test_all_modelled_fraction_when_no_imports(tmp_path: Path) -> None:
    src = _write(
        tmp_path / "ok.yaml",
        "CA1111111:\n"
        "  utility_name: All modelled\n"
        "  sources:\n"
        "    - {basin: FOL, share: 1.0, modelled: true}\n",
    )
    m = src.lookup("CA1111111")
    assert m is not None
    assert m.modelled_fraction == pytest.approx(1.0)
    assert m.unassessed_fraction == pytest.approx(0.0)


# --------------------------------------------------------------------------- #
# Groundwater kind (parallel SGMA branch)
# --------------------------------------------------------------------------- #
def test_kind_defaults_backward_compatible() -> None:
    # No `kind:` key in the shipped pilot YAML -> modelled=surface, imports=import.
    m = WaterSupplySources(path=REAL_YAML).lookup("CA1910067")
    assert m is not None
    assert {s.kind for s in m.modelled_sources} == {"surface"}
    assert {s.kind for s in m.unassessed_sources} == {"import"}


def test_groundwater_kind_splits_from_modelled_and_unassessed(tmp_path: Path) -> None:
    src = _write(
        tmp_path / "gw.yaml",
        "CA2222222:\n"
        "  utility_name: Mixed\n"
        "  sources:\n"
        "    - {basin: FOL, share: 0.5, modelled: true}\n"
        "    - {basin: '5-022.01', share: 0.3, modelled: false, kind: groundwater}\n"
        "    - {basin: SWP, share: 0.2, modelled: false, kind: import}\n",
    )
    m = src.lookup("CA2222222")
    assert m is not None
    assert m.modelled_fraction == pytest.approx(0.5)
    assert m.groundwater_fraction == pytest.approx(0.3)
    assert m.unassessed_fraction == pytest.approx(0.2)  # imports only, NOT groundwater
    assert [s.basin for s in m.groundwater_sources] == ["5-022.01"]
    assert {s.basin for s in m.unassessed_sources} == {"SWP"}
    # The three fractions partition total supply.
    assert m.modelled_fraction + m.groundwater_fraction + m.unassessed_fraction == pytest.approx(
        1.0
    )


def test_groundwater_must_not_be_modelled(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="groundwater source must be"):
        _write(
            tmp_path / "bad.yaml",
            "CA9999999:\n"
            "  utility_name: Bad\n"
            "  sources:\n"
            "    - {basin: '5-022.01', share: 1.0, modelled: true, kind: groundwater}\n",
        )


def test_unknown_kind_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="kind"):
        _write(
            tmp_path / "bad.yaml",
            "CA9999999:\n"
            "  utility_name: Bad\n"
            "  sources:\n"
            "    - {basin: FOL, share: 1.0, modelled: true, kind: reservoir}\n",
        )


# --------------------------------------------------------------------------- #
# Tier precedence (#279 decision 5): explicit rule, not filename order
# --------------------------------------------------------------------------- #
_ENTRY = """{pwsid}:
  sources:
  - basin: {basin}
    kind: groundwater
    modelled: false
    share: 1.0
  utility_name: {name}
"""


def test_primary_wins_over_tier(tmp_path: Path) -> None:
    primary = tmp_path / "water_supply_sources.yaml"
    primary.write_text(_ENTRY.format(pwsid="CA0000001", basin="1-001", name="PRIMARY"))
    tier = tmp_path / "water_supply_sources_aaa.yaml"
    tier.write_text(_ENTRY.format(pwsid="CA0000001", basin="9-999", name="TIER"))
    src = WaterSupplySources(path=primary)
    by = dict(src._by_pwsid)
    src._merge_tiers(by, set(by), [tier])
    assert by["CA0000001"].sources[0].basin == "1-001"


def test_tier_only_entries_merge(tmp_path: Path) -> None:
    primary = tmp_path / "water_supply_sources.yaml"
    primary.write_text(_ENTRY.format(pwsid="CA0000001", basin="1-001", name="P"))
    tier = tmp_path / "water_supply_sources_small.yaml"
    tier.write_text(_ENTRY.format(pwsid="CA0000002", basin="2-002", name="T"))
    src = WaterSupplySources(path=primary)
    by = dict(src._by_pwsid)
    src._merge_tiers(by, set(by), [tier])
    assert set(by) == {"CA0000001", "CA0000002"}


def test_tier_vs_tier_conflict_raises(tmp_path: Path) -> None:
    """Two tiers defining one PWSID must not be settled by filename sort order."""
    primary = tmp_path / "water_supply_sources.yaml"
    primary.write_text(_ENTRY.format(pwsid="CA0000001", basin="1-001", name="P"))
    a = tmp_path / "water_supply_sources_institutions.yaml"
    a.write_text(_ENTRY.format(pwsid="CA0000009", basin="3-003", name="A"))
    b = tmp_path / "water_supply_sources_small_systems.yaml"
    b.write_text(_ENTRY.format(pwsid="CA0000009", basin="4-004", name="B"))
    src = WaterSupplySources(path=primary)
    by = dict(src._by_pwsid)
    with pytest.raises(ValueError, match="two batch tiers"):
        src._merge_tiers(by, set(by), [a, b])


def test_shipped_config_has_no_tier_conflicts() -> None:
    """The real default config + tiers load under the new rule."""
    WaterSupplySources()  # raises on a tier-vs-tier conflict
