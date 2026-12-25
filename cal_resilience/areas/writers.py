"""Write the tract surface (proposal 0012 PR 5b, "Outputs"; ``tract_surface.md``).

From the tract results of :func:`~cal_resilience.areas.aggregate.tract_hazard_results`,
one hazard at a time, both weightings:

- ``tract_summary.csv``: one row per tract x hazard, the categories at every
  percentile for all three horizons, both weightings, the governing metric,
  coverage, scoring path and climate sampling;
- ``tract_indicators.parquet``: the long table, one row per tract x hazard x
  weighting x indicator x horizon, with the role, percentiles, coverage and the
  within-tract spread;
- ``tracts.parquet``: GeoParquet, full tract geometry and tract attributes;
- ``tracts_<hazard>.geojson``: one hazard per file, simplified geometry;
- the per-cell layer and the re-aggregation weights, copied through;
- ``README_tract_surface.md``, the sidecar.

**One hazard at a time, by structure** (proposal 0012 R13; the "Cross-hazard
consistency" principle). The summary and the long table carry hazards in rows,
never in columns; no column combines hazards; each GeoJSON holds one hazard;
``tracts.parquet`` holds no hazard at all and joins on ``tract_geoid``.
:data:`SUMMARY_COLUMNS` and :data:`INDICATOR_COLUMNS` are the whole column sets,
and the tests hold the files to them.

Every artifact carries the run id, the framework commit and the resolution
caveat: columns in the CSV, file metadata in the Parquet files, a top-level
``metadata`` member in the GeoJSON, the header of the README.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from cal_resilience.areas.aggregate import COVERAGE_FLOOR, WEIGHTINGS, tract_horizon_id
from cal_resilience.scoring.metric import EMPTY, governing_metric

#: Stated in every artifact (``tract_surface.md`` §1 and §10).
RESOLUTION_CAVEAT = (
    "Area screening on LOCA2 1/32-degree cells (~3 km), aggregated to 2020 census "
    "tracts: not street- or building-level. One hazard at a time: categories are "
    "not comparable across hazards and must not be combined."
)
METADATA_KEY = "cal_resilience"

SUMMARY_FILE = "tract_summary.csv"
SHARES_FILE = "tract_shares.csv"
EARTHQUAKE_FILE = "tract_earthquake.csv"
WATER_SHARES_FILE = "tract_water_supply.csv"
WATER_VALUES_FILE = "tract_water_supply_values.csv"
WATER_UTILITIES_FILE = "water_utilities.csv"
CONTEXT_FILE = "tract_context.csv"
CONTEXT_SOURCES_FILE = "tract_context_sources.csv"
#: HPI 3.0, under its publisher's non-commercial terms (config/area_context.yaml)
HPI_FILE = "tract_context_hpi.csv"
HPI_NOTICE_FILE = "tract_context_hpi_NOTICE.txt"
#: written beforehand by ``scripts/tract_overlays.py``, ``scripts/tract_water.py``
#: and ``scripts/tract_context.py``
SIDE_FILES = (
    SHARES_FILE,
    EARTHQUAKE_FILE,
    WATER_SHARES_FILE,
    WATER_VALUES_FILE,
    WATER_UTILITIES_FILE,
    CONTEXT_FILE,
    CONTEXT_SOURCES_FILE,
    HPI_FILE,
    HPI_NOTICE_FILE,
)
INDICATORS_FILE = "tract_indicators.parquet"
TRACTS_FILE = "tracts.parquet"
README_FILE = "README_tract_surface.md"
#: copied through from the tract-surface geography and the per-cell layer
SURFACE_FILES = ("cells.parquet", "weights_tract_cell.parquet", "weights_block_cell.parquet")
CELL_LAYER_DIR = "cell_indicators.zarr"

#: GeoJSON simplification (degrees, ~50 m) and coordinate precision (~1 m)
GEOJSON_TOLERANCE_DEG = 0.0005
GEOJSON_GRID_DEG = 1e-5

_PERCENTILES = ("p17", "p83", "p5", "p95")
_GOVERNING = (
    "governing_metric",
    "governing_also",
    "governing_value",
    "governing_likely_range",
    "governing_units",
    "governing_bands",
    "governing_current_value",
)
_STAMP_COLUMNS = ("run_id", "framework_commit")
_TRACT_ATTRIBUTES = ("county_fips", "name", "aland_m2", "awater_m2", "population", "n_cells")


def geojson_file(hazard: str) -> str:
    return f"tracts_{hazard}.geojson"


def _horizon_columns(hid: str, suffix: str) -> list[str]:
    base = f"{hid}{suffix}"
    return [base, *(f"{base}_{p}" for p in _PERCENTILES), f"{base}_agreement"]


def summary_columns(horizon_ids: Sequence[str]) -> list[str]:
    """The whole column set of ``tract_summary.csv`` and the GeoJSON properties."""
    cols = ["tract_geoid", "county_fips", "hazard_id", "scoring_path", "weighting_used"]
    for s in ("", "_area"):
        cols += [f"loca2_coverage{s or '_pop'}", f"climate_sampling{s}", f"substitutes{s}"]
        cols += [f"na_reason{s}"]
    for s in ("", "_area"):
        for hid in horizon_ids:
            cols += _horizon_columns(hid, s)
    cols.append("weighting_divergence")
    cols += list(_GOVERNING) + [f"{c}_area" for c in _GOVERNING]
    return cols + list(_STAMP_COLUMNS)


#: For the default horizons (``config/settings.yaml``); tests hold the files to it.
SUMMARY_COLUMNS = tuple(summary_columns(["baseline_1961_1990", "mid_2031_2060", "end_2070_2099"]))
#: ``tract_shares.csv``: hazards in rows, like the summary (R13).
SHARES_COLUMNS = (
    "tract_geoid",
    "county_fips",
    "hazard_id",
    "overlay_id",
    "class",
    "pop_share",
    "area_share",
    "weighting_used",
    "source_sha256",
    *_STAMP_COLUMNS,
)
#: ``tract_earthquake.csv``: the weighted uniform-hazard PGA (``areas/earthquake.py``).
EARTHQUAKE_COLUMNS = (
    "tract_geoid",
    "county_fips",
    "hazard_id",
    "pgauh_g",
    "pgauh_g_area",
    "spread_min_g",
    "spread_max_g",
    "spread_min_g_area",
    "spread_max_g_area",
    "weighting_used",
    "source_sha256",
    *_STAMP_COLUMNS,
)
#: ``tract_water_supply.csv``: shares by utility outcome (``areas/water.py``).
WATER_SHARES_COLUMNS = (
    "tract_geoid",
    "county_fips",
    "hazard_id",
    "horizon",
    "class",
    "pop_share",
    "area_share",
    "weighting_used",
    "source_sha256",
    *_STAMP_COLUMNS,
)
INDICATOR_COLUMNS = (
    "tract_geoid",
    "hazard_id",
    "weighting",
    "indicator",
    "role",
    "units",
    "horizon",
    "assessed",
    "p50",
    "p17",
    "p83",
    "p5",
    "p95",
    "ensemble_gcms",
    "category",
    "coverage_own",
    "coverage_after_substitution",
    "spread_min",
    "spread_p90",
    "spread_max",
)


@dataclass(frozen=True)
class Stamp:
    """What every artifact carries."""

    run_id: str
    framework_commit: str
    doi: str | None = None
    resolution_caveat: str = RESOLUTION_CAVEAT
    inputs: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}


def write_shares(out: Path, shares: pd.DataFrame, stamp: Stamp, sources: Mapping[str, str]) -> Path:
    """``tract_shares.csv``: the Pattern B/C shares (``areas/overlay.py``), one
    row per tract, overlay and class, each with its source layer's sha256."""
    from cal_resilience.areas.overlay import SHARE_COLUMNS

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    df = shares[list(SHARE_COLUMNS)].copy()
    df.insert(1, "county_fips", df.tract_geoid.str[2:5])
    df["source_sha256"] = df.overlay_id.map(sources)
    if df.source_sha256.isna().any():
        raise ValueError("every overlay needs its source sha256")
    df["run_id"] = stamp.run_id
    df["framework_commit"] = stamp.framework_commit
    path = out / SHARES_FILE
    df[list(SHARES_COLUMNS)].to_csv(path, index=False)
    return path


def write_earthquake(out: Path, values: pd.DataFrame, stamp: Stamp, source_sha256: str) -> Path:
    """``tract_earthquake.csv``: per tract, the population- and area-weighted
    2%-in-50-years PGA and its spread (``areas/earthquake.py``)."""
    from cal_resilience.areas.earthquake import VALUE_COLUMNS

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    df = values[list(VALUE_COLUMNS)].copy()
    df.insert(1, "county_fips", df.tract_geoid.str[2:5])
    df["source_sha256"] = source_sha256
    df["run_id"] = stamp.run_id
    df["framework_commit"] = stamp.framework_commit
    path = out / EARTHQUAKE_FILE
    df[list(EARTHQUAKE_COLUMNS)].to_csv(path, index=False)
    return path


def write_water(
    out: Path,
    shares: pd.DataFrame,
    values: pd.DataFrame,
    utilities: pd.DataFrame,
    stamp: Stamp,
    source_sha256: str,
) -> dict[str, Path]:
    """The water-supply files (``areas/water.py``): shares by utility outcome,
    the per-tract values, and one row per assessed utility and horizon."""
    from cal_resilience.areas.water import UTILITY_COLUMNS, VALUE_COLUMNS

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    written = {}
    for name, df, cols in (
        (WATER_SHARES_FILE, shares, WATER_SHARES_COLUMNS[:-3]),
        (WATER_VALUES_FILE, values, VALUE_COLUMNS),
        (WATER_UTILITIES_FILE, utilities, UTILITY_COLUMNS),
    ):
        cols = [c for c in cols if c != "county_fips"]
        d = df[cols].copy()
        if "tract_geoid" in d:
            d.insert(1, "county_fips", d.tract_geoid.str[2:5])
        d["source_sha256"] = source_sha256
        d["run_id"] = stamp.run_id
        d["framework_commit"] = stamp.framework_commit
        path = out / name
        d.to_csv(path, index=False)
        written[name] = path
    return written


def write_context(
    out: Path,
    table: pd.DataFrame,
    sources: pd.DataFrame,
    stamp: Stamp,
    lenses: Sequence = (),
) -> dict[str, Path]:
    """``tract_context.csv`` (every lens, one row per tract) and
    ``tract_context_sources.csv`` (one row per lens, with its file's sha256).

    A lens in ``lenses`` that names its own ``output_file`` (HPI 3.0, under its
    publisher's non-commercial terms) is written to that file instead, with
    its publisher's notice beside it as ``<file stem>_NOTICE.txt``, and its
    columns are left out of ``tract_context.csv``.
    """
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    own = [lens for lens in lenses if lens.output_file]
    groups = {CONTEXT_FILE: table.drop(columns=[c for x in own for c in x.output_columns])}
    for lens in own:
        groups[lens.output_file] = table[["tract_geoid", *lens.output_columns]]
    paths = {}
    for name, part in groups.items():
        df = part.copy()
        df.insert(1, "county_fips", df.tract_geoid.str[2:5])
        df["run_id"] = stamp.run_id
        df["framework_commit"] = stamp.framework_commit
        paths[name] = out / name
        df.to_csv(paths[name], index=False)
    for lens in own:
        notice = out / f"{Path(lens.output_file).stem}_NOTICE.txt"
        notice.write_text(lens.notice.strip() + "\n")
        paths[notice.name] = notice
    paths[CONTEXT_SOURCES_FILE] = out / CONTEXT_SOURCES_FILE
    sources.to_csv(paths[CONTEXT_SOURCES_FILE], index=False)
    return paths


def framework_commit() -> str:
    """``git rev-parse HEAD``, with ``-dirty`` when the tree has changes."""
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, text=True, capture_output=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{sha}-dirty" if dirty else sha


def _substitutes(meta: Mapping) -> str:
    return ";".join(
        f"{s['cell']}>{s['substitute']}:{s['km']:.2f}km" for s in meta.get("substitutes", [])
    )


def _categories(r, horizons, suffix: str) -> dict:
    hs = r.metadata.get("horizon_scores", {})
    out = {}
    for h in horizons:
        hid = tract_horizon_id(h)
        s = hs.get(h.id)
        base = f"{hid}{suffix}"
        out[base] = s["p50"] if s else "NA"
        for p in _PERCENTILES:
            out[f"{base}_{p}"] = s[p] if s else "NA"
        out[f"{base}_agreement"] = s["agreement"] if s else "na"
    return out


def _governing(r, cfg, suffix: str) -> dict:
    gm = governing_metric(r, cfg.thresholds) if r.indicator_results else EMPTY
    return {f"{k}{suffix}": v for k, v in gm.as_row().items()}


def summary_rows(pop: Sequence, area: Sequence, horizons, cfg, stamp: Stamp) -> list[dict]:
    """One row per tract for one hazard, from its population- and area-weighted
    results (aligned by tract)."""
    rows = []
    for p, a in zip(pop, area, strict=True):
        if p.facility_bldg_id != a.facility_bldg_id or p.hazard_id != a.hazard_id:
            raise ValueError("population and area results must be aligned by tract and hazard")
        row = {
            "tract_geoid": p.facility_bldg_id,
            "county_fips": p.facility_bldg_id[2:5],
            "hazard_id": p.hazard_id,
            "scoring_path": p.metadata["scoring_path"],
            "weighting_used": p.metadata["weighting_used"],
        }
        for r, s in ((p, ""), (a, "_area")):
            row[f"loca2_coverage{s or '_pop'}"] = round(r.metadata["loca2_coverage"], 4)
            row[f"climate_sampling{s}"] = r.metadata["climate_sampling"]
            row[f"substitutes{s}"] = _substitutes(r.metadata)
            row[f"na_reason{s}"] = r.metadata.get("na_reason", "")
        cp, ca = _categories(p, horizons, ""), _categories(a, horizons, "_area")
        row.update(cp)
        row.update(ca)
        row["weighting_divergence"] = any(
            cp[tract_horizon_id(h)] != ca[f"{tract_horizon_id(h)}_area"] for h in horizons
        )
        row.update(_governing(p, cfg, ""))
        row.update(_governing(a, cfg, "_area"))
        row["run_id"] = stamp.run_id
        row["framework_commit"] = stamp.framework_commit
        rows.append(row)
    return rows


def _finite(x) -> float:
    return float("nan") if x is None else float(x)


def indicator_rows(results: Iterable, horizons, cfg) -> list[dict]:
    """The long table for one hazard and weighting. An indicator below the
    coverage floor still has its rows, ``assessed = False`` and no values, so
    its coverage and spread stay visible."""
    from cal_resilience.areas.score import _AreaScorer
    from cal_resilience.gridded.engine import INDICATORS

    rows = []
    scorers: dict[str, _AreaScorer] = {}
    for r in results:
        scorer = scorers.setdefault(r.hazard_id, _AreaScorer(cfg, r.hazard_id))
        scored, reported = INDICATORS[r.hazard_id]
        got = {(ir.indicator_name, ir.horizon_id): ir for ir in r.indicator_results}
        cov = r.metadata["indicator_coverage"]
        for name, units in (*scored, *reported):
            role = "scored" if (name, units) in scored else "reported"
            for h in horizons:
                ir = got.get((name, h.id))
                sp = r.metadata["spread"][name][h.id]
                rows.append(
                    {
                        "tract_geoid": r.facility_bldg_id,
                        "hazard_id": r.hazard_id,
                        "weighting": r.metadata["weighting"],
                        "indicator": name,
                        "role": role,
                        "units": units,
                        "horizon": tract_horizon_id(h),
                        "assessed": ir is not None,
                        **{
                            p: _finite(getattr(ir, p, None))
                            for p in ("p50", "p17", "p83", "p5", "p95")
                        },
                        "ensemble_gcms": int(ir.ensemble_size or 0) if ir else 0,
                        "category": (
                            scorer.classify(name, ir.p50) if ir and role == "scored" else ""
                        ),
                        "coverage_own": round(cov[name]["own"], 4),
                        "coverage_after_substitution": round(cov[name]["after_substitution"], 4),
                        "spread_min": sp["min"],
                        "spread_p90": sp["p90"],
                        "spread_max": sp["max"],
                    }
                )
    return rows


def _meta_bytes(stamp: Stamp, **extra) -> bytes:
    return json.dumps({**stamp.as_dict(), **extra}, default=str).encode()


def _write_parquet(df: pd.DataFrame, path: Path, stamp: Stamp, **extra) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.Table.from_pandas(df, preserve_index=False)
    meta = dict(table.schema.metadata or {})
    meta[METADATA_KEY.encode()] = _meta_bytes(stamp, **extra)
    pq.write_table(table.replace_schema_metadata(meta), path)


def read_stamp(path: Path) -> dict:
    """The stamp of a Parquet or GeoJSON artifact written here."""
    path = Path(path)
    if path.suffix == ".geojson":
        return json.loads(path.read_text())["metadata"]
    import pyarrow.parquet as pq

    return json.loads(pq.read_schema(path).metadata[METADATA_KEY.encode()])


def tract_attributes(tracts_geo, weights: pd.DataFrame, tract_ids: Sequence[str]):
    """Tract geometry and attributes, no hazard: GEOID, county, name, land and
    water area, 2020 population, cells touched."""
    key = next(c for c in ("GEOID", "GEOID20", "tract_geoid") if c in tracts_geo.columns)
    by = weights.groupby("tract_geoid")
    # an unknown population stays NaN; a tract of zero residents sums to 0
    extra = pd.DataFrame({"population": by["pop"].sum(min_count=1), "n_cells": by.size()})
    g = tracts_geo.rename(
        columns={
            key: "tract_geoid",
            "COUNTYFP": "county_fips",
            "NAMELSAD": "name",
            "ALAND": "aland_m2",
            "AWATER": "awater_m2",
        }
    )
    g = g[g.tract_geoid.isin(set(tract_ids))].join(extra, on="tract_geoid")
    g["n_cells"] = g["n_cells"].fillna(0).astype(int)
    return g[["tract_geoid", *_TRACT_ATTRIBUTES, "geometry"]].sort_values("tract_geoid")


def write_geojson(summary: pd.DataFrame, tracts, path: Path, stamp: Stamp) -> None:
    """One hazard's tracts, simplified, with the summary row as properties."""
    import shapely

    if summary.hazard_id.nunique() != 1:
        raise ValueError("a tract GeoJSON holds exactly one hazard")
    g = tracts[["tract_geoid", "geometry"]].merge(summary, on="tract_geoid", how="inner")
    g = g.to_crs("EPSG:4326")
    geom = g.geometry.simplify(GEOJSON_TOLERANCE_DEG, preserve_topology=True)
    g = g.set_geometry(shapely.set_precision(geom.values, GEOJSON_GRID_DEG))
    doc = json.loads(g.to_json(na="null", drop_id=True))
    doc["metadata"] = {**stamp.as_dict(), "hazard_id": summary.hazard_id.iloc[0]}
    path.write_text(json.dumps(doc, separators=(",", ":"), allow_nan=False) + "\n")


def copy_surface(out: Path, surface_dir: Path | None, layer_root: Path | None) -> list[str]:
    """Copy the re-aggregation inputs and the per-cell layer next to the outputs."""
    copied = []
    if surface_dir is not None:
        for name in SURFACE_FILES:
            src = Path(surface_dir) / name
            if src.exists():
                shutil.copy2(src, out / name)
                copied.append(name)
    if layer_root is not None:
        dst = out / CELL_LAYER_DIR
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(layer_root, dst, ignore=shutil.ignore_patterns("_done"))
        copied.append(CELL_LAYER_DIR)
    return copied


def write_tract_surface(
    out: Path,
    results: Mapping[str, Mapping[str, Sequence]],
    horizons,
    cfg,
    stamp: Stamp,
    *,
    tracts_geo=None,
    weights: pd.DataFrame | None = None,
    surface_dir: Path | None = None,
    layer_root: Path | None = None,
) -> dict[str, Path]:
    """Write every artifact. ``results[hazard][weighting]`` is the list from
    :func:`tract_hazard_results`, for ``weighting`` in ``("pop", "area")``."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    hids = [tract_horizon_id(h) for h in horizons]
    columns = summary_columns(hids)
    written: dict[str, Path] = {}

    summaries, long_rows = [], []
    for hazard, by_w in results.items():
        if set(by_w) != set(WEIGHTINGS):
            raise ValueError(f"{hazard}: need results for both weightings {WEIGHTINGS}")
        summaries.append(
            pd.DataFrame(summary_rows(by_w["pop"], by_w["area"], horizons, cfg, stamp))
        )
        for w in WEIGHTINGS:
            long_rows += indicator_rows(by_w[w], horizons, cfg)
    summary = pd.concat(summaries, ignore_index=True)[columns]
    summary.to_csv(out / SUMMARY_FILE, index=False)
    written[SUMMARY_FILE] = out / SUMMARY_FILE

    long = pd.DataFrame(long_rows, columns=list(INDICATOR_COLUMNS))
    _write_parquet(long, out / INDICATORS_FILE, stamp, horizons=hids)
    written[INDICATORS_FILE] = out / INDICATORS_FILE

    if tracts_geo is not None and weights is not None:
        tracts = tract_attributes(tracts_geo, weights, summary.tract_geoid.unique())
        tracts.to_parquet(out / TRACTS_FILE, index=False)
        _restamp_geoparquet(out / TRACTS_FILE, stamp)
        written[TRACTS_FILE] = out / TRACTS_FILE
        for hazard in results:
            path = out / geojson_file(hazard)
            write_geojson(summary[summary.hazard_id == hazard], tracts, path, stamp)
            written[path.name] = path

    for name in copy_surface(out, surface_dir, layer_root):
        written[name] = out / name
    for name in SIDE_FILES:
        if (out / name).exists():
            written[name] = out / name
    readme = out / README_FILE
    readme.write_text(readme_text(stamp, hids, sorted(written), list(results)))
    written[README_FILE] = readme
    return written


def _restamp_geoparquet(path: Path, stamp: Stamp) -> None:
    """Add the stamp to a GeoParquet file's metadata, keeping its ``geo`` key."""
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    meta = dict(table.schema.metadata or {})
    meta[METADATA_KEY.encode()] = _meta_bytes(stamp)
    pq.write_table(table.replace_schema_metadata(meta), path)


def readme_text(stamp: Stamp, horizon_ids: Sequence[str], files: Sequence[str], hazards) -> str:
    h0, h1, h2 = horizon_ids
    lines = [
        "# Cal-Resilience tract surface",
        "",
        f"- Run: `{stamp.run_id}`",
        f"- Framework commit: `{stamp.framework_commit}`",
        *([f"- DOI: {stamp.doi}"] if stamp.doi else []),
        f"- Hazards: {', '.join(f'`{h}`' for h in hazards)}",
        "",
        f"> {stamp.resolution_caveat}",
        "",
        "Method: `docs/methods/tract_surface.md`. Every indicator is computed per LOCA2",
        "cell and per run, weighted to the tract, then scored with the facility bands",
        "unchanged. Categories are worst-of that hazard's scored indicators, and every",
        "category carries its governing metric (`governing_*`).",
        "",
        "## Files",
        "",
        *[f"- `{f}`" for f in files],
        "",
        "## Reading the summary",
        "",
        f"- One row per tract and hazard. Horizons: `{h0}` (historical), `{h1}` and",
        f"  `{h2}` (SSP3-7.0). Each has its median category, the likely range",
        "  (`_p17` / `_p83`), the very likely range (`_p5` / `_p95`) and the ensemble",
        "  agreement.",
        "- Unsuffixed columns are population-weighted (primary); `_area` columns are",
        "  area-weighted. `weighting_divergence` is true when the two medians differ at",
        "  any horizon, including when one is NA.",
        f"- `loca2_coverage_pop` / `_area`: the tract's weight on cells with data. Below "
        f"{COVERAGE_FLOOR}",
        "  a masked cell takes its nearest land cell within one ring (~3 km), shown in",
        "  `climate_sampling` and `substitutes` (`cell>substitute:distance`). If that",
        "  does not reach the floor, the tract is NA (`outside_loca2_land_mask`), never",
        '  "low".',
        "- `scoring_path`: `compound_only` for wildfire, which at a tract is the compound",
        "  fire-weather indicator alone; the building fire-zone and 0-500 m terms do not",
        "  apply.",
        "",
        "## Spread within the tract (`tract_indicators.parquet`)",
        "",
        "Per indicator and horizon: the minimum, maximum and weighted 90th percentile of",
        "the tract's per-cell ensemble medians, over cells with data holding at least 1%",
        "of the weight. Each weighting's spread uses its own weights, so the population",
        "and area spreads differ on purpose: a large gap means the extremes sit where few",
        "people live. The spread is reported, never scored.",
        "",
        *(
            [
                "## Hazard-zone shares (`tract_shares.csv`)",
                "",
                "One row per tract, overlay and class: the share of the tract's residents",
                "(`pop_share`) and land (`area_share`) in each class of a mapped hazard layer",
                "(CAL FIRE FHSZ, CGS tsunami, FEMA NFHL, NOAA sea-level-rise extents, USGS NSHM",
                "ground shaking). Overlapping zones count once, in the worse class; `unmapped`",
                "is land the layer does not cover, never outside the hazard.",
                "Shares are reported, never scored: no category is derived from them.",
                "FHSZ caveat: the layer pairs the 2024 SRA maps (very high, high, moderate)",
                "with the 2011 LRA layer (very high only), so in local responsibility areas",
                "`non_classified` includes land newer LRA maps class high or moderate.",
                "Flood (`nfhl`): `sfha_coastal_v` (V, VE) and `sfha_riverine_a` (every A zone)",
                "are the Special Flood Hazard Area; `undetermined_d` is zone D (studied, hazard",
                "undetermined); `mapped_outside_sfha` is inside an effective FIRM panel but none",
                "of those; `unmapped` is outside every panel. The mapped share is one minus",
                "`unmapped`. The 0.2%-annual-chance zone is not separated.",
                "Sea-level rise (`slr`): `first_connected_<k>ft` is land NOAA's ocean-connected",
                "extent first reaches at k ft above today's mean higher high water (MHHW); the",
                "share reached at k ft or lower is the sum of the classes up to k.",
                "`not_connected_10ft` is outside the 10 ft extent. Fractions exclude today's",
                "MHHW extent (open water, tidal flats); a block almost wholly inside it is",
                "`below_mhhw_today`. No projection is attached, and buildings use a different",
                "method (elevation against an OPC projection), so the two do not match.",
                "Earthquake (`nshm_pga`): the share in each building band of the 2%-in-50-years",
                "uniform-hazard PGA (below 0.10 g, 0.10-0.40 g, 0.40 g and above).",
                "",
            ]
            if SHARES_FILE in files
            else []
        ),
        *(
            [
                "## Earthquake ground shaking (`tract_earthquake.csv`)",
                "",
                "`pgauh_g` is the 2%-in-50-years uniform-hazard PGA (g, site class BC, about a",
                "2,475-year return period) from the USGS 2018 NSHM gridded hazard curves,",
                "weighted by residents; `pgauh_g_area` by land; the spread is the lowest and",
                "highest block value carrying weight. Buildings are scored on the ASCE 7-22",
                "design PGA (`pgam`), which caps the uniform-hazard value near major faults, so",
                "a tract there reads higher than its buildings. Reported, never scored.",
                "",
            ]
            if EARTHQUAKE_FILE in files
            else []
        ),
        *(
            [
                "## Water supply (`tract_water_supply*.csv`, `water_utilities.csv`)",
                "",
                "A tract is served by several water utilities, or by none, so it gets a",
                "distribution, not a category. Each 2020 block goes to the drinking-water",
                "service area (SWRCB SABL, then DWR i07 small systems) at its representative",
                "point; each utility is assessed once with the building method.",
                "`tract_water_supply.csv`: per horizon, the share of residents (`pop_share`)",
                "and land (`area_share`) whose utility is `high`, `medium` or `low`, or not",
                "assessed: `mapping_in_progress`, `not_modelled`, `no_reliable_match` (the",
                "building NA groups), `unscored` (mapped, but the model returned no value) or",
                "`no_service_area` (self-supplied or domestic wells, most likely).",
                "`tract_water_supply_values.csv`: the assessed, surface-runoff and groundwater",
                "shares of residents, the largest utility, and a runoff deficit (fraction of",
                "total supply, `deficit_p17`/`_p50`/`_p83` over GCMs) averaged over residents",
                "of utilities scored on runoff, only where they are at least half the tract.",
                "`water_utilities.csv`: one row per utility and horizon. Reported, never scored.",
                "",
            ]
            if WATER_SHARES_FILE in files
            else []
        ),
        *(
            [
                "## Vulnerability context (`tract_context.csv`)",
                "",
                "Published vulnerability lenses, joined unchanged on the 2020 tract GEOID:",
                "CalEnviroScreen 5.0 (`ces5_*`), the 2026 SB 535 designation (`sb535_2026_*`),",
                "CDC/ATSDR SVI 2022 (`svi2022_*`) and ACS 2020-2024 5-year table B03002",
                "(`acs5_*`: counts and margins of error unchanged, with each group's",
                "share and its margin of error, and for every estimate its coefficient of",
                "variation `<group>_cv` and `<group>_reliability`: high (CV up to 0.12),",
                "medium (up to 0.40), low, or zero_estimate). `<lens>_listed` is false where the",
                "publisher lists no row for the tract; its columns are then blank. SB 535 lists",
                "only designated tracts, so `sb535_2026_dac` is false elsewhere.",
                "`tract_context_sources.csv` gives each lens's publisher, release, licence and",
                "file sha256. No lens is preferred, combined with a hazard, used as a weight or",
                "used to rank, and the framework builds no index of its own. Published critiques",
                "of CalEnviroScreen are stated, not adjudicated (`docs/methods/tract_surface.md`",
                "§9). The ACS race and ethnicity columns are research context; how they are",
                "used is the user's responsibility.",
                "",
                "SVI source: Centers for Disease Control and Prevention / Agency for Toxic",
                "Substances and Disease Registry / Geospatial Research, Analysis, and Services",
                "Program. CDC/ATSDR Social Vulnerability Index 2022 Database California. Its use",
                "here does not imply endorsement by CDC, ATSDR, HHS or the United States",
                "Government.",
                "",
                "CalEnviroScreen 5.0: California Office of Environmental Health Hazard",
                "Assessment (OEHHA). SB 535 Disadvantaged Communities 2026: California",
                "Environmental Protection Agency (CalEPA), published by OEHHA. Both are State",
                "of California public-domain data, provided as is. Their use here does not",
                "imply endorsement by CalEPA, OEHHA or the State of California.",
                "",
            ]
            if CONTEXT_FILE in files
            else []
        ),
        *(
            [
                f"## California Healthy Places Index 3.0 (`{HPI_FILE}`)",
                "",
                "HPI 3.0 scores and percentiles (`hpi3_*`), overall and for its eight policy",
                "action areas, carried unchanged from the Public Health Alliance of Southern",
                "California's file on 2020 tracts. HPI 3.0 is built on 2010 tracts; the 2020",
                "values are the publisher's own crosswalk, not the framework's. Redistributed",
                "with the publisher's written consent, as context only.",
                "",
                "**This file is not covered by the licence of the rest of this dataset.** It",
                "is under the publisher's terms: non-commercial use only, with attribution.",
                f"`{HPI_NOTICE_FILE}` gives the citation, the copyright notice and the terms.",
                "Use does not imply endorsement by the Public Health Alliance of Southern",
                "California.",
                "",
            ]
            if HPI_FILE in files
            else []
        ),
        "## Do not",
        "",
        "- combine hazards, or rank tracts across hazards: one hazard per file, no",
        "  cross-hazard columns, by design;",
        "- read ~3 km values as street level;",
        "- read a tract value as any one building's value.",
        "",
        "Re-aggregate to other boundaries from `cell_indicators.zarr` and the",
        "`weights_*.parquet` files.",
        "",
    ]
    return "\n".join(lines)


def assert_one_hazard_per_column(columns: Iterable[str], hazards: Iterable[str]) -> None:
    """No column names a hazard or combines hazards (proposal 0012 R13)."""
    bad = [
        c
        for c in columns
        if any(h in c for h in hazards)
        or any(
            w in c for w in ("composite", "overall", "multi_hazard", "all_hazard", "worst_hazard")
        )
    ]
    if bad:
        raise AssertionError(f"cross-hazard columns: {bad}")


__all__ = [
    "EARTHQUAKE_COLUMNS",
    "INDICATOR_COLUMNS",
    "RESOLUTION_CAVEAT",
    "SHARES_COLUMNS",
    "SUMMARY_COLUMNS",
    "WATER_SHARES_COLUMNS",
    "Stamp",
    "assert_one_hazard_per_column",
    "framework_commit",
    "geojson_file",
    "indicator_rows",
    "read_stamp",
    "summary_columns",
    "summary_rows",
    "write_context",
    "write_earthquake",
    "write_shares",
    "write_tract_surface",
    "write_water",
]
