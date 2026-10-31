"""The prefetch can fetch a scenario other than the one the framework scores.

Everything before this hardcoded ssp3-7.0, which is right for the hazards: that
is the scenario the assessment scores against. It is wrong for the projected-ETo
library (#257), which ships all three SSPs as REAL runs rather than the weather
library's warming-level bridges -- that bridge exists because Cal-Adapt's WRF
publishes only ssp370, a limit of WRF and not of LOCA2.

Two properties keep this safe to mix in one cache:

* the historical baseline is scenario-independent and must stay `historical`
  whatever is asked for, or a "baseline" would silently differ per scenario;
* cache paths and status keys already carry the scenario, so two scenarios
  coexist without collision and `--resume` stays correct across them.
"""

from __future__ import annotations

import sys

sys.path.insert(0, "scripts")

from prefetch_cal_adapt import (
    AVAILABLE_SCENARIOS,
    DEFAULT_SCENARIO,
    HAZARD_VARIABLES,
    _build_fetch_specs,
    _spec_status_key,
)


class TestTheDefaultIsUnchanged:
    def test_it_still_defaults_to_the_scored_scenario(self) -> None:
        assert DEFAULT_SCENARIO == "ssp3-7.0"

    def test_omitting_the_argument_matches_the_old_behaviour(self) -> None:
        drought = HAZARD_VARIABLES["drought"]
        assert _build_fetch_specs(drought, True) == _build_fetch_specs(
            drought, True, scenario=DEFAULT_SCENARIO
        )


class TestTheBaselineStaysHistorical:
    def test_historical_specs_never_take_the_requested_scenario(self) -> None:
        """A 'baseline' that differed per scenario would not be a baseline."""
        for scenario in AVAILABLE_SCENARIOS:
            specs = _build_fetch_specs(HAZARD_VARIABLES["drought"], True, scenario=scenario)
            historical = {(s[3], s[4]) for s in specs if s[2] == "historical"}
            assert historical == {(1961, 1990), (1961, 2014)}, scenario

    def test_only_projection_horizons_switch(self) -> None:
        for scenario in AVAILABLE_SCENARIOS:
            specs = _build_fetch_specs(HAZARD_VARIABLES["drought"], True, scenario=scenario)
            future = {s[2] for s in specs if s[2] != "historical"}
            assert future == {scenario}, scenario


class TestScenariosCoexistInOneCache:
    def test_status_keys_differ_across_scenarios(self) -> None:
        """Same label and year range, different scenario. If the key collided,
        fetching ssp245 would mark ssp370 done and --resume would skip it."""
        a = _spec_status_key("mid_century", "tasmax", "ssp3-7.0", 2031, 2060)
        b = _spec_status_key("mid_century", "tasmax", "ssp2-4.5", 2031, 2060)
        assert a != b

    def test_the_spec_count_is_the_same_for_every_scenario(self) -> None:
        """Nothing is dropped or duplicated by switching -- 42 specs per cell
        either way, which is what the disk estimates rest on."""
        counts = {
            sc: len(_build_fetch_specs(HAZARD_VARIABLES["drought"], True, scenario=sc))
            for sc in AVAILABLE_SCENARIOS
        }
        assert len(set(counts.values())) == 1, counts
