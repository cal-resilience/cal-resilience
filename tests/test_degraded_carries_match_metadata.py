"""A degraded water-supply result carries its SABL match (#279 Stage 0, #277).

`sabl_verified` and `sabl_matched_by` were written only on the two SCORING
paths. `_degraded()` returned a bare HazardResult, so the 14,734 unassessed
facilities were the one population whose match quality was unknown -- while the
11,472 scored ones recorded it on every indicator.

That gap gates the curation work. Curating a utility onto facilities matched by
nearest-polygon guess propagates a WRONG utility, which is worse than an honest
NA, and until these fields are emitted nobody can tell how much of the gap is in
that state.

The underlying cause was that a degraded HazardResult had nowhere structured to
put anything. `leed_v5.py` recovered the PWSID by running a regex over the
English reason string -- which works until the wording changes, and can never
carry a fact the sentence does not happen to mention.
"""

from __future__ import annotations

import inspect
from pathlib import Path

WS_SRC = Path("cal_resilience/hazards/water_supply.py").read_text()
LEED_SRC = Path("cal_resilience/scoring/leed_v5.py").read_text()


class TestTheStructuredSlotExists:
    def test_hazard_result_has_a_metadata_field(self) -> None:
        from cal_resilience.hazards.base import HazardResult

        assert "metadata" in HazardResult.__dataclass_fields__

    def test_it_defaults_empty_so_scored_results_are_unaffected(self) -> None:
        from cal_resilience.hazards.base import HazardResult

        r = HazardResult(
            hazard_id="x",
            facility_bldg_id="y",
            current_score="NA",
            service_life_score="NA",
            indicator_results=[],
            risk_class=1,
        )
        assert r.metadata == {}


class TestEveryDegradedSitePassesTheMatch:
    def test_degraded_accepts_the_sabl_record(self) -> None:
        from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard

        sig = inspect.signature(WaterSupplyDroughtHazard._degraded)
        assert "sabl" in sig.parameters

    def test_no_call_site_omits_it_except_the_no_match_case(self) -> None:
        """The 'no service-area match' degrade genuinely has no sabl. Every
        other one does, and passing None there would recreate the blind spot."""
        calls = WS_SRC.count("self._degraded(")
        with_sabl = WS_SRC.count("                sabl,\n            )") + WS_SRC.count(
            "self._degraded(subject_id, reason, sabl)"
        )
        # 3 call sites; all 3 pass sabl (the no-match case passes sabl=None
        # through _resolve_with_reason, which is correct rather than omitted).
        assert calls == 3, f"call sites changed: {calls}"
        assert with_sabl == 3, f"only {with_sabl} of {calls} pass the match"

    def test_it_reads_the_attributes_defensively(self) -> None:
        """sabl is typed `object` across this module; getattr keeps a shape
        change from turning a reporting improvement into a crash."""
        from cal_resilience.hazards.water_supply import WaterSupplyDroughtHazard

        src = inspect.getsource(WaterSupplyDroughtHazard._degraded)
        assert 'getattr(sabl, "pwsid", None)' in src
        assert 'getattr(sabl, "is_verified", None)' in src


class TestTheConsumerPrefersTheSlot:
    def test_leed_reads_metadata_before_the_regex(self) -> None:
        assert "meta = hr.metadata or {}" in LEED_SRC
        assert 'meta.get("pwsid") or (m.group(1) if m else None)' in LEED_SRC

    def test_the_regex_survives_as_a_fallback(self) -> None:
        """A HazardResult built before `metadata` existed still resolves its
        PWSID; removing the fallback would break that silently."""
        assert 're.search(r"\\bPWSID\\s+(CA\\w+)", reason)' in LEED_SRC

    def test_the_match_fields_reach_the_row(self) -> None:
        assert '"sabl_verified": meta.get("sabl_verified")' in LEED_SRC
        assert '"sabl_matched_by": meta.get("sabl_matched_by")' in LEED_SRC
