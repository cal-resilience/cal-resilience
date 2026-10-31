"""A memoized result must not carry another facility's match (#293).

water_supply memoizes on the utility -- correct, since a source mix, B2
fractions and the groundwater band are all utility properties, and the memo is
what keeps a 26k-facility run affordable. But the cached result also carried
`sabl_verified` and `sabl_matched_by`, which describe how a FACILITY matched a
service-area polygon and vary within a utility.

So a facility 8 km outside a boundary inherited a sibling's `contains` label.
Measured before the fix: 8% of scored rows disagreed with a fresh lookup; the
gap rows, which are not memoized, disagreed 0%. After: 0% and 0%.

It also produced a false alarm in #292 -- the 500 m cap appeared to drop 90
`contains`-matched facilities, which should be impossible. They were never
contained.
"""

from __future__ import annotations

import inspect
from pathlib import Path

PIPE_SRC = Path("cal_resilience/pipeline.py").read_text()


class TestTheHookExists:
    def test_the_base_class_defaults_to_identity(self) -> None:
        """Most hazards emit nothing facility-specific, so the default must be
        a no-op rather than something every hazard has to opt out of."""
        from cal_resilience.hazards.base import HazardAssessor

        src = inspect.getsource(HazardAssessor.rebind_to_facility)
        assert "return result" in src

    def test_the_pipeline_calls_it_on_a_memo_hit(self) -> None:
        assert "assessor.rebind_to_facility(result, target)" in PIPE_SRC

    def test_it_runs_after_the_bldg_id_relabel(self) -> None:
        """The relabel sets identity; the rebind corrects provenance. Reversed,
        the rebind would act on a result still labelled with another facility."""
        relabel = PIPE_SRC.index("facility_bldg_id=facility.bldg_id")
        rebind = PIPE_SRC.index("assessor.rebind_to_facility")
        assert relabel < rebind


class TestWaterSupplyRebindsOnlyTheMatch:
    def test_it_rewrites_the_two_match_fields(self) -> None:
        from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard

        src = inspect.getsource(WaterSupplyDroughtHazard.rebind_to_facility)
        assert '"sabl_verified": sabl.is_verified' in src
        assert '"sabl_matched_by": sabl.matched_by' in src

    def test_it_does_not_touch_the_utility_level_payload(self) -> None:
        """Rewriting the source mix or B2 fractions per facility would defeat
        the memo this hook exists to correct."""
        from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard

        src = inspect.getsource(WaterSupplyDroughtHazard.rebind_to_facility)
        for utility_level in ("modelled_fraction", "groundwater_band", "b2_", "source_mix"):
            assert utility_level not in src, f"rebind must not rewrite {utility_level}"

    def test_a_lookup_failure_keeps_the_memoized_labels(self) -> None:
        """Failing to re-resolve is not evidence the cached label is wrong; it
        leaves the caller exactly where it was before this hook existed."""
        from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard

        src = inspect.getsource(WaterSupplyDroughtHazard.rebind_to_facility)
        assert "silent-ok" in src
        assert src.count("return result") >= 2  # lookup failed, and no match
