"""End-to-end orchestrator.

A :class:`Pipeline` takes a validated :class:`AppConfig` plus a geocoded
:class:`Portfolio` and runs every registered hazard against every
facility for a chosen scenario and set of horizons. The result is a
:class:`PortfolioAssessment` that knows how to serialise itself as a LEED
v5 workbook, a per-facility CSV summary, or a GeoJSON for mapping.
"""

from __future__ import annotations

import functools
import json
import logging
from collections import Counter
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from cal_resilience.config import AppConfig, HorizonDefinition
from cal_resilience.data_sources import load_builtin_data_sources
from cal_resilience.hazards import load_builtin_hazards
from cal_resilience.hazards import registry as hazard_registry
from cal_resilience.hazards._tier2 import (
    derive_adaptive_capacity_scored,
    derive_potential_impact_scored,
    derive_sensitivity_scored,
)
from cal_resilience.hazards.base import HazardAssessor, HazardResult
from cal_resilience.portfolio.coordinate_bounds import OUTSIDE_CALIFORNIA_REASON, in_california
from cal_resilience.portfolio.schema import Facility, Portfolio
from cal_resilience.portfolio.tier2_enrichment import enrich_from_spi as _enrich_detail_from_spi
from cal_resilience.scoring.excel_writer import (
    DEFAULT_MAX_FACILITY_SHEETS,
    build_leed_workbook,
)
from cal_resilience.scoring.leed_v5 import (
    METRIC_COLUMN_KEYS,
    MID_CENTURY_COLUMN_KEYS,
    assess_to_leed_row,
    ensemble_gcms_summary,
    extract_water_supply,
)
from cal_resilience.scoring.metric import INDICATOR_METRIC_KEYS, indicator_metrics
from cal_resilience.tier2 import Tier2ConfigError, Tier2Registry, Tier2Storage

log = logging.getLogger(__name__)


def _build_assessors(
    hazard_ids: list[str], config: AppConfig
) -> tuple[dict[str, HazardAssessor], dict[str, str]]:
    """Construct one assessor per hazard id.

    Returns ``(assessors, unavailable)``, where ``unavailable`` maps a hazard id
    that could not be built to the reason. Two distinct conditions used to be
    collapsed into a bare ``suppress(KeyError)`` and reported identically as
    "not registered":

    * the id is genuinely unregistered — only reachable via an explicit
      ``--hazard`` typo; and
    * the assessor's ``__init__`` raised, most often ``get_source(...)``
      failing because the data-source registry is empty.

    The second is not a typo and reporting it as one hides a real fault, so the
    reason now names what actually happened.
    """
    registered = set(hazard_registry.all())
    assessors: dict[str, HazardAssessor] = {}
    unavailable: dict[str, str] = {}
    for hazard_id in hazard_ids:
        if hazard_id not in registered:
            unavailable[hazard_id] = "not registered"
            continue
        try:
            assessors[hazard_id] = hazard_registry.get(hazard_id, config)
        except Exception as exc:  # a broken assessor must not sink the whole run
            unavailable[hazard_id] = f"assessor unavailable: {exc!r}"
            log.warning("hazard %s could not be constructed: %r", hazard_id, exc)
    return assessors, unavailable


@dataclass
class _FacilityOutcome:
    """What assessing one facility produced: its assessment (``None`` when the
    facility was skipped) plus any skip/failure entries to accumulate."""

    assessment: FacilityAssessment | None
    skipped: list[tuple[str, str]] = field(default_factory=list)
    failures: list[tuple[str, str, str]] = field(default_factory=list)
    # (bldg_id, reason) when the facility's LOCA2 cell carries no data (#199).
    off_grid: list[tuple[str, str]] = field(default_factory=list)


#: Default off-grid census, written by scripts/prefetch_cal_adapt.py (#199).
DEFAULT_SUBSTITUTES_PATH = Path("data/interim/off_grid_substitutes.yaml")


def load_substitute_cells(path: str | Path | None) -> dict[str, tuple[float, float, str]]:
    """Load ``{bldg_id: (lat, lon)}`` from an off-grid census file.

    The census is written by the prefetch so the assessment samples the SAME
    substitute cell the prefetch warmed. Without it the assessment re-searches
    live and cache-misses every spec for a cell nobody prefetched -- thousands
    of live fetches inside the assessment, which is the silent-slowness failure
    this project has hit repeatedly (#158, #178, #181).

    Entries with ``substitute: null`` are the unresolved half of the census and
    are deliberately skipped: they stay off-grid, exactly as if unlisted.

    A missing file is not an error. An assessment can legitimately run without a
    prefetch, and then the live search is the fallback.
    """
    if path is None:
        return {}
    path = Path(path)
    if not path.exists():
        return {}
    import yaml

    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    out: dict[str, tuple[float, float, str]] = {}
    for bldg_id, entry in (data.get("facilities") or {}).items():
        sub = (entry or {}).get("substitute")
        if not sub or "lat" not in sub or "lon" not in sub:
            continue
        # Provenance, in order of reliability:
        #   1. an explicit `source:` (written by the prefetch since #213)
        #   2. the `reason:` string, which pre-#213 files carry and which says
        #      plainly whether the capped search chose it
        #   3. "declared" -- a hand-written entry states neither
        #
        # #213 skipped straight to (3), so an older census loaded as "declared"
        # for every row even though it recorded "nearest land cell within the
        # search cap" in the very next field. That reintroduced the exact bug
        # #213 fixed, on any file written before it, and made the census look
        # like it needed regenerating when the information was already there.
        e = entry or {}
        source = str(e.get("source") or "").strip()
        if not source:
            reason = str(e.get("reason") or "").lower()
            source = "nearest_land_cell" if "nearest land cell" in reason else "declared"
        out[str(bldg_id)] = (float(sub["lat"]), float(sub["lon"]), source)
    if out:
        log.info("loaded %d off-grid substitute cell(s) from %s", len(out), path)
    return out


#: climate_sampling value for a facility whose cell has no data and for which
#: no land cell was found within the cap. The hazard could not be assessed.
OFF_GRID_NO_DATA = "off_grid_no_data"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km. Small distances here (<= one grid ring),
    so the spherical approximation is far below the grid's own resolution."""
    import math

    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


@dataclass(frozen=True)
class _OffGrid:
    """Verdict for a facility whose own LOCA2 cell carries no data (#199)."""

    reason: str
    #: Coordinate to sample instead, or None when nothing defensible was found.
    substitute: tuple[float, float] | None
    #: How the substitute was chosen: "declared" (a human said so, needs no
    #: distance justification) or "nearest_land_cell" (the capped search picked
    #: it, defensible only inside the cap). Empty when there is no substitute.
    source: str


def _off_grid_reason(
    facility: Facility,
    horizon_specs: list[HorizonDefinition],
    substitute_cells: dict[str, tuple[float, float, str]] | None = None,
) -> _OffGrid | None:
    """Off-grid verdict for this facility, or None when its cell has data.

    Probes the baseline horizon, because that is what the prefetch caches, so
    after a prefetch this costs a local file read. Memoised per cell inside the
    source, so a portfolio that collapses 3,739 facilities onto 38 cells asks 38
    times, not 3,739.

    Returns None on any error. An unreadable cell is a different failure with
    its own reporting; converting it into "this building has no climate" would
    turn a transient fetch problem into a permanent verdict.
    """
    from cal_resilience.data_sources import get_source

    baseline = next(
        (h for h in horizon_specs if "baseline" in h.id.lower()),
        horizon_specs[0] if horizon_specs else None,
    )
    if baseline is None:
        return None
    lat, lon = float(facility.latitude), float(facility.longitude)
    try:
        source = get_source("cal_adapt")
        ok = source.has_grid_data(
            lat,
            lon,
            scenario=baseline.scenario,
            start_year=baseline.start_year,
            end_year=baseline.end_year,
        )
    except Exception as exc:
        # silent-ok: probe failure is not an off-grid verdict.
        log.debug("off-grid probe unavailable for %s: %r", facility.bldg_id, exc)
        return None
    if ok:
        return None

    from cal_resilience.data_sources.cal_adapt import (
        DEFAULT_LAND_SEARCH_RINGS,
        snap_to_loca2_cell,
    )

    cell = snap_to_loca2_cell(lat, lon)

    # A user-declared substitute wins over the automatic search. It is the
    # escape hatch for a case the cap gets wrong, and being explicit it needs no
    # distance justification -- someone decided this on purpose.
    known = (substitute_cells or {}).get(facility.bldg_id)
    if known is not None:
        sub_lat, sub_lon = float(known[0]), float(known[1])
        source = known[2] if len(known) > 2 else "declared"
        how = "declared substitute" if source == "declared" else "resolved substitute"
        return _OffGrid(
            reason=(
                f"off-grid: LOCA2 cell {cell} has no data at ({lat:.4f}, {lon:.4f}); "
                f"using the {how} ({sub_lat:.4f}, {sub_lon:.4f})"
            ),
            substitute=(sub_lat, sub_lon),
            source=source,
        )

    # Otherwise the nearest land cell, capped. Inside one ring the displacement
    # is smaller than the grid spacing, so it is a resolution artefact rather
    # than a substitution.
    #
    # Reaching here means the prefetch census did not cover this facility, so
    # the search AND every spec for whatever cell it picks are live fetches.
    # Warn: it is the difference between a 26-minute assessment and a
    # 90-minute one, measured, and it is otherwise invisible -- the cache-miss
    # log is at debug level, so a run at INFO shows nothing at all.
    log.warning(
        "%s is off-grid and not in the substitute census, so the nearest land "
        "cell is being searched LIVE and its data fetched live. Run the "
        "prefetch first (it writes data/interim/off_grid_substitutes.yaml) to "
        "avoid this (#199).",
        facility.bldg_id,
    )
    try:
        near = source.nearest_land_cell(
            lat,
            lon,
            scenario=baseline.scenario,
            start_year=baseline.start_year,
            end_year=baseline.end_year,
        )
    except Exception as exc:
        log.debug("land-cell search failed for %s: %r", facility.bldg_id, exc)
        near = None

    if near is not None:
        return _OffGrid(
            reason=(
                f"off-grid: LOCA2 cell {cell} has no data at ({lat:.4f}, {lon:.4f}); "
                f"scored from the nearest land cell {near[2]:.2f} km away"
            ),
            substitute=(near[0], near[1]),
            source="nearest_land_cell",
        )

    return _OffGrid(
        reason=(
            f"off-grid: LOCA2 cell {cell} has no data at ({lat:.4f}, {lon:.4f}) "
            f"and no land cell within {DEFAULT_LAND_SEARCH_RINGS} cell(s). If the "
            f"coordinate is simply wrong, add an override to "
            f"data/raw/manual_coordinates.yaml; if the building is genuinely "
            f"there, declare a substitute cell"
        ),
        substitute=None,
        source="",
    )


def _assess_one_facility(
    facility: Facility,
    *,
    assessors: dict[str, HazardAssessor],
    hazard_ids: list[str],
    horizon_specs: list[HorizonDefinition],
    detail_registry: Tier2Registry | None,
    enrich_from_spi: bool,
    assess_memo: dict[tuple[str, Hashable], HazardResult],
    unavailable: dict[str, str] | None = None,
    substitute_cells: dict[str, tuple[float, float, str]] | None = None,
) -> _FacilityOutcome:
    """Assess every hazard for one facility.

    Module-level and free of :class:`Pipeline` state so the serial loop and the
    parallel workers run byte-identical logic — the only difference between the
    two paths is how facilities are distributed, never how one is scored.
    ``assess_memo`` is caller-owned: the serial path passes one dict for the
    whole run, a worker passes its own.
    """
    if not facility.has_coordinates:
        return _FacilityOutcome(None, skipped=[(facility.bldg_id, "missing coordinates")])
    # A point outside California is a data error (a dropped sign, a wrong-state
    # geocode), not a site the method can screen: skip it by name (#353).
    if not in_california(facility.latitude, facility.longitude):
        return _FacilityOutcome(None, skipped=[(facility.bldg_id, OUTSIDE_CALIFORNIA_REASON)])

    failures: list[tuple[str, str, str]] = []
    off_grid: list[tuple[str, str]] = []

    # Off-grid check, once per facility rather than once per hazard (#199).
    #
    # LOCA2 is masked to land. A coordinate over water snaps to a cell whose
    # every value is NaN, and the Pattern-A hazards then each improvised a
    # different answer from it: high_wind said NA, extreme_cold said "low" off a
    # frost count taken over an all-NaN array, and drought said HIGH. Four of
    # 420 facilities in one real portfolio were in this state -- an Oakland
    # estuary point, the SF Embarcadero, and points off Ventura and Catalina.
    #
    # required_sources is the discriminator: a hazard that does not read
    # cal_adapt is unaffected and still scores, because the static overlays
    # (earthquake, flooding, landslide, tsunami) are perfectly computable for a
    # coastal point and dropping them would lose real information.
    # The facility every hazard sees by default. Only the cal_adapt-reading
    # hazards are ever given a substituted one.
    climate_facility = facility
    # How each hazard's climate was sampled, per (facility, hazard) -- the grain
    # an analyst filters on (#210). Every hazard gets an entry, including the
    # ones that could not run: a missing row is invisible, an NA row is a fact.
    climate_sampling: dict[str, str] = {}
    # Kept as separate atomic fields rather than one composite string. The
    # composite carried an embedded comma, so `cut -d,` and `awk -F,` split it
    # mid-value -- which is exactly how an analyst reaches for a CSV.
    climate_sampling_km: dict[str, str] = {}
    climate_sampling_source: dict[str, str] = {}
    #: hazard_id -> why it produced no score. Surfaced per (facility, hazard).
    not_assessed: dict[str, str] = {}
    #: hazard_id -> stable code for the same (see na_codes below).
    not_assessed_code: dict[str, str] = {}
    unassessable_grid_hazards: list[str] = []
    grid_hazards = [
        h
        for h in hazard_ids
        if "cal_adapt" in getattr(assessors.get(h), "required_sources", []) or []
    ]
    if grid_hazards:
        verdict = _off_grid_reason(facility, horizon_specs, substitute_cells)
        if verdict is not None:
            off_grid.append((facility.bldg_id, verdict.reason))
            if verdict.substitute is None:
                # Nothing defensible within the cap -- Catalina is ~30 km from
                # the mainland, and scoring it off Los Angeles would be a
                # substitution rather than a resolution artefact. Skip the
                # grid hazards; the static overlays still score below.
                for hazard_id in grid_hazards:
                    failures.append((facility.bldg_id, hazard_id, verdict.reason))
                    climate_sampling[hazard_id] = OFF_GRID_NO_DATA
                unassessable_grid_hazards = list(grid_hazards)
                hazard_ids = [h for h in hazard_ids if h not in set(grid_hazards)]
            else:
                # Sample the substitute cell for the CLIMATE hazards ONLY.
                #
                # This used to reassign `facility`, which moved the coordinate
                # for every hazard, including the static overlays. That is
                # wrong in a way the climate substitution is not: a ~3 km
                # displacement is INSIDE LOCA2's resolution -- the entire
                # justification for the cap -- but it is nowhere near inside
                # the resolution of a FEMA flood zone, a CGS landslide polygon
                # or an Alquist-Priolo fault zone, which are parcel-scale.
                # Observed: SITE-02 returned ms58_value=5 susceptibility=moderate
                # for a landslide polygon at a point the building is not at.
                climate_facility = facility.model_copy(
                    update={
                        "latitude": verdict.substitute[0],
                        "longitude": verdict.substitute[1],
                        "geocoding_source": (
                            f"{facility.geocoding_source or 'unknown'} "
                            f"(climate sampled from a substitute LOCA2 cell)"
                        ),
                    }
                )
                km = _haversine_km(
                    float(facility.latitude),
                    float(facility.longitude),
                    verdict.substitute[0],
                    verdict.substitute[1],
                )
                label = verdict.source or "nearest_land_cell"
                for hazard_id in grid_hazards:
                    climate_sampling[hazard_id] = "substitute_cell"
                    climate_sampling_km[hazard_id] = f"{km:.2f}"
                    climate_sampling_source[hazard_id] = label

    detail = detail_registry.get(facility.bldg_id) if detail_registry else None
    if enrich_from_spi:
        detail = _enrich_detail_from_spi(facility, base=detail)
    hazard_results: list[HazardResult] = []
    grid_set = set(grid_hazards)
    for hazard_id in hazard_ids:
        # n/a is an affirmative statement, not a gap: a static overlay does not
        # read cal_adapt, so an off-grid cell cannot have affected it. Saying so
        # stops an analyst re-reviewing sound flood and seismic results.
        climate_sampling.setdefault(hazard_id, "own_cell" if hazard_id in grid_set else "n/a")
    for hazard_id in hazard_ids:
        assessor = assessors.get(hazard_id)
        if assessor is None:
            reason = (unavailable or {}).get(hazard_id, "not registered")
            failures.append((facility.bldg_id, hazard_id, reason))
            continue
        # The substituted coordinate reaches the climate hazards and nothing
        # else. memo_key must be computed from the SAME facility that assess()
        # receives, or a substituted facility would collide with a real one in
        # the memo.
        target = climate_facility if hazard_id in grid_set else facility
        if target is not facility and getattr(assessor, "reads_point_overlays", False):
            # A climate hazard that also reads a parcel-scale overlay (wildfire's
            # fire hazard zones): the overlay keeps the real coordinate and
            # only the climate moves (off_grid_facilities.md).
            target = facility.model_copy(
                update={
                    "climate_sampling_point": (
                        float(climate_facility.latitude),  # type: ignore[arg-type]
                        float(climate_facility.longitude),  # type: ignore[arg-type]
                    )
                }
            )
        mkey = assessor.memo_key(target, detail)
        cache_id = (hazard_id, mkey) if mkey is not None else None
        if cache_id is not None and cache_id in assess_memo:
            # Identical sampling cell → identical assess() output; reuse
            # it, re-labelled for this facility (issue #83) and re-bound for
            # any field that describes the FACILITY rather than the memo key
            # (#293 — water_supply's SABL match provenance was being inherited
            # from whichever facility on that utility was assessed first).
            result = replace(assess_memo[cache_id], facility_bldg_id=facility.bldg_id)
            result = assessor.rebind_to_facility(result, target)
        else:
            try:
                result = assessor.assess(target, horizon_specs, detail)
            except NotImplementedError:
                failures.append((facility.bldg_id, hazard_id, "stub"))
                continue
            except Exception as exc:  # pipeline-level safety net
                log.warning(
                    "hazard %s failed for facility %s: %s",
                    hazard_id,
                    facility.bldg_id,
                    exc,
                )
                failures.append((facility.bldg_id, hazard_id, repr(exc)))
                continue
            if cache_id is not None:
                assess_memo[cache_id] = result
        # Generic Tier 2 columns (col 5 Sensitivity from §2, col 6
        # Adaptive Capacity from §6/7/8, col 7 Potential Impact from the
        # hybrid formula + §9/§2) are hazard-agnostic beyond hazard_id,
        # so they're derived uniformly here rather than repeated in 11
        # assess() methods. A hazard that sets a value itself (future
        # hazard-specific refinement) wins — we only fill a gap. Order
        # matters: col 7 consumes the col 5/6 values derived just above.
        if result.sensitivity is None:
            scored = derive_sensitivity_scored(detail, hazard_id)
            if scored is not None:
                result = replace(result, sensitivity=scored.level, sensitivity_provenance=scored)
        if result.adaptive_capacity is None:
            scored_ac = derive_adaptive_capacity_scored(detail, hazard_id)
            if scored_ac is not None:
                result = replace(
                    result,
                    adaptive_capacity=scored_ac.level,
                    adaptive_capacity_provenance=scored_ac,
                )
        if result.potential_impact is None:
            scored_pi = derive_potential_impact_scored(
                detail,
                hazard_id,
                result.service_life_score,
                result.sensitivity,
                result.adaptive_capacity,
            )
            if scored_pi is not None:
                result = replace(
                    result,
                    potential_impact=scored_pi.level,
                    potential_impact_provenance=scored_pi,
                )
        hazard_results.append(result)

    # Tier 2 columns 5-7 are populated from a FacilityDetail record when
    # available (Sensitivity, Adaptive Capacity, Potential Impact above);
    # otherwise the LEED writer falls back to PLACEHOLDER_VALUE. When no
    # details_dir / CAL_RESILIENCE_DETAILS_DIR is configured, detail is
    # None for every facility — the ordinary Class-1 path.
    # Thresholds travel with every assessor's config; the LEED row needs them to
    # report the metric and bands behind each category (scoring/metric.py).
    thresholds = next(
        (
            t
            for a in assessors.values()
            if (t := getattr(getattr(a, "config", None), "thresholds", None)) is not None
        ),
        None,
    )
    leed_row = assess_to_leed_row(facility, hazard_results, thresholds=thresholds)
    # EVERY hazard that could not be assessed gets a row, marked NA -- not just
    # the off-grid ones #210 covered.
    #
    # A failed hazard produced no row at all, so the facility was silently
    # ABSENT for it rather than visibly unassessed. Measured on a real run: a
    # FEMA outage reset 142 connections and the workbook came out missing 142
    # flooding assessments -- eight of which had scored HIGH the run before.
    # Nothing in the output said so. An absence is invisible; an NA is a fact.
    #
    # The reason travels too: "not assessed" and "not assessed because a
    # third-party service was down" are different facts to a reader deciding
    # whether the run is worth repeating.
    na_reasons: dict[str, str] = {hid: reason for _b, hid, reason in failures}
    # A stable code beside the prose, so a summary row can be filtered/styled by
    # cause. Water supply carries its own taxonomy (water_supply.na_reasons);
    # the other paths get a coarse code.
    na_codes: dict[str, str] = {
        hid: ("not_implemented" if reason == "stub" else "failed") for _b, hid, reason in failures
    }
    for hazard_id in unassessable_grid_hazards:
        na_reasons.setdefault(hazard_id, "off-grid: no LOCA2 data for this cell")
        na_codes.setdefault(hazard_id, "off_grid")
    # A DEGRADED result is not a failure, and that distinction cost us the
    # reason. The hazard ran, returned a valid HazardResult, and wrote why it
    # could not score into `notes` -- water_supply does exactly this for a PWSID
    # with no curated source mix. But `failures` only holds hazards that RAISED,
    # so a degraded hazard reached the summary as a bare NA while its own detail
    # CSV carried the full explanation.
    #
    # Run 014 measured the cost: 63 facilities dropped to NA for water_supply
    # with an empty summary reason, while statewide_water_supply.csv named the
    # exact unmapped PWSID for every one. Diagnosing it took a two-run forensic
    # comparison to recover a fact the framework already knew (#276).
    #
    # Keyed on the band actually being NA rather than on notes alone: a hazard
    # may carry notes and still have scored, and a reason attached to a scored
    # row would read as a defect that is not there.
    for hazard_result in hazard_results:
        if not hazard_result.notes:
            continue
        band = str(leed_row.get(hazard_result.hazard_id, {}).get("current", "")).upper()
        if band == "NA":
            na_reasons.setdefault(hazard_result.hazard_id, hazard_result.notes)
            na_codes.setdefault(
                hazard_result.hazard_id,
                str((hazard_result.metadata or {}).get("na_reason") or "degraded"),
            )
    for hazard_id in na_reasons:
        leed_row.setdefault(
            hazard_id,
            {
                "current": "NA",
                "service_life": "NA",
                "exposure": "NA",
                "sensitivity": "NA",
                "adaptive_capacity": "NA",
                "risk": "NA",
                "potential_impact": "NA",
                "mid_century": "NA",
            },
        )
        not_assessed[hazard_id] = na_reasons[hazard_id]
        not_assessed_code[hazard_id] = na_codes.get(hazard_id, "")
    return _FacilityOutcome(
        FacilityAssessment(
            facility=facility,
            hazard_results=hazard_results,
            leed_row=leed_row,
            climate_sampling=climate_sampling,
            climate_sampling_km=climate_sampling_km,
            climate_sampling_source=climate_sampling_source,
            not_assessed=not_assessed,
            not_assessed_code=not_assessed_code,
            indicator_metrics=(
                [m for r in hazard_results for m in indicator_metrics(r, thresholds)]
                if thresholds is not None
                else []
            ),
        ),
        failures=failures,
        off_grid=off_grid,
    )


# Per-worker state for the parallel path, populated once by _worker_init. Holds
# the assessors (expensive to build — water_supply parses ~22k lines of YAML) and
# the Tier 2 registry, so a worker pays that cost once rather than per chunk.
_WORKER_STATE: dict[str, object] = {}


def _worker_init(
    config: AppConfig,
    hazard_ids: list[str],
    details_dir: str | Path | None,
    substitute_cells: dict[str, tuple[float, float, str]] | None = None,
) -> None:
    """Build one worker's assessors and Tier 2 registry.

    Runs once per worker process. Registries are import-time side effects that a
    spawned process does not inherit, so they are re-populated here. The Tier 2
    registry is rebuilt from ``details_dir`` rather than pickled across the
    process boundary.
    """
    load_builtin_data_sources()
    load_builtin_hazards()
    assessors, unavailable = _build_assessors(hazard_ids, config)
    _WORKER_STATE["assessors"] = assessors
    _WORKER_STATE["unavailable"] = unavailable
    _WORKER_STATE["detail_registry"] = _load_tier2_registry(details_dir)
    # Passed in rather than re-read per worker: every worker must resolve the
    # same substitute, or two facilities in one cell disagree about which cell
    # they are (#199).
    _WORKER_STATE["substitute_cells"] = substitute_cells or {}


def coordinate_chunks(
    facilities: list[Facility], n_chunks: int
) -> list[list[tuple[int, Facility]]]:
    """Split ``facilities`` into contiguous coordinate-sorted chunks.

    Each element is an ``(original_index, facility)`` pair, so the caller can
    restore the portfolio's own order after the chunks come back from workers in
    whatever order they finish.

    Sorting by coordinate is what preserves memoization under parallelism:
    facilities sharing a memo key (identical points, and mostly identical LOCA2
    cells) are adjacent after the sort, so they land in the same chunk and hit
    the same worker's memo. Only key-groups straddling a chunk boundary are
    scored twice — at most ``n_chunks - 1`` of them.

    Facilities with no coordinates sort last; they are skipped without a lookup,
    so where they land does not matter.
    """
    indexed = list(enumerate(facilities))
    indexed.sort(
        key=lambda pair: (
            pair[1].latitude is None or pair[1].longitude is None,
            pair[1].latitude or 0.0,
            pair[1].longitude or 0.0,
        )
    )
    if not indexed:
        return []
    n_chunks = max(1, min(len(indexed), n_chunks))
    size = (len(indexed) + n_chunks - 1) // n_chunks
    return [indexed[i : i + size] for i in range(0, len(indexed), size)]


def _worker_chunk(
    payload: tuple[list[tuple[int, Facility]], list[str], list[HorizonDefinition], bool],
) -> list[tuple[int, _FacilityOutcome]]:
    """Assess one contiguous chunk of facilities inside a worker process.

    The chunk carries its own memo — see :func:`coordinate_chunks` for why that
    stays nearly as effective as the serial run's single shared memo. Each
    outcome travels back paired with its original portfolio index.
    """
    chunk, hazard_ids, horizon_specs, enrich = payload
    assessors = _WORKER_STATE["assessors"]
    unavailable = _WORKER_STATE["unavailable"]
    detail_registry = _WORKER_STATE["detail_registry"]
    substitute_cells = _WORKER_STATE.get("substitute_cells") or {}
    assess_memo: dict[tuple[str, Hashable], HazardResult] = {}
    return [
        (
            original_index,
            _assess_one_facility(
                facility,
                assessors=assessors,  # type: ignore[arg-type]
                hazard_ids=hazard_ids,
                horizon_specs=horizon_specs,
                detail_registry=detail_registry,  # type: ignore[arg-type]
                enrich_from_spi=enrich,
                assess_memo=assess_memo,
                unavailable=unavailable,  # type: ignore[arg-type]
                substitute_cells=substitute_cells,  # type: ignore[arg-type]
            ),
        )
        for original_index, facility in chunk
    ]


def _assess_facilities_parallel(
    facilities: list[Facility],
    *,
    config: AppConfig,
    hazard_ids: list[str],
    horizon_specs: list[HorizonDefinition],
    details_dir: str | Path | None,
    enrich_from_spi: bool,
    workers: int,
    substitute_cells: dict[str, tuple[float, float, str]] | None = None,
) -> tuple[list[FacilityAssessment], list[tuple[str, str]], list[tuple[str, str, str]]]:
    """Assess a portfolio across ``workers`` processes, preserving serial output.

    Two properties make the parallel result identical to the serial one rather
    than merely equivalent:

    * **Ordering.** Facilities are dispatched sorted by coordinate (for memo
      locality) but every outcome is re-sorted into the caller's original
      portfolio order before returning, so rows, skips, and failures appear
      exactly where a serial run would put them.
    * **Isolation.** Each chunk carries its own memo and each worker its own
      assessors and source caches. Nothing is shared, so there is no ordering
      dependence between chunks.

    Memory is the cost: every worker loads its own copy of the offline overlays
    (the FEMA NFHL and CGS tsunami geoparquets are several hundred MB together),
    so peak RSS scales with ``workers``. Size the pool against available RAM,
    not just core count.
    """
    from concurrent.futures import ProcessPoolExecutor

    # More chunks than workers keeps the pool fed when facilities differ in cost;
    # chunks stay contiguous so memo locality survives.
    chunks = coordinate_chunks(facilities, workers * 4)
    log.info(
        "assessing %d facilities across %d workers (%d chunks of <=%d)",
        len(facilities),
        workers,
        len(chunks),
        max((len(c) for c in chunks), default=0),
    )

    collected: list[tuple[int, _FacilityOutcome]] = []
    with ProcessPoolExecutor(
        max_workers=workers,
        initializer=_worker_init,
        initargs=(config, hazard_ids, details_dir, substitute_cells),
    ) as pool:
        payloads = [(chunk, hazard_ids, horizon_specs, enrich_from_spi) for chunk in chunks]
        for chunk_result in pool.map(_worker_chunk, payloads):
            collected.extend(chunk_result)

    collected.sort(key=lambda pair: pair[0])
    assessments: list[FacilityAssessment] = []
    skipped: list[tuple[str, str]] = []
    failures: list[tuple[str, str, str]] = []
    off_grid: list[tuple[str, str]] = []
    for _, outcome in collected:
        if outcome.assessment is not None:
            assessments.append(outcome.assessment)
        skipped.extend(outcome.skipped)
        failures.extend(outcome.failures)
        off_grid.extend(outcome.off_grid)
    return assessments, skipped, failures, off_grid


def _load_tier2_registry(details_dir: str | Path | None) -> Tier2Registry | None:
    """Return a Tier 2 detail registry, or ``None`` when none is configured.

    Uses ``details_dir`` when given, else the ``CAL_RESILIENCE_DETAILS_DIR``
    environment default. When neither is set the framework runs without Tier 2
    detail and LEED columns 5-7 stay the placeholder — this is the common
    Class-1 path, not an error.
    """
    try:
        storage = Tier2Storage(base_dir=details_dir)
    except Tier2ConfigError:
        return None
    return Tier2Registry(storage)


# --------------------------------------------------------------------------- #
# Result container
# --------------------------------------------------------------------------- #
@dataclass
class FacilityAssessment:
    facility: Facility
    hazard_results: list[HazardResult]
    leed_row: dict[str, dict[str, str]]
    #: hazard_id -> how that hazard's climate was sampled (#210). "own_cell",
    #: "substitute_cell (N km, ...)", OFF_GRID_NO_DATA, or "n/a" for a hazard
    #: that does not read cal_adapt at all.
    climate_sampling: dict[str, str] = field(default_factory=dict)
    #: hazard_id -> displacement in km, only where a substitute was used.
    climate_sampling_km: dict[str, str] = field(default_factory=dict)
    #: hazard_id -> "declared" | "nearest_land_cell", only where substituted.
    climate_sampling_source: dict[str, str] = field(default_factory=dict)
    #: hazard_id -> why it produced no score, for rows written as NA.
    not_assessed: dict[str, str] = field(default_factory=dict)
    not_assessed_code: dict[str, str] = field(default_factory=dict)
    #: Every indicator behind every hazard at the service-life horizon, one dict
    #: per (hazard, indicator): value, likely range, units, bands, the category it
    #: alone gives, current value, scored / governs (scoring/metric.py).
    indicator_metrics: list[dict[str, str]] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Two droughts on one map (#347)
# --------------------------------------------------------------------------- #
# "Drought at the facility" is the building's own climate cell (SPEI-12,
# projected). "Drought at the water source" is the utility's source watersheds
# or aquifer -- often far away -- and its time basis depends on the source:
# surface runoff is a projection, the groundwater SGMA band is CURRENT
# conditions (~72% of scored supply points). A map that titles both "end-of-
# century drought" misreads most of the supply layer, so each carries its own
# basis + horizon. They are never combined or ranked against each other: "high"
# does not mean the same thing in the two columns (cross-hazard consistency).
DROUGHT_AT_FACILITY_BASIS = (
    "Local climate at the building (SPEI-12 drought), end-of-century projection"
)
_SUPPLY_BASIS = {
    "surface": ("Runoff in the utility's source watersheds (Noah-MP), end-of-century projection"),
    "groundwater": (
        "Sustainability of the utility's groundwater basin (DWR SGMA priority), "
        "current conditions -- not a projection"
    ),
}
_SUPPLY_HORIZON = {"surface": "end_century_projection", "groundwater": "current_conditions"}


@functools.lru_cache(maxsize=1)
def _gage_names() -> dict[str, str]:
    """GageID -> readable name, from the committed Noah-MP gage reference."""
    path = Path("config/noah_mp_gage_reference.yaml")
    if not path.exists():
        return {}
    gages = (yaml.safe_load(path.read_text()) or {}).get("gages") or {}
    out: dict[str, str] = {}
    for gid, g in gages.items():
        g = g or {}
        river, name = g.get("river"), g.get("name")
        out[str(gid)] = f"{river} ({name})" if river and name else str(name or river or gid)
    return out


def _pct(share: str) -> str:
    try:
        return f"{round(float(share) * 100)}%"
    except (TypeError, ValueError):
        return ""


def _describe_water_sources(ws: dict) -> str:
    """Human-readable source list, e.g. 'Tuolumne River (La Grange / Hetch
    Hetchy) 97%; imported/purchased SF Bay Area local 3%'."""
    names = _gage_names()
    parts: list[str] = []
    for tok in str(ws.get("modelled_basins") or "").split(","):
        basin, _, share = tok.strip().rpartition(":")
        if basin:
            parts.append(f"{names.get(basin, basin)} {_pct(share)}".strip())
    for tok in str(ws.get("groundwater_basins") or "").split(","):
        head = tok.strip().split("(")[0]
        num, _, share = head.rpartition(":")
        if num:
            parts.append(f"groundwater basin {num} {_pct(share)}".strip())
    for tok in str(ws.get("imports") or "").split(","):
        label, _, share = tok.strip().rpartition(":")
        if label:
            parts.append(f"imported/purchased {label} {_pct(share)} (not modelled)".strip())
    return "; ".join(parts)


def drought_map_fields(leed_row: dict, ws: dict | None) -> dict[str, object]:
    """Flat, self-describing GeoJSON properties keeping the two droughts apart."""
    local = leed_row.get("drought") or {}
    supply = leed_row.get("water_supply_drought") or {}
    out: dict[str, object] = {
        "drought_at_facility": local.get("risk", "NA"),
        "drought_at_facility_basis": DROUGHT_AT_FACILITY_BASIS,
        "drought_at_water_source": supply.get("risk", "NA"),
        "drought_at_water_source_basis": "",
        "drought_at_water_source_horizon": "",
    }
    if ws is None:
        return out
    if ws.get("assessed") is False:
        out["drought_at_water_source_basis"] = ws.get("na_group_label") or "Not assessed"
    else:
        signal = ws.get("primary_signal")
        out["drought_at_water_source_basis"] = _SUPPLY_BASIS.get(signal, "")
        out["drought_at_water_source_horizon"] = _SUPPLY_HORIZON.get(signal, "")
    out["water_utility"] = ws.get("utility_name") or ""
    out["water_utility_pwsid"] = ws.get("pwsid") or ""
    out["water_sources"] = _describe_water_sources(ws)
    return out


def _normalise_reason(reason: str) -> str:
    """Collapse a failure reason to its SHAPE, for grouping.

    Reasons embed the specifics that make each one unique -- coordinates, ids,
    durations -- so grouping on the raw string groups nothing. A real run
    produced 29 identical EPQS timeouts and rendered them as 29 separate lines
    plus "and 17 more distinct reason(s)", which is precisely the noise the
    grouping exists to remove.

    Numbers become <n>, so
        "EPQS lookup failed for lat=33.89, lon=-118.22: timed out"
    and the same failure at another building collapse to one row with a count.
    """
    import re

    collapsed = re.sub(r"-?\d+\.?\d*", "<n>", reason)
    return collapsed[:120]


@dataclass
class PortfolioAssessment:
    """Outputs of a full-portfolio assessment run."""

    facilities: list[FacilityAssessment]
    scenario: str
    horizons: list[HorizonDefinition]
    skipped: list[tuple[str, str]] = field(default_factory=list)
    # hazards x facilities failure log: [(facility_bldg_id, hazard_id, reason)]
    failures: list[tuple[str, str, str]] = field(default_factory=list)
    # Run-level hazards dropped from a DEFAULT (material-set) run because their
    # required offline caches are not built: [(hazard_id, reason)]. Empty on an
    # explicit --hazard run, which never gates on offline readiness.
    skipped_hazards: list[tuple[str, str]] = field(default_factory=list)
    # Facilities whose LOCA2 cell carries no data, so every Pattern-A hazard was
    # skipped rather than scored from NaN: [(bldg_id, reason)] (#199). A point
    # over water is usually a geocoding error, but a genuinely coastal building
    # can also fall outside the 3 km land mask.
    off_grid: list[tuple[str, str]] = field(default_factory=list)

    # ------------------------------------------------------------------ #
    # Serialisation
    # ------------------------------------------------------------------ #
    def to_leed_workbook(
        self,
        path: str | Path,
        template_path: str | Path | None = None,
        max_facility_sheets: int | None = DEFAULT_MAX_FACILITY_SHEETS,
    ) -> Path:
        """Write the LEED v5 workbook to ``path``. Returns the path."""
        from cal_resilience.config import load_config

        cfg = load_config()
        payload = [(fa.facility, fa.hazard_results, fa.leed_row) for fa in self.facilities]
        wb = build_leed_workbook(
            payload,
            cfg.hazards,
            template_path=template_path,
            max_facility_sheets=max_facility_sheets,
            thresholds=cfg.thresholds,
        )
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        wb.save(out)
        log.info("wrote LEED workbook to %s (%d facilities)", out, len(self.facilities))
        return out

    def to_summary_csv(self, path: str | Path) -> Path:
        """Write a flat CSV with one row per (facility, hazard)."""
        import csv

        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "bldg_id",
                    "bldg_name",
                    "county",
                    "property_type",
                    "hazard_id",
                    "current",
                    "service_life",
                    "exposure",
                    "sensitivity",
                    "adaptive_capacity",
                    "risk",
                    "potential_impact",
                    "ensemble_range",
                    "overlay_range",
                    "ensemble_agreement",
                    "ensemble_gcms",
                    *METRIC_COLUMN_KEYS,
                    "climate_sampling",
                    "climate_sampling_km",
                    "climate_sampling_source",
                    "not_assessed_reason",
                    "not_assessed_code",
                    # Appended, not inserted, so positional readers of the
                    # earlier columns are unaffected.
                    *MID_CENTURY_COLUMN_KEYS,
                ]
            )
            for fa in self.facilities:
                for hazard_id, row in fa.leed_row.items():
                    writer.writerow(
                        [
                            fa.facility.bldg_id,
                            fa.facility.bldg_name,
                            fa.facility.county,
                            fa.facility.property_type or "",
                            hazard_id,
                            row["current"],
                            row["service_life"],
                            row["exposure"],
                            row["sensitivity"],
                            row["adaptive_capacity"],
                            row["risk"],
                            row["potential_impact"],
                            row.get("ensemble_range", "—"),
                            row.get("overlay_range", "—"),
                            row.get("ensemble_agreement", "na"),
                            row.get("ensemble_gcms", "—"),
                            *(row.get(k, "—") for k in METRIC_COLUMN_KEYS),
                            fa.climate_sampling.get(hazard_id, "own_cell"),
                            fa.climate_sampling_km.get(hazard_id, ""),
                            fa.climate_sampling_source.get(hazard_id, ""),
                            fa.not_assessed.get(hazard_id, ""),
                            fa.not_assessed_code.get(hazard_id, ""),
                            *(row.get(k, "—") for k in MID_CENTURY_COLUMN_KEYS),
                        ]
                    )
        return out

    def to_hazard_metrics_csv(self, path: str | Path) -> Path:
        """One row per (facility, hazard, indicator) at the service-life horizon.

        The full breakdown behind every category: each indicator's value,
        likely range (p17 to p83), units, the bands it is classified against,
        the category it alone gives, its current value, whether it is scored,
        and whether it set the hazard's category. Unscored companions and
        diagnostics are listed with ``scored = no``. A compact companion to the
        indicators CSV, which carries every horizon and the full provenance.
        """
        import csv

        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["bldg_id", "bldg_name", "county", *INDICATOR_METRIC_KEYS])
            for fa in self.facilities:
                for m in fa.indicator_metrics:
                    writer.writerow(
                        [
                            fa.facility.bldg_id,
                            fa.facility.bldg_name,
                            fa.facility.county,
                            *(m.get(k, "—") for k in INDICATOR_METRIC_KEYS),
                        ]
                    )
        return out

    def to_indicators_csv(self, path: str | Path) -> Path:
        """One row per (facility, hazard, indicator, horizon) — the RAW values.

        Every number behind a score already exists on IndicatorResult and none
        of it reached a file. An analyst could see that a facility scored
        "high" and "[low, low, medium]", but not that its drought fraction was
        0.479, its ground elevation 0.7 ft, or its design PGA 0.59 g -- and not
        which cell, distribution or basin produced them. Those lived only in the
        run log, which is 130 MB and awkward to interrogate.

        For a framework whose claim is methodological transparency, discarding
        the numbers at write time is the wrong default.

        The per-GCM ensemble is summarised (size / mean / std) rather than
        expanded: 26,207 facilities x 11 hazards x ~70 members is a different
        artefact, and belongs behind its own flag if it is wanted.
        """
        import csv
        import json

        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        cols = [
            "bldg_id",
            "bldg_name",
            "county",
            "hazard_id",
            "indicator_name",
            "horizon_id",
            "value",
            "units",
            "p17",
            "p50",
            "p83",
            "p5",
            "p95",
            "ensemble_size",
            "ensemble_mean",
            "ensemble_std",
            "climate_sampling",
            "source_metadata",
        ]
        with out.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for fa in self.facilities:
                for hr in fa.hazard_results:
                    for ir in hr.indicator_results:
                        w.writerow(
                            {
                                "bldg_id": fa.facility.bldg_id,
                                "bldg_name": fa.facility.bldg_name,
                                "county": fa.facility.county,
                                "hazard_id": hr.hazard_id,
                                "indicator_name": ir.indicator_name,
                                "horizon_id": ir.horizon_id,
                                "value": ir.value,
                                "units": ir.units or "",
                                "p17": ir.p17,
                                "p50": ir.p50,
                                "p83": ir.p83,
                                # 5/95 overlay -- the "very likely range" the
                                # ensemble convention carries alongside 17/50/83.
                                "p5": getattr(ir, "p5", None),
                                "p95": getattr(ir, "p95", None),
                                "ensemble_size": ir.ensemble_size,
                                "ensemble_mean": ir.ensemble_mean,
                                "ensemble_std": ir.ensemble_std,
                                "climate_sampling": fa.climate_sampling.get(hr.hazard_id, ""),
                                # JSON so the provenance survives intact rather
                                # than being flattened into an unparseable blob.
                                "source_metadata": json.dumps(
                                    ir.source_metadata, default=str, sort_keys=True
                                ),
                            }
                        )
        return out

    def to_geojson(self, path: str | Path) -> Path:
        """Write a GeoJSON FeatureCollection of facility points with their risk tags."""
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        features = []
        for fa in self.facilities:
            if fa.facility.latitude is None or fa.facility.longitude is None:
                continue
            risk_summary = {hid: row["risk"] for hid, row in fa.leed_row.items()}
            properties = {
                "bldg_id": fa.facility.bldg_id,
                "bldg_name": fa.facility.bldg_name,
                "county": fa.facility.county,
                "property_type": fa.facility.property_type,
                # Nested, kept for callers that already read it.
                "risk": risk_summary,
            }
            # ...and flat, because nothing downstream can style on the nested
            # form. GeoJSON permits nested properties, but Leaflet and Mapbox
            # filter expressions, QGIS categorized styling and every
            # vector-tile pipeline address properties by a single key. A map
            # of `risk.wildfire` is not expressible; `risk_wildfire` is.
            # Both are written rather than the nested one replaced: the
            # duplication costs a few bytes per feature in a file that is
            # already point-per-facility, and silently changing the shape of
            # a published export would break whatever reads it today.
            for hazard_id, value in risk_summary.items():
                properties[f"risk_{hazard_id}"] = value
            # The mid-century (2031-2060) category, flat beside risk_<hazard>
            # (2070-2099), so a map can switch horizon on one key.
            for hazard_id, row in fa.leed_row.items():
                properties[f"mid_century_{hazard_id}"] = row.get("mid_century", "NA")
            # How many climate models stand behind each score, flat for the same
            # reason. A reduced ensemble (high wind, wildfire compound fire
            # weather: ensemble_handling.md decision 3, #355) is disclosed on the
            # map itself, not only in the CSV -- a viewer styling on risk_* would
            # otherwise never see it. reduced_ensemble_* is null for a hazard
            # with no ensemble (a static map layer).
            for result in fa.hazard_results:
                text, reduced = ensemble_gcms_summary(result)
                properties[f"ensemble_gcms_{result.hazard_id}"] = text
                properties[f"reduced_ensemble_{result.hazard_id}"] = reduced
            # The GOVERNING metric behind each category -- the indicator that
            # set it -- and its bands, flat per hazard: a map shows "44.5
            # days/yr (high >= 30)", not just "high" (scoring/metric.py). Every
            # other indicator is in the hazard-metrics CSV (join on bldg_id),
            # kept off the map to hold the file near 150 MB.
            for hazard_id, row in fa.leed_row.items():
                for key in METRIC_COLUMN_KEYS:
                    properties[f"{key}_{hazard_id}"] = row.get(key, "—")
            # Water-supply source-attribution block: ties the facility to its
            # water source (PWSID / utility / basins) + the B2/B1 source-drought
            # scores, distinct from the local-drought risk key (proposal 0008 B2).
            water_supply = extract_water_supply(fa.hazard_results)
            if water_supply is not None:
                properties["water_supply"] = water_supply
                # Flat, for the same reason as risk_<hazard>: a map can only
                # style "why NA" by category if the category is a single key.
                if water_supply.get("na_reason"):
                    properties["water_supply_na_reason"] = water_supply["na_reason"]
                    properties["water_supply_na_reason_label"] = water_supply["na_reason_label"]
                    properties["water_supply_na_group"] = water_supply.get("na_group")
                    properties["water_supply_na_group_label"] = water_supply.get("na_group_label")
            # Drought at the building vs drought at its water source -- two
            # different questions, labelled so a map cannot conflate them.
            properties.update(drought_map_fields(fa.leed_row, water_supply))
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [fa.facility.longitude, fa.facility.latitude],
                    },
                    "properties": properties,
                }
            )
        payload = {"type": "FeatureCollection", "features": features}
        with out.open("w", encoding="utf-8") as fh:
            # Compact: ~26k features x ~90 flat keys. Indentation roughly doubled
            # the file for no reader's benefit (QGIS, Leaflet and Mapbox parse
            # either); pipe through `python -m json.tool` to read it by eye.
            json.dump(payload, fh, separators=(",", ":"))
        return out

    def run_summary(self) -> str:
        """A self-contained diagnostic block for the run log.

        Every question asked of a real run in review turned into a separate
        request for a CSV or a grep over a 130 MB log: how many rows were
        written, which hazards were skipped and why, what the failures
        actually were, how many facilities were off-grid. All of it is already
        in this object; none of it was in the log.

        So it goes here. Failures are GROUPED by (hazard, reason) rather than
        listed -- 420 identical lines is the shape that made the log
        unreadable in the first place, and the count is the informative part.
        """
        lines: list[str] = []
        n_fac = len(self.facilities)
        hazards = sorted({h for fa in self.facilities for h in fa.leed_row})
        rows = sum(len(fa.leed_row) for fa in self.facilities)

        lines.append("=" * 68)
        lines.append("RUN SUMMARY")
        lines.append("=" * 68)
        lines.append(f"  scenario ............. {self.scenario}")
        lines.append(f"  facilities assessed .. {n_fac}")
        lines.append(f"  hazards scored ....... {len(hazards)}  {hazards}")
        expected = n_fac * len(hazards)
        flag = "" if rows == expected else f"   <-- EXPECTED {expected}"
        lines.append(f"  rows written ......... {rows}{flag}")

        if self.skipped_hazards:
            lines.append("")
            lines.append(
                f"  HAZARDS NOT RUN ({len(self.skipped_hazards)}) -- run-level, not per facility:"
            )
            for hid, why in self.skipped_hazards:
                lines.append(f"    {hid}: {why}")

        if self.skipped:
            lines.append("")
            lines.append(f"  FACILITIES SKIPPED ({len(self.skipped)}):")
            for why, n in Counter(w for _b, w in self.skipped).most_common():
                lines.append(f"    {n:6d}  {why}")

        if self.failures:
            lines.append("")
            lines.append(f"  PER-FACILITY FAILURES ({len(self.failures)}), grouped:")
            grouped = Counter((h, _normalise_reason(w)) for _b, h, w in self.failures)
            for (hid, why), n in grouped.most_common(12):
                lines.append(f"    {n:6d}  {hid}: {why}")
            if len(grouped) > 12:
                lines.append(f"    ... and {len(grouped) - 12} more distinct reason(s)")

        og = self.off_grid_rows()
        lines.append("")
        if og:
            lines.append(f"  OFF-GRID ({len(og)} facility/facilities on a cell with no data):")
            for res, n in Counter(str(r["resolution"]) for r in og).most_common():
                lines.append(f"    {n:6d}  {res}")
            km = [float(r["displacement_km"]) for r in og if r["displacement_km"]]
            if km:
                lines.append(f"    displacement: min {min(km):.2f} km, max {max(km):.2f} km")
        else:
            lines.append("  OFF-GRID: none")

        sampling = Counter(v for fa in self.facilities for v in fa.climate_sampling.values())
        if sampling:
            lines.append("")
            lines.append("  CLIMATE SAMPLING (per facility x hazard):")
            for v, n in sampling.most_common():
                lines.append(f"    {n:6d}  {v}")
        lines.append("=" * 68)
        return "\n".join(lines)

    def off_grid_rows(self) -> list[dict[str, object]]:
        """One row per facility whose LOCA2 cell carries no data (#210).

        The crosswalk an analyst needs: which buildings were off-grid, what was
        done about it, how far the substitute moved, and which hazards it
        touched. `resolution` separates a human decision from an automatic one
        -- a declared substitute needs no distance justification, an automatic
        one is defensible only inside the cap.
        """
        by_id = {b: reason for b, reason in self.off_grid}
        rows: list[dict[str, object]] = []
        for fa in self.facilities:
            bldg_id = fa.facility.bldg_id
            if bldg_id not in by_id:
                continue
            affected = {
                h: v for h, v in fa.climate_sampling.items() if v not in ("own_cell", "n/a")
            }
            haz = next(iter(affected), None)
            if haz is not None and affected[haz] == "substitute_cell":
                resolution = fa.climate_sampling_source.get(haz, "nearest_land_cell")
                displacement = fa.climate_sampling_km.get(haz, "")
            else:
                resolution, displacement = "none", ""
            rows.append(
                {
                    "bldg_id": bldg_id,
                    "bldg_name": fa.facility.bldg_name,
                    "latitude": fa.facility.latitude,
                    "longitude": fa.facility.longitude,
                    "resolution": resolution,
                    "displacement_km": displacement,
                    "hazards_affected": ";".join(sorted(affected)),
                    "reason": by_id[bldg_id],
                }
            )
        return rows

    def to_off_grid_csv(self, path: str | Path) -> Path:
        """Write :meth:`off_grid_rows` as CSV. Always writes, even when empty --
        an empty file is a reported zero; a missing one is ambiguous."""
        import csv

        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        cols = [
            "bldg_id",
            "bldg_name",
            "latitude",
            "longitude",
            "resolution",
            "displacement_km",
            "hazards_affected",
            "reason",
        ]
        with out.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for row in self.off_grid_rows():
                w.writerow(row)
        return out

    def to_water_supply_csv(self, path: str | Path) -> Path:
        """Write the water-supply source-attribution table (proposal 0008 B2).

        One row per facility that has a ``water_supply_drought`` result — the
        facility -> source chain (PWSID / utility / modelled basins + shares),
        the B2 total-supply score + bracket, the B1 conditional companion, the
        unassessed import fraction (named Colorado / SWP), KGE band, the parallel
        groundwater band (SGMA/B118, never folded into B2), and the source-mix
        caveat. Facilities whose water supply could not be assessed appear with
        the reason so coverage gaps stay visible. Returns the path even when no
        facility has a water-supply result (an empty table with a header).
        """
        import csv

        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "bldg_id",
                    "bldg_name",
                    "pwsid",
                    "utility_name",
                    "sabl_verified",
                    "sabl_matched_by",
                    "modelled_fraction",
                    "unassessed_fraction",
                    "modelled_basins",
                    "imports",
                    "b2_current",
                    "b2_service_life",
                    "b2_bracket",
                    "b1_conditional_band",
                    "per_basin_deficit",
                    "kge_band",
                    "groundwater_fraction",
                    "groundwater_band",
                    "groundwater_basins",
                    "source_mix_caveat",
                    "not_assessed_reason",
                    "na_reason",
                    "na_reason_label",
                    "na_group",
                ]
            )
            for fa in self.facilities:
                w = extract_water_supply(fa.hazard_results)
                if w is None:
                    continue
                writer.writerow(
                    [
                        fa.facility.bldg_id,
                        fa.facility.bldg_name,
                        w.get("pwsid", ""),
                        w.get("utility_name", ""),
                        w.get("sabl_verified", ""),
                        w.get("sabl_matched_by", ""),
                        w.get("modelled_fraction", ""),
                        w.get("unassessed_fraction", ""),
                        w.get("modelled_basins", ""),
                        w.get("imports", ""),
                        w.get("b2_current", ""),
                        w.get("b2_service_life", ""),
                        w.get("b2_bracket", ""),
                        w.get("b1_band", ""),
                        w.get("per_basin_deficit", ""),
                        w.get("kge_band", ""),
                        w.get("groundwater_fraction", ""),
                        w.get("groundwater_band", ""),
                        w.get("groundwater_basins", ""),
                        w.get("source_mix_caveat", ""),
                        w.get("not_assessed_reason", ""),
                        w.get("na_reason") or "",
                        w.get("na_reason_label") or "",
                        w.get("na_group") or "",
                    ]
                )
        return out


# --------------------------------------------------------------------------- #
# Pipeline
# --------------------------------------------------------------------------- #
class Pipeline:
    """Orchestrates hazard assessment across a portfolio."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        load_builtin_data_sources()
        load_builtin_hazards()

    # ------------------------------------------------------------------ #
    # Assessment
    # ------------------------------------------------------------------ #
    def assess_portfolio(
        self,
        portfolio: Portfolio,
        *,
        scenario: str | None = None,
        horizons: list[str] | None = None,
        hazards: list[str] | None = None,
        details_dir: str | Path | None = None,
        enrich_from_spi: bool = False,
        workers: int | None = None,
        substitutes_path: str | Path | None = DEFAULT_SUBSTITUTES_PATH,
    ) -> PortfolioAssessment:
        """Run the hazard assessment across an entire portfolio.

        Parameters
        ----------
        portfolio
            Pre-geocoded portfolio. Facilities without coordinates are
            skipped and listed in :attr:`PortfolioAssessment.skipped`.
        scenario
            Override the scenario on non-historical horizons. Defaults to
            :attr:`ScenariosConfig.default_scenario`.
        horizons
            Horizon ids from ``config/scenarios.yaml``. Defaults to
            :attr:`ScenariosConfig.default_horizons`.
        hazards
            Hazard ids to assess. Defaults to every hazard where
            ``ca_material=True`` in ``config/hazards.yaml``.
        details_dir
            Directory of Tier 2 ``FacilityDetail`` YAML records. Defaults to
            the ``CAL_RESILIENCE_DETAILS_DIR`` environment variable. When
            neither is set the run has no Tier 2 detail and LEED columns 5-7
            stay the placeholder (the ordinary Class-1 path).
        enrich_from_spi
            When ``True``, fill Section-1 Tier 2 record fields (``year_built``,
            ``gross_floor_area_sf``) from each facility's Tier 1 record via
            :func:`cal_resilience.portfolio.tier2_enrichment.enrich_from_spi`.
            Explicit ``details_dir`` records win; this only fills gaps. It never
            writes sections 2-10, so LEED columns 5-7 are unaffected (issue #77).
            Default ``False`` — the ordinary output is unchanged.
        workers
            Assess facilities across this many worker processes. ``None`` or
            ``1`` (the default) keeps the serial path, so existing callers are
            unchanged. The parallel path returns byte-identical output — rows,
            skips, and failures are restored to portfolio order.

            Two consequences of worker isolation. First, **data sources
            patched or mocked in the calling process do not reach the
            workers**: each worker rebuilds the registry and its own assessors
            from scratch, so a caller that installs a stub into
            ``data_sources.registry._INSTANCES`` (or patches a source module)
            gets the *real* adapter under ``workers > 1``, silently — the run
            succeeds with plausible-looking numbers that are not the mocked
            ones. Keep such callers serial. Second, each
            worker loads its own copy of the offline overlay caches, so peak
            memory scales with the worker count.

        Returns
        -------
        PortfolioAssessment
        """
        scenario_id = scenario or self.config.scenarios.default_scenario
        horizon_specs = self._resolve_horizons(scenario_id, horizons)
        hazard_ids, skipped_hazards = self._resolve_hazards(hazards)
        detail_registry = _load_tier2_registry(details_dir)

        facility_assessments: list[FacilityAssessment] = []
        skipped: list[tuple[str, str]] = []
        failures: list[tuple[str, str, str]] = []
        off_grid: list[tuple[str, str]] = []
        # Off-grid substitutes the prefetch already resolved and warmed. Read
        # rather than recomputed so the assessment samples the same cell the
        # prefetch cached (#199).
        substitute_cells = load_substitute_cells(substitutes_path)
        # Per-run memo of assess() output, keyed by (hazard_id, hazard.memo_key).
        # A hazard returns a memo_key at its own sampling resolution (Pattern-A
        # hazards → their LOCA2 cell; per-point hazards → None = don't memo), so
        # a cluster of buildings in one cell is scored once, not once each
        # (issue #83). Only the assess() score is memoized; per-facility Tier 2
        # columns 5-7 are still derived below for every facility.
        assess_memo: dict[tuple[str, Hashable], HazardResult] = {}

        # Instantiate each assessor ONCE, before the facility loop. Building an
        # assessor can be expensive -- water_supply loads (and glob-merges) the
        # config/water_supply_sources*.yaml tiers, a ~22k-line parse -- so doing it
        # per (facility x hazard) re-parsed those configs tens of thousands of
        # times, which dominated a full-portfolio run. Assessors are
        # facility-agnostic (the facility is an assess() argument) and share their
        # source caches across facilities, so one instance per hazard is both
        # correct and the intent.
        # An id that cannot be assessed -- unregistered, or an assessor whose
        # __init__ raised -- is left out here and recorded as a per-facility
        # failure below (shape preserved), with the reason distinguishing the two.
        assessors, unavailable = _build_assessors(hazard_ids, self.config)

        if workers is not None and workers > 1:
            facility_assessments, skipped, failures, off_grid = _assess_facilities_parallel(
                list(portfolio),
                config=self.config,
                hazard_ids=hazard_ids,
                horizon_specs=horizon_specs,
                details_dir=details_dir,
                enrich_from_spi=enrich_from_spi,
                workers=workers,
                substitute_cells=substitute_cells,
            )
        else:
            for facility in portfolio:
                outcome = _assess_one_facility(
                    facility,
                    assessors=assessors,
                    hazard_ids=hazard_ids,
                    horizon_specs=horizon_specs,
                    detail_registry=detail_registry,
                    enrich_from_spi=enrich_from_spi,
                    assess_memo=assess_memo,
                    unavailable=unavailable,
                    substitute_cells=substitute_cells,
                )
                if outcome.assessment is not None:
                    facility_assessments.append(outcome.assessment)
                skipped.extend(outcome.skipped)
                failures.extend(outcome.failures)
                off_grid.extend(outcome.off_grid)

        if off_grid:
            # Loud, and once. These facilities produced no Pattern-A scores at
            # all, and the previous behaviour was to invent them (#199).
            log.warning(
                "%d facility/facilities sit on a LOCA2 cell with no data and "
                "have NO Pattern-A scores: %s. Check the coordinates -- a point "
                "over water is usually a geocoding error, though a genuinely "
                "coastal building can also fall outside the 3 km land mask.",
                len(off_grid),
                ", ".join(b for b, _ in off_grid[:10]) + (" ..." if len(off_grid) > 10 else ""),
            )

        return PortfolioAssessment(
            facilities=facility_assessments,
            scenario=scenario_id,
            horizons=horizon_specs,
            skipped=skipped,
            failures=failures,
            skipped_hazards=skipped_hazards,
            off_grid=off_grid,
        )

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _resolve_horizons(
        self, scenario_id: str, horizon_ids: list[str] | None
    ) -> list[HorizonDefinition]:
        ids: Iterable[str] = horizon_ids or self.config.scenarios.default_horizons
        specs: list[HorizonDefinition] = []
        for hid in ids:
            if hid not in self.config.scenarios.horizons:
                raise KeyError(f"unknown horizon {hid!r}")
            spec = self.config.scenarios.horizons[hid]
            if spec.scenario != "historical":
                spec = spec.model_copy(update={"scenario": scenario_id})
            specs.append(spec)
        return specs

    def _resolve_hazards(
        self, hazards: list[str] | None
    ) -> tuple[list[str], list[tuple[str, str]]]:
        """Resolve the hazards to run and any dropped for offline-unreadiness.

        An explicit ``hazards`` list is honoured verbatim (the caller asked for
        it → run it, live if needed). A DEFAULT run (``hazards is None``) takes
        the material set but drops any hazard whose required sources are not
        offline-ready, so an un-prefetched environment stays fast and offline
        instead of attempting slow live calls per facility. Returns
        ``(hazard_ids, skipped_hazards)``."""
        if hazards is not None:
            return hazards, []
        resolved: list[str] = []
        skipped: list[tuple[str, str]] = []
        for h in self.config.hazards.material_only().values():
            if h.id not in hazard_registry.all():
                continue
            # A stub is not implemented, so it cannot produce a score for ANY
            # facility. Reporting that once is clearer than 26,207 identical NA
            # rows saying "stub" -- the run-level fact is that the hazard does
            # not exist yet, not that it failed per building.
            #
            # It was previously invisible in a different way: a stub raised
            # per facility, the rows were dropped, and the hazard was simply
            # absent from the workbook with nothing to say why.
            if self._is_stub(h.id):
                skipped.append(
                    (
                        h.id,
                        "not implemented (stub) — the hazard has no assessor yet; "
                        "see cal_resilience/hazards/_stub.py",
                    )
                )
                continue
            unready = self._offline_unready_sources(h.id)
            if unready:
                skipped.append(
                    (
                        h.id,
                        f"offline cache not built for {', '.join(unready)} — "
                        f"run scripts/acquire_data.py <source> or the matching "
                        f"scripts/prefetch_*.py (kept out of the "
                        f"default run to avoid live calls; still reachable via --hazard)",
                    )
                )
                continue
            resolved.append(h.id)
        return resolved, skipped

    @staticmethod
    def _is_stub(hazard_id: str) -> bool:
        """Is this hazard's assessor a not-yet-implemented stub?

        Checked on the CLASS, so no instance is built and no facility is
        touched. StubHazard is the marker the placeholder hazards already
        inherit from.
        """
        from cal_resilience.hazards._stub import StubHazard

        try:
            cls = hazard_registry.get_class(hazard_id)
        except Exception as exc:
            # silent-ok: an unresolvable hazard is not a stub, and the
            # offline-readiness check immediately below reports it loudly.
            log.debug("stub check: %r did not resolve: %r", hazard_id, exc)
            return False
        return isinstance(cls, type) and issubclass(cls, StubHazard)

    def _offline_unready_sources(self, hazard_id: str) -> list[str]:
        """A hazard's ``required_sources`` that are not offline-ready (empty =
        all ready). A source that fails to resolve counts as unready."""
        from cal_resilience.data_sources import get_source

        try:
            cls = hazard_registry.get_class(hazard_id)
        except Exception as exc:
            # NOT silent-ok. [] means "no unready sources", i.e. offline-READY --
            # so an unresolvable hazard is reported as good to run offline. The
            # degradation is in the unsafe direction, which is the one shape that
            # must never be quiet.
            log.warning(
                "offline-readiness: hazard %r did not resolve (%r); reporting it "
                "as having no unready sources, which may overstate readiness",
                hazard_id,
                exc,
            )
            return []
        unready: list[str] = []
        for name in getattr(cls, "required_sources", []):
            try:
                if not get_source(name).is_offline_ready():
                    unready.append(name)
            except Exception as exc:
                # silent-ok: counted UNREADY, the conservative direction, and the
                # caller reports the hazard as skipped by name.
                log.debug("offline-readiness: source %r unresolvable: %r", name, exc)
                unready.append(name)
        return unready
