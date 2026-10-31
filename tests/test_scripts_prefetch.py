"""Light unit tests for scripts/prefetch_cal_adapt.py.

Only covers the non-network helpers — candidate selection, status-file
round-trip, and the resume check. The worker function ``_prefetch_one``
is tested implicitly by prototype run 001 since it requires live
Cal-Adapt access.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib

import pytest

SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "prefetch_cal_adapt.py"


@pytest.fixture(scope="module")
def prefetch_mod():
    """Import scripts/prefetch_cal_adapt.py as a module for direct testing."""
    spec = importlib.util.spec_from_file_location("prefetch_cal_adapt", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestStatusRoundtrip:
    def test_save_and_load_roundtrip(self, prefetch_mod, tmp_path: pathlib.Path) -> None:
        status_path = tmp_path / "prefetch_status.json"
        payload = {
            "X-1": {
                "bldg_id": "X-1",
                "horizons": {"baseline": {"scenario": "historical"}},
            }
        }
        prefetch_mod._save_status(status_path, payload)
        reloaded = prefetch_mod._load_status(status_path)
        assert reloaded == payload

    def test_load_missing_returns_empty_dict(self, prefetch_mod, tmp_path: pathlib.Path) -> None:
        assert prefetch_mod._load_status(tmp_path / "absent.json") == {}


class TestAlreadyComplete:
    """The Round-4 API takes a `specs` list. Legacy tasmax-only entries
    (status format with a "horizons" dict) still resolve as complete
    when the call's specs are exclusively the legacy three tasmax
    horizons.
    """

    @pytest.fixture()
    def legacy_tasmax_specs(self, prefetch_mod):
        return prefetch_mod._build_fetch_specs(("tasmax",), include_drought=False)

    def test_empty_is_incomplete(self, prefetch_mod, legacy_tasmax_specs) -> None:
        assert prefetch_mod._already_complete(None, legacy_tasmax_specs) is False
        assert prefetch_mod._already_complete({}, legacy_tasmax_specs) is False

    def test_missing_horizon_is_incomplete(self, prefetch_mod, legacy_tasmax_specs) -> None:
        assert (
            prefetch_mod._already_complete(
                {"horizons": {"baseline": {}, "mid_century": {}}}, legacy_tasmax_specs
            )
            is False
        )

    def test_all_horizons_present_is_complete(self, prefetch_mod, legacy_tasmax_specs) -> None:
        # Legacy status format with the three tasmax horizons present.
        assert (
            prefetch_mod._already_complete(
                {"horizons": {"baseline": {}, "mid_century": {}, "end_century": {}}},
                legacy_tasmax_specs,
            )
            is True
        )

    def test_round4_fetched_list_is_complete(self, prefetch_mod) -> None:
        # New status format: "fetched" list of spec keys.
        specs = prefetch_mod._build_fetch_specs(("tasmax", "wspeed"), include_drought=False)
        keys = [prefetch_mod._spec_status_key(*s) for s in specs]
        assert prefetch_mod._already_complete({"fetched": keys}, specs) is True
        # Drop any one key → incomplete.
        assert prefetch_mod._already_complete({"fetched": keys[:-1]}, specs) is False

    def test_legacy_status_does_not_satisfy_round4_specs(self, prefetch_mod) -> None:
        # Legacy "horizons" entry covers tasmax only; if the call asks
        # for wspeed too, the entry is incomplete.
        specs = prefetch_mod._build_fetch_specs(("tasmax", "wspeed"), include_drought=False)
        legacy = {"horizons": {"baseline": {}, "mid_century": {}, "end_century": {}}}
        assert prefetch_mod._already_complete(legacy, specs) is False


class TestBuildFetchSpecs:
    def test_tasmax_only_yields_three_horizons(self, prefetch_mod) -> None:
        specs = prefetch_mod._build_fetch_specs(("tasmax",), include_drought=False)
        assert len(specs) == 3
        assert {s[1] for s in specs} == {"tasmax"}
        assert {s[0] for s in specs} == {"baseline", "mid_century", "end_century"}

    def test_drought_adds_extended_specs(self, prefetch_mod) -> None:
        plain = prefetch_mod._build_fetch_specs(("pr", "tasmin", "tasmax"), include_drought=False)
        with_drought = prefetch_mod._build_fetch_specs(
            ("pr", "tasmin", "tasmax"), include_drought=True
        )
        # 3 standard horizons * 3 vars = 9 plain; +3 extended * 3 vars = 9 more.
        assert len(plain) == 9
        assert len(with_drought) == 18
        labels = {s[0] for s in with_drought}
        assert "drought_hist_1961_2014" in labels
        assert "drought_future_2015_2099" in labels

    def test_extended_ranges_follow_the_caller_not_the_drought_set(self, prefetch_mod) -> None:
        """The extended ranges are derived from HAZARD_VARIABLES["drought"] so
        they cannot go stale when a variable is added (#248 added four). They
        are INTERSECTED with the caller's variables, because a function that
        returns specs for variables its caller never mentioned is a trap --
        and asking for one variable is how the coverage report and the
        per-hazard prefetch both call this."""
        one = prefetch_mod._build_fetch_specs(("pr",), include_drought=True)
        assert len(one) == 6  # 3 standard + 3 extended, for pr alone
        assert {spec[1] for spec in one} == {"pr"}

    def test_every_drought_variable_gets_the_extended_ranges(self, prefetch_mod) -> None:
        """SPEI needs a continuous record to calibrate against, so every
        variable feeding it needs 1961-2014 and 2015-2099 -- not just the three
        the list was originally hardcoded to. Getting this wrong would have the
        PM diagnostic refuse to run on a cache that had just cost hours."""
        drought_vars = prefetch_mod.HAZARD_VARIABLES["drought"]
        specs = prefetch_mod._build_fetch_specs(drought_vars, include_drought=True)
        extended = {spec[1] for spec in specs if spec[0].startswith("drought_")}
        assert extended == set(drought_vars)

    def test_dedup_when_variable_repeats(self, prefetch_mod) -> None:
        # Tasmax appears in extreme_heat, extreme_cold, drought; only one
        # tasmax * baseline spec should be emitted.
        specs = prefetch_mod._build_fetch_specs(("tasmax", "tasmax"), include_drought=False)
        assert len(specs) == 3


class TestCandidateSelection:
    def test_prototype_scope_reads_selection_file(
        self, prefetch_mod, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        selection_path = tmp_path / "prototype_facility_selection.json"
        selection_path.write_text(
            json.dumps(
                {
                    "selections": [
                        {
                            "bldg_id": "AAA-1",
                            "bldg_name": "Alpha",
                            "latitude": 37.0,
                            "longitude": -122.0,
                        }
                    ]
                }
            )
        )
        monkeypatch.setattr(prefetch_mod, "SELECTION_PATH", selection_path)
        got = prefetch_mod._select_candidates("prototype", None)
        assert [c["bldg_id"] for c in got] == ["AAA-1"]

    def test_region_scope_requires_region_name(self, prefetch_mod) -> None:
        with pytest.raises(ValueError, match="region"):
            prefetch_mod._select_candidates("region", None)

    def test_unknown_scope_raises(self, prefetch_mod) -> None:
        with pytest.raises(ValueError, match="unknown scope"):
            prefetch_mod._select_candidates("bogus", None)


class TestFmtDuration:
    def test_seconds_only(self, prefetch_mod) -> None:
        assert prefetch_mod._fmt_duration(42) == "42s"

    def test_minutes(self, prefetch_mod) -> None:
        assert prefetch_mod._fmt_duration(125) == "2m 05s"

    def test_hours(self, prefetch_mod) -> None:
        assert prefetch_mod._fmt_duration(3725) == "1h 02m"

    def test_negative_clamps_to_zero(self, prefetch_mod) -> None:
        assert prefetch_mod._fmt_duration(-10) == "0s"
