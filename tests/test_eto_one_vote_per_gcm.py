"""The projected-ETo library takes its percentiles over models, not runs.

``ensemble_handling.md`` decision 2: per GCM, the ``r1i1p1f1`` run's value, else
the median of that GCM's runs, then percentiles across GCMs. The build used to
take percentiles across whatever runs reached it. Since #357 that was one run
per GCM except for a model without ``r1i1p1f1`` (HadGEM3-GC31-LL), which still
voted once per run.

The synthetic ensemble below makes the two rules give different medians:

    AAA  r1 = 3, r2 = 100   -> 3 (r1i1p1f1; r2 ignored)
    HAD  4, 5, 9 (no r1)     -> 5 (median of its runs)
    BBB  r1 = 6              -> 6

    per model: median(3, 5, 6) = 5      per run: median(3, 100, 4, 5, 9, 6) = 5.5
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import numpy as np
import pandas as pd
import pytest

from cal_resilience.hazards._ensemble import collapse_rows_to_gcm, collapse_to_gcm

ROOT = pathlib.Path(__file__).resolve().parents[1]
LABELS = [
    "LOCA2_AAA_r1i1p1f1",
    "LOCA2_AAA_r2i1p1f1",
    "LOCA2_HAD_r1i1p1f3",
    "LOCA2_HAD_r2i1p1f3",
    "LOCA2_HAD_r3i1p1f3",
    "LOCA2_BBB_r1i1p1f1",
]
LEVELS = np.array([3.0, 100.0, 4.0, 5.0, 9.0, 6.0])


@pytest.fixture()
def build(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "build_eto_library", ROOT / "scripts" / "build_eto_library.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- #
# the element-wise collapse equals the per-value rule
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("seed", range(20))
def test_rows_collapse_equals_collapse_to_gcm_at_every_position(seed: int) -> None:
    rng = np.random.default_rng(seed)
    vals = rng.normal(5.0, 2.0, size=(len(LABELS), 40))
    vals[rng.random(vals.shape) < 0.15] = np.nan  # including r1i1p1f1 gaps
    got, names = collapse_rows_to_gcm(vals, LABELS)
    assert names == ("AAA", "HAD", "BBB")
    for k in range(vals.shape[1]):
        want, want_names, _ = collapse_to_gcm(vals[:, k], LABELS)
        present = [names.index(n) for n in want_names]
        np.testing.assert_array_equal(got[present, k], want)
        absent = [i for i in range(len(names)) if i not in present]
        assert np.isnan(got[absent, k]).all()  # a model with no finite run here


def test_rows_collapse_refuses_mismatched_labels() -> None:
    with pytest.raises(ValueError, match="labels"):
        collapse_rows_to_gcm(np.zeros((3, 2)), LABELS)


# --------------------------------------------------------------------------- #
# the build, end to end, on a synthetic ensemble
# --------------------------------------------------------------------------- #
def test_the_build_takes_percentiles_over_models(build, monkeypatch, tmp_path) -> None:
    import cal_resilience.data_sources as ds

    days = pd.date_range("2031-01-01", "2031-12-31", freq="D")
    eto = np.repeat(LEVELS[:, None], len(days), axis=1)  # mm/day, constant per run

    monkeypatch.setattr(
        build,
        "_stations",
        lambda: pd.DataFrame(
            {
                "station": [1],
                "name": ["Test"],
                "county": ["Yolo"],
                "lat": [38.5],
                "lon": [-121.8],
                "elev_m": [20.0],
            }
        ),
    )
    monkeypatch.setattr(build, "_cached", lambda *a, **k: True)
    monkeypatch.setattr(build, "_eto_per_member", lambda *a, **k: (days, eto, list(LABELS)))
    monkeypatch.setattr(ds, "load_builtin_data_sources", lambda: None)
    monkeypatch.setattr(ds, "get_source", lambda name: object())
    out = tmp_path / "lib"
    monkeypatch.setattr(
        sys,
        "argv",
        ["build", "--out-dir", str(out), "--scenarios", "ssp2-4.5", "--no-substitutes", "--daily"],
    )
    assert build.main() in (0, None)  # main returns None on success

    annual = pd.read_csv(out / "eto_annual.csv")
    assert set(annual.n_members) == {3} and set(annual.n_runs) == {6}
    # median over models (3, 5, 6) x 365 days, not over runs (5.5 x 365)
    assert annual["annual_mm_p50"].tolist() == pytest.approx([5.0 * 365] * len(annual))

    monthly = pd.read_csv(out / "eto_monthly_climatology.csv")
    assert monthly["eto_mm_day_p50"].tolist() == pytest.approx([5.0] * len(monthly))

    daily = pd.concat(pd.read_csv(f) for f in out.rglob("*_daily.csv"))
    assert daily["eto_mm_p50"].tolist() == pytest.approx([5.0] * len(daily))
    assert set(daily.n_members) == {3}
