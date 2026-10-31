"""Unit tests for the ensemble-handling configuration and agreement classifier."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from cal_resilience import load_config
from cal_resilience.config import (
    AgreementThresholds,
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
        assert cfg.agreement_thresholds.robust_min_fraction == 0.80
        assert cfg.agreement_thresholds.likely_min_fraction == 0.50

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

    def test_fraction_out_of_unit_interval_rejected(self) -> None:
        with pytest.raises(ValueError):
            AgreementThresholds(robust_min_fraction=1.5, likely_min_fraction=0.5)
        with pytest.raises(ValueError):
            AgreementThresholds(robust_min_fraction=0.8, likely_min_fraction=-0.1)

    def test_robust_must_be_at_least_likely(self) -> None:
        with pytest.raises(ValueError):
            EnsembleConfig(
                agreement_thresholds=AgreementThresholds(
                    robust_min_fraction=0.3, likely_min_fraction=0.5
                )
            )


class TestClassifyAgreement:
    def _cfg(self, robust: float = 0.8, likely: float = 0.5) -> EnsembleConfig:
        return EnsembleConfig(
            agreement_thresholds=AgreementThresholds(
                robust_min_fraction=robust, likely_min_fraction=likely
            )
        )

    def test_robust_when_fraction_meets_threshold(self) -> None:
        cfg = self._cfg()
        assert cfg.classify_agreement(15, 15) == "robust"
        assert cfg.classify_agreement(12, 15) == "robust"  # 0.80 exactly

    def test_likely_when_between_cutoffs(self) -> None:
        cfg = self._cfg()
        assert cfg.classify_agreement(10, 15) == "likely"  # ~0.667
        assert cfg.classify_agreement(8, 15) == "likely"  # ~0.533

    def test_contested_below_likely_cutoff(self) -> None:
        cfg = self._cfg()
        assert cfg.classify_agreement(7, 15) == "contested"  # ~0.467
        assert cfg.classify_agreement(0, 15) == "contested"

    def test_empty_ensemble_is_na(self) -> None:
        cfg = self._cfg()
        assert cfg.classify_agreement(0, 0) == "na"

    def test_negative_total_is_na(self) -> None:
        cfg = self._cfg()
        assert cfg.classify_agreement(3, -1) == "na"

    def test_stricter_cutoffs_shift_classification(self) -> None:
        cfg = self._cfg(robust=0.95, likely=0.70)
        # 12/15 = 0.80 which was robust under defaults, now only likely
        assert cfg.classify_agreement(12, 15) == "likely"
        # 10/15 = 0.667 which was likely under defaults, now contested
        assert cfg.classify_agreement(10, 15) == "contested"


class TestLoadFromYaml:
    def test_custom_yaml_overrides_defaults(self, tmp_path: Path) -> None:
        custom = {
            "percentiles": {"low": 10, "median": 50, "high": 90},
            "agreement_thresholds": {
                "robust_min_fraction": 0.90,
                "likely_min_fraction": 0.60,
            },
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
        assert app.ensemble.agreement_thresholds.robust_min_fraction == 0.90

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
