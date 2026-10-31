"""The daily ETo series is keyed by (station, scenario, horizon, date) (#257).

Without the scenario column the file is ambiguous rather than merely terse.
`horizons_for(SCENARIOS)` yields seven combinations but only three distinct
horizon labels: `mid_century` arrives once per SSP, each over the same
2031-2060 dates with different values. Dropping the scenario leaves three
indistinguishable blocks per station and no way for a reader to tell which is
which -- and nothing raises, because they are simply extra rows.

The bug was introduced by extending the build to three SSPs (#296); while it
shipped ssp3-7.0 alone, the horizon label was a unique key and the omission was
invisible. It was caught before the daily artefact was ever generated, which is
why there is no corrected-file note here.

These tests run on synthetic frames -- the keying is a property of how the rows
are assembled, and building 20 M real rows to check a column name would be a
different and much slower test.
"""

from __future__ import annotations

import importlib.util

import pandas as pd
import pytest

SPEC = importlib.util.spec_from_file_location("bel", "scripts/build_eto_library.py")
bel = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(bel)


class TestTheHorizonLabelIsNotAKey:
    def test_three_scenarios_repeat_every_projection_label(self) -> None:
        """The premise. If this ever stops being true the scenario column is
        still correct, but the urgency behind it is gone."""
        combos = bel.horizons_for(bel.SCENARIOS)
        labels = [h for h, _, _, _ in combos]
        assert len(combos) == 7
        assert len(set(labels)) == 3
        assert labels.count("mid_century") == 3
        assert labels.count("end_century") == 3

    def test_the_repeats_share_their_date_range(self) -> None:
        """Which is what makes them indistinguishable rather than merely
        duplicated -- a reader cannot separate them by year either."""
        spans = {(y0, y1) for h, _, y0, y1 in bel.horizons_for(bel.SCENARIOS) if h == "mid_century"}
        assert spans == {(2031, 2060)}


class TestTheDailyFrameCarriesTheScenario:
    def test_the_source_writes_a_scenario_column(self) -> None:
        import inspect

        src = inspect.getsource(bel.main)
        daily_block = src[src.index("if args.daily:") :]
        daily_block = daily_block[: daily_block.index('print(f"    [{n}')]
        assert '"scenario": scenario' in daily_block
        assert '"station": r.station' in daily_block
        assert '"date": time_index' in daily_block

    def test_the_source_carries_the_substitution_flag(self) -> None:
        import inspect

        src = inspect.getsource(bel.main)
        daily_block = src[src.index("if args.daily:") :]
        assert '"off_grid_substituted"' in daily_block[: daily_block.index('print(f"    [{n}')]

    def test_the_damping_flag_is_applied_to_every_daily_frame(self) -> None:
        import inspect

        src = inspect.getsource(bel.main)
        assert 'frame["coastal_damping"]' in src


class TestTheKeyIsUniqueOnceScenarioIsPresent:
    def _frames(self, with_scenario: bool) -> pd.DataFrame:
        rows = []
        for horizon, scenario, y0, _ in bel.horizons_for(bel.SCENARIOS):
            for day in pd.date_range(f"{y0}-01-01", periods=3):
                r = {"station": 1, "horizon": horizon, "date": day, "eto_mm_median": 1.0}
                if with_scenario:
                    r["scenario"] = scenario
                rows.append(r)
        return pd.DataFrame(rows)

    def test_without_the_scenario_the_key_collides(self) -> None:
        """The failure, demonstrated rather than described."""
        df = self._frames(with_scenario=False)
        dupes = df.duplicated(subset=["station", "horizon", "date"]).sum()
        assert dupes == 12, "expected 2 extra copies each of 6 projection days"

    def test_with_the_scenario_the_key_is_unique(self) -> None:
        df = self._frames(with_scenario=True)
        assert not df.duplicated(subset=["station", "scenario", "horizon", "date"]).any()
        # Control: the frame is non-empty, so "no duplicates" is not vacuous.
        assert len(df) == 21


class TestTheRowEstimateIsHonest:
    def test_the_docstring_no_longer_claims_the_single_scenario_figure(self) -> None:
        """~8.5 M was right for three combinations. Seven is ~20 M, and a
        reader sizing a download deserves the real number.

        The old figure may still be NAMED -- it explains why the number moved --
        but it must not be the claim. So the test is about the claim form
        ("8.5 M rows"), not about the digits appearing anywhere."""
        assert "8.5 M rows" not in bel.__doc__
        assert "~20 M" in bel.__doc__

    def test_the_median_caveat_travels_with_it(self) -> None:
        """A median series is not a realisation -- its day-to-day variability is
        damped because members do not align their wet and dry days."""
        doc = bel.__doc__.lower()
        assert "not a member" in doc or "not a realisation" in doc
        assert "understate extremes" in doc


@pytest.mark.parametrize("scenario", bel.SCENARIOS)
def test_every_scenario_appears_in_the_combination_list(scenario: str) -> None:
    assert scenario in {sc for _, sc, _, _ in bel.horizons_for(bel.SCENARIOS)}
