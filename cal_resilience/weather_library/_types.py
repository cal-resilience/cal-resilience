"""Pydantic types for the cal_resilience.weather_library pipeline.

Two models flow through the EPW pipeline:

* :class:`EPWGenerationRequest` — the input descriptor for a
  single EPW: which zone, which scenario (or ``None`` for
  baseline), which horizon (year range and label), and the
  output path.
* :class:`EPWGenerationResult` — the output record once the EPW
  has been written: the request that produced it plus the
  per-simulation TMY metadata, the chosen ensemble aggregation,
  and the wall-clock spent.

Both are immutable Pydantic models so they round-trip cleanly to
JSON for the ``comparison_metadata.csv`` artifact and any future
audit-trail use.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

HorizonLabel = Literal["baseline", "mid_century", "end_century"]
EnsembleAggregation = Literal["median", "mean", "per_simulation"]


class EPWGenerationRequest(BaseModel):
    """Descriptor for a single (zone, scenario, horizon) EPW request."""

    model_config = ConfigDict(frozen=True)

    zone_id: int = Field(..., ge=1, le=16, description="Title 24 climate zone (1-16)")
    city_slug: str | None = Field(
        None,
        description=(
            "Specific city slug within ``zone_id`` (e.g. ``'cz01_scotia'`` for "
            "Scotia in CZ1). When ``None``, the pipeline falls back to the "
            "zone's reference city -- the v0.1 behavior before the registry "
            "expanded to per-zone secondary cities. ``default_v0_1_requests`` "
            "sets this so each registered (city, horizon) tuple resolves to "
            "its own coordinates / station / EPW LOCATION header rather than "
            "always producing the reference city's TMY."
        ),
    )
    horizon_label: HorizonLabel
    period_start: int = Field(..., ge=1950, le=2100)
    period_end: int = Field(..., ge=1950, le=2100)
    scenario: str | None = Field(
        None,
        description=(
            "Cal-Adapt scenario id (e.g. 'ssp3-7.0') for future horizons; "
            "None for baseline. v0.1 supports 'ssp3-7.0' only — the WRF "
            "catalog does not publish SSP 2-4.5 or 5-8.5."
        ),
    )
    output_path: Path
    ensemble_aggregation: EnsembleAggregation = "median"
    publish_per_model: bool = Field(
        False,
        description=(
            "When True, also write one EPW per contributing WRF simulation "
            "under ``<output_path.parent>/per_model/`` alongside the "
            "aggregated headline EPW. Useful for reviewer-facing inter-"
            "model comparison work and for energy modelers who want "
            "single-model coherence. See ``docs/methods/tmy_methodology.md`` "
            '§"What v0.2 may revisit". Default False preserves the v0.1 '
            "median-only deliverable."
        ),
    )
    publish_percentile_bracket: bool = Field(
        False,
        description=(
            "When True, also write p17 and p83 percentile-aggregated EPWs "
            "under ``<output_path.parent>/percentiles/`` alongside the "
            "median headline. Matches the framework's primary 17/50/83 "
            "ensemble convention per ``docs/methods/ensemble_handling.md`` "
            "decision 1. The headline EPW (median = p50) is already on "
            "disk; the p17 + p83 sidecars complete the IPCC AR6 'likely "
            "range' bracket. Default False preserves the v0.1 median-only "
            "deliverable."
        ),
    )
    publish_overlay_bracket: bool = Field(
        False,
        description=(
            "When True, also write p5 and p95 percentile-aggregated EPWs "
            "alongside the headline median, in the same "
            "``<output_path.parent>/percentiles/`` directory as the "
            "primary 17/83 bracket. Matches the framework's overlay "
            "ensemble convention (IPCC AR6 'very likely range') per "
            "``docs/methods/ensemble_handling.md`` decision 1. Independent "
            "of ``publish_percentile_bracket``; both can be set to publish "
            "the full 5/17/50/83/95 ladder. Default False preserves the "
            "v0.1 median-only deliverable."
        ),
    )


class EPWGenerationResult(BaseModel):
    """Record produced after an EPW is successfully written."""

    model_config = ConfigDict(frozen=True)

    request: EPWGenerationRequest
    output_path: Path
    simulations_used: tuple[str, ...] = Field(
        ...,
        description=(
            "WRF simulation identifiers contributing to the TMY ensemble — "
            "typically the four bias-adjusted WRF models exposed by "
            "climakitae's TMY class."
        ),
    )
    ensemble_aggregation: EnsembleAggregation
    climakitae_version: str
    cal_resilience_version: str
    generated_at: str = Field(..., description="ISO-8601 timestamp at which the EPW was written")
    wall_clock_seconds: float = Field(..., ge=0.0)
    file_size_bytes: int = Field(..., ge=0)
    per_model_paths: tuple[Path, ...] = Field(
        default=(),
        description=(
            "Per-WRF-model EPW file paths written when "
            "``request.publish_per_model`` is True. Empty tuple when "
            "per-model publication was skipped."
        ),
    )
    per_model_simulations: tuple[str, ...] = Field(
        default=(),
        description=(
            "WRF simulation identifiers in the same order as "
            "``per_model_paths``. ``per_model_paths[i]`` was generated "
            "from the TMY of ``per_model_simulations[i]``."
        ),
    )
    bracket_paths: tuple[Path, ...] = Field(
        default=(),
        description=(
            "Percentile-bracket EPW file paths written when "
            "``request.publish_percentile_bracket`` is True. Typically two "
            "paths (p17, p83); the median headline already lives at "
            "``output_path``."
        ),
    )
    bracket_percentiles: tuple[int, ...] = Field(
        default=(),
        description=(
            "Percentile integers in the same order as ``bracket_paths`` "
            "(e.g. ``(17, 83)`` for the primary likely-range bracket)."
        ),
    )
    overlay_paths: tuple[Path, ...] = Field(
        default=(),
        description=(
            "Overlay-bracket EPW file paths written when "
            "``request.publish_overlay_bracket`` is True (typically p5 and "
            "p95). Stored in the same ``percentiles/`` directory as the "
            "primary bracket."
        ),
    )
    overlay_percentiles: tuple[int, ...] = Field(
        default=(),
        description=(
            "Percentile integers in the same order as ``overlay_paths`` "
            "(e.g. ``(5, 95)`` for the IPCC AR6 very-likely-range overlay)."
        ),
    )
    wrf_cell_latitude: float | None = Field(
        default=None,
        description=(
            "Latitude of the WRF grid cell climakitae actually selected, when "
            "captured from the TMY result (issue #48). None if unavailable."
        ),
    )
    wrf_cell_longitude: float | None = Field(
        default=None,
        description="Longitude of the selected WRF cell; see wrf_cell_latitude.",
    )
    wrf_cell_elevation_m: float | None = Field(
        default=None,
        description=(
            "Model-terrain (HGT) elevation of the selected WRF cell, when "
            "captured. None if unavailable."
        ),
    )
