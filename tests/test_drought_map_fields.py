"""Drought at the facility vs drought at the water source, on the map (#347)."""

from __future__ import annotations

from cal_resilience.pipeline import drought_map_fields

LEED = {"drought": {"risk": "high"}, "water_supply_drought": {"risk": "medium"}}


def test_surface_supply_is_a_projection_with_named_sources() -> None:
    ws = {
        "assessed": True,
        "primary_signal": "surface",
        "utility_name": "SFPUC",
        "pwsid": "CA3810011",
        "modelled_basins": "TLG:0.97",
        "groundwater_basins": "—",
        "imports": "SF Bay Area local:0.03",
    }
    f = drought_map_fields(LEED, ws)
    assert f["drought_at_facility"] == "high"
    assert f["drought_at_water_source"] == "medium"
    assert "projection" in f["drought_at_facility_basis"]
    assert f["drought_at_water_source_horizon"] == "end_century_projection"
    assert f["water_sources"] == (
        "Tuolumne River (La Grange / Hetch Hetchy) 97%; "
        "imported/purchased SF Bay Area local 3% (not modelled)"
    )
    assert f["water_utility_pwsid"] == "CA3810011"


def test_groundwater_supply_is_current_conditions_not_a_projection() -> None:
    ws = {
        "assessed": True,
        "primary_signal": "groundwater",
        "utility_name": "UC Davis",
        "pwsid": "CA5710009",
        "modelled_basins": "—",
        "groundwater_basins": "5-021.67:0.41(medium)",
        "imports": "—",
    }
    f = drought_map_fields(LEED, ws)
    assert f["drought_at_water_source_horizon"] == "current_conditions"
    assert "not a projection" in f["drought_at_water_source_basis"]
    assert f["water_sources"] == "groundwater basin 5-021.67 41%"


def test_unassessed_supply_states_why() -> None:
    ws = {
        "assessed": False,
        "pwsid": "CA9999999",
        "na_group_label": "Water-source mapping in progress",
    }
    f = drought_map_fields({"drought": {"risk": "low"}, "water_supply_drought": {"risk": "NA"}}, ws)
    assert f["drought_at_water_source"] == "NA"
    assert f["drought_at_water_source_basis"] == "Water-source mapping in progress"
    assert f["drought_at_water_source_horizon"] == ""
    assert f["drought_at_facility"] == "low"


def test_no_water_supply_result() -> None:
    f = drought_map_fields({"drought": {"risk": "medium"}}, None)
    assert f["drought_at_facility"] == "medium"
    assert f["drought_at_water_source"] == "NA"
    assert "water_utility" not in f


def test_the_two_droughts_are_never_combined_or_ranked() -> None:
    """Cross-hazard consistency: no field compares or merges the two columns."""
    f = drought_map_fields(LEED, {"assessed": True, "primary_signal": "surface"})
    assert not [k for k in f if any(w in k for w in ("vs", "compare", "combined", "worst", "max"))]
