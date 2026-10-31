"""The SPEI drought cutoff is configurable, and provenance reports the real one.

Run 012 measured why this needs to be a run-time question rather than a code
edit. At the -1.0 "moderate drought" bar (McKee 1993), a warmed California is in
drought most months, so the fraction pins against its ceiling: 37.2% of
facilities sit at exactly 1.000 at end-century under Hargreaves. Above the 67th
percentile every facility carries the identical value, so no threshold can
separate them -- the information is gone before banding starts.

Stricter bars lower the baseline the indicator starts from and keep it off the
ceiling for longer:

    -1.0  moderate   baseline ~15.9%   (P(Z <= -1.0); measured statewide 0.155)
    -1.5  severe     baseline  ~6.7%
    -2.0  extreme    baseline  ~2.3%

Changing it changes every drought number the framework produces, which is why
it travels in provenance. **-2.0 was adopted on 2026-09-10** after run 013 swept
all three statewide: at -1.0, 37.2% of facilities sat at exactly 1.000 at
end-century and p67 was 1.000, so a third of the portfolio carried one value and
no threshold could separate it. At -2.0 that is 2.8%.

**-1.5 replaced it on 2026-10-13** (#383): that saturation was measured on an
SPEI whose precipitation was never converted to mm. On corrected values no
cutoff saturates, and -1.5 with bands at 2x / 4x its baseline was chosen
(docs/prototype_runs/019_drought_resweep.md).
"""

from __future__ import annotations

import numpy as np
import pytest
import yaml

from cal_resilience.hazards._drought_utils import DEFAULT_DROUGHT_CUTOFF, drought_fraction


class TestTheDefaultIsUnchanged:
    def test_config_ships_the_adopted_cutoff(self) -> None:
        """This test failing is not a bug -- it means someone changed the
        methodology. It should fail loudly and be updated deliberately (#1).

        Updated 2026-09-10: -1.0 -> -2.0 (run 013). Updated 2026-10-13:
        -2.0 -> -1.5 on corrected precipitation (#383, run 019 sweep)."""
        with open("config/hazards.yaml") as fh:
            drought = yaml.safe_load(fh)["hazards"]["drought"]
        assert drought["params"]["spei_cutoff"] == -1.5

    def test_the_module_default_agrees_with_the_config(self) -> None:
        """Two sources of truth that could drift. The fallback is only reached
        when the config key is absent, and it must not mean something else."""
        with open("config/hazards.yaml") as fh:
            drought = yaml.safe_load(fh)["hazards"]["drought"]
        assert drought["params"]["spei_cutoff"] == DEFAULT_DROUGHT_CUTOFF


class TestTheCutoffActuallyBites:
    def test_a_stricter_cutoff_lowers_the_fraction(self) -> None:
        """The property the whole change rests on: fewer months clear a higher
        bar, so the indicator sits further from its ceiling."""
        rng = np.random.default_rng(0)
        spei = rng.normal(0.0, 1.0, 20_000)
        f10 = drought_fraction(spei, cutoff=-1.0)
        f15 = drought_fraction(spei, cutoff=-1.5)
        f20 = drought_fraction(spei, cutoff=-2.0)
        assert f10 > f15 > f20

    def test_the_bars_match_the_normal_distribution(self) -> None:
        """Sanity-check the documented baselines. A standardized index is
        normal by construction, so these are analytic, not empirical."""
        rng = np.random.default_rng(1)
        spei = rng.normal(0.0, 1.0, 200_000)
        for cutoff, expected in ((-1.0, 0.1587), (-1.5, 0.0668), (-2.0, 0.0228)):
            assert drought_fraction(spei, cutoff=cutoff) == pytest.approx(expected, abs=0.004)

    def test_a_shifted_climate_saturates_at_minus_one_but_not_minus_two(self) -> None:
        """The run-012 failure mode in miniature: shift the distribution and the
        -1.0 bar pins at 1.0 while a stricter bar still discriminates."""
        rng = np.random.default_rng(2)
        shifted = rng.normal(-3.0, 1.0, 20_000)  # a strongly dried climate
        assert drought_fraction(shifted, cutoff=-1.0) > 0.97  # against the ceiling
        assert drought_fraction(shifted, cutoff=-2.0) < 0.90  # still has spread


class TestProvenanceTellsTheTruth:
    def test_provenance_reports_the_configured_value_not_the_constant(self) -> None:
        """The failure this guards is silent: values computed at one bar,
        provenance naming another. Nothing downstream could detect it."""
        from pathlib import Path

        src = Path("cal_resilience/hazards/drought.py").read_text()
        assert '"spei_cutoff": self._spei_cutoff' in src
        assert '"spei_cutoff": DEFAULT_DROUGHT_CUTOFF' not in src


class TestRejectsNonsense:
    @pytest.mark.parametrize("bad", [0.5, 1.0, -3.5, -10.0])
    def test_out_of_range_cutoffs_are_rejected(self, bad: float) -> None:
        """A positive cutoff would classify wet months as drought; below -3.0
        nothing is ever in drought and every fraction is 0.0. Both produce
        plausible-looking output, so they must fail at config-read time."""
        from cal_resilience.config import load_config
        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.hazards.drought import DroughtHazard

        load_builtin_data_sources()
        cfg = load_config()
        cfg.hazards.hazards["drought"].params["spei_cutoff"] = bad
        with pytest.raises(ValueError, match="spei_cutoff"):
            _ = DroughtHazard(cfg)._spei_cutoff

    def test_a_missing_key_falls_back_rather_than_raising(self) -> None:
        """Config carried forward from an older revision must still run."""
        from cal_resilience.config import load_config
        from cal_resilience.data_sources import load_builtin_data_sources
        from cal_resilience.hazards.drought import DroughtHazard

        load_builtin_data_sources()
        cfg = load_config()
        cfg.hazards.hazards["drought"].params.pop("spei_cutoff", None)
        assert DroughtHazard(cfg)._spei_cutoff == DEFAULT_DROUGHT_CUTOFF


class TestTheConfigDirOverride:
    """A sweep must not edit the tracked config to change one value.

    Editing it in place leaves a dirty tree, conflicts with a `git pull`
    mid-sweep, and attributes an output to a config that no longer exists on
    disk by the time anyone reads the result.
    """

    def test_the_env_var_redirects_config_loading(self, tmp_path) -> None:
        import shutil

        from cal_resilience.config import load_config

        shutil.copytree("config", tmp_path / "cfg")
        path = tmp_path / "cfg" / "hazards.yaml"
        doc = yaml.safe_load(path.read_text())
        doc["hazards"]["drought"].setdefault("params", {})["spei_cutoff"] = -1.0
        path.write_text(yaml.safe_dump(doc, sort_keys=False))

        import os

        prev = os.environ.get("CAL_RESILIENCE_CONFIG_DIR")
        os.environ["CAL_RESILIENCE_CONFIG_DIR"] = str(tmp_path / "cfg")
        try:
            assert load_config().hazards.hazards["drought"].params["spei_cutoff"] == -1.0
            # And the tracked config is untouched.
            with open("config/hazards.yaml") as fh:
                tracked = yaml.safe_load(fh)
            assert tracked["hazards"]["drought"]["params"]["spei_cutoff"] == -1.5
        finally:
            os.environ.pop("CAL_RESILIENCE_CONFIG_DIR", None)
            if prev is not None:
                os.environ["CAL_RESILIENCE_CONFIG_DIR"] = prev

    def test_an_explicit_argument_still_wins_over_the_env(self, tmp_path) -> None:
        import os

        from cal_resilience.config import load_config

        os.environ["CAL_RESILIENCE_CONFIG_DIR"] = str(tmp_path / "does-not-exist")
        try:
            assert load_config("config").hazards.hazards["drought"].params["spei_cutoff"] == -1.5
        finally:
            os.environ.pop("CAL_RESILIENCE_CONFIG_DIR", None)

    def test_a_bad_env_path_raises_rather_than_falling_back(self, tmp_path) -> None:
        """Silently using the tracked config would label a sweep rung with a
        cutoff it was not computed at -- undetectable in the output."""
        import os

        import pytest as _pytest

        from cal_resilience.config import load_config

        os.environ["CAL_RESILIENCE_CONFIG_DIR"] = str(tmp_path / "nope")
        try:
            with _pytest.raises(FileNotFoundError, match="CAL_RESILIENCE_CONFIG_DIR"):
                load_config()
        finally:
            os.environ.pop("CAL_RESILIENCE_CONFIG_DIR", None)
