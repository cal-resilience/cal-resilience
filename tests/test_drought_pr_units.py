"""Drought precipitation units and PET latitude (#383).

LOCA2-Hybrid publishes ``pr`` as a flux in kg m-2 s-1. The drought hazard
assumed mm/day and never converted it, so precipitation entered SPEI 86,400x
too small and the "SPEI" was effectively a standardised -PET index. These tests
pin the conversion, refuse unconverted or unlabelled precipitation, and pin
the cell-centre PET latitude that makes one cell's drought value well defined.
"""

from __future__ import annotations

import numpy as np
import pytest
import xarray as xr

from cal_resilience import load_config
from cal_resilience.config import AppConfig
from cal_resilience.data_sources.cal_adapt import loca2_cell_center, snap_to_loca2_cell
from cal_resilience.hazards._drought_utils import SECONDS_PER_DAY, precip_to_mm_per_day
from cal_resilience.portfolio.schema import Facility
from tests.test_hazard_drought import (  # noqa: F401  (_fresh_registries is an autouse fixture)
    _build_drought_hazard,
    _fresh_registries,
    _MockCalAdaptForDrought,
)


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
        construction_year=2005,
        latitude=38.58,
        longitude=-121.49,
    )


class TestPrecipToMmPerDay:
    def test_flux_is_multiplied_by_seconds_per_day(self) -> None:
        flux = np.array([1.0e-5, 2.0e-5, 0.0])
        np.testing.assert_allclose(precip_to_mm_per_day(flux, "kg m-2 s-1"), flux * 86_400)

    @pytest.mark.parametrize("units", ["kg m-2 s-1", " KG M-2 S-1 ", "kg  m-2  s-1", "kg/m2/s"])
    def test_flux_spellings(self, units: str) -> None:
        out = precip_to_mm_per_day(np.array([1.0e-5]), units)
        assert out[0] == pytest.approx(1.0e-5 * SECONDS_PER_DAY)

    def test_mm_per_day_passes_through(self) -> None:
        mm = np.array([0.0, 2.5, 10.0])
        np.testing.assert_array_equal(precip_to_mm_per_day(mm, "mm/day"), mm)

    @pytest.mark.parametrize("units", [None, "", "m", "inches"])
    def test_missing_or_unknown_units_raise(self, units: str | None) -> None:
        with pytest.raises(ValueError, match="#383"):
            precip_to_mm_per_day(np.array([2.0]), units)

    def test_a_flux_mislabelled_as_mm_per_day_is_refused(self) -> None:
        # The exact failure #383 describes: flux magnitudes under a mm/day label.
        with pytest.raises(ValueError, match="almost certainly wrong"):
            precip_to_mm_per_day(np.full(365, 1.8e-5), "mm/day")

    def test_an_all_nan_record_is_not_judged(self) -> None:
        # An off-grid (masked) cell has no values to judge; NaN must pass
        # through so the existing NaN handling reports the absence.
        out = precip_to_mm_per_day(np.full(10, np.nan), "kg m-2 s-1")
        assert np.isnan(out).all()


class TestCellCentre:
    @pytest.mark.parametrize("lat,lon", [(38.58, -121.49), (34.0001, -118.2499), (41.99, -124.0)])
    def test_centre_lies_in_the_same_cell(self, lat: float, lon: float) -> None:
        clat, clon = loca2_cell_center(lat, lon)
        assert snap_to_loca2_cell(clat, clon) == snap_to_loca2_cell(lat, lon)
        i, j = snap_to_loca2_cell(lat, lon)
        assert (clat, clon) == ((i + 0.5) / 32, (j + 0.5) / 32)


class _FluxMock(_MockCalAdaptForDrought):
    """The same synthetic ensemble, with ``pr`` delivered as LOCA2 does."""

    def fetch_point_cached(self, **kwargs) -> xr.DataArray:  # type: ignore[override]
        da = super().fetch_point_cached(**kwargs)
        if kwargs["variable"] == "pr":
            return (da / SECONDS_PER_DAY).assign_attrs(units="kg m-2 s-1")
        return da


class _UnlabelledMock(_MockCalAdaptForDrought):
    def fetch_point_cached(self, **kwargs) -> xr.DataArray:  # type: ignore[override]
        da = super().fetch_point_cached(**kwargs)
        if kwargs["variable"] == "pr":
            return da.drop_attrs()
        return da


def _ensembles(result) -> dict[tuple[str, str], tuple[float, ...]]:
    return {(ir.indicator_name, ir.horizon_id): ir.ensemble for ir in result.indicator_results}


_PROFILE = dict(
    baseline_precip_factors=[1.0] * 4,
    future_precip_factors=[0.7] * 4,
    future_temp_shift_celsius=4.0,
)


class TestDroughtHazardUnits:
    def test_flux_input_equals_mm_per_day_input(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        horizons = cfg.default_horizon_specs()
        mm = _build_drought_hazard(cfg, _MockCalAdaptForDrought(**_PROFILE)).assess(
            sacramento_facility, horizons
        )
        flux = _build_drought_hazard(cfg, _FluxMock(**_PROFILE)).assess(
            sacramento_facility, horizons
        )
        a, b = _ensembles(mm), _ensembles(flux)
        assert a.keys() == b.keys()
        for key in a:
            np.testing.assert_allclose(b[key], a[key], rtol=0, atol=1e-12, err_msg=str(key))
        assert mm.service_life_score == flux.service_life_score

    def test_provenance_records_the_conversion(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        result = _build_drought_hazard(cfg, _FluxMock(**_PROFILE)).assess(
            sacramento_facility, cfg.default_horizon_specs()
        )
        spei = next(
            ir
            for ir in result.indicator_results
            if ir.indicator_name == "spei_drought_fraction_12mo"
        )
        assert spei.source_metadata["precip_units_source"] == "kg m-2 s-1"
        assert spei.source_metadata["precip_units_used"] == "mm/day"

    def test_unlabelled_precipitation_is_refused(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        hazard = _build_drought_hazard(cfg, _UnlabelledMock(**_PROFILE))
        with pytest.raises(ValueError, match="#383"):
            hazard.assess(sacramento_facility, cfg.default_horizon_specs())


class TestCellCentreLatitude:
    def test_two_buildings_in_one_cell_get_one_drought_value(
        self, cfg: AppConfig, sacramento_facility: Facility
    ) -> None:
        # Both points lie in the same 1/32 degree cell but ~2.5 km apart in
        # latitude. With the building's own latitude their PET differed.
        north = sacramento_facility.model_copy(update={"bldg_id": "N", "latitude": 38.6240})
        south = sacramento_facility.model_copy(update={"bldg_id": "S", "latitude": 38.5940})
        assert snap_to_loca2_cell(38.6240, -121.49) == snap_to_loca2_cell(38.5940, -121.49)
        horizons = cfg.default_horizon_specs()
        rn = _build_drought_hazard(cfg, _FluxMock(**_PROFILE)).assess(north, horizons)
        rs = _build_drought_hazard(cfg, _FluxMock(**_PROFILE)).assess(south, horizons)
        assert _ensembles(rn) == _ensembles(rs)
        spei = next(
            ir for ir in rn.indicator_results if ir.indicator_name == "spei_drought_fraction_12mo"
        )
        assert spei.source_metadata["pet_latitude"] == loca2_cell_center(38.6240, -121.49)[0]
