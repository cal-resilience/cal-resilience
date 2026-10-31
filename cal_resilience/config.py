"""Configuration loader.

Reads YAML files from the ``config/`` directory and validates them against
Pydantic models. The resulting :class:`AppConfig` is passed to the pipeline
and hazard plugins.

The goal is that every threshold, scenario, horizon, and data-source URL is
expressed in YAML — never hard-coded — so calibration decisions are
reviewable, diff-able, and version-controlled separately from the analytics.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator

# --------------------------------------------------------------------------- #
# Locate config/ relative to the installed package by default. The user can
# override with an explicit path to support alternative portfolios (e.g. CDCR,
# DSH) or experimental calibrations.
# --------------------------------------------------------------------------- #

_PACKAGE_ROOT = Path(__file__).resolve().parent
_REPO_ROOT = _PACKAGE_ROOT.parent
DEFAULT_CONFIG_DIR = _REPO_ROOT / "config"


# --------------------------------------------------------------------------- #
# Hazard taxonomy models
# --------------------------------------------------------------------------- #


class HazardIndicator(BaseModel):
    """One climate or geospatial indicator contributing to a hazard score."""

    name: str
    variable: str | None = None
    aggregation: str | None = None
    units: str | None = None


class HazardDefinition(BaseModel):
    id: str
    leed_name: str
    ca_material: bool
    climate_driven: bool
    primary_source: str | None = None
    arup_sub: Literal["earthquake", "flood", "wind", "heat", "derived"]
    indicators: list[HazardIndicator] = Field(default_factory=list)
    #: Hazard-specific numeric settings, read by that hazard's assessor.
    #: Deliberately untyped here: a setting belongs to the one assessor that
    #: understands it, and a field per hazard on this shared model would make
    #: every hazard's config surface visible to every other. The assessor
    #: validates its own keys and supplies its own default, so an unrecognised
    #: key is inert rather than an error -- config carried forward from an
    #: older revision should not stop a run.
    params: dict[str, float] = Field(default_factory=dict)


class HazardsConfig(BaseModel):
    hazards: dict[str, HazardDefinition]

    def material_only(self) -> dict[str, HazardDefinition]:
        """Return only hazards marked as materially relevant for California."""
        return {k: v for k, v in self.hazards.items() if v.ca_material}


# --------------------------------------------------------------------------- #
# Scenarios and horizons
# --------------------------------------------------------------------------- #


class ScenarioDefinition(BaseModel):
    id: str
    cal_adapt_experiment: str
    description: str
    start_year: int
    end_year: int


class HorizonDefinition(BaseModel):
    id: str
    label: str
    start_year: int
    end_year: int
    scenario: str  # references a scenario id


class ScenariosConfig(BaseModel):
    default_scenario: str
    scenarios: dict[str, ScenarioDefinition]
    horizons: dict[str, HorizonDefinition]
    default_horizons: list[str]

    @field_validator("horizons")
    @classmethod
    def _horizons_have_start_before_end(
        cls, v: dict[str, HorizonDefinition]
    ) -> dict[str, HorizonDefinition]:
        for k, h in v.items():
            if h.start_year > h.end_year:
                raise ValueError(f"horizon {k!r}: start_year > end_year")
        return v


# --------------------------------------------------------------------------- #
# Thresholds
# --------------------------------------------------------------------------- #


class NumericThreshold(BaseModel):
    medium_lower_bound: float
    high_lower_bound: float
    direction: Literal["ascending", "descending"] = "ascending"
    units: str | None = None

    def classify(self, value: float | None) -> Literal["NA", "low", "medium", "high"]:
        """Classify a numeric indicator value into LEED score bands."""
        if value is None:
            return "NA"
        # NaN means the indicator could not be computed. It is NOT a value, and
        # it must not be scored as one.
        #
        # Without this guard NaN reached the comparison chain below, where every
        # comparison against NaN is False -- so it fell through each band and
        # returned "high", in BOTH directions. A facility whose SPEI fit failed
        # outright was therefore reported as high drought risk with full
        # confidence, which is worse than reporting nothing: an unusable input
        # became a maximally alarming output, and nothing downstream could tell
        # it apart from a real high score.
        #
        # Found on the CDCR rung, where 2 facilities x 3 horizons scored "high"
        # drought off an all-NaN SPEI series (#196). The guard belongs here
        # rather than in any one hazard: every Pattern-A indicator flows through
        # this classifier, so any of them could produce the same fabricated
        # score.
        if isinstance(value, float) and math.isnan(value):
            return "NA"
        if self.direction == "ascending":
            if value < self.medium_lower_bound:
                return "low"
            if value < self.high_lower_bound:
                return "medium"
            return "high"
        # descending: lower is worse
        if value > self.medium_lower_bound:
            return "low"
        if value > self.high_lower_bound:
            return "medium"
        return "high"


class CategoricalThreshold(BaseModel):
    categorical: dict[str, str]

    def classify(self, value: Any) -> Literal["NA", "low", "medium", "high"]:
        if value is None:
            return "NA"
        key = str(value).lower()
        mapping = {k.lower(): v for k, v in self.categorical.items()}
        result = mapping.get(key)
        if result not in {"low", "medium", "high"}:
            return "NA"
        return result  # type: ignore[return-value]


Threshold = NumericThreshold | CategoricalThreshold


class AdaptiveCapacityDowngrade(BaseModel):
    condition: str
    value: Any
    capacity: Literal["low", "medium", "high"]


class AdaptiveCapacityHeuristic(BaseModel):
    default: Literal["low", "medium", "high"] = "high"
    downgrades: list[AdaptiveCapacityDowngrade] = Field(default_factory=list)


class ThresholdsConfig(BaseModel):
    # Second-level values are usually indicator dicts (categorical or numeric
    # threshold blocks), but some hazards also keep scalar tuning knobs at
    # this level (e.g. sea_level_rise.storm_surge_buffer_ft). The typed
    # ``get()`` lookup below filters down to dict-shaped indicators, so
    # scalar siblings are safely ignored.
    thresholds: dict[str, dict[str, Any]]
    adaptive_capacity_heuristic: AdaptiveCapacityHeuristic

    def get(self, hazard_id: str, indicator_name: str) -> Threshold | None:
        """Return a typed threshold object for (hazard, indicator) or None."""
        indicators = self.thresholds.get(hazard_id, {})
        raw = indicators.get(indicator_name)
        if not isinstance(raw, dict):
            return None
        if "categorical" in raw:
            return CategoricalThreshold(categorical=raw["categorical"])
        if "medium_lower_bound" in raw and "high_lower_bound" in raw:
            return NumericThreshold(**raw)
        return None


# --------------------------------------------------------------------------- #
# External data source registry
# --------------------------------------------------------------------------- #


class SourceRecord(BaseModel):
    model_config = {"extra": "allow"}  # registry entries have source-specific fields
    name: str
    citation: str | None = None


class SourcesConfig(BaseModel):
    sources: dict[str, SourceRecord]


# --------------------------------------------------------------------------- #
# Ensemble handling
# --------------------------------------------------------------------------- #


AgreementFlag = Literal["robust", "likely", "contested", "na"]


class EnsemblePercentiles(BaseModel):
    """Percentile triplet reported for every climate indicator."""

    low: int = 17
    median: int = 50
    high: int = 83

    @field_validator("low", "median", "high")
    @classmethod
    def _in_range(cls, v: int) -> int:
        if not 0 < v < 100:
            raise ValueError(f"percentile {v} must be in (0, 100)")
        return v


class OverlayPercentiles(BaseModel):
    """Wider-tail overlay (IPCC AR6 'very likely range') computed alongside
    the primary :class:`EnsemblePercentiles`. Surfaced in machine-readable
    outputs (CSV, GeoJSON, IndicatorResult). The headline LEED workbook
    keeps reporting only the primary bracket. See
    ``docs/methods/ensemble_handling.md`` decision 1 for the dual-overlay
    rationale."""

    low: int = 5
    high: int = 95

    @field_validator("low", "high")
    @classmethod
    def _in_range(cls, v: int) -> int:
        if not 0 < v < 100:
            raise ValueError(f"overlay percentile {v} must be in (0, 100)")
        return v


class EnsembleSelection(BaseModel):
    method: Literal["all_available", "exclude_hot_models"] = "all_available"
    excluded_gcms: list[str] = Field(default_factory=list)


class AgreementThresholds(BaseModel):
    robust_min_fraction: float = 0.80
    likely_min_fraction: float = 0.50

    @field_validator("robust_min_fraction", "likely_min_fraction")
    @classmethod
    def _unit_interval(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError(f"fraction {v} must be in [0, 1]")
        return v


class EnsembleConfig(BaseModel):
    """GCM ensemble handling — full spec in ``docs/methods/ensemble_handling.md``."""

    percentiles: EnsemblePercentiles = Field(default_factory=EnsemblePercentiles)
    overlay_percentiles: OverlayPercentiles = Field(default_factory=OverlayPercentiles)
    ensemble_weighting: Literal["equal_per_gcm", "equal_per_run"] = "equal_per_gcm"
    ensemble_selection: EnsembleSelection = Field(default_factory=EnsembleSelection)
    agreement_thresholds: AgreementThresholds = Field(default_factory=AgreementThresholds)

    @field_validator("ensemble_weighting")
    @classmethod
    def _weighting_is_implemented(cls, v: str) -> str:
        # The code enforces one vote per GCM (hazards/_ensemble.py). A setting
        # the code ignores is how per-run weighting went unnoticed (#355), so an
        # unimplemented value is refused rather than accepted silently.
        if v != "equal_per_gcm":
            raise ValueError(
                f"ensemble_weighting={v!r} is not implemented; the framework applies "
                "equal_per_gcm (ensemble_handling.md decision 2)"
            )
        return v

    @field_validator("ensemble_selection")
    @classmethod
    def _selection_is_implemented(cls, v: EnsembleSelection) -> EnsembleSelection:
        if v.method != "all_available" or v.excluded_gcms:
            raise ValueError(
                "ensemble_selection other than all_available with no exclusions is "
                "not implemented; every GCM the catalog publishes is used "
                "(ensemble_handling.md decision 3)"
            )
        return v

    @field_validator("agreement_thresholds")
    @classmethod
    def _robust_above_likely(cls, v: AgreementThresholds) -> AgreementThresholds:
        if v.robust_min_fraction < v.likely_min_fraction:
            raise ValueError(
                "robust_min_fraction must be >= likely_min_fraction "
                f"(got {v.robust_min_fraction} vs {v.likely_min_fraction})"
            )
        return v

    @field_validator("overlay_percentiles")
    @classmethod
    def _overlay_brackets_primary(cls, v: OverlayPercentiles, info) -> OverlayPercentiles:
        """The overlay must bracket the primary range (low <= primary.low and
        high >= primary.high). Otherwise the overlay is not a wider tail."""
        primary = info.data.get("percentiles")
        if primary is None:
            return v
        if v.low > primary.low:
            raise ValueError(
                f"overlay_percentiles.low ({v.low}) must be <= " f"percentiles.low ({primary.low})"
            )
        if v.high < primary.high:
            raise ValueError(
                f"overlay_percentiles.high ({v.high}) must be >= "
                f"percentiles.high ({primary.high})"
            )
        return v

    def classify_agreement(self, n_in_category: int, n_total: int) -> AgreementFlag:
        """Classify the fraction of ensemble members landing in the median's
        category into ``robust`` / ``likely`` / ``contested``.

        ``n_total == 0`` returns ``"na"`` so callers can surface missing
        ensembles distinctly from contested ones.
        """
        if n_total <= 0:
            return "na"
        fraction = n_in_category / n_total
        if fraction >= self.agreement_thresholds.robust_min_fraction:
            return "robust"
        if fraction >= self.agreement_thresholds.likely_min_fraction:
            return "likely"
        return "contested"


# --------------------------------------------------------------------------- #
# Portfolio input defaults
# --------------------------------------------------------------------------- #


class PortfolioConfig(BaseModel):
    """Default portfolio source and scope.

    Formalizes the SPI-as-default decision from proposal 0005 (which had
    only ever been a hardcoded CLI branch). ``default_portfolio`` is the
    source used when the CLI is given a scope (``--agency``) but no
    explicit ``--portfolio``; ``default_agency`` is the scope used when
    neither flag is given. ``default_agency=None`` preserves the
    no-scope safety prompt (bare ``cal-resilience assess`` does not launch
    a statewide run).
    """

    default_portfolio: str = "spi"
    default_agency: str | None = None


# --------------------------------------------------------------------------- #
# Top-level AppConfig
# --------------------------------------------------------------------------- #


class AppConfig(BaseModel):
    hazards: HazardsConfig
    scenarios: ScenariosConfig
    thresholds: ThresholdsConfig
    sources: SourcesConfig
    ensemble: EnsembleConfig = Field(default_factory=EnsembleConfig)
    portfolio: PortfolioConfig = Field(default_factory=PortfolioConfig)
    config_dir: Path

    def default_horizon_specs(
        self, scenario_override: str | None = None
    ) -> list[HorizonDefinition]:
        """Return horizon definitions for the default horizons, optionally
        overriding the scenario on future horizons."""
        horizons = [self.scenarios.horizons[h] for h in self.scenarios.default_horizons]
        if scenario_override is not None:
            return [
                h.model_copy(
                    update={
                        "scenario": h.scenario if h.scenario == "historical" else scenario_override
                    }
                )
                for h in horizons
            ]
        return horizons


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"config file missing: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"config file {path} did not load into a mapping")
    return data


def load_config(config_dir: Path | str | None = None) -> AppConfig:
    """Load all YAML config files from ``config_dir`` (default: repo's
    ``config/`` directory) and return a validated :class:`AppConfig`.

    Parameters
    ----------
    config_dir
        Path to the directory containing ``hazards.yaml``, ``scenarios.yaml``,
        ``thresholds.yaml``, and ``sources.yaml``. If None, falls back to
        ``$CAL_RESILIENCE_CONFIG_DIR`` and then to the default location
        alongside the installed package.

    The environment override exists so a parameter sweep can point a run at a
    patched copy of the config instead of editing the tracked one in place.
    Editing the tracked config for a run is how a working tree ends up dirty,
    a `git pull` conflicts mid-experiment, and -- worst -- an output ends up
    attributed to a config that no longer exists on disk.

    Raises
    ------
    FileNotFoundError
        If any required config file is missing.
    pydantic.ValidationError
        If a config file has an invalid schema.
    """
    if config_dir is not None:
        cfg_dir = Path(config_dir)
    elif os.environ.get("CAL_RESILIENCE_CONFIG_DIR"):
        cfg_dir = Path(os.environ["CAL_RESILIENCE_CONFIG_DIR"])
        if not cfg_dir.is_dir():
            raise FileNotFoundError(
                f"CAL_RESILIENCE_CONFIG_DIR points at {cfg_dir}, which is not a "
                "directory. Refusing to fall back to the default config: a "
                "sweep that silently used the tracked config would produce "
                "results labelled as one thing and computed from another."
            )
    else:
        cfg_dir = DEFAULT_CONFIG_DIR
    cfg_dir = cfg_dir.resolve()

    hazards_raw = _load_yaml(cfg_dir / "hazards.yaml")
    scenarios_raw = _load_yaml(cfg_dir / "scenarios.yaml")
    thresholds_raw = _load_yaml(cfg_dir / "thresholds.yaml")
    sources_raw = _load_yaml(cfg_dir / "sources.yaml")

    # ensemble.yaml is optional — projects running against older configs
    # fall back to the Pydantic defaults, which match the v0.1 decisions.
    ensemble_path = cfg_dir / "ensemble.yaml"
    ensemble_raw = _load_yaml(ensemble_path) if ensemble_path.exists() else {}

    # portfolio.yaml is optional — absent OR present-but-empty (e.g. a user
    # comments out both lines to "use defaults") both fall back to the
    # Pydantic defaults (default_portfolio="spi", default_agency=None), i.e.
    # SPI-first with the no-scope prompt preserved. Use a tolerant load
    # rather than _load_yaml, which raises on a None/comment-only mapping.
    portfolio_path = cfg_dir / "portfolio.yaml"
    portfolio_raw: dict[str, Any] = {}
    if portfolio_path.exists():
        loaded = yaml.safe_load(portfolio_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            portfolio_raw = loaded

    return AppConfig(
        hazards=HazardsConfig(**hazards_raw),
        scenarios=ScenariosConfig(**scenarios_raw),
        thresholds=ThresholdsConfig(**thresholds_raw),
        sources=SourcesConfig(**sources_raw),
        ensemble=EnsembleConfig(**ensemble_raw),
        portfolio=PortfolioConfig(**portfolio_raw),
        config_dir=cfg_dir,
    )
