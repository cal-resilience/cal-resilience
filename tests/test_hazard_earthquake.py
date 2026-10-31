"""Unit tests for the Earthquake hazard module.

Mocks UsgsNshmSource so tests run offline. The slow integration test
that hits the real USGS designmaps endpoint lives in
tests/test_data_source_usgs_nshm.py.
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
def sf_facility() -> Facility:
    return Facility(
        bldg_id="38-A1",
        bldg_name="SF Civic Center",
        address="400 McAllister St",
        city="San Francisco",
        county="San Francisco",
        property_type="Courthouse",
        latitude=37.7749,
        longitude=-122.4194,
    )


@pytest.fixture()
def sac_facility() -> Facility:
    return Facility(
        bldg_id="34-C2",
        bldg_name="Sacramento Juvenile",
        address="9555 Kiefer Blvd",
        city="Sacramento",
        county="Sacramento",
        property_type="Courthouse",
        latitude=38.5766,
        longitude=-121.4944,
    )


class _MockNshm:
    """Stand-in for UsgsNshmSource that returns canned PGA values."""

    name = "usgs_nshm"
    source_metadata_key = "usgs_nshm_2023"

    def __init__(
        self, pgam: float, pgauh: float | None = None, pga84th: float | None = None
    ) -> None:
        self._pgam = float(pgam)
        self._pgauh = pgauh if pgauh is not None else float(pgam)
        self._pga84th = pga84th

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "vintage": "USGS NSHM 2018 (mock)",
            "site_class": "BC",
        }

    def get_pga_2pct_50yr(self, lat: float, lon: float) -> float:
        return self._pgam

    def get_full_record(self, lat: float, lon: float) -> dict:
        return {"pgam": self._pgam, "pgauh": self._pgauh, "pga84th": self._pga84th}


def _build_earthquake_hazard(cfg: AppConfig, mock_source: _MockNshm):
    from cal_resilience.hazards import earthquake as eq_mod

    hazard_registry.clear()
    hazard_registry.register("earthquake")(eq_mod.EarthquakeHazard)
    with patch.object(eq_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("earthquake", cfg)


class TestEarthquakeHazardScoring:
    @pytest.mark.parametrize(
        "pgam,expected",
        [
            (0.05, "low"),  # well below 0.10 g cutoff
            (0.09, "low"),  # just below cutoff
            (0.10, "medium"),  # exactly at low/medium boundary → medium
            (0.25, "medium"),  # mid medium band
            (0.39, "medium"),  # just below medium/high cutoff
            (0.40, "high"),  # exactly at medium/high boundary → high
            (0.55, "high"),  # SF design-PGA reference
            (0.87, "high"),  # Sonoma-like very-high seismic
        ],
    )
    def test_pga_drives_category(
        self,
        cfg: AppConfig,
        sf_facility: Facility,
        pgam: float,
        expected: str,
    ) -> None:
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=pgam))
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        result = hazard.assess(sf_facility, horizons)
        assert result.current_score == expected
        assert result.service_life_score == expected


class TestHorizonInvariance:
    def test_three_horizons_identical(self, cfg: AppConfig, sf_facility: Facility) -> None:
        # The USGS NSHM is a static map — no temporal projection.
        # All three horizons must return the same indicator value.
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.54, pgauh=0.75, pga84th=0.54))
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        result = hazard.assess(sf_facility, horizons)
        assert len(result.indicator_results) == 3
        values = [ind.value for ind in result.indicator_results]
        assert values == [0.54, 0.54, 0.54]
        assert result.current_score == result.service_life_score
        # No ensemble — robust agreement at every horizon.
        assert all(v == "robust" for v in result.ensemble_agreement.values())


class TestProvenanceFields:
    def test_indicator_carries_underlying_pga_components(
        self, cfg: AppConfig, sf_facility: Facility
    ) -> None:
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.54, pgauh=0.75, pga84th=0.54))
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        result = hazard.assess(sf_facility, horizons)
        meta = result.indicator_results[0].source_metadata
        assert meta["pga_design_g"] == pytest.approx(0.54)
        assert meta["pgauh_g"] == pytest.approx(0.75)
        assert meta["pga84th_g"] == pytest.approx(0.54)
        assert meta["deterministic_categorical"] is True
        assert meta["horizon_invariant"] is True

    def test_sacramento_pga84th_null_passes_through(
        self, cfg: AppConfig, sac_facility: Facility
    ) -> None:
        # Lower-hazard areas: pga84th is null in the API response.
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.25, pgauh=0.25, pga84th=None))
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        result = hazard.assess(sac_facility, horizons)
        meta = result.indicator_results[0].source_metadata
        assert meta["pga84th_g"] is None
        assert result.current_score == "medium"


class TestNotesAndRiskClass:
    def test_notes_carry_pga_value(self, cfg: AppConfig, sf_facility: Facility) -> None:
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.54))
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        result = hazard.assess(sf_facility, horizons)
        assert "0.540" in result.notes
        assert "USGS NSHM 2018" in result.notes
        assert "horizon-invariant" in result.notes

    def test_risk_class_one(self, cfg: AppConfig, sf_facility: Facility) -> None:
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.42))
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        result = hazard.assess(sf_facility, horizons)
        assert result.risk_class == 1


class TestPreconditions:
    def test_facility_without_coordinates_raises(self, cfg: AppConfig) -> None:
        bare = Facility(
            bldg_id="X-001",
            bldg_name="No coords",
            address="",
            city="?",
            county="?",
            property_type="Courthouse",
        )
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.5))
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        with pytest.raises(ValueError, match="no coordinates"):
            hazard.assess(bare, horizons)

    def test_empty_horizons_raises(self, cfg: AppConfig, sf_facility: Facility) -> None:
        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.5))
        with pytest.raises(ValueError, match="at least one horizon"):
            hazard.assess(sf_facility, [])


@pytest.mark.slow
class TestLiveDesignmaps:
    """End-to-end test against the live USGS designmaps endpoint."""

    def test_sf_civic_center_scores_high(self, cfg: AppConfig, sf_facility: Facility) -> None:
        from cal_resilience.data_sources import (
            load_builtin_data_sources,
        )
        from cal_resilience.data_sources import (
            registry as ds_reg,
        )
        from cal_resilience.hazards import earthquake as eq_mod

        # Force a fresh source instance and a guaranteed earthquake
        # registration (the autouse fixture above can clear earlier
        # registrations from this test module's imports).
        ds_reg._INSTANCES.clear()  # type: ignore[attr-defined]
        load_builtin_data_sources()
        if "earthquake" not in hazard_registry._REGISTRY:  # type: ignore[attr-defined]
            hazard_registry.register("earthquake")(eq_mod.EarthquakeHazard)
        hazard = hazard_registry.get("earthquake", cfg)
        horizons = [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]
        result = hazard.assess(sf_facility, horizons)
        assert result.current_score == "high"
        assert 0.4 <= float(result.indicator_results[0].value) <= 0.7


class TestNehrpSiteAmplification:
    """NEHRP / ASCE 7 site-class amplification of the BC-reference PGA when a
    Tier 2 record supplies building.site_class_asce_7 (earthquake v0.2 plan)."""

    @staticmethod
    def _horizons(cfg: AppConfig):
        return [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]

    @staticmethod
    def _detail(site_class):
        from cal_resilience.tier2.enums import ConfidenceLevel
        from cal_resilience.tier2.metadata import FieldMetadata
        from cal_resilience.tier2.models import FacilityDetail

        d = FacilityDetail(bldg_id="38-A1")
        d.building.site_class_asce_7 = FieldMetadata(
            value=site_class, source="geotech boring log", confidence=ConfidenceLevel.HIGH
        )
        return d

    def test_softer_soil_amplifies_and_can_raise_category(
        self, cfg: AppConfig, sf_facility: Facility
    ) -> None:
        from cal_resilience.tier2.enums import SiteClassASCE7

        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.35))  # medium at BC
        # Site class E, F_PGA=1.4 at 0.35 g -> 0.49 g -> high.
        res = hazard.assess(sf_facility, self._horizons(cfg), detail=self._detail(SiteClassASCE7.E))
        assert res.indicator_results[0].value == pytest.approx(0.49)
        assert res.current_score == "high"
        # No detail: unchanged at the BC reference -> medium.
        base = hazard.assess(sf_facility, self._horizons(cfg))
        assert base.indicator_results[0].value == pytest.approx(0.35)
        assert base.current_score == "medium"

    def test_low_to_medium_amplification(self, cfg: AppConfig, sf_facility: Facility) -> None:
        from cal_resilience.tier2.enums import SiteClassASCE7

        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.09))  # low at BC
        # Site class D, F_PGA=1.6 at 0.09 g -> 0.144 g -> medium.
        res = hazard.assess(sf_facility, self._horizons(cfg), detail=self._detail(SiteClassASCE7.D))
        assert res.indicator_results[0].value == pytest.approx(0.144)
        assert res.current_score == "medium"

    def test_harder_soil_de_amplifies(self, cfg: AppConfig, sf_facility: Facility) -> None:
        from cal_resilience.tier2.enums import SiteClassASCE7

        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.11))  # medium at BC
        # Site class A, F_PGA=0.8 -> 0.088 g -> low.
        res = hazard.assess(sf_facility, self._horizons(cfg), detail=self._detail(SiteClassASCE7.A))
        assert res.indicator_results[0].value == pytest.approx(0.088)
        assert res.current_score == "low"

    def test_site_class_f_flagged_not_amplified(
        self, cfg: AppConfig, sf_facility: Facility
    ) -> None:
        from cal_resilience.tier2.enums import SiteClassASCE7

        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.35))
        res = hazard.assess(sf_facility, self._horizons(cfg), detail=self._detail(SiteClassASCE7.F))
        # Site-specific study required -> not amplified; value unchanged.
        assert res.indicator_results[0].value == pytest.approx(0.35)
        amp = res.indicator_results[0].source_metadata["site_class_amplification"]
        assert amp["fpga"] is None
        assert "site-specific" in amp["datum"]

    def test_provenance_records_amplification(self, cfg: AppConfig, sf_facility: Facility) -> None:
        from cal_resilience.tier2.enums import SiteClassASCE7

        hazard = _build_earthquake_hazard(cfg, _MockNshm(pgam=0.40))
        res = hazard.assess(sf_facility, self._horizons(cfg), detail=self._detail(SiteClassASCE7.D))
        meta = res.indicator_results[0].source_metadata
        amp = meta["site_class_amplification"]
        assert amp["site_class"] == "d"
        assert amp["fpga"] == pytest.approx(1.2)  # D at 0.40 g
        assert amp["pga_bc_g"] == pytest.approx(0.40)
        assert amp["pga_site_g"] == pytest.approx(0.48)
        assert "site_class_source" in amp
        assert meta["pga_bc_g"] == pytest.approx(0.40)
        assert meta["pga_design_g"] == pytest.approx(0.48)  # the classified value
        # No-detail run carries a None amplification block (v0.1 behaviour).
        base = hazard.assess(sf_facility, self._horizons(cfg))
        assert base.indicator_results[0].source_metadata["site_class_amplification"] is None

    def test_amplification_does_not_drive_cols_5_7(self) -> None:
        # site_class_asce_7 refines the shaking SCORE, never LEED cols 5-7.
        from cal_resilience.hazards._tier2 import (
            derive_adaptive_capacity,
            derive_potential_impact,
            derive_sensitivity,
        )
        from cal_resilience.tier2.enums import SiteClassASCE7

        detail = self._detail(SiteClassASCE7.E)
        assert derive_sensitivity(detail, "earthquake") is None
        assert derive_adaptive_capacity(detail, "earthquake") is None
        assert derive_potential_impact(detail, "earthquake", "high", None, None) is None
