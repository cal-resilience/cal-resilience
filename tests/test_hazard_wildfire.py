"""Unit tests for the Wildfire reference hazard module.

Mocks CalFireFhszSource so the tests run offline. The integration test
that hits the real CAL FIRE GeoParquet is exercised via the prototype
run, not pytest, because it requires the layer to be acquired first.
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
def sacramento_facility() -> Facility:
    return Facility(
        bldg_id="SAC-001",
        bldg_name="Downtown Sacramento Building",
        address="100 First St",
        city="Sacramento",
        county="Sacramento",
        property_type="Courthouse",
        latitude=38.58,
        longitude=-121.49,
    )


class _MockCalFire:
    """Stand-in for CalFireFhszSource that returns a fixed FHSZ class.

    Optionally also mocks ``multi_ring_exposure`` (the generic ring routine
    behind the near-field score) with a fixed score; if ``multi_ring_score``
    is left at ``None`` the score is 0.0 (used by the FHSZ-only legacy tests).
    """

    name = "calfire_fhsz"
    source_metadata_key = "calfire_fhsz"

    def __init__(self, class_value: str, multi_ring_score: float | None = None) -> None:
        self._class = class_value
        self._multi_ring_score = multi_ring_score

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def classify(self, lat: float, lon: float) -> str:
        return self._class

    def multi_ring_exposure(
        self,
        lat: float,
        lon: float,
        rings: list[dict],
        class_weights: dict[str, float],
        max_search_km: float = 20.0,
    ) -> dict:
        score = self._multi_ring_score if self._multi_ring_score is not None else 0.0
        return {
            "score": score,
            "per_ring": [
                {
                    "id": r["id"],
                    "inner_km": r["inner_km"],
                    "outer_km": r["outer_km"],
                    "weight": r["weight"],
                    "area_fractions": {"non_classified": 1.0},
                    "ring_contribution": 0.0,
                }
                for r in rings
            ],
            "excluded_ocean_km2": 0.0,
            "params": {
                "rings": rings,
                "class_weights": class_weights,
                "max_search_km": max_search_km,
                "ocean_exclusion": "not_applied_v1",
            },
        }


def _build_wildfire_hazard(cfg: AppConfig, mock_source: _MockCalFire):
    from cal_resilience.hazards import wildfire as wf_mod

    hazard_registry.clear()
    hazard_registry.register("wildfire")(wf_mod.WildfireHazard)
    with patch.object(wf_mod, "get_source", return_value=mock_source):
        return hazard_registry.get("wildfire", cfg)


class TestOffGridBuildingKeepsItsOverlays:
    """off_grid_facilities.md: the substitute moves the climate sampling point
    only. Through statewide-run-018 wildfire read its fire hazard zone and
    0-500 m measure at the substitute cell too, 2.6-4.5 km from the building."""

    def test_overlays_at_the_building_climate_at_the_substitute(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        overlay_points: list[tuple[float, float]] = []

        class _Recording(_MockCalFire):
            def classify(self, lat: float, lon: float) -> str:
                overlay_points.append((lat, lon))
                return super().classify(lat, lon)

            def multi_ring_exposure(self, lat, lon, *a, **k) -> dict:
                overlay_points.append((lat, lon))
                return super().multi_ring_exposure(lat, lon, *a, **k)

        hazard = _build_wildfire_hazard(cfg, _Recording("moderate"))
        climate_points: list[tuple[float, float]] = []
        hazard._compound_triggering = lambda lat, lon, horizons: climate_points.append((lat, lon))
        fac = sacramento_facility.model_copy(update={"climate_sampling_point": (38.60, -121.52)})
        hazard.assess(fac, cfg.default_horizon_specs())
        assert overlay_points == [(38.58, -121.49)] * 2
        assert climate_points == [(38.60, -121.52)]

    def test_the_sampling_point_is_not_exported(self, sacramento_facility: Facility) -> None:
        fac = sacramento_facility.model_copy(update={"climate_sampling_point": (38.60, -121.52)})
        assert "climate_sampling_point" not in fac.model_dump()


class TestWildfireHazard:
    def test_very_high_fhsz_maps_to_high_score(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("very_high"))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        assert result.current_score == "high"
        assert result.service_life_score == "high"
        # Per-percentile fields collapse to the same category for a deterministic lookup.
        assert result.current_score_p17 == "high"
        assert result.current_score_p83 == "high"
        assert result.service_life_score_p17 == "high"
        assert result.service_life_score_p83 == "high"

    def test_non_classified_maps_to_low(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("non_classified"))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        assert result.current_score == "low"
        assert result.service_life_score == "low"

    def test_horizon_invariant(self, cfg: AppConfig, sacramento_facility: Facility) -> None:
        """Same FHSZ class is reported at every horizon (FHSZ is current-state only)."""
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("high"))
        horizons = cfg.default_horizon_specs()
        result = hazard.assess(sacramento_facility, horizons)
        # Filter to the FHSZ indicator — near_field_exposure_500m carries a
        # numeric score rather than a class string and is checked
        # separately by the near-field tests below.
        fhsz_seen = {
            ir.horizon_id: ir.value
            for ir in result.indicator_results
            if ir.indicator_name == "fhsz_class"
        }
        assert set(fhsz_seen.keys()) == {h.id for h in horizons}
        assert set(fhsz_seen.values()) == {"high"}

    def test_indicator_results_carry_deterministic_flag(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("high"))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        for ir in result.indicator_results:
            assert ir.ensemble is None  # no ensemble propagation for categorical
            assert ir.source_metadata.get("deterministic_categorical") is True
            assert (
                ir.source_metadata.get("ensemble_propagation")
                == "not applicable (categorical lookup)"
            )

    def test_ensemble_agreement_is_robust(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("moderate"))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        for h in cfg.default_horizon_specs():
            assert result.ensemble_agreement[h.id] == "robust"

    def test_missing_coordinates_raises(self, cfg: AppConfig) -> None:
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("high"))
        ungeocoded = Facility(
            bldg_id="NOGEO",
            bldg_name="no coords",
            address="N/A",
            city="Nowhere",
            county="Nowhere",
        )
        with pytest.raises(ValueError):
            hazard.assess(ungeocoded, cfg.default_horizon_specs())

    def test_notes_record_fhsz_class(self, cfg: AppConfig, sacramento_facility: Facility) -> None:
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("very_high"))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        assert "very_high" in result.notes
        assert "hectares_burned" in result.notes  # documented as deferred

    def test_hectares_burned_is_acknowledged_as_not_implemented(self) -> None:
        from cal_resilience.hazards import wildfire as wf_mod

        assert "hectares_burned" in wf_mod.NOT_YET_IMPLEMENTED_INDICATORS

    def test_near_field_indicator_appears_per_horizon(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """Each horizon carries fhsz_class + near_field_exposure_500m (#375)."""
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("non_classified", multi_ring_score=0.05))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        per_horizon: dict[str, set[str]] = {}
        for ir in result.indicator_results:
            per_horizon.setdefault(ir.horizon_id, set()).add(ir.indicator_name)
        for horizon_id, names in per_horizon.items():
            assert "fhsz_class" in names, f"{horizon_id} missing fhsz_class"
            assert "near_field_exposure_500m" in names, f"{horizon_id} missing near_field"
            assert "multi_ring_exposure" not in names  # the 0-20 km rings are retired

    def test_near_field_bands_are_anchored_to_the_fhsz_classes(self, cfg: AppConfig) -> None:
        """0.20 = land entirely Moderate, 0.50 = entirely High (wildfire_methodology.md)."""
        block = cfg.thresholds.thresholds["wildfire"]["near_field_exposure_500m"]
        cw = block["class_weights"]
        assert block["medium_lower_bound"] == cw["moderate"]
        assert block["high_lower_bound"] == cw["high"]
        assert sum(r["weight"] for r in block["rings"]) == pytest.approx(1.0)
        assert max(r["outer_km"] for r in block["rings"]) == pytest.approx(0.5)
        assert "multi_ring_exposure" not in cfg.thresholds.thresholds["wildfire"]

    def test_near_field_score_promotes_at_point_low_to_medium(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """A non_classified at-point + medium near field → combined medium."""
        # 0.25 sits in the [0.20, 0.50) "medium" band.
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("non_classified", multi_ring_score=0.25))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        assert result.service_life_score == "medium"

    def test_near_field_score_promotes_to_high(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """A non_classified at-point + a high near field → combined high."""
        # 0.60 >= 0.50 high_lower_bound.
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("non_classified", multi_ring_score=0.60))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        assert result.service_life_score == "high"

    def test_a_score_below_the_moderate_anchor_stays_low(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """0.15 would have been medium under the old 0.10 band; it is low now."""
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("non_classified", multi_ring_score=0.15))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        near = [
            ir for ir in result.indicator_results if ir.indicator_name == "near_field_exposure_500m"
        ]
        assert near and hazard.classify("near_field_exposure_500m", near[0].value) == "low"

    def test_at_point_high_dominates_over_zero_near_field(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """very_high at-point + 0.0 near field → combined high (worst-of)."""
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("very_high", multi_ring_score=0.0))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        assert result.service_life_score == "high"

    def test_near_field_per_tier_breakdown_in_metadata(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        """The IndicatorResult carries the per-tier breakdown for the workbook diagnostic."""
        hazard = _build_wildfire_hazard(cfg, _MockCalFire("non_classified", multi_ring_score=0.15))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        near_irs = [
            ir for ir in result.indicator_results if ir.indicator_name == "near_field_exposure_500m"
        ]
        assert near_irs
        per_tier = near_irs[0].source_metadata.get("near_field_per_tier")
        assert per_tier is not None
        # Three Beverly tiers: radiant, short-range and long-range spotting.
        assert [t["id"] for t in per_tier] == [
            "radiant_0_30m",
            "short_spot_30_100m",
            "long_spot_100_500m",
        ]
        for entry in per_tier:
            assert {"id", "inner_km", "outer_km", "weight", "area_fractions"} <= set(entry)


class TestLeedRowAgreement:
    """The LEED writer renders categorical hazards as 'robust (deterministic)'."""

    def test_wildfire_agreement_renders_with_deterministic_suffix(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        from cal_resilience.scoring.leed_v5 import assess_to_leed_row

        hazard = _build_wildfire_hazard(cfg, _MockCalFire("very_high"))
        result = hazard.assess(sacramento_facility, cfg.default_horizon_specs())
        rows = assess_to_leed_row(sacramento_facility, [result])
        wf_row = rows["wildfire"]
        assert wf_row["ensemble_agreement"] == "robust (deterministic)"
        assert wf_row["ensemble_range"] == "[high, high, high]"


class _MockCalAdaptFW:
    """4-variable Cal-Adapt mock for compound-triggering. A bimodal 'spike'
    design: a fixed number of fire-weather days per year (tasmax/wind high, RH
    low, precip zero), more of them in the future so the compound count rises.
    All members identical -> tight ensemble, robust agreement."""

    name = "cal_adapt"
    source_metadata_key = "cal_adapt_mock"

    def __init__(self, baseline_days: int = 10, future_days: int = 40) -> None:
        self._baseline_days = baseline_days
        self._future_days = future_days

    def is_available(self) -> bool:
        return True

    def describe(self) -> dict:
        return {"source_metadata_key": self.source_metadata_key, "mock": True}

    def fetch_point_cached(
        self,
        *,
        variable,
        lat,
        lon,
        scenario,
        start_year,
        end_year,
        timescale="daily",
        downscaling_method="Statistical",
    ):
        import numpy as np
        import pandas as pd
        import xarray as xr

        times = pd.date_range(f"{start_year}-01-01", f"{end_year}-12-31", freq="D")
        future = scenario != "historical"
        k = self._future_days if future else self._baseline_days
        spike = times.dayofyear.values <= k  # first k days of each year are fire-weather
        table = {
            "tasmax": (np.where(spike, 315.0, 290.0), "K"),  # hot spikes
            "hurs": (np.where(spike, 8.0, 55.0), "%"),  # low RH -> high VPD
            "wspeed": (np.where(spike, 9.0, 1.0), "m s-1"),  # windy spikes
            "pr": (np.where(spike, 0.0, 6.0), "mm"),  # dry spikes
        }
        vals, units = table.get(variable, (np.zeros(len(times)), ""))
        n_sim = 3
        data = np.repeat(vals.reshape(len(times), 1), n_sim, axis=1)
        return xr.DataArray(
            data,
            dims=["time", "simulation"],
            coords={"time": times, "simulation": list(range(n_sim))},
            attrs={"units": units},
        )


class _MaskedCalAdapt(_MockCalAdaptFW):
    """A cell over water: every variable is NaN at every time and run."""

    def fetch_point_cached(self, **kwargs):
        da = super().fetch_point_cached(**kwargs)
        return da * float("nan")


class _RaisingCalAdapt(_MockCalAdaptFW):
    def fetch_point_cached(self, **kwargs):
        raise RuntimeError("cal-adapt unavailable")


def _build_wildfire_hybrid(cfg: AppConfig, fhsz_mock: _MockCalFire, cal_adapt_mock):
    from cal_resilience.hazards import wildfire as wf_mod

    hazard_registry.clear()
    hazard_registry.register("wildfire")(wf_mod.WildfireHazard)

    def _dispatch(source_id: str):
        return cal_adapt_mock if source_id == "cal_adapt" else fhsz_mock

    with patch.object(wf_mod, "get_source", side_effect=_dispatch):
        return hazard_registry.get("wildfire", cfg)


class TestCompoundTriggering:
    @staticmethod
    def _horizons(cfg: AppConfig):
        return [cfg.scenarios.horizons[h] for h in cfg.scenarios.default_horizons]

    def test_compound_projects_low_to_high(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        # Low FHSZ so the projecting compound signal drives the combined score.
        hazard = _build_wildfire_hybrid(
            cfg, _MockCalFire("non_classified"), _MockCalAdaptFW(baseline_days=10, future_days=60)
        )
        res = hazard.assess(sacramento_facility, self._horizons(cfg))
        # baseline ~10 compound days/yr (low, < 22), future ~60 (high, >= 45) -> projects.
        assert res.current_score == "low"
        assert res.service_life_score == "high"
        # The compound IndicatorResult is present, carries an ensemble, and is
        # NOT horizon-invariant (the FHSZ indicator still is -> a hybrid).
        names = {ir.indicator_name for ir in res.indicator_results}
        assert "compound_fire_weather_days" in names
        compound = next(
            ir for ir in res.indicator_results if ir.indicator_name == "compound_fire_weather_days"
        )
        assert compound.ensemble is not None
        assert compound.source_metadata["horizon_invariant"] is False
        assert any(
            ir.source_metadata.get("horizon_invariant") for ir in res.indicator_results
        )  # FHSZ still invariant -> genuinely hybrid

    def test_worst_of_keeps_high_fhsz(self, cfg: AppConfig, sacramento_facility: Facility) -> None:
        # High FHSZ dominates even when the compound count is low at both horizons.
        hazard = _build_wildfire_hybrid(
            cfg, _MockCalFire("very_high"), _MockCalAdaptFW(baseline_days=2, future_days=2)
        )
        res = hazard.assess(sacramento_facility, self._horizons(cfg))
        assert res.current_score == "high"
        assert res.service_life_score == "high"

    def test_fallback_to_deterministic_when_cal_adapt_fails(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_wildfire_hybrid(cfg, _MockCalFire("high"), _RaisingCalAdapt())
        res = hazard.assess(sacramento_facility, self._horizons(cfg))
        # Deterministic-only: no compound indicator; horizon-invariant preserved.
        names = {ir.indicator_name for ir in res.indicator_results}
        assert "compound_fire_weather_days" not in names
        assert res.current_score == res.service_life_score == "high"

    def test_masked_cell_reports_na_instead_of_crashing(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        # A cell with no LOCA2 data (over water) gives all-NaN series. The
        # per-cell engine reaches this; the facility path substitutes first.
        hazard = _build_wildfire_hybrid(cfg, _MockCalFire("non_classified"), _MaskedCalAdapt())
        out = hazard._compound_triggering(
            float(sacramento_facility.latitude),
            float(sacramento_facility.longitude),
            self._horizons(cfg),
        )
        assert out is not None
        svc = self._horizons(cfg)[-1].id
        assert out["indicators"][svc].p50 is None
        assert "compound_fire_weather_days(service-life p50)=NA" in out["notes"]
