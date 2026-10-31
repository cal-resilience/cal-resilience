"""California county choropleth of per-hazard exposure (proposal 0006 capability 4).

The tabular roll-ups in :mod:`cal_resilience.analytics.spi_summary` answer "how
many facilities score ``high`` on each hazard, grouped by county." This module
puts *one* of those hazard columns on a map: a California county choropleth of
the **percent of a county's facilities that score ``high``** on a single chosen
hazard.

**One hazard per map, never a composite.** A choropleth shades each county by a
single scalar, so it must show exactly one hazard's ``%high`` — cal-resilience
does not assert a composite multi-hazard score ("Cross-hazard
consistency"), and a blended "county risk index" would be exactly that. The
command therefore *requires* ``--hazard``; there is no all-hazard map. This is
the same discipline the tabular roll-ups and the site-screening ranking follow.

**County boundaries are fetched lazily.** The Census Cartographic Boundary
counties are downloaded once and cached under ``data/interim/`` (gitignored);
the fetch and the geopandas/matplotlib imports live inside the render functions,
never at module import, so importing this module (and the CLI) stays cheap and
network-free. The pure join/aggregation helpers (:func:`county_pct_high`,
:func:`feature_collection`, :func:`join_report`) need neither geopandas nor the
network and carry the tested logic.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from cal_resilience.analytics.spi_summary import DistributionRow

log = logging.getLogger(__name__)

# US Census 2023 Cartographic Boundary counties (1:500k), a small, license-clean
# source. STATEFP "06" is California. Cached once under data/interim/.
CENSUS_COUNTY_ZIP_URL = "https://www2.census.gov/geo/tiger/GENZ2023/shp/cb_2023_us_county_500k.zip"
CALIFORNIA_STATEFP = "06"
DEFAULT_CACHE = Path("data/interim/ca_counties.geojson")

# The group label spi_summary emits for facilities with no county string; it
# cannot be placed on the map and is dropped (with a log line), never blended in.
_UNKNOWN_COUNTY = "(unknown county)"


def normalize_county(name: str) -> str:
    """Canonicalize a county name for joining across sources.

    SPI carries upper-case names like ``"SAN DIEGO"``; the Census layer carries
    title-case ``"San Diego"`` (and sometimes a ``" County"`` suffix). Normalize
    to upper-case, strip a trailing ``" COUNTY"``, and collapse internal
    whitespace so the two join cleanly.
    """
    n = (name or "").strip().upper()
    if n.endswith(" COUNTY"):
        n = n[: -len(" COUNTY")].strip()
    return " ".join(n.split())


@dataclass(frozen=True)
class CountyHazardCell:
    """One county's ``%high`` for the chosen hazard — the map-ready unit."""

    county: str  # the county string as it appears in the assessment
    normalized: str  # normalize_county(county), the join key
    hazard: str
    total: int
    n_high: int
    pct_high: float


def county_pct_high(rows: Iterable[DistributionRow], hazard: str) -> list[CountyHazardCell]:
    """Reduce ``distribution(by="county")`` rows to one ``%high`` cell per county.

    ``rows`` must be the output of
    :func:`cal_resilience.analytics.spi_summary.distribution` with ``by="county"``.
    Selects the single chosen ``hazard`` (raising ``ValueError`` if that hazard is
    not present, listing what is), drops the ``(unknown county)`` group (logged),
    and returns one :class:`CountyHazardCell` per remaining county, sorted by name.
    Does **not** combine hazards — a choropleth shows one hazard, never a blend.
    """
    rows = list(rows)
    matched = [r for r in rows if r.hazard == hazard]
    if not matched:
        available = sorted({r.hazard for r in rows})
        raise ValueError(f"hazard {hazard!r} not in assessment; available hazards: {available}")
    cells: list[CountyHazardCell] = []
    for r in sorted(matched, key=lambda x: x.group):
        if r.group == _UNKNOWN_COUNTY:
            log.info(
                "county-map: dropping %d facility(ies) with no county (cannot be mapped)",
                r.total,
            )
            continue
        cells.append(
            CountyHazardCell(
                county=r.group,
                normalized=normalize_county(r.group),
                hazard=hazard,
                total=r.total,
                n_high=r.count("high"),
                pct_high=r.pct("high"),
            )
        )
    return cells


@dataclass(frozen=True)
class JoinReport:
    """Result of joining the per-county cells to a set of boundary names."""

    matched: list[CountyHazardCell]
    unmatched_counties: list[str]  # assessment counties with no boundary polygon


def join_report(cells: Iterable[CountyHazardCell], boundary_norms: Iterable[str]) -> JoinReport:
    """Split ``cells`` into those matching a boundary polygon and those not.

    ``boundary_norms`` is the set of :func:`normalize_county` names available in
    the boundary layer. Counties in the assessment with no matching polygon are
    collected in ``unmatched_counties`` (and logged by the caller) rather than
    dropped silently.
    """
    available = set(boundary_norms)
    matched: list[CountyHazardCell] = []
    unmatched: list[str] = []
    for cell in cells:
        if cell.normalized in available:
            matched.append(cell)
        else:
            unmatched.append(cell.county)
    return JoinReport(matched=matched, unmatched_counties=unmatched)


def feature_collection(
    cells: Iterable[CountyHazardCell],
    geometries: Mapping[str, dict],
) -> dict:
    """Build a GeoJSON ``FeatureCollection`` — one feature per *matched* county.

    ``geometries`` maps a :func:`normalize_county` name to a GeoJSON geometry
    dict (as produced from the boundary layer). Each matched county becomes one
    feature carrying ``pct_high`` (rounded), ``n_high``, ``n_facilities``,
    ``county``, and ``hazard`` properties. Counties with no geometry are logged
    and omitted (they carry no place on the map). Pure — needs neither geopandas
    nor the network — so it is the unit under test for the export path.
    """
    features: list[dict] = []
    unmatched: list[str] = []
    for cell in cells:
        geom = geometries.get(cell.normalized)
        if geom is None:
            unmatched.append(cell.county)
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "county": cell.county,
                    "hazard": cell.hazard,
                    "pct_high": round(cell.pct_high, 1),
                    "n_high": cell.n_high,
                    "n_facilities": cell.total,
                },
            }
        )
    if unmatched:
        log.warning(
            "county-map: %d county(ies) had no boundary polygon and were dropped: %s",
            len(unmatched),
            ", ".join(sorted(unmatched)),
        )
    return {"type": "FeatureCollection", "features": features}


# --------------------------------------------------------------------------- #
# Boundary loading + rendering — lazy, geopandas/matplotlib, kept off the import
# path. Not exercised by the unit tests (no network, no PNG rasterization there).
# --------------------------------------------------------------------------- #
def load_ca_counties(
    *,
    cache_path: Path = DEFAULT_CACHE,
    url: str = CENSUS_COUNTY_ZIP_URL,
):  # pragma: no cover - network + geopandas, exercised only in the live command
    """Load California county polygons, caching under ``data/interim/``.

    Fetches the Census county boundary zip once (to the cache directory), filters
    to California (``STATEFP == "06"``), adds a ``county_norm`` join column, and
    caches the result as GeoJSON. Subsequent calls read the cache. Returns a
    GeoDataFrame. Imports geopandas lazily so the module import stays cheap.
    """
    import geopandas as gpd

    cache_path = Path(cache_path)
    if cache_path.exists():
        gdf = gpd.read_file(cache_path)
        if "county_norm" not in gdf.columns:
            gdf["county_norm"] = gdf["NAME"].map(normalize_county)
        return gdf

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    zip_path = cache_path.parent / "cb_2023_us_county_500k.zip"
    if not zip_path.exists():
        import urllib.request

        log.info("county-map: fetching county boundaries from %s", url)
        urllib.request.urlretrieve(url, zip_path)  # fixed census URL

    gdf = gpd.read_file(f"zip://{zip_path}")
    ca = gdf[gdf["STATEFP"] == CALIFORNIA_STATEFP].copy()
    ca["county_norm"] = ca["NAME"].map(normalize_county)
    ca.to_file(cache_path, driver="GeoJSON")
    log.info("county-map: cached %d California county polygons to %s", len(ca), cache_path)
    return ca


def _geometries_from_gdf(gdf) -> dict[str, dict]:  # pragma: no cover - needs geopandas
    """Map ``county_norm`` → GeoJSON geometry dict from a boundary GeoDataFrame."""
    from shapely.geometry import mapping

    return {row.county_norm: mapping(row.geometry) for row in gdf.itertuples()}


def render_choropleth(
    gdf,
    cells: Iterable[CountyHazardCell],
    *,
    hazard: str,
    horizon: str,
    output: Path,
) -> None:  # pragma: no cover - matplotlib rasterization, exercised in the live command
    """Render a PNG choropleth of ``%high`` by county onto ``output``.

    All California counties are drawn in a light neutral fill; counties with
    assessment data are overlaid, shaded by ``pct_high`` on a 0-100 sequential
    ramp with a colorbar. Counties without data stay neutral (honest absence).
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    pct_by_norm = {c.normalized: c.pct_high for c in cells}
    gdf = gdf.copy()
    gdf["pct_high"] = gdf["county_norm"].map(pct_by_norm)

    fig, ax = plt.subplots(figsize=(8, 10))
    gdf.plot(ax=ax, color="#eeeeee", edgecolor="#999999", linewidth=0.4)
    has_data = gdf[gdf["pct_high"].notna()]
    if not has_data.empty:
        has_data.plot(
            ax=ax,
            column="pct_high",
            cmap="OrRd",
            edgecolor="#555555",
            linewidth=0.4,
            legend=True,
            vmin=0,
            vmax=100,
            legend_kwds={"label": f"% facilities scoring high — {hazard}", "shrink": 0.5},
        )
    ax.set_title(f"{hazard} — % high by county ({horizon} horizon)")
    ax.axis("off")
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=150, bbox_inches="tight")
    plt.close(fig)


@dataclass(frozen=True)
class CountyMapResult:
    """Outcome of a rendered/exported county map."""

    output: Path
    format: str  # "png" or "geojson"
    n_matched: int
    unmatched_counties: list[str]


def render_county_map(
    rows: Iterable[DistributionRow],
    *,
    hazard: str,
    horizon: str,
    output: Path,
    cache_path: Path = DEFAULT_CACHE,
    boundary_url: str = CENSUS_COUNTY_ZIP_URL,
) -> CountyMapResult:  # pragma: no cover - orchestrates the lazy geo path
    """End-to-end: reduce rows to per-county ``%high``, join to boundaries, write.

    Writes a GeoJSON ``FeatureCollection`` when ``output`` ends in ``.geojson``,
    otherwise a PNG choropleth. Logs any assessment counties that had no boundary
    polygon. Raises ``ValueError`` (via :func:`county_pct_high`) if ``hazard`` is
    absent from the assessment.
    """
    output = Path(output)
    cells = county_pct_high(rows, hazard)
    gdf = load_ca_counties(cache_path=cache_path, url=boundary_url)

    report = join_report(cells, set(gdf["county_norm"]))
    if report.unmatched_counties:
        log.warning(
            "county-map: %d assessment county(ies) had no boundary match: %s",
            len(report.unmatched_counties),
            ", ".join(sorted(report.unmatched_counties)),
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    if output.suffix.lower() == ".geojson":
        geometries = _geometries_from_gdf(gdf)
        collection = feature_collection(cells, geometries)
        output.write_text(json.dumps(collection), encoding="utf-8")
        fmt = "geojson"
    else:
        render_choropleth(gdf, report.matched, hazard=hazard, horizon=horizon, output=output)
        fmt = "png"

    return CountyMapResult(
        output=output,
        format=fmt,
        n_matched=len(report.matched),
        unmatched_counties=report.unmatched_counties,
    )
