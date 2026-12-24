"""The SPEI failed-fit count computes its own L-moments; they must agree with
``climate_indices``.

``count_failed_pearson_months`` used to call the private
``climate_indices.lmoments._estimate_lmoments``, which 3.4.0 removed. It now
uses ``_drought_utils.sample_lmoments``. These tests hold it to the library on
whichever version is installed, so a later change to the library's fit shows up
here rather than as a silently wrong count in provenance.
"""

from __future__ import annotations

import numpy as np
import pytest

from cal_resilience.hazards._drought_utils import pearson_fit_fails, sample_lmoments


def _library_refuses(values: np.ndarray) -> bool:
    from climate_indices import lmoments

    finite = values[~np.isnan(values)]
    try:
        lmoments.fit(finite)
    except ValueError:
        return True
    return False


def _samples() -> list[tuple[str, np.ndarray]]:
    rng = np.random.default_rng(196)
    out = [
        ("constant", np.full(30, -250.0)),
        ("one outlier", np.array([-250.0] * 29 + [5000.0])),
        ("one low outlier", np.array([-5000.0] + [-250.0] * 29)),
        ("two values", np.array([-250.0] * 15 + [-240.0] * 15)),
        ("four values", np.array([-3.0, -1.0, 2.0, 9.0])),
        ("three values", np.array([-3.0, -1.0, 2.0])),
        ("with gaps", np.r_[rng.normal(-100, 40, 25), [np.nan] * 5]),
    ]
    for k in range(40):
        out.append((f"normal {k}", rng.normal(-100, 40, 30)))
        out.append((f"gamma {k}", rng.gamma(0.3 + k / 20, 50, 30) - 200))
    return out


@pytest.mark.parametrize("name,values", _samples(), ids=lambda v: v if isinstance(v, str) else "")
def test_failure_rule_matches_the_library(name: str, values: np.ndarray) -> None:
    assert pearson_fit_fails(values) == _library_refuses(values), name


def test_lmoments_match_the_textbook_values() -> None:
    # Hosking (1990): for 1..n, l1 = (n+1)/2, l2 = (n+1)/6, t3 = 0.
    l1, l2, t3 = sample_lmoments(np.arange(1.0, 11.0))
    assert l1 == pytest.approx(5.5)
    assert l2 == pytest.approx(11 / 6)
    assert t3 == pytest.approx(0.0, abs=1e-12)


def test_a_constant_sample_has_no_l_scale() -> None:
    assert sample_lmoments(np.full(30, 0.1))[1] == 0.0


def _symmetric_monthly(years: int = 30) -> np.ndarray:
    # Every calendar month draws the same sample, symmetric about 50 mm: the
    # L-skew is zero to rounding, the near-normal case lmoments.fit returns
    # as skew = 0.0.
    yearly = np.array([50.0 + ((y % 15) - 7) * 2.0 for y in range(years)])
    return np.repeat(yearly, 12)


def test_near_normal_fit_is_silent_and_unchanged() -> None:
    import warnings

    from climate_indices import compute, indices

    from cal_resilience.hazards._drought_utils import compute_spi_series

    x = _symmetric_monthly()
    kw = dict(data_start_year=1961, calibration_year_initial=1961, calibration_year_final=1990)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        ours = compute_spi_series(x, scale=1, **kw)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        raw = indices.spi(
            values=x,
            scale=1,
            distribution=indices.Distribution.pearson,
            periodicity=compute.Periodicity.monthly,
            **kw,
        )
    np.testing.assert_array_equal(ours, raw)
    assert not np.isnan(ours).any()
