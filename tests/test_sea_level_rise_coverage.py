"""Coverage-focused tests for the Sea Level Rise hazard's less-travelled paths.

Complements ``tests/test_hazard_sea_level_rise.py`` by exercising:

* the coastal-connectivity gate for genuinely non-tidal counties
  (``_build_not_tidal_result`` — the existing suite's "inland" facility
  uses Sacramento, which *is* a tidal-Delta county and therefore never
  reaches the gate),
* the empty-horizons guard, and
* the ``_worst_for_horizon`` empty-applicable "NA" fallback.

Like the sibling suite this mocks OpcSlrSource so tests run offline, and
saves/restores the global hazard + data-source registries so no state
leaks into other modules.
"""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import pytest

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.data_sources import registry as ds_registry
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.portfolio.schema import Facility


@pytest.fixture(autouse=True)
def _fresh_registries() -> Generator[None, None, None]:
    saved_h = dict(hazard_registry._REGISTRY)  # type: ignore[attr-defined]
    saved_d_cls = dict(ds_registry._REGISTRY)  # type: ignore[attr-defined]
    saved_d_inst = dict(ds_registry._INSTANCES)  # type: ignore[attr-defined]
    yield
    hazard_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    hazard_registry._REGISTRY.update(saved_h)  # type: ignore[attr-defined]
    ds_registry._REGISTRY.clear()  # type: ignore[attr-defined]
    ds_registry._REGISTRY.update(saved_d_cls)  # type: ignore[attr-defined]
    ds_registry._INSTANCES.clear()  # type: ignore[attr-defined]
    ds_registry._INSTANCES.update(saved_d_inst)  # type: ignore[attr-defined]


@pytest.fixture()
def cfg() -> AppConfig:
    return load_config()


@pytest.fixture()
def non_tidal_facility() -> Facility:
    """El Centro-style facility: below sea level in the Salton Sink but
    hydrologically disconnected from the Pacific. Imperial is *not* in
    ``CA_TIDAL_COUNTIES`` — exactly the false-positive class the gate
    (Run 007b) was built to suppress."""
    return Facility(
        bldg_id="EC-001",
        bldg_name="El Centro courthouse",
        address="939 Main St",
        city="El Centro",
        county="Imperial",
        property_type="Courthouse",
        latitude=32.79,
        longitude=-115.56,
    )


class _MockOpc:
    """Stand-in for OpcSlrSource (mirrors the sibling test's mock)."""

    name = "opc_slr"
    source_metadata_key = "opc_slr_guidance"

    def __init__(
        self,
        elevation_ft: float,
        slr_table: dict[int, float] | None = None,
    ) -> None:
        self._elevation_ft = elevation_ft
        self._slr_table = slr_table or {2050: 0.8, 2100: 3.5}
        self.elevation_calls = 0

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def elevation_feet(self, lat: float, lon: float) -> float:
        self.elevation_calls += 1
        return self._elevation_ft

    def slr_feet(self, year: int, scenario: str = "intermediate_high") -> float:
        return self._slr_table[int(year)]


def _build_slr_hazard(cfg: AppConfig, mock_source: _MockOpc):
    from cal_resilience.hazards import sea_level_rise as slr_mod

    hazard_registry.clear()
    hazard_registry.register("sea_level_rise")(slr_mod.SeaLevelRiseHazard)

    # Per-name: the mock stands in for opc_slr only. Returning it for every
    # source made the connectivity gate receive an OPC mock, which is how the
    # AttributeError that this patch also fixes in the hazard was found.
    def _get(name: str):
        if name == "tidal_connectivity":
            raise KeyError(name)
        return mock_source

    with patch.object(slr_mod, "get_source", side_effect=_get):
        return hazard_registry.get("sea_level_rise", cfg)


class TestCoastalConnectivityGate:
    def test_non_tidal_county_short_circuits_to_not_exposed(
        self, cfg: AppConfig, non_tidal_facility: Facility
    ) -> None:
        """A below-sea-level Imperial-county facility must score ``low`` at
        every horizon: the gate fires before any elevation logic runs. A
        very low elevation (would otherwise be "exposed") proves the gate,
        not the elevation, drives the result."""
        mock = _MockOpc(elevation_ft=-40.0)  # Salton Sink is below MSL
        hazard = _build_slr_hazard(cfg, mock)
        result = hazard.assess(non_tidal_facility, cfg.default_horizon_specs())

        assert result.current_score == "low"
        assert result.service_life_score == "low"
        assert result.current_score_p17 == "low"
        assert result.current_score_p83 == "low"
        assert result.service_life_score_p17 == "low"
        assert result.service_life_score_p83 == "low"
        # The gate must not perform an elevation lookup for a non-tidal site.
        assert mock.elevation_calls == 0

    def test_non_tidal_indicators_are_fully_populated(
        self, cfg: AppConfig, non_tidal_facility: Facility
    ) -> None:
        """Both LEED indicators are emitted per horizon, all ``not_exposed``,
        carrying the not_tidal provenance and the county name."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=-40.0))
        horizons = cfg.default_horizon_specs()
        result = hazard.assess(non_tidal_facility, horizons)

        # 2 indicators per horizon.
        assert len(result.indicator_results) == 2 * len(horizons)
        for ir in result.indicator_results:
            assert ir.value == "not_exposed"
            assert ir.units == "class"
            assert ir.source_metadata["coastal_connectivity"] == "not_tidal_county"
            assert ir.source_metadata["facility_county"] == "Imperial"
            assert ir.source_metadata["horizon_invariant"] is True
            assert ir.source_metadata["deterministic_categorical"] is True
            assert ir.ensemble is None

        # Every horizon reported robust agreement.
        for h in horizons:
            assert result.ensemble_agreement[h.id] == "robust"

        assert "not_exposed" in result.notes
        assert "coastal-connectivity gate" in result.notes

    def test_non_tidal_applicable_flag_matches_horizon_end_year(
        self, cfg: AppConfig, non_tidal_facility: Facility
    ) -> None:
        """Even on the gated path the applicable-indicator bookkeeping must
        match the live path: mid_century → 2050, end_century → 2100."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=-40.0))
        result = hazard.assess(non_tidal_facility, cfg.default_horizon_specs())

        per_horizon: dict[str, dict[str, bool]] = {}
        for ir in result.indicator_results:
            per_horizon.setdefault(ir.horizon_id, {})[ir.indicator_name] = bool(
                ir.source_metadata.get("applicable_for_horizon")
            )
        assert per_horizon["mid_century"] == {
            "exposure_at_2050": True,
            "exposure_at_2100": False,
        }
        assert per_horizon["end_century"] == {
            "exposure_at_2050": False,
            "exposure_at_2100": True,
        }

    def test_empty_county_string_is_treated_as_non_tidal(self, cfg: AppConfig) -> None:
        """A facility with a blank county cannot be proven tidally connected,
        so it takes the gated (not_exposed) path rather than raising."""
        mock = _MockOpc(elevation_ft=-40.0)
        hazard = _build_slr_hazard(cfg, mock)
        blank_county = Facility(
            bldg_id="BLANK-001",
            bldg_name="Unknown-county site",
            address="N/A",
            city="Somewhere",
            county="   ",  # whitespace-only -> stripped to "" -> not tidal
            property_type="Courthouse",
            latitude=34.0,
            longitude=-117.0,
        )
        result = hazard.assess(blank_county, cfg.default_horizon_specs())
        assert result.service_life_score == "low"
        assert mock.elevation_calls == 0
        assert result.indicator_results[0].source_metadata["facility_county"] == ""


class TestGuardsAndHelpers:
    def test_empty_horizons_raises(self, cfg: AppConfig, non_tidal_facility: Facility) -> None:
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        with pytest.raises(ValueError, match="at least one horizon"):
            hazard.assess(non_tidal_facility, [])

    def test_worst_for_horizon_no_applicable_returns_na(self, cfg: AppConfig) -> None:
        """With no indicator carrying ``applicable_for_horizon`` for the
        requested horizon id, the helper collapses to ``"NA"``."""
        hazard = _build_slr_hazard(cfg, _MockOpc(elevation_ft=4.0))
        assert hazard._worst_for_horizon([], "no_such_horizon") == "NA"
