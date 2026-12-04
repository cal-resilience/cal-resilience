"""DWR SGMA / Bulletin 118 groundwater-basin adapter (v0.4, R8 #105).

The groundwater branch of the water-supply hazard. Groundwater is a *managed*
system — pumping decouples aquifer levels from climate, and no future GW-level
projection exists — so the groundwater indicator is a **Pattern-B/C structural
assessment reported as current sustainability**, not an ensemble projection
(proposal 0008; the methodology decision recorded on R8 #105).

This adapter provides the **primary (Pattern-B, authoritative) signal**: DWR's
SGMA 2019 basin prioritization, the legally-operative sustainability designation.
It resolves a facility coordinate to its Bulletin 118 groundwater basin
(``Basin_Subbasin_Number``, the groundwater join spine) and that basin's
``Priority`` (High / Medium / Low / Very Low), and maps it to a low/medium/high
band. All 21 critically-overdrafted (COD) basins are High-priority, so the band
needs only ``Priority``.

It also provides the **corroborating Pattern-C layers**: observed groundwater-
level decline (``gw_level_trend``) and InSAR land subsidence (``subsidence_for_basin``),
combined by ``corroborated_band`` — either signal, when it crosses a screening
threshold, escalates the SGMA band by one step (``high`` ceiling) and never lowers
it. Both read offline caches (built by ``scripts/prefetch_dwr_gw_levels.py`` /
``scripts/prefetch_dwr_insar.py``) and degrade to ``None`` when absent, so the
SGMA band still scores. The weak Noah-MP ``SOIL_M`` recharge overlay remains a
follow-up.

Endpoint (verified 2026-07-25): the SGMA prioritization is a joined ArcGIS
MapServer layer exposing both the B118 basin identity and the priority in one
point query; its field names are fully qualified (``…SDE.…Priority``), resolved
defensively here. Offline-first GeoParquet cache with a live ArcGIS fallback,
mirroring :mod:`cal_resilience.data_sources._swrcb_sabl`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal
from urllib.parse import urlencode

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_LAYER_PATH = Path("data/interim/dwr_sgma/sgma_basins.geoparquet")

# SGMA 2019 basin prioritization (joined to B118 basins) — point-in-polygon.
SGMA_PRIORITIZATION_URL = (
    "https://gis.water.ca.gov/arcgis/rest/services/Geoscientific/"
    "i08_B118_SGMA_2019_Basin_Prioritization/MapServer/1/query"
)

Band = Literal["NA", "low", "medium", "high"]

# SGMA Priority -> low/medium/high band (the Pattern-B anchor).
_PRIORITY_BAND: dict[str, Band] = {
    "High": "high",
    "Medium": "medium",
    "Low": "low",
    "Very Low": "low",
}

_BAND_RANK: dict[Band, int] = {"NA": 0, "low": 1, "medium": 2, "high": 3}
_RANK_BAND: dict[int, Band] = {0: "NA", 1: "low", 2: "medium", 3: "high"}

DEFAULT_ADJUDICATED_PATH = Path("config/adjudicated_basins.yaml")

# Pattern-C corroboration caches (R8 #105) — offline build artifacts, gitignored,
# populated by scripts/prefetch_dwr_gw_levels.py and scripts/prefetch_dwr_insar.py.
DEFAULT_GW_LEVELS_PATH = Path("data/interim/dwr_gw_levels/basin_gw_trends.parquet")
DEFAULT_INSAR_PATH = Path("data/interim/dwr_insar/basin_subsidence.parquet")

# Screening thresholds for the observed-evidence corroboration. PROVISIONAL
# conventions (see water_supply_drought.md "Groundwater corroboration"), consistent
# with the no-codified-CA-threshold finding for the surface indicator (Block 9).
GW_DECLINE_HIGH_FT_PER_YR = 2.0  # sustained GW-elevation decline steeper than this -> high concern
GW_SUBSIDENCE_HIGH_FT_PER_YR = 0.1  # subsidence faster than ~1.2 in/yr -> high concern


def _load_adjudicated(path: str | Path = DEFAULT_ADJUDICATED_PATH) -> dict[str, str]:
    """B118 basin number -> name for the Water Code 10720.8 adjudicated basins.

    Adjudicated basins are exempt from the SGMA prioritization process, so DWR
    often assigns them "Very Low" priority — which does NOT mean low risk
    (adjudication follows historical overdraft severe enough to require court
    management). We escalate their band (see :attr:`SgmaBasin.band`)."""
    p = Path(path)
    if not p.exists():
        return {}
    import yaml

    raw = yaml.safe_load(p.read_text()) or {}
    return {str(k): str(v) for k, v in (raw.get("adjudicated_basins") or {}).items()}


# Loaded once at import; empty until config/adjudicated_basins.yaml ships.
_ADJUDICATED: dict[str, str] = _load_adjudicated()


@dataclass(frozen=True)
class SgmaBasin:
    """A facility's Bulletin 118 groundwater basin + SGMA priority."""

    basin_number: str  # Basin_Subbasin_Number, e.g. "5-021.65"
    basin_name: str | None
    priority: str | None  # High | Medium | Low | Very Low
    adjudicated: bool = False  # Water Code 10720.8 adjudicated area

    @property
    def band(self) -> Band:
        base = _PRIORITY_BAND.get(str(self.priority or "").strip(), "NA")
        # Adjudicated basins are stressed-but-managed: their "Very Low"
        # SGMA-exempt priority understates risk, so floor the band at medium
        # (never escalated to high — active court management caps it).
        if self.adjudicated:
            return _RANK_BAND[max(_BAND_RANK[base], _BAND_RANK["medium"])]
        return base


@dataclass(frozen=True)
class LevelTrend:
    """Observed multi-year groundwater-elevation trend for a B118 basin."""

    basin_number: str
    slope_ft_per_yr: float | None  # negative = declining groundwater elevation
    n_wells: int
    start_year: int | None
    end_year: int | None

    @property
    def is_declining_steep(self) -> bool:
        """Decline steeper than the screening threshold (a high-concern signal)."""
        return (
            self.slope_ft_per_yr is not None and self.slope_ft_per_yr <= -GW_DECLINE_HIGH_FT_PER_YR
        )


@dataclass(frozen=True)
class Subsidence:
    """Observed InSAR land-subsidence rate for a B118 basin."""

    basin_number: str
    rate_ft_per_yr: float | None  # negative = subsiding (downward displacement)

    @property
    def is_high(self) -> bool:
        """Subsidence faster than the screening threshold (a high-concern signal)."""
        return (
            self.rate_ft_per_yr is not None and self.rate_ft_per_yr <= -GW_SUBSIDENCE_HIGH_FT_PER_YR
        )


@register("dwr_sgma")
class DwrSgmaSource(DataSource):
    """DWR SGMA/B118 groundwater-basin lookup (offline-first + live ArcGIS)."""

    name: ClassVar[str] = "dwr_sgma"
    source_metadata_key: ClassVar[str] = "dwr_sgma"

    def __init__(
        self,
        layer_path: str | Path | None = DEFAULT_LAYER_PATH,
        *,
        allow_live_query: bool = True,
        gw_levels_path: str | Path | None = DEFAULT_GW_LEVELS_PATH,
        insar_path: str | Path | None = DEFAULT_INSAR_PATH,
    ) -> None:
        self._layer_path = Path(layer_path) if layer_path is not None else None
        self._allow_live = allow_live_query
        self._gdf = None
        self._priority_index: dict[str, SgmaBasin] | None = None  # by basin number (live)
        # Pattern-C corroboration caches (offline-only; None disables the layer,
        # so the SGMA band still scores when the caches are absent).
        self._gw_levels_path = Path(gw_levels_path) if gw_levels_path is not None else None
        self._insar_path = Path(insar_path) if insar_path is not None else None
        self._gw_trends: dict[str, LevelTrend] | None = None
        self._subsidence: dict[str, Subsidence] | None = None

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        if self._layer_path is not None and self._layer_path.exists():
            return True
        return self._allow_live

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "provider": "California DWR — SGMA 2019 basin prioritization / Bulletin 118",
            "rest_service": SGMA_PRIORITIZATION_URL,
            "indicator_kind": "Pattern-B current-sustainability (not an ensemble projection)",
        }

    # ------------------------------------------------------------------ #
    # Lookup API
    # ------------------------------------------------------------------ #
    def basin_at(self, lat: float, lon: float) -> SgmaBasin | None:
        """The SGMA/B118 groundwater basin covering ``(lat, lon)``, or ``None``
        when the point is outside all delineated groundwater basins (e.g. a
        hard-rock upland — a facility there has no B118 groundwater unit)."""
        if self._layer_path is not None and self._layer_path.exists():
            return self._basin_offline(lat, lon)
        if self._allow_live:
            return self._basin_live(lat, lon)
        return None

    def groundwater_band(self, lat: float, lon: float) -> Band:
        """The groundwater-sustainability band at ``(lat, lon)`` — the Pattern-B
        anchor (``NA`` outside all B118 basins)."""
        basin = self.basin_at(lat, lon)
        return basin.band if basin is not None else "NA"

    def nearest_basin(
        self, lat: float, lon: float, max_distance_m: float
    ) -> tuple[SgmaBasin, float] | None:
        """The nearest B118 basin within ``max_distance_m``, and that distance.

        **Deliberately NOT wired into `basin_at` or `groundwater_band`.** Those
        answer "which basin is this point in", and the honest answer outside a
        delineated basin is ``None``. Folding a nearest-neighbour fallback into
        them would silently give every hard-rock facility a neighbouring basin's
        band, which is exactly the wrong-band-with-false-confidence failure the
        curation work is trying to avoid (#279).

        This exists for **curation review only**: a SABL service-area centroid
        can fall just outside its own basin as a centroid artefact — Cal Poly
        Pomona is 75 m from San Gabriel Valley, Atascadero 352 m from Salinas
        Valley — and those are unambiguous. Beyond about 2 km they stop being
        artefacts and start being real hard-rock systems adjacent to an alluvial
        basin they do not pump. The caller supplies the tolerance and is expected
        to review each result; nothing here promotes anything automatically.

        Distance is computed in EPSG:3310 (California Albers), not degrees.
        """
        if max_distance_m <= 0:
            return None
        if self._layer_path is None or not self._layer_path.exists():
            return None

        import geopandas as gpd
        from shapely.geometry import Point

        gdf = self._ensure_gdf()
        pt = gpd.GeoSeries([Point(lon, lat)], crs=gdf.crs or "EPSG:4326").to_crs(3310)
        projected = gdf.to_crs(3310)
        distances = projected.geometry.distance(pt.iloc[0])
        idx = distances.idxmin()
        distance_m = float(distances.loc[idx])
        if distance_m > max_distance_m:
            return None
        basin = _basin_from(dict(gdf.loc[idx]))
        return (basin, distance_m) if basin is not None else None

    def priority_for_basin(self, basin_number: str) -> SgmaBasin | None:
        """The SGMA/B118 basin identified by its ``Basin_Subbasin_Number`` (e.g.
        ``"5-022.01"``), resolved by **identity rather than by facility
        coordinate**.

        This is the memo-safe groundwater lookup for the water-supply hazard: a
        utility's groundwater supply is a property of the *utility* (its wellfield
        basin, carried in the source mapping), not of an individual facility's
        location. Keying on the basin number means two facilities on the same
        PWSID resolve the same groundwater band — consistent with the hazard's
        per-PWSID memoization (a coordinate-based lookup would leak the first
        facility's location to every facility on that utility)."""
        if self._layer_path is not None and self._layer_path.exists():
            return self._priority_offline(basin_number)
        if self._allow_live:
            return self._priority_live(basin_number)
        return None

    # ------------------------------------------------------------------ #
    # Pattern-C corroboration (observed decline + subsidence; R8 #105)
    # ------------------------------------------------------------------ #
    def gw_level_trend(self, basin_number: str) -> LevelTrend | None:
        """Observed multi-year groundwater-elevation trend for the basin, from the
        offline cache (``None`` when the cache is absent — the corroboration layer
        degrades and the SGMA band still scores)."""
        idx = self._gw_trends_index()
        return idx.get(str(basin_number)) if idx is not None else None

    def subsidence_for_basin(self, basin_number: str) -> Subsidence | None:
        """Observed InSAR land-subsidence rate for the basin, from the offline
        cache (``None`` when the cache is absent)."""
        idx = self._subsidence_index()
        return idx.get(str(basin_number)) if idx is not None else None

    def corroboration_caches_present(self) -> bool:
        """True when at least one corroboration cache (decline or InSAR) loads."""
        return self._gw_trends_index() is not None or self._subsidence_index() is not None

    def corroborated_band(self, basin: SgmaBasin) -> tuple[Band, dict]:
        """Escalate the SGMA band by the observed-evidence corroboration and
        return ``(band, provenance)``.

        Either a steep measured decline OR high subsidence escalates the band by
        one step (``high`` ceiling); corroboration NEVER lowers the band, and does
        nothing to an ``NA`` (no-B118) basin. The provenance records both raw
        signals and the pre-corroboration band so the escalation is auditable."""
        base = basin.band
        trend = self.gw_level_trend(basin.basin_number)
        subs = self.subsidence_for_basin(basin.basin_number)
        escalate = (trend is not None and trend.is_declining_steep) or (
            subs is not None and subs.is_high
        )
        band = base
        if escalate and base != "NA":
            band = _RANK_BAND[min(_BAND_RANK["high"], _BAND_RANK[base] + 1)]
        prov = {
            "gw_band_precorroboration": base,
            "gw_corroboration_escalated": bool(escalate and base != "NA"),
            "gw_level_trend_ft_per_yr": trend.slope_ft_per_yr if trend else None,
            "gw_level_trend_wells": trend.n_wells if trend else None,
            "subsidence_ft_per_yr": subs.rate_ft_per_yr if subs else None,
        }
        return band, prov

    def _gw_trends_index(self) -> dict[str, LevelTrend] | None:
        if self._gw_trends is None:
            self._gw_trends = self._load_trend_cache()
        return self._gw_trends or None

    def _subsidence_index(self) -> dict[str, Subsidence] | None:
        if self._subsidence is None:
            self._subsidence = self._load_subsidence_cache()
        return self._subsidence or None

    def _load_trend_cache(self) -> dict[str, LevelTrend]:
        path = self._gw_levels_path
        if path is None or not path.exists():
            return {}
        import pandas as pd

        df = pd.read_parquet(path)
        out: dict[str, LevelTrend] = {}
        for _, r in df.iterrows():
            bn = str(r["basin_number"])
            out[bn] = LevelTrend(
                basin_number=bn,
                slope_ft_per_yr=_opt_float(r.get("slope_ft_per_yr")),
                n_wells=int(r.get("n_wells") or 0),
                start_year=_opt_int(r.get("start_year")),
                end_year=_opt_int(r.get("end_year")),
            )
        return out

    def _load_subsidence_cache(self) -> dict[str, Subsidence]:
        path = self._insar_path
        if path is None or not path.exists():
            return {}
        import pandas as pd

        df = pd.read_parquet(path)
        out: dict[str, Subsidence] = {}
        for _, r in df.iterrows():
            bn = str(r["basin_number"])
            out[bn] = Subsidence(
                basin_number=bn, rate_ft_per_yr=_opt_float(r.get("rate_ft_per_yr"))
            )
        return out

    # ------------------------------------------------------------------ #
    # Offline / live
    # ------------------------------------------------------------------ #
    def _ensure_gdf(self):
        import geopandas as gpd

        if self._gdf is None:
            path = self._layer_path
            assert path is not None
            gdf = gpd.read_parquet(path) if path.suffix == ".geoparquet" else gpd.read_file(path)
            if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(epsg=4326)
            self._gdf = gdf
        return self._gdf

    def _basin_offline(self, lat: float, lon: float) -> SgmaBasin | None:
        from shapely.geometry import Point

        from cal_resilience.data_sources._spatial import contained_rows

        gdf = self._ensure_gdf()
        hits = contained_rows(gdf, Point(lon, lat))  # spatial-index accelerated
        if hits is None or hits.empty:
            return None
        return _basin_from(dict(hits.iloc[0]))

    def _priority_offline(self, basin_number: str) -> SgmaBasin | None:
        gdf = self._ensure_gdf()
        target = str(basin_number).strip()
        for _, row in gdf.iterrows():
            basin = _basin_from(dict(row))
            if basin is not None and basin.basin_number.strip() == target:
                return basin
        return None

    def _priority_live(self, basin_number: str) -> SgmaBasin | None:
        # Index the full prioritization layer (~500 B118 basins) once, then look
        # up by number. Fetching all attributes and filtering client-side via
        # ``_basin_from`` sidesteps the layer's fully-qualified field names (a
        # server ``where`` on the bare ``Basin_Subbasin_Number`` is unreliable).
        if self._priority_index is None:
            self._priority_index = self._fetch_priority_index()
        return self._priority_index.get(str(basin_number).strip())

    def _fetch_priority_index(self) -> dict[str, SgmaBasin]:
        import json
        import urllib.request

        params = {
            "where": "1=1",
            "outFields": "*",
            "returnGeometry": "false",
            "f": "json",
        }
        url = f"{SGMA_PRIORITIZATION_URL}?{urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=30) as fh:
                payload = json.load(fh)
        except OSError as exc:
            raise RuntimeError(f"SGMA basin-index query failed: {exc}") from exc
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(f"SGMA query service error: {payload['error']}")
        index: dict[str, SgmaBasin] = {}
        for feat in payload.get("features", []):
            basin = _basin_from(feat.get("attributes", {}))
            if basin is not None:
                index[basin.basin_number.strip()] = basin
        return index

    def _basin_live(self, lat: float, lon: float) -> SgmaBasin | None:
        import json
        import urllib.request

        params = {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "returnGeometry": "false",
            "f": "json",
        }
        url = f"{SGMA_PRIORITIZATION_URL}?{urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=30) as fh:
                payload = json.load(fh)
        except OSError as exc:
            raise RuntimeError(f"SGMA query failed for lat={lat}, lon={lon}: {exc}") from exc
        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(f"SGMA query service error: {payload['error']}")
        feats = payload.get("features", [])
        if not feats:
            return None
        return _basin_from(feats[0].get("attributes", {}))


def _basin_from(attrs: dict) -> SgmaBasin | None:
    """Build an SgmaBasin from an attribute dict, tolerating the SGMA layer's
    fully-qualified field names (``…SDE.…Basin_Subbasin_Number`` / ``.Priority``)
    as well as the plain B118 names."""
    number = _field(attrs, "Basin_Subbasin_Number")
    if number is None:
        return None
    return SgmaBasin(
        basin_number=str(number),
        basin_name=_field(attrs, "Basin_Subbasin_Name"),
        priority=_field(attrs, "Priority"),
        adjudicated=str(number) in _ADJUDICATED,
    )


def _field(attrs: dict, suffix: str) -> object | None:
    """Return the value whose key equals or ends with ``suffix`` (handles the
    fully-qualified ArcGIS join field names)."""
    if suffix in attrs and attrs[suffix] is not None:
        return attrs[suffix]
    for key, value in attrs.items():
        if (key.endswith("." + suffix) or key.endswith(suffix)) and value is not None:
            return value
    return None


def _opt_float(value: object) -> float | None:
    try:
        import math

        f = float(value)  # type: ignore[arg-type]
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _opt_int(value: object) -> int | None:
    f = _opt_float(value)
    return int(f) if f is not None else None
