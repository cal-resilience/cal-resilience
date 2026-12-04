"""Unit tests for the ensemble-handling configuration and agreement classifier."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from cal_resilience import load_config
from cal_resilience.config import (
    EnsembleConfig,
    EnsemblePercentiles,
    OverlayPercentiles,
)


class TestEnsembleDefaults:
    def test_default_ensemble_matches_v01_decisions(self) -> None:
        cfg = EnsembleConfig()
        assert cfg.percentiles.low == 17
        assert cfg.percentiles.median == 50
        assert cfg.percentiles.high == 83
        assert cfg.overlay_percentiles.low == 5
        assert cfg.overlay_percentiles.high == 95
        assert cfg.ensemble_weighting == "equal_per_gcm"
        assert cfg.ensemble_selection.method == "all_available"
        assert cfg.ensemble_selection.excluded_gcms == []

    def test_app_config_carries_ensemble(self) -> None:
        app = load_config()
        assert isinstance(app.ensemble, EnsembleConfig)
        # config/ensemble.yaml exists in the repo, so defaults are loaded
        assert app.ensemble.percentiles.median == 50
        assert app.ensemble.overlay_percentiles.low == 5
        assert app.ensemble.overlay_percentiles.high == 95


class TestValidators:
    def test_percentile_out_of_range_rejected(self) -> None:
        with pytest.raises(ValueError):
            EnsemblePercentiles(low=0, median=50, high=83)
        with pytest.raises(ValueError):
            EnsemblePercentiles(low=17, median=50, high=100)

    def test_overlay_percentile_out_of_range_rejected(self) -> None:
        with pytest.raises(ValueError):
            OverlayPercentiles(low=0, high=95)
        with pytest.raises(ValueError):
            OverlayPercentiles(low=5, high=100)

    def test_overlay_must_bracket_primary(self) -> None:
        # overlay.low must be <= primary.low
        with pytest.raises(ValueError, match=r"overlay_percentiles\.low"):
            EnsembleConfig(
                percentiles=EnsemblePercentiles(low=17, median=50, high=83),
                overlay_percentiles=OverlayPercentiles(low=20, high=95),
            )
        # overlay.high must be >= primary.high
        with pytest.raises(ValueError, match=r"overlay_percentiles\.high"):
            EnsembleConfig(
                percentiles=EnsemblePercentiles(low=17, median=50, high=83),
                overlay_percentiles=OverlayPercentiles(low=5, high=80),
            )

    def test_overlay_may_equal_primary(self) -> None:
        # Boundary case: low==low and high==high are accepted (overlay is the
        # same as the primary bracket; degenerate but not invalid).
        cfg = EnsembleConfig(
            percentiles=EnsemblePercentiles(low=17, median=50, high=83),
            overlay_percentiles=OverlayPercentiles(low=17, high=83),
        )
        assert cfg.overlay_percentiles.low == 17
        assert cfg.overlay_percentiles.high == 83

    def test_the_old_agreement_fractions_are_refused(self) -> None:
        # Since 2026-12-03 agreement is the span of the p17/p50/p83 categories;
        # a leftover share-of-GCMs setting must not be silently ignored.
        with pytest.raises(ValueError, match="no longer used"):
            EnsembleConfig.model_validate(
                {"agreement_thresholds": {"robust_min_fraction": 0.8, "likely_min_fraction": 0.5}}
            )


class TestAgreementFromCategories:
    """ensemble_handling.md: robust = one category, likely = span of one,
    contested = span of two; the flag always agrees with the Ensemble Range."""

    @pytest.mark.parametrize(
        "cats,flag",
        [
            (("high", "high", "high"), "robust"),
            (("low", "low", "low"), "robust"),
            (("medium", "high", "high"), "likely"),
            (("low", "low", "medium"), "likely"),
            (("low", "medium", "high"), "contested"),
            (("low", "high", "high"), "contested"),
            (("NA", "NA", "NA"), "na"),
            (("low", "NA", "high"), "na"),
        ],
    )
    def test_span_rule(self, cats, flag) -> None:
        from cal_resilience.hazards._scoring import agreement_from_categories

        assert agreement_from_categories(*cats) == flag


class TestLoadFromYaml:
    def test_custom_yaml_overrides_defaults(self, tmp_path: Path) -> None:
        custom = {
            "percentiles": {"low": 10, "median": 50, "high": 90},
        }
        # Write a mini config dir with only ensemble.yaml overridden
        # plus symlinks to the real config for the other files.
        (tmp_path / "ensemble.yaml").write_text(yaml.safe_dump(custom))
        real = Path("config").resolve()
        for name in ("hazards.yaml", "scenarios.yaml", "thresholds.yaml", "sources.yaml"):
            (tmp_path / name).symlink_to(real / name)

        app = load_config(tmp_path)
        assert app.ensemble.percentiles.low == 10
        assert app.ensemble.percentiles.high == 90
        assert app.ensemble.ensemble_weighting == "equal_per_gcm"

    @pytest.mark.parametrize(
        "override",
        [
            {"ensemble_weighting": "equal_per_run"},
            {"ensemble_selection": {"method": "exclude_hot_models"}},
            {"ensemble_selection": {"method": "all_available", "excluded_gcms": ["CanESM5"]}},
        ],
    )
    def test_unimplemented_settings_are_refused(self, tmp_path: Path, override: dict) -> None:
        """The code applies one vote per GCM over every GCM. A setting it would
        ignore must fail at load, not pass silently (#355)."""
        (tmp_path / "ensemble.yaml").write_text(yaml.safe_dump(override))
        real = Path("config").resolve()
        for name in ("hazards.yaml", "scenarios.yaml", "thresholds.yaml", "sources.yaml"):
            (tmp_path / name).symlink_to(real / name)
        with pytest.raises(ValueError, match="not implemented"):
            load_config(tmp_path)

    def test_missing_ensemble_yaml_uses_defaults(self, tmp_path: Path) -> None:
        real = Path("config").resolve()
        for name in ("hazards.yaml", "scenarios.yaml", "thresholds.yaml", "sources.yaml"):
            (tmp_path / name).symlink_to(real / name)
        # Deliberately no ensemble.yaml
        app = load_config(tmp_path)
        assert app.ensemble.percentiles.median == 50
        assert app.ensemble.ensemble_weighting == "equal_per_gcm"
