"""SWRCB SABL drinking-water service-area boundary adapter (v0.3 water supply).

The California State Water Resources Control Board publishes the **State
Drinking Water System Area Boundaries Layer (SABL)** — one verified
service-area polygon per public water system, keyed by PWSID. It is the first
link in the water-supply attribution chain: facility ``(lat, lon)`` →
point-in-polygon → PWSID → (via ``config/water_supply_sources.yaml``) →
source basin(s).

Mirrors :mod:`cal_resilience.data_sources.fema_nfhl`: an offline-first
GeoParquet cache with a live ArcGIS REST fallback. The canonical SABL
FeatureServer is hosted by SWRCB; only its ``/query`` path is publicly reachable
(the metadata/Hub HTML pages are Incapsula bot-protected — issue R7). The
``/query`` endpoint is un-gated and returns ~4,985 systems; a Sonoma County
mirror is the failover host. Endpoints verified 2026-07-24.

Schema (fields carried through to :class:`SablFeature`): ``SABL_PWSID`` (7-char
PWSID), ``WATER_SYSTEM_NAME`` (system name), ``OWNER_TYPE_CODE``, ``COUNTY``,
``BOUNDARY_TYPE``, ``VERIFIED_STATUS`` — the older ArcGIS-Online mirror used
truncated 10-char names (``WATER_SY_1``/``VERIFIED_S``/…), which are still
accepted. The layer carries **no source-attribution field** — PWSID → basin is
the curated
UWMP mapping (issue R3, #93).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlencode

from cal_resilience.data_sources._spatial import contained_rows, nearest_row_index
from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_LAYER_PATH = Path("data/interim/swrcb_sabl/sabl_polygons.geoparquet")

#: How far outside a service area a facility may sit and still be matched to it
#: by the ``nearest`` fallback, in metres. 0 disables the cap.
#:
#: Measured statewide over 5,129 nearest matches: median 1.74 km, p90 6.8 km,
#: 45% beyond 2 km, 4% beyond 10 km. Those facilities were assigned a utility --
#: and through it a source mix and a drought band -- on a guess.
#:
#: 500 m keeps the 28% that are boundary digitisation (530 of 2,025 scored
#: matches) and drops the rest to an honest "no service-area match" (#277).
DEFAULT_NEAREST_MAX_DISTANCE_M = 500.0


def _distance_m(gdf: object, idx: int, point: object) -> float | None:
    """Metres from ``point`` to the polygon at ``idx``, via EPSG:3310.

    California Albers, not degrees: a degree of longitude is ~30% shorter at the
    Oregon border than at the Mexican one, so a tolerance expressed in metres
    has to be measured in a projected CRS or it silently means different things
    in different parts of the state.
    """
    try:
        import geopandas as gpd

        row = gdf.iloc[[idx]]  # type: ignore[attr-defined]
        crs = getattr(gdf, "crs", None) or "EPSG:4326"
        pt = gpd.GeoSeries([point], crs=crs).to_crs(3310)
        return float(row.to_crs(3310).geometry.iloc[0].distance(pt.iloc[0]))
    except Exception:
        # silent-ok: failing to MEASURE the distance is not evidence the match
        # is bad, so the caller keeps it rather than dropping it. A reprojection
        # error here would otherwise turn a reporting refinement into silent
        # coverage loss -- the opposite of what the cap is for.
        return None


# Canonical SWRCB SABL FeatureServer. IMPORTANT: only the `/query` path is
# publicly reachable — the layer-root/metadata/Hub HTML pages sit behind
# Incapsula bot-protection and return empty metadata to plain HTTP clients
# (the empty-schema symptom seen during reconnaissance). The `/query` endpoint
# itself is un-gated and returns ~4,985 systems. Verified 2026-07-24.
SABL_FEATURE_LAYER_URL = (
    "https://gispublic.waterboards.ca.gov/portalserver/rest/services/Drinking_Water/"
    "California_Drinking_Water_System_Area_Boundaries/FeatureServer/0/query"
)
# Un-gated county mirror used as a failover when the SWRCB host is unreachable.
SABL_FAILOVER_LAYER_URL = (
    "https://socogis.sonomacounty.ca.gov/map/rest/services/OWTSPublic/"
    "California_Drinking_Water_System_Area_Boundaries/FeatureServer/0/query"
)

# Candidate column names per field, tried in order. The SWRCB service uses the
# long-form names (`SABL_PWSID`, `WATER_SYSTEM_NAME`, `VERIFIED_STATUS`, …); the
# older ArcGIS-Online mirror used truncated 10-char names (`WATER_SY_1`,
# `VERIFIED_S`, …). Both are accepted so the offline cache and either live
# endpoint resolve.
_PWSID_COLS = ("SABL_PWSID", "PWSID", "pwsid")
_NAME_COLS = ("WATER_SYSTEM_NAME", "WATER_SY_1", "WATER_SYST", "name")
_OWNER_COLS = ("OWNER_TYPE_CODE", "OWNER_TYPE", "owner_type")
_BOUNDARY_COLS = ("BOUNDARY_TYPE", "BOUNDARY_T", "boundary_type")
_VERIFIED_COLS = ("VERIFIED_STATUS", "VERIFIED_S", "verified_status")
_COUNTY_COLS = ("COUNTY", "county")
_POPULATION_COLS = ("POPULATION", "population")
_FEDERAL_CLASS_COLS = ("FEDERAL_CLASSIFICATION", "FEDERAL_CL", "federal_classification")
_STATE_CLASS_COLS = ("STATE_CLASSIFICATION", "STATE_CLAS", "state_classification")


@dataclass(frozen=True)
class SablFeature:
    """A resolved SABL service-area match for a facility coordinate."""

    pwsid: str
    water_system_name: str | None
    owner_type: str | None
    boundary_type: str | None
    verified_status: str | None
    county: str | None
    # "contains" = the point fell inside this polygon; "nearest" = no polygon
    # contained the point, this is the closest one (best-effort, reduced
    # confidence — flag it in output, per proposal 0007 §Risk).
    matched_by: str
    # System classification + population: what lets the water-supply hazard say
    # *why* a match is not assessable (transient non-community, recycled-water
    # boundary, population 0/1) instead of one undifferentiated NA (#279/#347).
    population: int | None = None
    federal_classification: str | None = None
    state_classification: str | None = None

    @property
    def is_verified(self) -> bool:
        return str(self.verified_status or "").strip().lower().startswith("verif")


@register("swrcb_sabl")
class SwrcbSablSource(DataSource):
    """SWRCB SABL service-area lookup, offline-first with live-REST fallback."""

    name: ClassVar[str] = "swrcb_sabl"
    source_metadata_key: ClassVar[str] = "swrcb_sabl"

    def __init__(
        self,
        layer_path: str | Path | None = DEFAULT_LAYER_PATH,
        *,
        allow_live_query: bool = True,
        nearest_fallback: bool = True,
        nearest_max_distance_m: float = DEFAULT_NEAREST_MAX_DISTANCE_M,
    ) -> None:
        self._layer_path = Path(layer_path) if layer_path is not None else None
        self._allow_live = allow_live_query
        self._nearest_fallback = nearest_fallback
        self._nearest_max_distance_m = nearest_max_distance_m
        self._gdf = None  # lazily loaded
        self._potable = None  # self._gdf minus non-potable boundaries (lazy)

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        if self._layer_path is not None and self._layer_path.exists():
            return True
        return self._allow_live

    def is_offline_ready(self) -> bool:
        # Ready without a network call only when the offline GeoParquet exists
        # (the live ArcGIS path does NOT count — see DataSource.is_offline_ready).
        return self._layer_path is not None and self._layer_path.exists()

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "layer_path": str(self._layer_path) if self._layer_path else None,
            "rest_service": SABL_FEATURE_LAYER_URL,
            "rest_service_failover": SABL_FAILOVER_LAYER_URL,
            "provider": "California SWRCB Division of Drinking Water (SABL)",
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def find_water_system(self, lat: float, lon: float) -> SablFeature | None:
        """Return the SABL service area covering ``(lat, lon)``, or ``None``.

        Preference order:

        1. Offline GeoParquet (fast, reproducible). Point-in-polygon
           ``contains``; if no polygon contains the point and
           ``nearest_fallback`` is set, the nearest polygon is returned with
           ``matched_by="nearest"`` (reduced confidence).
        2. Live ArcGIS REST intersect query (when the offline cache is missing
           and ``allow_live_query`` is set). No nearest fallback in live mode.
        3. ``None`` — no data accessible, or the point is outside all service
           areas with nearest fallback disabled. The caller (hazard) flags
           "no SABL match" (e.g. new construction, unincorporated area, or a
           small system below SABL coverage — issue R7, #97).
        """
        if self._layer_path is not None and self._layer_path.exists():
            return self._find_offline(lat, lon)
        if self._allow_live:
            return self._find_live(lat, lon)
        return None

    def centroid_for(self, pwsid: str) -> tuple[float, float] | None:
        """Return an interior ``(lat, lon)`` point of the PWSID's SABL service
        area, or ``None`` if the PWSID has no mapped polygon.

        Resolved by PWSID **identity** (not by a facility coordinate), so it is
        the utility-scoped point used to look up a groundwater-dependent utility's
        DWR B118 basin (memo-safe — every facility on the PWSID resolves the same
        basin). Uses ``representative_point`` rather than the centroid so the
        result is guaranteed to lie inside a concave or multipart service area."""
        if self._layer_path is not None and self._layer_path.exists():
            return self._centroid_offline(pwsid)
        if self._allow_live:
            return self._centroid_live(pwsid)
        return None

    def _centroid_offline(self, pwsid: str) -> tuple[float, float] | None:
        import geopandas as gpd  # noqa: F401  (parity with _find_offline load path)

        if self._gdf is None:
            self._find_offline(0.0, 0.0)  # triggers the lazy load
        if self._gdf is None or self._gdf.empty:
            return None
        col = next((c for c in _PWSID_COLS if c in self._gdf.columns), None)
        if col is None:
            return None
        hits = self._gdf[self._gdf[col].astype(str).str.upper() == pwsid.upper()]
        if hits.empty:
            return None
        geom = hits.geometry.union_all() if len(hits) > 1 else hits.geometry.iloc[0]
        pt = geom.representative_point()
        return (pt.y, pt.x)

    def _centroid_live(self, pwsid: str) -> tuple[float, float] | None:
        from shapely.geometry import Polygon

        params = {
            "where": f"SABL_PWSID='{pwsid}'",
            "outFields": "SABL_PWSID",
            "returnGeometry": "true",
            "outSR": 4326,
            "f": "json",
        }
        for base in (SABL_FEATURE_LAYER_URL, SABL_FAILOVER_LAYER_URL):
            try:
                payload = self._get_json(f"{base}?{urlencode(params)}")
            except OSError:
                continue
            if isinstance(payload, dict) and payload.get("error"):
                continue
            feats = payload.get("features", [])
            if not feats:
                return None
            rings = (feats[0].get("geometry") or {}).get("rings") or []
            if not rings:
                return None
            # Largest ring as the exterior; representative_point stays interior.
            largest = max(rings, key=len)
            try:
                pt = Polygon(largest).representative_point()
            except Exception as exc:
                # silent-ok: no centroid -> the caller's future-recharge proxy
                # reports NA, which is a stated output rather than a hidden one.
                log.debug("SABL service-area ring is not a valid polygon: %r", exc)
                return None
            return (pt.y, pt.x)
        return None

    def layer(self):
        """The offline service-area layer (EPSG:4326), loaded once."""
        import geopandas as gpd

        if self._gdf is None:
            if self._layer_path is None or not self._layer_path.exists():
                raise FileNotFoundError(f"SABL layer not found: {self._layer_path}")
            log.info("loading SABL layer from %s", self._layer_path)
            path = self._layer_path
            gdf = gpd.read_parquet(path) if path.suffix == ".geoparquet" else gpd.read_file(path)
            if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(epsg=4326)
            self._gdf = gdf
        return self._gdf

    def feature_from_row(self, row: object, *, matched_by: str) -> SablFeature | None:
        """A :class:`SablFeature` from one row of :meth:`layer`."""
        return self._feature_from_row(row, matched_by=matched_by)

    @property
    def nearest_max_distance_m(self) -> float:
        return self._nearest_max_distance_m

    @property
    def nearest_fallback(self) -> bool:
        return self._nearest_fallback

    def _find_offline(self, lat: float, lon: float) -> SablFeature | None:
        from shapely.geometry import Point

        self.layer()
        if self._potable is None:
            self._potable = self._gdf[~nonpotable_mask(self._gdf)]

        point = Point(lon, lat)
        # Spatial-index point-in-polygon (identical result to a linear
        # gdf.contains scan, ~O(log n) — the per-facility hot path at portfolio
        # scale). See _spatial.contained_rows.
        hits = contained_rows(self._gdf, point)
        if not hits.empty:
            # Overlapping service areas used to resolve by FILE ORDER (iloc[0]),
            # so a recycled-water distribution boundary drawn over a city's
            # potable area could win -- 603 state facilities landed on one, every
            # one of them inside a potable system underneath (#277). A building's
            # drinking supply cannot come from a recycled-water boundary or a
            # system serving 0-1 people, so prefer a potable hit. If only a
            # non-potable boundary contains the point it is kept, and the hazard
            # reports it as a suspect match rather than guessing.
            potable_hits = hits[~nonpotable_mask(hits)]
            chosen = potable_hits.iloc[0] if not potable_hits.empty else hits.iloc[0]
            return self._feature_from_row(chosen, matched_by="contains")
        if not self._nearest_fallback or self._gdf.empty:
            return None
        # No service area contained the point: the nearest polygon is a
        # best-effort fallback, marked "nearest" so the reduced confidence
        # surfaces in output rather than masquerading as a contained hit. Only
        # potable boundaries are candidates -- "nearest recycled-water pipe
        # network" says nothing about who supplies a building's drinking water.
        pool = self._potable if not self._potable.empty else self._gdf
        nearest_idx = nearest_row_index(pool, point)
        if nearest_idx is None:
            return None
        # Distance cap. A service area is a LEGAL BILLING BOUNDARY, not a
        # continuous field: being 2 km outside one does not make a facility a
        # customer, it usually means a private well or a different utility
        # entirely. Measured statewide, the median nearest match sat 1.74 km out
        # and 45% were beyond 2 km -- those were assigned a utility, and through
        # it a source mix and a drought band, on a guess.
        #
        # Under 500 m the match is boundary digitisation and worth keeping: 530
        # of the 2,025 scored nearest matches fall there. Beyond it the answer
        # is an honest "no service-area match" (#277).
        #
        # Deliberately TIGHTER than the 2 km B118 groundwater tolerance. That
        # one asks which aquifer lies under a building, and geology is
        # continuous, so a nearby basin is probably still the right one. This
        # asks which utility bills it. The same number would be wrong for both.
        if self._nearest_max_distance_m > 0:
            distance_m = _distance_m(pool, nearest_idx, point)
            if distance_m is not None and distance_m > self._nearest_max_distance_m:
                return None
        return self._feature_from_row(pool.iloc[nearest_idx], matched_by="nearest")

    def _find_live(self, lat: float, lon: float) -> SablFeature | None:
        """Query the SWRCB SABL `/query` endpoint, failing over to the county
        mirror if the primary host is unreachable. Only the `/query` path is
        public (the metadata/Hub pages are Incapsula-gated)."""
        params = {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "returnGeometry": "false",
            "f": "json",
        }
        endpoints = (SABL_FEATURE_LAYER_URL, SABL_FAILOVER_LAYER_URL)
        last_exc: Exception | None = None
        for base in endpoints:
            try:
                payload = self._get_json(f"{base}?{urlencode(params)}")
            except OSError as exc:
                last_exc = exc
                log.warning("SABL endpoint unreachable, trying failover: %s (%s)", base, exc)
                continue
            if isinstance(payload, dict) and payload.get("error"):
                raise RuntimeError(
                    f"SABL live query returned a service error for lat={lat}, lon={lon}: "
                    f"{payload['error']}"
                )
            features = payload.get("features", [])
            if not features:
                return None  # genuinely outside all mapped service areas
            # Same potable preference as the offline path (#277).
            attrs_list = [f.get("attributes", {}) for f in features]
            potable = [
                a
                for a in attrs_list
                if not is_nonpotable_boundary(
                    _first_in_dict(a, _STATE_CLASS_COLS), _first_in_dict(a, _POPULATION_COLS)
                )
            ]
            return self._feature_from_attrs((potable or attrs_list)[0], matched_by="contains")
        raise RuntimeError(
            f"all SABL endpoints failed for lat={lat}, lon={lon}: {last_exc}. "
            f"Provide the offline SABL layer (SwrcbSablSource(layer_path=...)) "
            f"to avoid per-point live queries, or retry when the service is up."
        )

    @staticmethod
    def _get_json(url: str) -> dict:
        import json
        import urllib.request

        log.debug("SABL live query: %s", url)
        # A browser-style User-Agent avoids over-eager bot heuristics on the
        # /query path (which is otherwise un-gated).
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        with urllib.request.urlopen(req, timeout=30) as fh:
            return json.load(fh)

    # ------------------------------------------------------------------ #
    # Row/attr -> SablFeature
    # ------------------------------------------------------------------ #
    def _feature_from_row(self, row: object, *, matched_by: str) -> SablFeature | None:
        return self._build(lambda cols: _first_present(row, cols), matched_by=matched_by)

    def _feature_from_attrs(self, attrs: dict, *, matched_by: str) -> SablFeature | None:
        return self._build(lambda cols: _first_in_dict(attrs, cols), matched_by=matched_by)

    @staticmethod
    def _build(get, *, matched_by: str) -> SablFeature | None:
        pwsid = get(_PWSID_COLS)
        if pwsid is None or str(pwsid).strip() == "":
            log.warning("SABL match had no PWSID field; treating as no match")
            return None
        return SablFeature(
            pwsid=str(pwsid).strip(),
            water_system_name=_as_str(get(_NAME_COLS)),
            owner_type=_as_str(get(_OWNER_COLS)),
            boundary_type=_as_str(get(_BOUNDARY_COLS)),
            verified_status=_as_str(get(_VERIFIED_COLS)),
            county=_as_str(get(_COUNTY_COLS)),
            matched_by=matched_by,
            population=_as_int(get(_POPULATION_COLS)),
            federal_classification=_as_str(get(_FEDERAL_CLASS_COLS)),
            state_classification=_as_str(get(_STATE_CLASS_COLS)),
        )


def _first_present(row: object, cols: tuple[str, ...]) -> object | None:
    for c in cols:
        try:
            if c in row:  # pandas Series supports __contains__ on the index
                val = row[c]
                if val is not None:
                    return val
        except TypeError:
            continue
    return None


def _first_in_dict(attrs: dict, cols: tuple[str, ...]) -> object | None:
    for c in cols:
        if c in attrs and attrs[c] is not None:
            return attrs[c]
    return None


def _as_str(value: object | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def is_nonpotable_boundary(state_classification: object, population: object) -> bool:
    """True for a boundary that cannot be a building's drinking-water supply: a
    recycled-water distribution area, or a system serving 0-1 people (#277).

    The single definition -- the matcher uses it to prefer a potable service
    area, and the water-supply hazard uses it to label a suspect match."""
    sc = str(state_classification or "").strip().lower()
    pop = _as_int(population)
    return sc == "recycled water" or (pop is not None and pop <= 1)


def nonpotable_mask(df):
    """Boolean Series over ``df`` rows: :func:`is_nonpotable_boundary`."""
    import pandas as pd

    sc_col = next((c for c in _STATE_CLASS_COLS if c in df.columns), None)
    pop_col = next((c for c in _POPULATION_COLS if c in df.columns), None)
    mask = pd.Series(False, index=df.index)
    if sc_col is not None:
        mask |= df[sc_col].astype(str).str.strip().str.lower().eq("recycled water")
    if pop_col is not None:
        mask |= pd.to_numeric(df[pop_col], errors="coerce").le(1).fillna(False)
    return mask


def _as_int(value: object | None) -> int | None:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return int(f)
