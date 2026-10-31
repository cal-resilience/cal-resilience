"""CAL FIRE Fire Hazard Severity Zone (FHSZ) adapter.

CAL FIRE publishes a zoned polygon layer categorising parcels by modelled
wildfire hazard (Moderate / High / Very High). The State Responsibility
Area (SRA) covers state-owned wildlands; the Local Responsibility Area
(LRA) covers incorporated cities and unincorporated pockets outside SRA.
Both layers must be combined for a statewide assessment.

This adapter is a *query-only* layer over a pre-acquired GeoParquet on
disk. It does not download anything by itself — that is the deliberate
job of :mod:`cal_resilience.data_sources._acquisition` and
``scripts/acquire_data.py``, kept separate so the framework never makes
network calls behind a user's back during pipeline runs.

To populate the on-disk layer the first time::

    python scripts/acquire_data.py calfire_fhsz

The source URL, processor, and target path live in
``config/sources.yaml`` under ``calfire_fhsz``;
``docs/runbook/data_acquisition.md`` is the runbook.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import ClassVar, Literal

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

FhszClass = Literal["non_classified", "moderate", "high", "very_high"]

DEFAULT_LAYER_PATH = Path("data/interim/calfire_fhsz/fhsz_combined.geoparquet")
DEFAULT_LAND_MASK_PATH = Path("data/interim/ca_land_mask/california.geoparquet")

# CAL FIRE publishes hazard-class codes as strings in the HAZ_CLASS (or
# HAZARD_CLASS) field. Map every common spelling to our canonical string.
_CLASS_NORMALISATION: dict[str, FhszClass] = {
    "moderate": "moderate",
    "high": "high",
    "very high": "very_high",
    "very_high": "very_high",
    "veryhigh": "very_high",
}


@register("calfire_fhsz")
class CalFireFhszSource(DataSource):
    """Point-in-polygon lookup against the CAL FIRE FHSZ layer."""

    source_metadata_key: ClassVar[str] = "calfire_fhsz"

    def __init__(
        self,
        layer_path: str | Path | None = DEFAULT_LAYER_PATH,
        land_mask_path: str | Path | None = DEFAULT_LAND_MASK_PATH,
    ) -> None:
        self._layer_path = Path(layer_path) if layer_path is not None else None
        self._land_mask_path = Path(land_mask_path) if land_mask_path is not None else None
        self._gdf = None  # Lazily loaded on first query (EPSG:4326).
        self._gdf_albers = None  # Lazily projected to EPSG:3310 (CA Albers, metres).
        self._gdf_albers_sindex = None  # Spatial index for the projected layer.
        self._land_mask = None  # Lazily loaded California polygon (EPSG:3310).

    # ------------------------------------------------------------------ #
    # DataSource contract
    # ------------------------------------------------------------------ #
    def is_available(self) -> bool:
        return self._layer_path is not None and self._layer_path.exists()

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "layer_path": str(self._layer_path) if self._layer_path else None,
            "vintage": 2024,
            "responsibility_areas": ["SRA", "LRA"],
        }

    # ------------------------------------------------------------------ #
    # Query API
    # ------------------------------------------------------------------ #
    def _load(self) -> object:
        """Load the layer on first access. Raises FileNotFoundError cleanly."""
        if self._gdf is not None:
            return self._gdf
        if self._layer_path is None or not self._layer_path.exists():
            raise FileNotFoundError(
                f"CAL FIRE FHSZ data not found at {self._layer_path!r}. "
                f"Run: python scripts/acquire_data.py calfire_fhsz "
                f"(see docs/runbook/data_acquisition.md for details)."
            )
        import geopandas as gpd

        log.info("loading CAL FIRE FHSZ layer from %s", self._layer_path)
        gdf = (
            gpd.read_file(self._layer_path)
            if self._layer_path.suffix != ".geoparquet"
            else gpd.read_parquet(self._layer_path)
        )
        if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs(epsg=4326)
        self._gdf = gdf
        return self._gdf

    def _load_albers(self):
        """Return the FHSZ layer projected to California Albers (EPSG:3310).

        California Albers is the standard equal-area projection for
        California-scale calculations: distances and areas are valid in
        metres / square metres without distortion. The reprojection
        happens once per source instance and the result is cached
        alongside the source's spatial index, so multi_ring_exposure
        calls across hundreds of facilities don't re-project the
        statewide layer each time.
        """
        if self._gdf_albers is not None:
            return self._gdf_albers, self._gdf_albers_sindex
        gdf = self._load()
        log.info("projecting CAL FIRE FHSZ to EPSG:3310 (CA Albers) for distance work")
        gdf_albers = gdf.to_crs(epsg=3310)
        self._gdf_albers = gdf_albers
        # The first ``.sindex`` call builds the rtree; cache the handle.
        self._gdf_albers_sindex = gdf_albers.sindex
        return self._gdf_albers, self._gdf_albers_sindex

    def _load_land_mask(self):
        """Return California's land polygon in EPSG:3310 (CA Albers).

        The mask is the Census 2023 cartographic-boundary California
        polygon, acquired via ``scripts/acquire_data.py ca_land_mask``.
        Cached on the source instance so multi_ring_exposure calls
        across the portfolio don't re-read the GeoParquet each time.
        Returns ``None`` if no land mask is configured.
        """
        if self._land_mask is not None:
            return self._land_mask
        if self._land_mask_path is None or not self._land_mask_path.exists():
            return None
        import geopandas as gpd

        log.info("loading California land mask from %s", self._land_mask_path)
        gdf = gpd.read_parquet(self._land_mask_path)
        if gdf.crs is not None and gdf.crs.to_epsg() != 3310:
            gdf = gdf.to_crs(epsg=3310)
        # The Census file is a single feature; extract its geometry.
        self._land_mask = gdf.geometry.iloc[0]
        return self._land_mask

    def multi_ring_exposure(
        self,
        lat: float,
        lon: float,
        rings: list[dict],
        class_weights: dict[str, float],
        max_search_km: float = 20.0,
        clip_to_land_mask: bool = True,
    ) -> dict:
        """Compute a multi-ring weighted-aggregate wildfire exposure for a point.

        For each concentric ring around the facility this method computes
        the fraction of the ring's area covered by FHSZ polygons of each
        class, multiplies by the per-ring and per-class weights, and
        aggregates into a single dimensionless exposure score in
        ``[0, 1]``. The routine is generic over the rings it is given; the
        wildfire hazard calls it with the three 0-500 m tiers of its
        ``near_field_exposure_500m`` indicator (#375). The per-ring
        breakdown is exposed via the returned ``per_ring`` list and
        surfaces in the LEED workbook diagnostic table.

        All geometric work happens in EPSG:3310 (California Albers, metres)
        for valid distances and areas. The FHSZ statewide layer is
        reprojected once per source instance and indexed with rtree, so
        the per-facility cost is dominated by the buffer + clip rather
        than the spatial join — empirically <0.5 s/facility on a
        statewide layer of ~19,000 polygons.

        Parameters
        ----------
        lat, lon
            Facility coordinates in WGS-84 / EPSG:4326.
        rings
            Ordered list of ``{id, inner_km, outer_km, weight}`` dicts.
            Inner edge ``inner_km == 0`` collapses to a disc.
        class_weights
            Map of FHSZ class string (``"very_high"``, ``"high"``,
            ``"moderate"``, ``"non_classified"``) to a weight in [0, 1].
            Classes not present in the map contribute 0.
        max_search_km
            Bounding-box radius for the rtree query. Must be ≥ the
            largest ring's outer_km. Used as a sanity check.
        clip_to_land_mask
            Default True. Clip every ring annulus to the California
            land mask before computing area fractions, so coastal
            facilities don't have ocean inflating their ring
            denominators. Set False only for explicit
            before/after comparison testing — production behaviour
            is always clipped. The mask is loaded lazily from
            ``data/interim/ca_land_mask/california.geoparquet``; if
            the file is absent, the call falls back to the unclipped
            behaviour with a warning.

        Returns
        -------
        dict
            ``score`` — exposure score in [0, sum_rings weight_r *
                max_class weight_c], which is [0, 1] for the shipped
                weights. Land under overlapping polygons counts once,
                under its worst class.
            ``per_ring`` — list of dicts, one per ring, with
                ``id``, ``inner_km``, ``outer_km``, ``area_fractions``
                (dict[class -> float]), and ``ring_contribution``.
            ``excluded_ocean_km2`` — diagnostic. Sum of
                (raw ring area - land-clipped ring area) across
                rings, in km². Zero for inland facilities; positive
                for coastal facilities. Used to surface "this score
                grew because we removed ocean" in the workbook.
            ``params`` — echo of the rings + class_weights config used,
                so the LEED workbook's provenance row carries the
                weights.

        Known v1.5 limitation: the land mask is the full California
        polygon. For an island facility (e.g. Catalina) whose rings
        reach the mainland, the mainland would mistakenly count as
        "land" inside the ring denominator. The Catalina-to-mainland
        distance is ~35 km, so the 10-20 km ring just falls short
        and this is not actually triggered for the prototype set.
        A connected-component land mask anchored to the facility's
        actual landmass is the v2 refinement.
        """
        import geopandas as gpd
        from shapely.geometry import Point
        from shapely.ops import unary_union

        if max(r["outer_km"] for r in rings) > max_search_km + 1e-6:
            raise ValueError(f"largest ring outer_km exceeds max_search_km ({max_search_km})")

        gdf_albers, sindex = self._load_albers()

        # Project the facility point to CA Albers (metres).
        facility_point_albers = (
            gpd.GeoDataFrame(geometry=[Point(lon, lat)], crs="EPSG:4326")
            .to_crs(epsg=3310)
            .geometry.iloc[0]
        )

        # Outer envelope used to prune the rtree query — every ring sits
        # inside this disc, so polygons it doesn't touch can be ignored.
        envelope = facility_point_albers.buffer(max_search_km * 1000.0)
        candidate_idx = list(sindex.intersection(envelope.bounds))
        candidates = gdf_albers.iloc[candidate_idx]
        # Hard intersection filter — the bounds query is an approximation.
        candidates = candidates[candidates.intersects(envelope)]

        # Lazily fetch the California land mask if clipping is requested.
        # Falls back to the unclipped path with a warning if the file
        # isn't on disk — keeps the framework usable on a fresh checkout
        # before the analyst has acquired ca_land_mask.
        land_mask = None
        if clip_to_land_mask:
            land_mask = self._load_land_mask()
            if land_mask is None:
                log.warning(
                    "ca_land_mask not present at %s; falling back to unclipped "
                    "ring areas. Run scripts/acquire_data.py ca_land_mask to fix.",
                    self._land_mask_path,
                )

        per_ring: list[dict] = []
        score = 0.0
        excluded_ocean_m2_total = 0.0
        for ring_cfg in rings:
            inner_m = float(ring_cfg["inner_km"]) * 1000.0
            outer_m = float(ring_cfg["outer_km"]) * 1000.0
            ring_weight = float(ring_cfg["weight"])
            ring_id = ring_cfg["id"]

            outer = facility_point_albers.buffer(outer_m)
            ring_geom_raw = (
                outer.difference(facility_point_albers.buffer(inner_m)) if inner_m > 0 else outer
            )
            ring_geom_raw_area = ring_geom_raw.area  # m²
            # Apply the land-mask clip if requested. For inland facilities
            # the clipped geometry equals the raw geometry to within
            # numerical noise, so this is a no-op there.
            if land_mask is not None:
                ring_geom = ring_geom_raw.intersection(land_mask)
            else:
                ring_geom = ring_geom_raw
            ring_area = ring_geom.area  # m² — the *land* area now
            excluded_ocean_m2_total += max(ring_geom_raw_area - ring_area, 0.0)

            if ring_area <= 0:
                # Hypothetical: a facility several km offshore whose
                # entire ring is over open water. Emit zeroed fractions
                # plus a warning rather than dividing by zero.
                log.warning(
                    "ring %s for facility @ (%.4f, %.4f) is entirely over ocean; "
                    "contributing 0 to multi-ring score",
                    ring_id,
                    lat,
                    lon,
                )
                per_ring.append(
                    {
                        "id": ring_id,
                        "inner_km": float(ring_cfg["inner_km"]),
                        "outer_km": float(ring_cfg["outer_km"]),
                        "weight": ring_weight,
                        "area_fractions": {
                            "very_high": 0.0,
                            "high": 0.0,
                            "moderate": 0.0,
                            "non_classified": 0.0,
                        },
                        "ring_contribution": 0.0,
                    }
                )
                continue

            # Restrict to candidates that overlap *this* ring (after
            # land clip) before asking shapely for intersection areas.
            ring_candidates = candidates[candidates.intersects(ring_geom)]

            by_class: dict[str, list] = {}
            for _, row in ring_candidates.iterrows():
                raw_class = row.get("HAZ_CLASS")
                normalised = _CLASS_NORMALISATION.get(str(raw_class).strip().lower())
                if normalised is None:
                    continue
                inter = row.geometry.intersection(ring_geom)
                if inter.is_empty:
                    continue
                by_class.setdefault(normalised, []).append(inter)

            # SRA and LRA polygons overlap in places, and a layer can repeat
            # a polygon. Summing intersection areas would count that land
            # twice and push the score past 1. Each piece of land counts
            # once, under its worst class, as in ``classify``.
            class_areas: dict[str, float] = {}
            claimed = None
            for cls in ("very_high", "high", "moderate"):
                if cls not in by_class:
                    continue
                land = unary_union(by_class[cls])
                if claimed is not None:
                    land = land.difference(claimed)
                class_areas[cls] = land.area
                claimed = land if claimed is None else claimed.union(land)

            # Total mapped area in this ring (everything in FHSZ
            # polygons). Anything left over is non_classified.
            mapped_area = sum(class_areas.values())
            unmapped_area = max(ring_area - mapped_area, 0.0)
            class_areas["non_classified"] = unmapped_area

            area_fractions = {cls: a / ring_area for cls, a in class_areas.items()}
            # Weighted contribution from this ring to the overall score.
            ring_class_score = sum(
                class_weights.get(cls, 0.0) * frac for cls, frac in area_fractions.items()
            )
            ring_contribution = ring_weight * ring_class_score
            score += ring_contribution
            per_ring.append(
                {
                    "id": ring_id,
                    "inner_km": float(ring_cfg["inner_km"]),
                    "outer_km": float(ring_cfg["outer_km"]),
                    "weight": ring_weight,
                    "area_fractions": area_fractions,
                    "ring_contribution": ring_contribution,
                }
            )

        return {
            "score": score,
            "per_ring": per_ring,
            "excluded_ocean_km2": excluded_ocean_m2_total / 1_000_000.0,
            "params": {
                "rings": rings,
                "class_weights": class_weights,
                "max_search_km": max_search_km,
                "clip_to_land_mask": clip_to_land_mask,
                "ocean_exclusion": (
                    "v1.5_ca_land_mask"
                    if (clip_to_land_mask and land_mask is not None)
                    else "not_applied"
                ),
            },
        }

    def classify(self, lat: float, lon: float) -> FhszClass:
        """Classify the point into an FHSZ class.

        Returns
        -------
        ``"non_classified"``
            The point falls outside every FHSZ polygon.
        ``"moderate"`` / ``"high"`` / ``"very_high"``
            Canonical FHSZ class of the polygon containing the point. If
            multiple polygons overlap, the worst class wins.
        """
        import geopandas as gpd
        from shapely.geometry import Point

        gdf = self._load()
        point = Point(lon, lat)
        # Use a spatial index via sjoin for performance even on the statewide
        # layer. For one-off lookups a boolean mask is fine.
        hits = gdf[gdf.contains(point)]
        if hits.empty:
            return "non_classified"

        # Find the worst class among hits. Column name varies across CAL FIRE
        # releases: HAZ_CLASS (modern), HAZARD_CLASS, FHSZ (legacy).
        class_col = next(
            (c for c in ["HAZ_CLASS", "HAZARD_CLASS", "FHSZ", "haz_class"] if c in hits.columns),
            None,
        )
        if class_col is None:
            log.warning("FHSZ layer has no recognisable class column: %s", list(hits.columns))
            return "non_classified"

        order = {"moderate": 0, "high": 1, "very_high": 2}
        worst: FhszClass = "non_classified"
        worst_rank = -1
        for raw in hits[class_col].tolist():
            normalised = _CLASS_NORMALISATION.get(str(raw).strip().lower())
            if normalised is None:
                continue
            rank = order[normalised]
            if rank > worst_rank:
                worst_rank = rank
                worst = normalised
        _ = gpd  # keep import observable for type checkers
        return worst
