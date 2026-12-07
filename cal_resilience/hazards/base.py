"""Abstract base classes and result dataclasses for hazard assessors.

The design intentionally separates three concerns:

1. **Indicator results** — one per indicator per horizon, carrying the raw
   value, the units, the source provenance, and (for climate-driven
   indicators) the full GCM ensemble plus derived percentiles.
2. **Hazard results** — aggregated, per-facility, per-hazard scores with
   per-percentile categories and ensemble-agreement flags per horizon.
3. **Hazard assessors** — stateless (modulo cached data source instances)
   plugins that know how to turn a facility and a list of horizons into a
   hazard result.

Every new hazard subclass only needs to set :attr:`hazard_id` and
:attr:`required_sources` and implement :meth:`assess`. See
``cal_resilience/hazards/extreme_heat.py`` for the reference pattern.

Ensemble propagation follows the v0.1 decisions in
``docs/methods/ensemble_handling.md``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Hashable
from dataclasses import dataclass, field
from typing import ClassVar, Literal

import numpy as np

from cal_resilience.config import AgreementFlag, AppConfig, HorizonDefinition
from cal_resilience.hazards._ensemble import collapse_to_gcm
from cal_resilience.portfolio.detail import FacilityDetail
from cal_resilience.portfolio.schema import Facility

ScoreLevel = Literal["NA", "low", "medium", "high"]

# Confidence ordering for the conservative (min) provenance badge on a
# detail-derived LEED column value.
_CONFIDENCE_RANK: dict[str, int] = {"unknown": 0, "low": 1, "medium": 2, "high": 3}


@dataclass(frozen=True)
class Contributor:
    """One Tier 2 input that fed a derived LEED column value.

    ``field`` is a dotted path (e.g. ``operational.essential_services_``
    ``classification``) or an intervention reference; ``source`` and
    ``confidence`` come from the driving :class:`FieldMetadata` (or a synthetic
    note for §10 interventions, which carry no per-field provenance).
    """

    field: str
    source: str
    confidence: str


@dataclass(frozen=True)
class DerivedScore:
    """A derived column level plus the Tier 2 provenance that produced it."""

    level: ScoreLevel
    contributors: tuple[Contributor, ...] = ()

    @property
    def confidence(self) -> str:
        """Most-conservative (minimum) confidence across the contributors.

        Returns ``"unknown"`` when no contributor carries a rankable
        confidence (e.g. a value driven only by non-Tier-2 inputs).
        """
        ranked = [c.confidence for c in self.contributors if c.confidence in _CONFIDENCE_RANK]
        if not ranked:
            return "unknown"
        return min(ranked, key=lambda c: _CONFIDENCE_RANK[c])


@dataclass(frozen=True)
class IndicatorResult:
    """A single indicator evaluation for a specific (facility, hazard, horizon).

    Two flavours of indicator exist:

    * **Climate-driven** indicators (``tasmax``, ``pr``, etc.) carry a full
      GCM ensemble. ``ensemble`` holds the per-GCM values as a tuple, and
      the derived percentile fields (``p17``, ``p50``, ``p83``,
      ``ensemble_mean``, ``ensemble_std``, ``ensemble_size``) are populated.
      ``value`` is an alias for ``p50`` — the scalar the caller will
      usually want.
    * **Categorical** indicators (FHSZ class, FEMA flood zone, tsunami
      inclusion) have no ensemble dimension. ``ensemble`` is None; ``value``
      carries the single string/numeric/boolean result.

    Attributes
    ----------
    indicator_name
        Matches ``HazardIndicator.name`` in ``config/hazards.yaml``.
    horizon_id
        Matches ``HorizonDefinition.id`` in ``config/scenarios.yaml``.
    value
        Scalar indicator value. For ensemble indicators this equals ``p50``.
        ``None`` when the indicator could not be evaluated.
    units
        Human-readable unit string (e.g. ``"days_per_year"``).
    source_metadata
        :meth:`DataSource.describe` dict for the source that produced the
        value. Travels with the result so the output workbook cells can
        cite their origin.
    ensemble
        Per-GCM values as an immutable tuple of floats, or ``None`` for
        categorical indicators.
    p17 / p50 / p83
        IPCC AR6 "likely range" percentiles computed from ``ensemble``.
    p5 / p95
        IPCC AR6 "very likely range" overlay percentiles. ``None`` unless
        the caller passes ``overlay_percentiles`` to ``from_ensemble``.
        See ``docs/methods/ensemble_handling.md`` decision 1.
    ensemble_mean, ensemble_std, ensemble_size
        Additional summary statistics over ``ensemble``.
    gcm_labels
        Optional per-GCM names, aligned with ``ensemble`` indices.
    """

    indicator_name: str
    horizon_id: str
    value: float | str | bool | None
    units: str | None
    source_metadata: dict = field(default_factory=dict)
    ensemble: tuple[float, ...] | None = None
    p17: float | None = None
    p50: float | None = None
    p83: float | None = None
    p5: float | None = None
    p95: float | None = None
    ensemble_mean: float | None = None
    ensemble_std: float | None = None
    ensemble_size: int | None = None
    gcm_labels: tuple[str, ...] | None = None

    @classmethod
    def from_ensemble(
        cls,
        *,
        indicator_name: str,
        horizon_id: str,
        values: np.ndarray | list[float] | tuple[float, ...],
        units: str | None,
        source_metadata: dict | None = None,
        percentiles: tuple[int, int, int] = (17, 50, 83),
        overlay_percentiles: tuple[int, int] | None = None,
        gcm_labels: tuple[str, ...] | None = None,
    ) -> IndicatorResult:
        """Build an ``IndicatorResult`` from per-GCM values.

        NaN values are dropped. If the filtered array is empty the result
        carries ``value=None`` and every ensemble field stays unset.

        If ``overlay_percentiles`` is provided (e.g. ``(5, 95)``), the
        corresponding empirical percentiles are also computed and stored
        in ``p5`` / ``p95``. The field names are nominal — they hold
        whatever overlay percentiles the caller requested.

        **One vote per GCM** (``ensemble_handling.md`` decision 2, #355). When
        ``gcm_labels`` are given they must align with ``values`` (same horizon,
        same order). Runs of the same GCM are collapsed before any percentile:
        the ``r1i1p1f1`` value, else the median of that GCM's runs. ``ensemble``,
        ``ensemble_size`` and ``gcm_labels`` then describe GCMs, and
        ``source_metadata`` records ``ensemble_size`` (GCMs), ``ensemble_runs``
        and ``ensemble_weighting``.
        """
        source_metadata = dict(source_metadata or {})
        if gcm_labels is not None:
            arr, gcm_labels, n_runs = collapse_to_gcm(values, list(gcm_labels))
            source_metadata.update(
                ensemble_size=int(arr.size),
                ensemble_runs=n_runs,
                ensemble_weighting="equal_per_gcm",
            )
        else:
            arr = np.asarray(values, dtype=float).ravel()
            arr = arr[~np.isnan(arr)]
        if arr.size == 0:
            return cls(
                indicator_name=indicator_name,
                horizon_id=horizon_id,
                value=None,
                units=units,
                source_metadata=source_metadata,
            )
        p_low, p_mid, p_high = percentiles
        p17 = float(np.percentile(arr, p_low))
        p50 = float(np.percentile(arr, p_mid))
        p83 = float(np.percentile(arr, p_high))
        p5: float | None = None
        p95: float | None = None
        if overlay_percentiles is not None:
            overlay_low, overlay_high = overlay_percentiles
            p5 = float(np.percentile(arr, overlay_low))
            p95 = float(np.percentile(arr, overlay_high))
        return cls(
            indicator_name=indicator_name,
            horizon_id=horizon_id,
            value=p50,
            units=units,
            source_metadata=source_metadata,
            ensemble=tuple(float(x) for x in arr),
            p17=p17,
            p50=p50,
            p83=p83,
            p5=p5,
            p95=p95,
            ensemble_mean=float(arr.mean()),
            ensemble_std=float(arr.std(ddof=0)),
            ensemble_size=int(arr.size),
            gcm_labels=gcm_labels,
        )


@dataclass(frozen=True)
class HorizonScore:
    """One horizon's category at each percentile, and the ensemble agreement.

    ``p50`` is the headline category. The likely-range brackets (``p17`` /
    ``p83``) and the overlay brackets (``p5`` / ``p95``) are ``None`` where a
    hazard has none to give (``ensemble_handling.md`` decision 1): a
    deterministic overlay repeats its one category in ``p17`` / ``p83`` and
    leaves the overlay empty.
    """

    p17: ScoreLevel | None
    p50: ScoreLevel
    p83: ScoreLevel | None
    p5: ScoreLevel | None = None
    p95: ScoreLevel | None = None
    agreement: str = "na"


#: The score a horizon the hazard did not score reads as.
NOT_SCORED = HorizonScore(p17=None, p50="NA", p83=None)


def invariant_horizon_scores(
    horizons: list[HorizonDefinition], score: ScoreLevel, agreement: str = "robust"
) -> dict[str, HorizonScore]:
    """The same category at every horizon: a deterministic, horizon-invariant
    lookup (a hazard zone, a design ground motion). Carried at mid-century as
    at 2070-2099, so every horizon of every hazard has a category."""
    one = HorizonScore(p17=score, p50=score, p83=score, agreement=agreement)
    return {h.id: one for h in horizons}


@dataclass(frozen=True)
class HazardResult:
    """A hazard's scored, per-facility result across all horizons.

    ``current_score`` and ``service_life_score`` always hold the median
    (p50) category, so consumers that never touch the ensemble see the
    same shape as before. The p17 and p83 category fields are ``None``
    when the hazard has no ensemble dimension (e.g. a pure
    point-in-polygon tsunami check). ``ensemble_agreement`` maps horizon
    ids to ``"robust" | "likely" | "contested" | "na"``; horizons missing
    an ensemble fall back to ``"na"``.

    Attributes
    ----------
    hazard_id
        Matches ``HazardDefinition.id`` in ``config/hazards.yaml``.
    facility_bldg_id
        Matches :attr:`Facility.bldg_id`.
    current_score, service_life_score
        Median-category (p50) scores at baseline and service-life horizons.
    indicator_results
        Per-indicator, per-horizon results driving the scores.
    risk_class
        Arup Risk Class achieved (0-3). Portfolio screening is 1; site-
        specific studies would be 2 or 3.
    notes
        Free-form hazard-specific commentary.
    current_score_p17 / _p83, service_life_score_p17 / _p83
        Per-percentile category scores. ``None`` for ensemble-free hazards.
    current_score_p5 / _p95, service_life_score_p5 / _p95
        Overlay-percentile category scores (IPCC AR6 "very likely range").
        ``None`` unless the hazard module computed them — Pattern A hazards
        do; deterministic-categorical hazards leave them ``None``. See
        ``docs/methods/ensemble_handling.md`` decision 1.
    ensemble_agreement
        Horizon id -> ``"robust" | "likely" | "contested" | "na"``.
    horizon_scores
        Horizon id -> :class:`HorizonScore`, for EVERY horizon assessed
        (baseline, mid-century, end-century by default). ``current_score`` /
        ``service_life_score`` and their bracket fields are the first and last
        of these; the horizons between (mid-century) are read here, through
        :meth:`score_at`. Empty for a result that scored nothing (NA).
    """

    hazard_id: str
    facility_bldg_id: str
    current_score: ScoreLevel
    service_life_score: ScoreLevel
    indicator_results: list[IndicatorResult]
    risk_class: int
    notes: str = ""
    current_score_p17: ScoreLevel | None = None
    current_score_p83: ScoreLevel | None = None
    service_life_score_p17: ScoreLevel | None = None
    service_life_score_p83: ScoreLevel | None = None
    current_score_p5: ScoreLevel | None = None
    current_score_p95: ScoreLevel | None = None
    service_life_score_p5: ScoreLevel | None = None
    service_life_score_p95: ScoreLevel | None = None
    ensemble_agreement: dict[str, AgreementFlag] = field(default_factory=dict)
    horizon_scores: dict[str, HorizonScore] = field(default_factory=dict)
    # Tier 2 / Class 2 columns (LEED v5 columns 5-7), populated from a
    # FacilityDetail when one is available (see docs/architecture/
    # tier_2_schema.md). The generic §2 Sensitivity is derived uniformly by
    # the pipeline (hazards/_tier2.derive_sensitivity); a hazard may also set
    # these in its own assess() for hazard-specific refinement, which wins.
    # ``None`` means no value was derived — detail-driven only, so the LEED
    # writer falls back to PLACEHOLDER_VALUE rather than inferring from
    # property type (see leed_v5.py "Detail-driven, not inferred").
    sensitivity: ScoreLevel | None = None
    adaptive_capacity: ScoreLevel | None = None
    potential_impact: ScoreLevel | None = None
    # Provenance sidecars for the derived columns above: the contributing Tier 2
    # fields + a conservative (min) confidence badge, surfaced in the workbook.
    # ``None`` when the column was not detail-derived (placeholder).
    sensitivity_provenance: DerivedScore | None = None
    adaptive_capacity_provenance: DerivedScore | None = None
    potential_impact_provenance: DerivedScore | None = None

    #: Structured facts about a result that produced NO indicators.
    #:
    #: A scored hazard carries its provenance on each IndicatorResult. A
    #: DEGRADED one -- ran fine, could not score, explained itself in ``notes``
    #: -- had nowhere to put anything, so downstream code recovered facts by
    #: regex over the prose: ``leed_v5.py`` scraped the PWSID out of the reason
    #: string with ``re.search(r"\bPWSID\s+(CA\w+)")``.
    #:
    #: That works until the wording changes. It also cannot carry anything the
    #: sentence does not happen to mention -- which is why water-supply match
    #: quality was invisible for the 14,734 unassessed facilities while being
    #: recorded for the 11,472 scored ones (#277, #279).
    #:
    #: Empty for every scored result. Populate it only where there is no
    #: IndicatorResult to hang provenance on.
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def current_score_p50(self) -> ScoreLevel:
        """Alias for :attr:`current_score`."""
        return self.current_score

    @property
    def service_life_score_p50(self) -> ScoreLevel:
        """Alias for :attr:`service_life_score`."""
        return self.service_life_score

    def score_at(self, horizon_id: str) -> HorizonScore:
        """The categories at ``horizon_id``; :data:`NOT_SCORED` when the
        hazard did not score that horizon (an NA result, or a run that did not
        ask for it)."""
        return self.horizon_scores.get(horizon_id, NOT_SCORED)


class HazardAssessor(ABC):
    """Abstract base class every hazard plugin must implement.

    Subclasses set :attr:`hazard_id` and :attr:`required_sources` as class
    attributes and implement :meth:`assess`. The :attr:`config` reference is
    provided in the constructor so subclasses have immediate access to
    thresholds, hazard indicator definitions, source metadata, and the
    ensemble-handling configuration.
    """

    hazard_id: ClassVar[str] = ""
    required_sources: ClassVar[list[str]] = []
    #: True for a climate hazard that also reads a parcel-scale overlay at the
    #: building (wildfire: the fire hazard zones). When the building's LOCA2
    #: cell is off-grid, the pipeline gives such a hazard the real coordinate
    #: with ``Facility.climate_sampling_point`` set to the substitute cell,
    #: instead of moving the whole facility (``off_grid_facilities.md``).
    reads_point_overlays: ClassVar[bool] = False

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    @abstractmethod
    def assess(
        self,
        facility: Facility,
        horizons: list[HorizonDefinition],
        detail: FacilityDetail | None = None,
    ) -> HazardResult:
        """Produce a :class:`HazardResult` for one facility across horizons.

        Parameters
        ----------
        facility
            The facility being scored. Must already be geocoded (i.e.
            :attr:`Facility.has_coordinates` is ``True``) if the hazard uses
            climate or point-in-polygon indicators.
        horizons
            Ordered list of horizons to evaluate. The first is treated as
            the baseline; the last is treated as the service-life horizon
            unless the subclass overrides this convention.
        detail
            Optional Tier 2 building-detail record. v0.1 always passes
            ``None``; v0.2 will pass a populated :class:`FacilityDetail`
            when one is available so hazards can refine columns 5-7
            (Sensitivity, Adaptive Capacity, Potential Impact). See
            ``docs/architecture/tier_2_schema.md`` for the schema and
            ``docs/scope.md`` for the Class 1 / Class 2 boundary.
        """

    def memo_key(self, facility: Facility, detail: FacilityDetail | None = None) -> Hashable | None:
        """A key identifying facilities whose :meth:`assess` output is identical,
        **at this hazard's sampling resolution** — or ``None`` to disable
        memoization (the default).

        The pipeline computes :meth:`assess` once per distinct non-``None`` key
        and reuses the result (re-labelled with each facility's ``bldg_id``) for
        the rest — a large speed-up for portfolios clustered into few cells.

        The contract is a **correctness** one: a hazard must never return a key
        coarser than it samples, or the memo would hand one building another's
        answer. A Pattern-A hazard that samples the LOCA2 single-nearest-cell
        returns that cell (see :func:`loca2_cell_memo_key`). A per-point hazard
        varies *within* a cell, so it must key on the point itself, never the
        cell (see :func:`point_memo_key`) — worthwhile because the static
        overlays reach the network or a large geoparquet per lookup. Returning
        ``None`` is the safe default for a hazard whose output depends on
        anything not captured by a key. If a hazard begins consuming ``detail``
        to refine its score (the ``TODO(v0.2)`` refinements), its resolution
        drops to the building, so ``memo_key`` must deepen to include the detail
        fields it reads — or return ``None`` for detailed facilities.

        Note: only the hazard *score* (this method's subject) is memoized; the
        per-facility Tier 2 LEED columns 5-7 are derived from ``detail`` after
        :meth:`assess` and always run per facility.
        """
        return None

    def rebind_to_facility(self, result: HazardResult, facility: Facility) -> HazardResult:
        """Adjust a memoized ``result`` for the facility now receiving it.

        Default: identity, which is right whenever every field the hazard emits
        is a property of the memo key. Override when a result carries something
        that describes the FACILITY rather than the shared key.

        water_supply is the case that forced this. Its key is the utility --
        correct, since a source mix is a utility property and the memo is what
        keeps a 26k-facility run affordable -- but the result also carried
        ``sabl_verified`` and ``sabl_matched_by``, which describe how *that*
        facility matched a service-area polygon. A facility 8 km outside a
        boundary inherited a sibling's ``contains`` label; 8% of scored rows
        disagreed with a fresh lookup (#293).

        The pipeline calls this on every memo hit, so an override must be cheap
        relative to the work the memo avoids -- a point-in-polygon against a
        cached spatial index, not a re-assessment.
        """
        return result

    # ------------------------------------------------------------------
    # Convenience helpers available to subclasses (not abstract)
    # ------------------------------------------------------------------
    def classify(self, indicator_name: str, value: float | str | bool | None) -> ScoreLevel:
        """Classify ``value`` into low/medium/high/NA for this hazard's indicator."""
        threshold = self.config.thresholds.get(self.hazard_id, indicator_name)
        if threshold is None:
            return "NA"
        return threshold.classify(value)

    @staticmethod
    def worst(scores: list[ScoreLevel]) -> ScoreLevel:
        """Return the worst score in a list.

        Ordering is ``high > medium > low > NA``. An all-NA input collapses
        to ``NA``. Pre-filtering NA values is the caller's choice.
        """
        order = {"NA": 0, "low": 1, "medium": 2, "high": 3}
        if not scores:
            return "NA"
        worst_level: ScoreLevel = "NA"
        worst_rank = -1
        for s in scores:
            rank = order[s]
            if rank > worst_rank:
                worst_rank = rank
                worst_level = s
        return worst_level


def loca2_cell_memo_key(facility: Facility) -> tuple[int, int] | None:
    """The LOCA2 1/32° cell a facility falls in, or ``None`` when it has no
    coordinates. Pattern-A hazards return this from :meth:`HazardAssessor.memo_key`
    because their single-nearest-cell methodology makes every building in a cell
    score identically. Imported lazily to avoid a hazards→data_sources import
    cycle at module load."""
    if facility.latitude is None or facility.longitude is None:
        return None
    from cal_resilience.data_sources.cal_adapt import snap_to_loca2_cell

    return snap_to_loca2_cell(float(facility.latitude), float(facility.longitude))


#: Decimal places the point memo key rounds to. 5 dp is ~1.1 m — finer than any
#: overlay layer's own resolution, and it matches the key ``cgs_landslide``
#: already uses for its own on-disk identify cache, so the two never disagree
#: about which facilities are "the same point".
POINT_MEMO_PRECISION_DP = 5


def point_memo_key(facility: Facility) -> tuple[float, float] | None:
    """The facility's coordinate, rounded, or ``None`` when it has no coordinates.

    Deterministic *point-sampled* hazards (Pattern B/C overlays: earthquake
    shaking, flood zone, landslide susceptibility, tsunami inundation) return
    this from :meth:`HazardAssessor.memo_key`. Unlike the Pattern-A hazards they
    must **not** key on the LOCA2 cell — their answers vary within a cell — but
    two facilities at the *same* coordinate sample the same static raster or
    polygon and so score identically by construction.

    This is not an approximation: SPI geocodes many buildings to a shared street
    address, so a real portfolio collapses substantially (statewide SPI: 26,207
    facilities → 5,770 distinct points, 4.5x). Each collapsed duplicate saves a
    live USGS/CGS HTTPS call or a point-in-polygon probe against a multi-hundred-MB
    geoparquet.

    A hazard that also reads Tier 2 ``detail`` must extend this key with the
    detail fields it consumes (see ``earthquake.py``) — the memo contract in
    :meth:`HazardAssessor.memo_key` requires it.
    """
    if facility.latitude is None or facility.longitude is None:
        return None
    return (
        round(float(facility.latitude), POINT_MEMO_PRECISION_DP),
        round(float(facility.longitude), POINT_MEMO_PRECISION_DP),
    )
