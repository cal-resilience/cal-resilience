"""`coastal_damping` marks the stations LOCA2 barely warms (#257).

A user who sorts this dataset by warming finds California stations that
scarcely warm at all: on the 261-station build, Port Hueneme goes -1.79% from
baseline to end-century under ssp5-8.5 against a +12.96% median. That is real --
LOCA2 damps the warming signal at the immediate shoreline, where sea surface
temperature dominates the boundary condition -- and the honest place to answer
it is in the data rather than only in the memo.

Two properties the flag must keep, both easy to lose in a refactor:

**Descriptive, not corrective.** No ETo value changes. The flag says "this row
is far below the statewide distribution", nothing more.

**Not a substitution artefact.** 9 of the 11 flagged stations are sampled at
their own cell, and the most damped station in the dataset was never
substituted. A reader who conflates the two would conclude the off-grid
substitution depresses warming, which the data contradicts.

The frames here are synthetic. The flag is a pure function of the assembled
rows, so a cache-backed test would be slower and answer a different question.
"""

from __future__ import annotations

import importlib.util

import pytest

SPEC = importlib.util.spec_from_file_location("bel", "scripts/build_eto_library.py")
bel = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(bel)

MED = "annual_mm_p50"


def _rows(warming_by_station: dict[int, float], scenario: str = "ssp5-8.5") -> list[dict]:
    """One baseline and one end-century row per station, at a given warming."""
    out = []
    for st, pct in warming_by_station.items():
        base = 1000.0
        out.append(
            {
                "station": st,
                "name": f"S{st}",
                "scenario": "historical",
                "horizon": "baseline",
                MED: base,
                "off_grid_substituted": False,
            }
        )
        out.append(
            {
                "station": st,
                "name": f"S{st}",
                "scenario": scenario,
                "horizon": "end_century",
                MED: base * (1 + pct / 100),
                "off_grid_substituted": False,
            }
        )
    return out


class TestItFindsTheDampedTail:
    def test_a_station_far_below_the_median_is_flagged(self) -> None:
        # 20 stations near +13%, one at -2%.
        w = {i: 13.0 + (i % 3) for i in range(20)}
        w[99] = -2.0
        _, _, flag, ref = bel._coastal_damping(_rows(w), MED)
        assert ref == "ssp5-8.5"
        assert flag[99] is True
        # The positive control: the ordinary stations are NOT flagged, so the
        # test above is not passing because everything is flagged.
        assert not any(flag[i] for i in range(20))

    def test_the_reported_warming_is_the_measured_one(self) -> None:
        warming, resid, _, _ = bel._coastal_damping(_rows({1: 13.0, 2: 13.0, 3: -2.0}), MED)
        assert warming[3] == pytest.approx(-2.0, abs=1e-6)
        assert warming[1] == pytest.approx(13.0, abs=1e-6)
        # residual is against the cross-station median, which is 13.0 here
        assert resid[3] == pytest.approx(-15.0, abs=1e-6)

    def test_a_uniform_distribution_flags_nobody(self) -> None:
        """Zero spread must not flag every station through a divide-by-zero or
        a degenerate cutoff."""
        _, _, flag, _ = bel._coastal_damping(_rows({i: 13.0 for i in range(10)}), MED)
        assert set(flag.values()) == {False}


class TestItIsDescriptiveNotCorrective:
    def test_no_eto_value_is_modified(self) -> None:
        rows = _rows({1: 13.0, 2: -5.0})
        before = [r[MED] for r in rows]
        bel._coastal_damping(rows, MED)
        assert [r[MED] for r in rows] == before

    def test_the_threshold_is_the_documented_one(self) -> None:
        """-2.0 sd is chosen because it is the tightest bar at which the flag is
        100% specific to coastal counties. Changing it changes what the column
        means and should be deliberate."""
        assert bel.DAMPING_SD == 2.0


class TestScenarioSelection:
    def test_it_prefers_ssp585_where_the_signal_is_largest(self) -> None:
        assert bel.DAMPING_SCENARIO_PREFERENCE[0] == "ssp5-8.5"

    def test_it_falls_back_when_the_strongest_is_absent(self) -> None:
        _, _, _, ref = bel._coastal_damping(_rows({1: 13.0, 2: 1.0}, scenario="ssp3-7.0"), MED)
        assert ref == "ssp3-7.0"

    def test_a_baseline_only_build_flags_nobody_rather_than_failing(self) -> None:
        rows = [
            {
                "station": 1,
                "name": "S1",
                "scenario": "historical",
                "horizon": "baseline",
                MED: 1000.0,
                "off_grid_substituted": False,
            }
        ]
        _, _, flag, ref = bel._coastal_damping(rows, MED)
        assert ref is None
        assert flag == {1: False}
        # Control: with a projection present the same call DOES produce a
        # reference, so the None above is the baseline-only case and not a
        # function that never works.
        assert bel._coastal_damping(_rows({1: 13.0, 2: 1.0}), MED)[3] == "ssp5-8.5"


class TestItIsNotAboutSubstitution:
    def test_an_unsubstituted_station_can_be_flagged(self) -> None:
        """The property the memo turns on. Port Hueneme is the most damped
        station in the real build and was never substituted; if the flag could
        only land on substituted rows it would be measuring the wrong thing."""
        w = {i: 13.0 for i in range(20)}
        w[99] = -2.0
        rows = _rows(w)
        assert all(r["off_grid_substituted"] is False for r in rows)
        _, _, flag, _ = bel._coastal_damping(rows, MED)
        assert flag[99] is True
