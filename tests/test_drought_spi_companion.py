"""SPI is reported alongside SPEI, and does not change the drought score (#248, #6).

The statewide run returned drought `high` for all 26,206 facilities with no
`medium` anywhere. The cause is the PET term: SPEI is precipitation minus
potential evapotranspiration, PET is computed from temperature, and under
SSP3-7.0 temperature rises everywhere.

Measured over 8 cells x ~60 GCMs (`scripts/diagnose_spi_vs_spei.py`), median
drought fraction baseline -> end-century:

    SPEI  0.155 -> 0.933   (drift +0.779)
    SPI   0.158 -> 0.158   (drift +0.001)

So SPI is reported as a companion. It is deliberately NOT scored: the combiner
takes the worst indicator, SPEI is always the worse of the pair under warming,
so scoring both would cost the compute and change nothing. That is exactly what
happened to the April-1 SWE indicator in water_supply -- computed statewide and
surfaced nowhere.
"""

from __future__ import annotations

import numpy as np
import pytest

from cal_resilience.hazards._drought_utils import (
    CALIBRATION_YEAR_INITIAL,
    compute_spei_series,
    compute_spi_series,
    drought_fraction,
)


def _monthly_precip(n_years: int, *, mm_per_month: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.clip(rng.normal(mm_per_month, mm_per_month * 0.4, n_years * 12), 0, None)


class TestComputeSpiSeries:
    def test_it_returns_one_value_per_month(self) -> None:
        p = _monthly_precip(60, mm_per_month=50)
        out = compute_spi_series(p, data_start_year=CALIBRATION_YEAR_INITIAL)
        assert out.shape == p.shape

    def test_the_first_months_are_nan_burn_in(self) -> None:
        """A 12-month index cannot produce a value before 12 months exist. The
        NaNs must survive rather than being filled -- drought_fraction excludes
        them from both numerator and denominator."""
        out = compute_spi_series(
            _monthly_precip(60, mm_per_month=50), data_start_year=CALIBRATION_YEAR_INITIAL
        )
        assert np.isnan(out[:11]).all()

    def test_it_ignores_temperature_entirely(self) -> None:
        """The defining property. SPEI given the same precipitation but hotter
        temperatures moves; SPI cannot, because it never sees them."""
        p = _monthly_precip(60, mm_per_month=50)
        cool = compute_spi_series(p, data_start_year=CALIBRATION_YEAR_INITIAL)
        # There is no temperature argument to vary -- that IS the assertion.
        assert "pet" not in compute_spi_series.__code__.co_varnames
        assert np.allclose(
            cool,
            compute_spi_series(p, data_start_year=CALIBRATION_YEAR_INITIAL),
            equal_nan=True,
        )


class TestSpiDoesNotSaturateWhenSpeiDoes:
    def test_rising_pet_moves_spei_and_leaves_spi_alone(self) -> None:
        """The mechanism, reproduced in miniature.

        Same precipitation throughout. PET rises in the second half of the
        record, as it does under a warming scenario. SPEI's drought fraction
        must climb; SPI's must not move at all.
        """
        n_years = 80
        precip = _monthly_precip(n_years, mm_per_month=50, seed=7)
        months = n_years * 12
        # PET flat over the calibration window, then rising.
        pet = np.full(months, 60.0)
        pet[months // 2 :] = np.linspace(60.0, 130.0, months - months // 2)

        spei = compute_spei_series(
            monthly_precip_mm=precip,
            monthly_pet_mm=pet,
            data_start_year=CALIBRATION_YEAR_INITIAL,
        )
        spi = compute_spi_series(precip, data_start_year=CALIBRATION_YEAR_INITIAL)

        early, late = slice(12, months // 2), slice(months // 2, None)
        spei_drift = drought_fraction(spei[late]) - drought_fraction(spei[early])
        spi_drift = drought_fraction(spi[late]) - drought_fraction(spi[early])

        assert spei_drift > 0.20, f"SPEI should climb with PET; drift={spei_drift:.3f}"
        assert abs(spi_drift) < 0.10, f"SPI must not follow PET; drift={spi_drift:.3f}"

    def test_spi_still_responds_to_precipitation(self) -> None:
        """The other half: an index that never moves would be useless in a
        different way. SPI must track a genuine drying signal."""
        n_years = 80
        months = n_years * 12
        precip = _monthly_precip(n_years, mm_per_month=50, seed=3)
        precip[months // 2 :] *= 0.35  # a real drying trend
        spi = compute_spi_series(precip, data_start_year=CALIBRATION_YEAR_INITIAL)
        early, late = slice(12, months // 2), slice(months // 2, None)
        assert drought_fraction(spi[late]) > drought_fraction(spi[early]) + 0.20


class TestReportedNotScored:
    def test_spi_has_no_threshold_entry(self) -> None:
        """classify() is never called on it, so a thresholds entry would be
        dead config that invites the assumption it is applied."""
        import yaml

        with open("config/thresholds.yaml") as fh:
            th = yaml.safe_load(fh)["thresholds"]["drought"]
        assert "spei_drought_fraction_12mo" in th
        assert "spi_drought_fraction_12mo" not in th

    def test_the_indicator_is_declared_in_hazards_config(self) -> None:
        import yaml

        with open("config/hazards.yaml") as fh:
            drought = yaml.safe_load(fh)["hazards"]["drought"]
        names = [i["name"] for i in drought["indicators"]]
        assert "spi_12mo" in names

    def test_the_hazard_module_marks_it_unscored(self) -> None:
        """The provenance must say so, because a reader of the indicators CSV
        sees two drought rows and needs to know which one drove the band."""
        from pathlib import Path

        src = Path("cal_resilience/hazards/drought.py").read_text()
        assert '"scored": False' in src
        # And it must not be fed to classify().
        assert "classify(SPI_INDICATOR_NAME" not in src


@pytest.mark.slow
class TestAgainstRealData:
    def test_sacramento_reports_both_and_keeps_its_score(self) -> None:
        """Skips without a warm Cal-Adapt cache."""
        from cal_resilience.config import load_config
        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.hazards import load_builtin_hazards
        from cal_resilience.hazards import registry as hz
        from cal_resilience.portfolio.schema import Facility

        load_builtin_data_sources()
        load_builtin_hazards()
        cfg = load_config()
        facility = Facility(
            bldg_id="T-1",
            bldg_name="T",
            address="1 Way",
            city="Sacramento",
            county="Sacramento",
            latitude=38.58,
            longitude=-121.49,
        )
        try:
            result = hz.get("drought", cfg).assess(facility, cfg.default_horizon_specs())
        except Exception as exc:  # pragma: no cover - environment-dependent
            pytest.skip(f"Cal-Adapt data unavailable: {exc}")

        names = {i.indicator_name for i in result.indicator_results}
        assert {"spei_drought_fraction_12mo", "spi_drought_fraction_12mo"} <= names
        spi = [i for i in result.indicator_results if i.indicator_name.startswith("spi_")]
        assert all(i.source_metadata.get("scored") is False for i in spi)
