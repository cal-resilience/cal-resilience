"""SPEI over a Penman-Monteith PET is reported, on a 9-of-15 ensemble (#248).

The Hargreaves-Samani PET the drought score uses needs only temperature, and
that is exactly the property Sheffield/Wood/Roderick (2012) and Milly & Dunne
(2016) identify as overstating drying: warming raises the PET term everywhere,
so SPEI falls everywhere. The statewide run's `high` for all 26,205 scored
facilities is the shape that predicts.

An ASCE-EWRI Penman-Monteith ETo answers the objection -- humidity and
radiation bound the demand -- and the implementation validates against CIMIS at
+0.005 mm/day bias and r = 0.973 -- and, since 2026-09-08, across DWR's full
station archive at -0.038 mm/day and r = 0.9909 over 701,611 station-days
(`scripts/validate_eto_sftp_archive.py`). But it costs ensemble breadth:

    scored SPEI (pr/tasmin/tasmax)   15 models   70 simulations
    PM SPEI     (+4 more variables)   9 models   31 simulations

CESM2-LENS, FGOALS-g3, IPSL-CM6A-LR, KACE-1-0-G, MIROC6 and TaiESM1 do not
publish the full set. `ensemble_handling.md` decision 3 commits the framework to
all 15, so scoring PM would rest one Pattern A column on 40% fewer models than
every other -- invisibly. It is therefore reported, with the reduction stated
in provenance, and promoting it is a memo decision rather than a code change.

The measurement that decision would weigh: PM barely changes the end-century
result (drift +0.790 vs Hargreaves' +0.824) but unpins mid-century badly
(50.5% -> 10.5% of members at the ceiling).
"""

from __future__ import annotations

import inspect
from pathlib import Path

import numpy as np
import pytest

from cal_resilience.hazards.drought import (
    PM_EXTRA_VARIABLES,
    PM_SPEI_INDICATOR_NAME,
    DroughtHazard,
)

SRC = Path("cal_resilience/hazards/drought.py").read_text()


class TestTheReducedEnsembleIsDeclared:
    def test_the_extra_variables_are_the_four_penman_monteith_needs(self) -> None:
        assert set(PM_EXTRA_VARIABLES) == {"rsds", "hursmin", "hursmax", "wspeed"}

    def test_the_nine_of_fifteen_constraint_is_documented_in_source(self) -> None:
        """A reader who finds this indicator in the CSV must be able to learn,
        from the code, that it is not the full ensemble."""
        assert "9 of 15" in SRC

    def test_the_six_missing_models_are_named(self) -> None:
        """Named rather than counted: 'six models are missing' cannot be checked
        against the catalog by a reader, and the set changes as LOCA2 publishes."""
        for model in (
            "CESM2-LENS",
            "FGOALS-g3",
            "IPSL-CM6A-LR",
            "KACE-1-0-G",
            "MIROC6",
            "TaiESM1",
        ):
            assert model in SRC, f"{model} not named in drought.py"

    def test_provenance_carries_the_reduction_as_a_flag_not_only_prose(self) -> None:
        """`reduced_ensemble: True` is machine-readable; a note is not. The
        dashboard team consumes these rows programmatically (#254)."""
        assert '"reduced_ensemble": True' in SRC
        assert '"ensemble_members"' in SRC


class TestReportedNotScored:
    def test_it_has_no_threshold_entry(self) -> None:
        import yaml

        with open("config/thresholds.yaml") as fh:
            th = yaml.safe_load(fh)["thresholds"]["drought"]
        assert "spei_drought_fraction_12mo" in th
        assert PM_SPEI_INDICATOR_NAME not in th

    def test_it_is_declared_in_hazards_config(self) -> None:
        import yaml

        with open("config/hazards.yaml") as fh:
            drought = yaml.safe_load(fh)["hazards"]["drought"]
        assert "spei_pm_12mo" in [i["name"] for i in drought["indicators"]]

    def test_it_is_never_passed_to_classify(self) -> None:
        assert f"classify({PM_SPEI_INDICATOR_NAME}" not in SRC
        assert "classify(PM_SPEI_INDICATOR_NAME" not in SRC


class TestMemberAlignment:
    """The bug this class exists to prevent has been introduced three times.

    Positional `isel(simulation=k)` addresses a different model in each
    variable's array once the member counts differ -- and past the end of the
    shortest. With seven variables at 15/15/15/14/13/13/11 it is guaranteed.
    """

    def test_the_pm_path_selects_by_label(self) -> None:
        src = inspect.getsource(DroughtHazard._pm_spei_fraction_per_gcm)
        assert "_select_member_by_label" in src
        # Everything after the docstring: it quotes `isel(simulation=k)` to
        # explain what must not happen, and a naive substring check flags the
        # warning rather than the offence. (getdoc() dedents, so it will not
        # match the indented source -- split on the closing quotes instead.)
        body = src.split('"""')[2]
        assert "isel(simulation" not in body

    def test_the_label_selector_uses_sel_not_isel(self) -> None:
        src = inspect.getsource(DroughtHazard._select_member_by_label)
        assert "sel(simulation=gcm)" in src
        assert "isel" not in src

    def test_it_intersects_across_every_variable(self) -> None:
        """Not just pr against the extras: hursmin (13) and wspeed (11) differ
        from each other too."""
        src = inspect.getsource(DroughtHazard._pm_spei_fraction_per_gcm)
        assert "arrays.values()" in src


class TestGracefulAbsence:
    def test_missing_extras_return_empty_rather_than_raise(self) -> None:
        """Statewide, most cells will not have rsds/wspeed cached for a long
        time. Drought must still score -- a companion that breaks the hazard it
        accompanies is worse than no companion."""
        src = inspect.getsource(DroughtHazard._pm_spei_fraction_per_gcm)
        assert "return np.asarray([], dtype=float), ()" in src

    def test_the_indicator_is_skipped_when_empty(self) -> None:
        assert "if pm_per_gcm.size:" in SRC


class TestTheCacheGateIsLoadBearing:
    """`fetch_point_cached` does NOT raise on a miss -- it silently fetches.

    So a try/except around the fetch does not implement graceful absence; it
    implements a live S3 download of every simulation over the full record.
    Measured on an uncached cell, the difference is a 10-second assessment
    versus one that had not produced output after ten minutes. Statewide that
    is a run that never finishes, and it would look like a hang, not an error.
    """

    def test_availability_is_checked_before_the_fetch_not_after(self) -> None:
        src = inspect.getsource(DroughtHazard._pm_spei_fraction_per_gcm)
        gate = src.index("_pm_inputs_cached")
        fetch = src.index("_fetch_long_record")
        assert gate < fetch, "the cache gate must precede the fetch"

    def test_the_gate_checks_all_four_variables(self) -> None:
        """A partial cache still triggers the fetch, so any-of is not enough."""
        src = inspect.getsource(DroughtHazard._pm_inputs_cached)
        assert "for variable in PM_EXTRA_VARIABLES" in src
        assert "all(" in src

    def test_the_gate_checks_both_scenario_specs_for_projections(self) -> None:
        """A projection horizon splices historical with the scenario run. Both
        halves must be present or the splice fetches the missing one."""
        src = inspect.getsource(DroughtHazard._pm_inputs_cached)
        assert "HISTORICAL_END_YEAR" in src
        assert "horizon.scenario" in src

    def test_a_cache_disabled_source_reports_uncached(self) -> None:
        """`cell_cache_path` raises RuntimeError with no cache dir. Letting
        that propagate would break drought entirely on a cache-disabled run."""
        src = inspect.getsource(DroughtHazard._pm_inputs_cached)
        assert "except (RuntimeError, AttributeError):" in src
        assert "return False" in src


class TestTheEtoItself:
    """Guards on the PET the companion rests on, independent of LOCA2."""

    def test_higher_humidity_lowers_eto(self) -> None:
        """The whole reason PM differs from Hargreaves. Temperature held fixed,
        a wetter atmosphere must evaporate less."""
        from cal_resilience.hazards._penman_monteith import daily_eto_penman_monteith

        common = dict(
            tmin_celsius=np.array([15.0]),
            tmax_celsius=np.array([30.0]),
            wind_speed_ms=np.array([2.0]),
            solar_radiation_mj=np.array([22.0]),
            day_of_year=np.array([180]),
            latitude_degrees=38.5,
        )
        dry = daily_eto_penman_monteith(
            rh_min_percent=np.array([15.0]), rh_max_percent=np.array([50.0]), **common
        )
        humid = daily_eto_penman_monteith(
            rh_min_percent=np.array([60.0]), rh_max_percent=np.array([95.0]), **common
        )
        assert humid[0] < dry[0]

    def test_hargreaves_cannot_make_that_distinction(self) -> None:
        """The contrast, asserted rather than assumed: the scored PET has no
        humidity argument at all.

        The positive half is load-bearing. Without it this test passes for a
        `daily_pet_hargreaves(**kwargs)` or one taking a config object -- the
        absence of a humidity parameter proves nothing if there are no named
        parameters to inspect."""
        from cal_resilience.hazards._drought_utils import daily_pet_hargreaves

        params = inspect.signature(daily_pet_hargreaves).parameters
        assert {"daily_tmin_celsius", "daily_tmax_celsius"} <= set(params), (
            "the signature is not the named-argument shape this test inspects; "
            "the absence check below would be vacuous"
        )
        assert not [p for p in params if "hum" in p or "rh" in p]


@pytest.mark.slow
class TestAgainstRealData:
    def test_sacramento_reports_pm_on_fewer_members_than_spei(self) -> None:
        """Skips unless the PM variables are cached for this cell."""
        from cal_resilience.config import load_config
        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.hazards import load_builtin_hazards
        from cal_resilience.hazards import registry as hz
        from cal_resilience.portfolio.schema import Facility

        load_builtin_data_sources()
        load_builtin_hazards()
        cfg = load_config()
        facility = Facility(
            bldg_id="T-1",
            bldg_name="T",
            address="1 Way",
            city="Sacramento",
            county="Sacramento",
            latitude=38.58,
            longitude=-121.49,
        )
        try:
            result = hz.get("drought", cfg).assess(facility, cfg.default_horizon_specs())
        except Exception as exc:  # pragma: no cover - environment-dependent
            pytest.skip(f"Cal-Adapt data unavailable: {exc}")

        by_name = {i.indicator_name: i for i in result.indicator_results}
        if PM_SPEI_INDICATOR_NAME not in by_name:
            pytest.skip("Penman-Monteith variables not cached for this cell")

        pm = by_name[PM_SPEI_INDICATOR_NAME]
        assert pm.source_metadata.get("scored") is False
        assert pm.source_metadata.get("reduced_ensemble") is True
        # The point of the whole memo question.
        assert pm.source_metadata["ensemble_members"] < (
            pm.source_metadata["ensemble_members_scored_indicator"]
        )
