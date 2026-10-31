"""scripts/analyze_drought_sweep.py: rung loading, band search, report (#383)."""

from __future__ import annotations

import importlib.util
import json
import pathlib

import numpy as np
import pandas as pd
import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "analyze_drought_sweep.py"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("analyze_drought_sweep", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _rung(tmp_path: pathlib.Path, cutoff: float, end: list[float]) -> pathlib.Path:
    rows = []
    meta = json.dumps({"spei_cutoff": cutoff})
    for i, e in enumerate(end):
        for h, v in (("baseline", 0.01 + 0.001 * i), ("mid_century", e / 2), ("end_century", e)):
            for ind, val in (
                ("spei_drought_fraction_12mo", v),
                ("spei_pm_drought_fraction_12mo", v * 1.1),
            ):
                rows.append(
                    {
                        "bldg_id": f"B{i}",
                        "hazard_id": "drought",
                        "indicator_name": ind,
                        "horizon_id": h,
                        "p50": val,
                        "source_metadata": meta,
                    }
                )
    rows.append(
        {
            "bldg_id": "B0",
            "hazard_id": "extreme_heat",
            "indicator_name": "x",
            "horizon_id": "baseline",
            "p50": 1.0,
            "source_metadata": "{}",
        }
    )
    path = tmp_path / f"rung_{cutoff}.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def test_the_cutoff_comes_from_provenance_not_the_file_name(mod, tmp_path) -> None:
    cutoff, df = mod.load_rung(_rung(tmp_path, -1.25, [0.1, 0.3, 0.6]))
    assert cutoff == -1.25
    assert set(df["indicator_name"]) == {mod.SPEI, mod.SPEI_PM}


def test_shares_follow_the_framework_band_rule(mod) -> None:
    # low < medium <= medium < high <= high
    assert mod.shares(np.array([0.1, 0.2, 0.3, 0.5]), 0.2, 0.5) == (0.25, 0.5, 0.25)


def test_no_candidate_lets_a_baseline_facility_leave_low(mod, tmp_path) -> None:
    _, df = mod.load_rung(_rung(tmp_path, -1.0, list(np.linspace(0.05, 0.9, 40))))
    w = mod.wide(df, mod.SPEI)
    cand = mod.band_candidates(w)
    assert not cand.empty
    assert (cand["medium"] > w["baseline"].max()).all()
    assert (cand["high"] > cand["medium"]).all()
    s = cand[["end_low", "end_medium", "end_high"]].sum(axis=1)
    np.testing.assert_allclose(s, 1.0)
    assert cand["bits_min"].is_monotonic_decreasing


def test_report_runs_end_to_end(mod, tmp_path) -> None:
    rungs = {}
    for c, end in (
        (-1.0, list(np.linspace(0.1, 0.9, 30))),
        (-2.0, list(np.linspace(0.02, 0.4, 30))),
    ):
        cutoff, df = mod.load_rung(_rung(tmp_path, c, end))
        rungs[cutoff] = df
    text = mod.report(rungs)
    assert "## Cutoff -1.00" in text and "## Cutoff -2.00" in text
    assert "Penman-Monteith companion" in text
    assert "Rank stability" in text
