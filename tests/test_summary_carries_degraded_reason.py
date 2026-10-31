"""A degraded hazard's reason reaches the summary CSV, not just its own (#276).

`na_reasons` was built from `failures` -- hazards that RAISED. A degraded result
is not a failure: the hazard ran, returned a valid HazardResult, and wrote why it
could not score into `notes`. water_supply does this for a PWSID with no curated
source mix.

So the reason reached `statewide_water_supply.csv` and never the summary. Run 014
dropped 63 facilities to NA for water_supply with an empty summary reason, while
the water-supply CSV named the exact unmapped PWSID for every one of them. The
fact was already known and simply not carried, which took a two-run forensic
comparison to rediscover.

An NA with no reason is indistinguishable from a facility that was never
assessable -- the same class of defect the silent-handler audit exists to catch.
"""

from __future__ import annotations

from pathlib import Path

SRC = Path("cal_resilience/pipeline.py").read_text()


class TestDegradedReasonsReachTheSummary:
    def test_hazard_results_are_scanned_for_notes(self) -> None:
        """Not just `failures`. A degraded hazard never appears there."""
        assert "for hazard_result in hazard_results:" in SRC
        assert "hazard_result.notes" in SRC

    def test_it_is_keyed_on_the_band_being_na(self) -> None:
        """A hazard may carry notes and still have scored. Attaching a
        not-assessed reason to a scored row would read as a defect that is not
        there, so the NA band is the trigger rather than the presence of notes."""
        assert 'if band == "NA":' in SRC

    def test_it_does_not_overwrite_a_failure_reason(self) -> None:
        """A hazard that RAISED has a more specific reason than a degraded one.
        setdefault, not assignment."""
        idx = SRC.index("for hazard_result in hazard_results:")
        block = SRC[idx : idx + 600]
        assert "na_reasons.setdefault(" in block
        assert "na_reasons[hazard_result.hazard_id] =" not in block

    def test_the_failure_path_still_populates_first(self) -> None:
        """Ordering matters: failures build na_reasons, then degraded results
        fill gaps. Reversed, a degraded reason could mask a raised one."""
        failures_at = SRC.index("na_reasons: dict[str, str] = {hid: reason")
        degraded_at = SRC.index(
            "for hazard_result in hazard_results:\n        if not hazard_result.notes"
        )
        assert failures_at < degraded_at
