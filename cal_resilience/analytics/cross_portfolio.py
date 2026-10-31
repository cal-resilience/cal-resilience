"""Cross-portfolio comparison utilities (proposal 0006 capability 2).

Two portfolios of the same facilities often overlap geographically — for
example an SPI agency subset and a user-supplied list of the same sites,
which may carry different metadata for the same buildings. Because every
portfolio loads into the shared
:class:`~cal_resilience.portfolio.schema.Facility` model, surfacing that
overlap is a matter of geographic matching plus structural metadata
comparison — no new data model.

Three primitives:

* :func:`find_geographic_overlap` — pair facilities across two portfolios
  that sit within a distance threshold of each other (1:1, nearest-first).
* :func:`compare_metadata` — for one matched pair, diff the metadata
  fields the two source datasets both carry (year built, square footage,
  property type, county).
* :func:`coverage_gap_analysis` — report which facilities matched and
  which are present in one portfolio but absent from the other.

All three operate on the shared ``Facility`` schema, so they are portfolio
agnostic — "a" and "b" can be any two portfolios.

Scale note
----------
Matching is O(n_a * n_b) in the worst case, with a cheap latitude prune
that makes it near-linear when the threshold is small (the default
0.5 km ≈ 0.0045° of latitude). This is sized for the intended use —
a user-supplied list (~hundreds) against an agency-scoped SPI subset
(hundreds to low thousands). Comparing two statewide 26k-structure
portfolios would want a spatial index; that is out of scope for v0.2.
"""

from __future__ import annotations

from collections.abc import Iterable

from cal_resilience.portfolio.schema import Facility
from cal_resilience.utils.geo import haversine_km

# 1 degree of latitude ≈ 111.32 km everywhere. Used only as a cheap
# pre-filter: if two facilities differ by more than the threshold in
# latitude alone, they cannot be within the threshold great-circle
# distance, so we skip the haversine call.
_KM_PER_DEG_LAT = 111.32

FacilityPair = tuple[Facility, Facility]


def _coordinated(facilities: Iterable[Facility]) -> list[Facility]:
    """Return only the facilities that carry usable coordinates."""
    return [f for f in facilities if f.has_coordinates]


def find_geographic_overlap(
    portfolio_a: Iterable[Facility],
    portfolio_b: Iterable[Facility],
    distance_threshold_km: float = 0.5,
) -> list[FacilityPair]:
    """Pair facilities across two portfolios that are geographically co-located.

    Every returned pair ``(a, b)`` has ``a`` from ``portfolio_a`` and ``b``
    from ``portfolio_b`` within ``distance_threshold_km`` great-circle
    kilometres of each other. Matching is 1:1 and nearest-first: all
    candidate pairs within the threshold are ranked by distance and
    assigned greedily, so no facility appears in more than one pair and
    the closest co-locations win. The result order is by ascending
    distance (ties broken by input order, deterministically).

    Facilities without coordinates are silently skipped — they cannot be
    matched. Use :func:`coverage_gap_analysis` to account for them.

    Parameters
    ----------
    portfolio_a, portfolio_b
        Any iterables of :class:`Facility` (a ``Portfolio`` is iterable).
    distance_threshold_km
        Maximum great-circle distance for a pair to count as the same
        physical facility. The default 0.5 km reflects that a courthouse
        centroid recorded independently by two agencies rarely diverges
        by more than a few hundred metres.

    Returns
    -------
    list[tuple[Facility, Facility]]
        Matched pairs, closest first.
    """
    if distance_threshold_km <= 0:
        raise ValueError(f"distance_threshold_km must be positive, got {distance_threshold_km!r}")

    a_coord = _coordinated(portfolio_a)
    b_coord = _coordinated(portfolio_b)
    lat_prune_deg = distance_threshold_km / _KM_PER_DEG_LAT

    # Build every candidate pair inside the threshold, tagged with the
    # original indices so the greedy assignment below stays deterministic.
    candidates: list[tuple[float, int, int]] = []
    for ia, fa in enumerate(a_coord):
        for ib, fb in enumerate(b_coord):
            if abs(fa.latitude - fb.latitude) > lat_prune_deg:  # cheap reject
                continue
            dist = haversine_km(fa.latitude, fa.longitude, fb.latitude, fb.longitude)
            if dist <= distance_threshold_km:
                candidates.append((dist, ia, ib))

    # Nearest-first greedy 1:1 assignment. Sorting by (dist, ia, ib) keeps
    # the outcome stable regardless of dict/set iteration order.
    candidates.sort()
    used_a: set[int] = set()
    used_b: set[int] = set()
    pairs: list[FacilityPair] = []
    for _dist, ia, ib in candidates:
        if ia in used_a or ib in used_b:
            continue
        used_a.add(ia)
        used_b.add(ib)
        pairs.append((a_coord[ia], b_coord[ib]))
    return pairs


def compare_metadata(pair: FacilityPair) -> dict:
    """Diff the metadata a paired facility carries in each portfolio.

    Returns a structured comparison of the fields both source datasets
    populate. Numeric fields report both values and their delta; the
    categorical field reports both values and whether they agree. The
    great-circle separation of the two records is always included.

    Parameters
    ----------
    pair
        A ``(facility_a, facility_b)`` tuple, e.g. an element of
        :func:`find_geographic_overlap`'s result.

    Returns
    -------
    dict
        ``{"bldg_id_a", "bldg_id_b", "distance_km", "construction_year",
        "building_gross_sf", "property_type", "county"}`` where each field
        entry is itself a dict describing the two values and their
        agreement.
    """
    a, b = pair

    def _numeric(field: str) -> dict:
        va = getattr(a, field)
        vb = getattr(b, field)
        both = va is not None and vb is not None
        return {
            "a": va,
            "b": vb,
            "delta": (vb - va) if both else None,
            "match": (va == vb) if both else None,
        }

    def _categorical(field: str, *, casefold: bool = False) -> dict:
        va = getattr(a, field)
        vb = getattr(b, field)
        both = va is not None and vb is not None
        if both and casefold:
            match: bool | None = str(va).casefold() == str(vb).casefold()
        elif both:
            match = va == vb
        else:
            match = None
        return {"a": va, "b": vb, "match": match}

    distance_km: float | None = None
    if a.has_coordinates and b.has_coordinates:
        distance_km = haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)

    return {
        "bldg_id_a": a.bldg_id,
        "bldg_id_b": b.bldg_id,
        "distance_km": distance_km,
        "construction_year": _numeric("construction_year"),
        "building_gross_sf": _numeric("building_gross_sf"),
        "property_type": _categorical("property_type"),
        "county": _categorical("county", casefold=True),
    }


def coverage_gap_analysis(
    portfolio_a: Iterable[Facility],
    portfolio_b: Iterable[Facility],
    distance_threshold_km: float = 0.5,
) -> dict:
    """Report matched facilities and coverage gaps between two portfolios.

    Runs :func:`find_geographic_overlap` and rolls the result up into
    counts plus the identities of the facilities that appear in only one
    portfolio. Facilities without coordinates cannot be matched; they are
    counted separately (``n_uncoordinated_*``) rather than being lumped
    into the "only in A/B" gap, which is reserved for coordinated
    facilities that genuinely have no counterpart.

    Parameters
    ----------
    portfolio_a, portfolio_b
        Any iterables of :class:`Facility`.
    distance_threshold_km
        Passed through to :func:`find_geographic_overlap`.

    Returns
    -------
    dict
        Summary counts, ``match_rate_a`` / ``match_rate_b`` (matched over
        coordinated), and ``only_in_a`` / ``only_in_b`` as lists of
        ``bldg_id`` strings (coordinated facilities with no match).
    """
    a_list = list(portfolio_a)
    b_list = list(portfolio_b)
    a_coord = _coordinated(a_list)
    b_coord = _coordinated(b_list)

    pairs = find_geographic_overlap(a_coord, b_coord, distance_threshold_km)
    matched_a = {id(a) for a, _ in pairs}
    matched_b = {id(b) for _, b in pairs}

    only_in_a = [f.bldg_id for f in a_coord if id(f) not in matched_a]
    only_in_b = [f.bldg_id for f in b_coord if id(f) not in matched_b]

    return {
        "n_a": len(a_list),
        "n_b": len(b_list),
        "n_a_coordinated": len(a_coord),
        "n_b_coordinated": len(b_coord),
        "n_uncoordinated_a": len(a_list) - len(a_coord),
        "n_uncoordinated_b": len(b_list) - len(b_coord),
        "n_matched": len(pairs),
        "match_rate_a": (len(pairs) / len(a_coord)) if a_coord else 0.0,
        "match_rate_b": (len(pairs) / len(b_coord)) if b_coord else 0.0,
        "only_in_a": only_in_a,
        "only_in_b": only_in_b,
    }
