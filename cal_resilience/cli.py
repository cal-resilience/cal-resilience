"""Command-line entry points.

The CLI is intentionally thin — every command is a one-to-three line
wrapper around a function defined elsewhere in the package. This keeps
the commands testable via the Python API and makes the shell interface a
matter of presentation only.

Commands:

* ``geocode``  — address → lat/lon for every facility in a workbook.
* ``assess``   — run the full hazard pipeline on a geocoded portfolio.
* ``screen-sites`` — rank candidate sites by climate risk (point-based).
* ``summarize`` — print a terse overview of a saved assessment CSV.
"""

# ruff: noqa: B008  # Typer expects typer.Option(...) in argument defaults.

from __future__ import annotations

import logging
from pathlib import Path

import typer

from cal_resilience import load_config
from cal_resilience.pipeline import Pipeline
from cal_resilience.portfolio.geocoder import (
    CascadeGeocoder,
    MapboxGeocoder,
    NominatimGeocoder,
    geocode_portfolio,
)
from cal_resilience.portfolio.loader import load_property_list
from cal_resilience.portfolio.resolve import resolve_default_scope
from cal_resilience.portfolio.schema import Facility, Portfolio
from cal_resilience.scoring.excel_writer import DEFAULT_MAX_FACILITY_SHEETS
from cal_resilience.utils.logging import configure_logging

app = typer.Typer(
    help=(
        "Cal Resilience — climate and natural-hazard resilience screening "
        "for California building portfolios, built on Cal-Adapt and "
        "California's 5th Climate Change Assessment."
    )
)
log = logging.getLogger(__name__)


@app.command()
def geocode(
    input: Path = typer.Option(
        ...,
        "--input",
        "-i",
        help="Path to a California building-portfolio workbook (.xlsx) in the "
        "property-list format (see cal_resilience.portfolio.loader).",
    ),
    output: Path = typer.Option(..., "--output", "-o", help="Output Parquet path"),
    cache_path: Path | None = typer.Option(
        Path("data/interim/geocode_cache.parquet"),
        "--cache",
        help="Geocode cache path (Parquet)",
    ),
    manual_coordinates: Path | None = typer.Option(
        Path("data/raw/manual_coordinates.yaml"),
        "--manual-coordinates",
        help="YAML file of bldg_id → lat/lon overrides. Set to an empty string "
        "or a non-existent path to skip.",
    ),
    provider: str = typer.Option(
        "nominatim",
        "--provider",
        help="Geocoding provider: 'nominatim' (free, default), 'mapbox' "
        "(paid, requires MAPBOX_TOKEN or MAPBOX_ACCESS_TOKEN env var), or "
        "'cascade' (Nominatim primary, Mapbox fallback for the addresses "
        "Nominatim cannot resolve).",
    ),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Geocode a building-portfolio workbook (property-list format)."""
    configure_logging(log_level)
    portfolio = load_property_list(input)
    log.info("loaded %d facilities from %s", len(portfolio), input)
    provider_key = provider.strip().lower()
    if provider_key == "nominatim":
        geocoder = NominatimGeocoder(user_agent="cal-resilience-cli")
    elif provider_key == "mapbox":
        geocoder = MapboxGeocoder()
    elif provider_key == "cascade":
        geocoder = CascadeGeocoder(
            [NominatimGeocoder(user_agent="cal-resilience-cli"), MapboxGeocoder()]
        )
    else:
        raise typer.BadParameter(
            f"unknown provider {provider!r}; use 'nominatim', 'mapbox', or 'cascade'"
        )
    geocoded = geocode_portfolio(
        portfolio,
        geocoder,
        cache_path=cache_path,
        manual_coordinates_path=manual_coordinates,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    geocoded.to_parquet(output)
    typer.echo(f"wrote {output}")


@app.command()
def assess(
    portfolio_spec: str | None = typer.Option(
        None,
        "--portfolio",
        "-p",
        help="Portfolio source: 'spi' (DGS State Property Inventory, "
        "the primary source, requires --agency), or a filesystem path to a "
        "portfolio file (a geocoded Parquet, or a .csv/.geojson/.xlsx "
        "locations file). Optional: when --agency is provided without "
        "--portfolio, defaults to 'spi'.",
    ),
    agency: str | None = typer.Option(
        None,
        "--agency",
        help="Agency banner name (e.g. CDCR, DSH, CSU, UC, Caltrans) "
        "or literal SPI Agency string. Banner names resolve to all member "
        "institutions via config/agency_groups.yaml; literal strings use "
        "case-insensitive substring matching. Required for --portfolio spi.",
    ),
    scenario: str = typer.Option("ssp3-7.0", "--scenario", "-s"),
    output: Path = typer.Option(..., "--output", "-o", help="Output workbook .xlsx"),
    summary_csv: Path | None = typer.Option(None, "--summary-csv"),
    max_facility_sheets: int = typer.Option(
        DEFAULT_MAX_FACILITY_SHEETS,
        "--max-facility-sheets",
        help="Omit per-facility workbook sheets above this many facilities, writing "
        "only the summary sheets (the omission is stated in Portfolio Summary). "
        "0 disables the cap. Statewide produced 26,209 sheets in a 72 MB file that "
        "is impractical to open; the summary CSV carries every facility.",
    ),
    water_supply_csv: Path | None = typer.Option(
        None,
        "--water-supply-csv",
        help="Write the water-supply source-attribution table (PWSID / utility / "
        "modelled basins + shares, B2 + B1 scores, groundwater band, unassessed "
        "imports, and not-assessed reasons). Only meaningful with "
        "--hazard water_supply_drought.",
    ),
    geojson: Path | None = typer.Option(None, "--geojson"),
    hazard_metrics_csv: Path | None = typer.Option(
        None,
        "--hazard-metrics-csv",
        help="Write every indicator behind every hazard: one row per (facility, "
        "hazard, indicator) at the service-life horizon, with its value, likely "
        "range, units, the bands it is classified against, the category it alone "
        "gives, its current value, and whether it set the hazard's category.",
    ),
    indicators_csv: Path | None = typer.Option(
        None,
        "--indicators-csv",
        help="Write the RAW indicator values behind every score: one row per "
        "(facility, hazard, indicator, horizon) with value, units, the 17/50/83 "
        "and 5/95 brackets, ensemble size/mean/std, and the provenance dict as "
        "JSON. The scores alone do not let a reader check the numbers.",
    ),
    off_grid_csv: Path | None = typer.Option(
        None,
        "--off-grid-csv",
        help="Write the off-grid crosswalk: which facilities sit on a LOCA2 "
        "cell with no data, whether a substitute cell was used and how far away, "
        "and which hazards were affected. The summary CSV also carries a "
        "per-hazard climate_sampling column (#210).",
    ),
    off_grid_substitutes: Path | None = typer.Option(
        Path("data/interim/off_grid_substitutes.yaml"),
        "--off-grid-substitutes",
        help="Off-grid census written by scripts/prefetch_cal_adapt.py. A "
        "facility whose LOCA2 cell has no data (a coordinate over water) is "
        "sampled from the substitute cell named here -- the same one the "
        "prefetch warmed. Without it the assessment re-searches live and "
        "cache-misses every spec for that cell. Missing file is fine (#199).",
    ),
    template_path: Path | None = typer.Option(
        None,
        "--template",
        help="Path to the LEED v5 D+C Climate Resilience Assessment template "
        "workbook (.xlsx). Required to preserve the exact template layout; "
        "omit for the minimal fallback sheets.",
    ),
    hazards: list[str] | None = typer.Option(
        None, "--hazard", "-h", help="Limit to these hazard ids (repeatable)"
    ),
    no_geocode: bool = typer.Option(
        False,
        "--no-geocode",
        help="For a user locations file (.csv/.geojson/.xlsx): do not "
        "geocode address-only rows. Rows without coordinates are then "
        "excluded from assessment. Ignored for spi/parquet sources.",
    ),
    enrich_from_spi: bool = typer.Option(
        False,
        "--enrich-from-spi",
        help="Fill Section-1 Tier 2 record fields (year_built, "
        "gross_floor_area_sf) from each facility's SPI/Tier 1 record, with a "
        "medium-confidence provenance badge. Explicit --template Tier 2 records "
        "win; LEED columns 5-7 are unaffected (detail-driven only).",
    ),
    workers: int = typer.Option(
        1,
        "--workers",
        "-j",
        min=1,
        help="Assess facilities across this many processes. Default 1 (serial). "
        "Output is identical either way — rows keep portfolio order. Workers are "
        "isolated: each rebuilds its own data sources (so in-process patches or "
        "mocks do not reach them) and loads its own copy of the offline overlay "
        "caches, so size the pool against RAM, not just cores.",
    ),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Run the hazard assessment pipeline on a geocoded portfolio.

    Portfolio source and scope resolve through the shared config
    defaults (``config/portfolio.yaml``): ``--portfolio`` overrides the
    source, ``--agency`` scopes it, and ``default_portfolio`` (SPI)
    fills in the source when only ``--agency`` is given.

    If neither ``--portfolio`` nor ``--agency`` is provided and no
    ``default_agency`` is configured, the command prints a helpful
    agency menu and exits without running anything, to keep users from
    accidentally launching a 26K-facility EC2-scale operation.
    """
    configure_logging(log_level)
    cfg = load_config()
    portfolio_spec, agency = resolve_default_scope(portfolio_spec, agency, cfg)
    if portfolio_spec is None:
        _print_no_scope_prompt()
        raise typer.Exit(code=1)
    portfolio = _resolve_portfolio(portfolio_spec, agency=agency, geocode=not no_geocode)
    log.info("assessing %d facilities", len(portfolio))

    pipeline = Pipeline(cfg)
    assessment = pipeline.assess_portfolio(
        portfolio,
        scenario=scenario,
        hazards=hazards,
        enrich_from_spi=enrich_from_spi,
        workers=workers,
        substitutes_path=off_grid_substitutes,
    )
    # Print BEFORE the writers, so a failure writing an artefact still leaves
    # the diagnostic block in the log.
    for line in assessment.run_summary().splitlines():
        typer.echo(line)
    assessment.to_leed_workbook(
        output,
        template_path=template_path,
        max_facility_sheets=max_facility_sheets or None,
    )
    if summary_csv is not None:
        assessment.to_summary_csv(summary_csv)
    if water_supply_csv is not None:
        assessment.to_water_supply_csv(water_supply_csv)
    if off_grid_csv is not None:
        assessment.to_off_grid_csv(off_grid_csv)
    if indicators_csv is not None:
        assessment.to_indicators_csv(indicators_csv)
    if hazard_metrics_csv is not None:
        assessment.to_hazard_metrics_csv(hazard_metrics_csv)
    if geojson is not None:
        assessment.to_geojson(geojson)

    typer.echo(
        f"assessment complete: {len(assessment.facilities)} facilities, "
        f"{len(assessment.skipped)} skipped, {len(assessment.failures)} failures"
    )


def _print_no_scope_prompt() -> None:
    """Print the agency menu shown when assess is called without
    --portfolio or --agency. Saves users from accidentally launching
    a statewide 26K-facility run."""
    typer.echo(
        "No --portfolio or --agency specified. SPI contains 107 agencies; "
        "running all of them is typically a v0.2 EC2-scale operation."
    )
    typer.echo("")
    typer.echo("Try one of:")
    typer.echo('  --agency "DSH"      (5 hospitals, ~10 minutes)')
    typer.echo('  --agency "CDCR"     (25+ institutions, ~40 minutes)')
    typer.echo('  --agency "CSU"      (23 campuses, ~2 hours)')
    typer.echo('  --agency "UC"       (~71 cells, ~2 hours)')
    typer.echo('  --agency "JUDICIAL COUNCIL OF CALIFORNIA"  (~118 facilities, ~2.3 hours)')
    typer.echo("  --portfolio spi --agency <NAME>  (explicit form)")
    typer.echo(
        "  --portfolio /path/to/portfolio.csv  (your own locations file: csv/geojson/xlsx/parquet)"
    )
    typer.echo("")
    typer.echo("To list all 107 SPI agencies:")
    typer.echo("  cal-resilience list-agencies")
    typer.echo("")
    typer.echo("To see Studio Lab tractability per agency:")
    typer.echo("  cal-resilience list-agencies --tractability")


def _resolve_portfolio(spec: str, *, agency: str | None, geocode: bool = True) -> Portfolio:
    """Resolve a polymorphic ``--portfolio`` value to a Portfolio.

    Thin CLI wrapper over
    :func:`cal_resilience.portfolio.resolve.resolve_portfolio` — the
    shared resolver (spi, or a file path in Parquet, CSV, GeoJSON, or
    Excel) used by both this CLI and the prefetch script. This wrapper
    only translates :class:`PortfolioResolutionError` into
    ``typer.BadParameter`` so the shell surface stays friendly.
    """
    from cal_resilience.portfolio.resolve import (
        PortfolioResolutionError,
        resolve_portfolio,
    )

    try:
        return resolve_portfolio(spec, agency=agency, geocode=geocode)
    except PortfolioResolutionError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _candidate_portfolio(lat: float, lon: float, name: str | None) -> Portfolio:
    """Build a one-facility Portfolio for a single lat/lon candidate site."""
    label = name or "candidate"
    facility = Facility(
        bldg_id=label,
        bldg_name=label,
        address="(coordinate candidate)",
        city="(coordinate candidate)",
        county="(coordinate candidate)",
        latitude=lat,
        longitude=lon,
    )
    return Portfolio(facilities=[facility], source="screen-sites")


@app.command("screen-sites")
def screen_sites(
    lat: float | None = typer.Option(None, "--lat", help="Latitude of a single candidate site."),
    lon: float | None = typer.Option(None, "--lon", help="Longitude of a single candidate site."),
    name: str | None = typer.Option(None, "--name", help="Label for the --lat/--lon candidate."),
    candidates: Path | None = typer.Option(
        None,
        "--candidates",
        "-c",
        help="Candidate sites file (.csv / .geojson Points / .xlsx) with "
        "coordinates or geocodable addresses. Mutually exclusive with --lat/--lon.",
    ),
    scenario: str = typer.Option("ssp3-7.0", "--scenario", "-s"),
    hazards: list[str] | None = typer.Option(
        None, "--hazard", "-h", help="Limit to these hazard ids (repeatable)."
    ),
    rank_by: str | None = typer.Option(
        None,
        "--rank-by",
        help="Rank candidates by this single hazard id instead of the default "
        "high-risk-flag count (a transparent tally, not a composite score).",
    ),
    score: str = typer.Option(
        "service_life",
        "--score",
        help="Per-hazard score to compare on: 'service_life' (end-of-design-life, "
        "the forward-looking default) or 'current' (present-day).",
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the ranked comparison to this CSV."
    ),
    no_geocode: bool = typer.Option(
        False, "--no-geocode", help="Do not geocode address-only candidate rows."
    ),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Rank candidate sites by climate risk (point-based site-selection prototype).

    Provide either a single ``--lat/--lon`` candidate or a ``--candidates`` file
    (CSV / GeoJSON Points / Excel). Runs each candidate through the hazard
    pipeline and prints a ranked comparison, lowest-risk first.

    The default ranking is the **count** of hazards a candidate scores ``high``
    on (``medium`` count as tiebreak) — a transparent tally, **not** a composite
    multi-hazard score (cal-resilience does not produce one). ``--rank-by``
    orders by a single hazard instead. The full per-hazard matrix is always
    shown. Scores default to the end-of-design-life horizon (``--score``).
    """
    from cal_resilience.analytics import site_screening

    configure_logging(log_level)
    if candidates is not None and (lat is not None or lon is not None):
        raise typer.BadParameter("use either --candidates or --lat/--lon, not both")
    if candidates is not None:
        portfolio = _resolve_portfolio(str(candidates), agency=None, geocode=not no_geocode)
    elif lat is not None and lon is not None:
        portfolio = _candidate_portfolio(lat, lon, name)
    else:
        raise typer.BadParameter("provide --candidates <file> or both --lat and --lon")

    cfg = load_config()
    log.info("screening %d candidate site(s)", len(portfolio))
    assessment = Pipeline(cfg).assess_portfolio(portfolio, scenario=scenario, hazards=hazards)

    try:
        results = site_screening.rank_candidates(assessment, score_key=score, rank_by=rank_by)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    basis = "high-risk-flag count" if rank_by is None else f"hazard '{rank_by}'"
    typer.echo(
        f"Candidate ranking by {basis} on the {score} horizon, lowest risk first.\n"
        "Projecting hazards show current→service_life; static current-day layers "
        "show a single value:\n"
    )
    typer.echo(site_screening.render_table(results))
    notes = site_screening.unassessed_notes(results)
    if notes:
        typer.echo("\nnot assessed:")
        for note in notes:
            typer.echo(f"  {note}")
    if assessment.skipped:
        typer.echo(f"\nskipped (no coordinates): {len(assessment.skipped)}")
    if output is not None:
        site_screening.write_csv(results, output)
        typer.echo(f"\nwrote ranked comparison to {output}")


@app.command()
def summarize(
    assessment: Path = typer.Option(
        ..., "--assessment", "-a", help="Summary CSV produced by `assess`"
    ),
) -> None:
    """Print a short overview of a saved assessment CSV."""
    import pandas as pd

    df = pd.read_csv(assessment)
    typer.echo(f"rows: {len(df)}")
    typer.echo(f"facilities: {df['bldg_id'].nunique()}")
    typer.echo(f"hazards: {df['hazard_id'].nunique()}")
    typer.echo("risk counts:")
    counts = df.groupby(["hazard_id", "risk"]).size().unstack(fill_value=0)
    typer.echo(counts.to_string())


@app.command("list-agencies")
def list_agencies(
    groups: bool = typer.Option(
        False,
        "--groups",
        help="Show the parent-banner inventory (CDCR, DSH, ...) with their "
        "member institutions instead of the flat agency list.",
    ),
    tractability: bool = typer.Option(
        False,
        "--tractability",
        help="Annotate each agency with a rough Studio Lab tractability "
        "estimate (facility count + approximate hours). Useful for the "
        "v0.2 cloud-architecture path-selection decision.",
    ),
    log_level: str = typer.Option("WARNING", "--log-level"),
) -> None:
    """List the SPI Agency strings and / or the agency_groups banners.

    Default: print the sorted, distinct SPI Agency strings from the
    currently cached Structure layer (one per line).

    With ``--groups``: print each banner from
    ``config/agency_groups.yaml`` followed by its members.

    With ``--tractability``: per-agency Studio Lab estimate
    (facility count + ``facilities * 1s / 3600`` hours as an
    upper-bound approximation; the real number is lower thanks to
    LOCA2 cell deduplication). See ``docs/cloud_architecture.md``
    §"Studio Lab viability per agency" for the empirical table.
    """
    configure_logging(log_level)

    if groups:
        from cal_resilience.portfolio.agency_groups import load_agency_groups

        banners = load_agency_groups()
        for name in sorted(banners):
            g = banners[name]
            typer.echo(f"{name} ({g.strategy})")
            for inst in g.institutions:
                typer.echo(f"  - {inst}")
        return

    from cal_resilience.data_sources.dgs_spi import SpiSource

    src = SpiSource()
    try:
        agencies = src.list_agencies()
    except Exception as exc:
        typer.echo(
            f"error: could not load SPI Structure layer ({exc}). "
            f"Run `cal-resilience assess --portfolio spi --agency <name>` "
            f"once to warm the cache, or pass --groups to inspect banners "
            f"without hitting SPI.",
            err=True,
        )
        raise typer.Exit(code=1) from exc

    if not tractability:
        for a in agencies:
            typer.echo(a)
        return

    # Tractability: facility count per agency + approximate hours.
    # Note: this is a rough upper bound -- cell deduplication reduces
    # real cost substantially (see proposal 0005 v2 §"Three structural
    # patterns" and docs/cloud_architecture.md).
    structures = src.load_structures()
    counts = structures["Agency"].dropna().astype(str).str.strip().value_counts().sort_index()
    typer.echo(f"{'agency':<60} {'facilities':>11} {'~hours':>8}  verdict")
    typer.echo("-" * 100)
    for name, n in counts.items():
        # 1 second per facility upper bound (full live-fetch w/o cell
        # dedup) -- real perf is much better for clustered agencies.
        hours = float(n) / 3600.0
        if hours <= 3.5:
            verdict = "Studio Lab (comfortable)"
        elif hours <= 4.0:
            verdict = "Studio Lab (tight)"
        elif hours <= 8.0:
            verdict = "Studio Lab (split across 2 sessions)"
        else:
            verdict = "EC2 us-west-2"
        typer.echo(f"{name:<60} {n:>11} {hours:>7.2f}  {verdict}")


# ---------------------------------------------------------------------------
# Tier 2 subcommands — read/inspect/validate FacilityDetail YAML records.
# ---------------------------------------------------------------------------
tier2_app = typer.Typer(
    help=(
        "Tier 2 / Class 2 building-detail commands. Operate on YAML records "
        "in $CAL_RESILIENCE_DETAILS_DIR. See "
        "docs/architecture/tier_2_implementation.md for the framework "
        "context."
    )
)
app.add_typer(tier2_app, name="tier2")


@tier2_app.command("validate")
def tier2_validate(
    yaml_path: Path = typer.Argument(..., help="Path to a Tier 2 YAML file"),
) -> None:
    """Validate a single Tier 2 YAML against the FacilityDetail schema.

    Exits 0 on success, 1 with detailed Pydantic errors on failure.
    Useful before committing a hand-edited record.
    """
    import yaml as _yaml
    from pydantic import ValidationError

    from cal_resilience.tier2 import FacilityDetail

    if not yaml_path.exists():
        typer.echo(f"error: {yaml_path} does not exist", err=True)
        raise typer.Exit(code=1)
    try:
        with yaml_path.open("r", encoding="utf-8") as fh:
            data = _yaml.safe_load(fh)
    except _yaml.YAMLError as exc:
        typer.echo(f"error: YAML parse failure: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if data is None:
        typer.echo(f"warning: {yaml_path} is empty (no records); valid as empty.")
        raise typer.Exit(code=0)
    try:
        detail = FacilityDetail.model_validate(data)
    except ValidationError as exc:
        typer.echo(f"error: schema validation failed for {yaml_path}:", err=True)
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(
        f"ok: {yaml_path} validates as FacilityDetail "
        f"(bldg_id={detail.bldg_id}, "
        f"populated_fields={detail.populated_field_count()}/"
        f"{detail.total_field_count()})"
    )


@tier2_app.command("list")
def tier2_list(
    show_completeness: bool = typer.Option(
        False,
        "--show-completeness/--no-show-completeness",
        help="Also report populated-field count and completeness percent",
    ),
) -> None:
    """List all bldg_ids with Tier 2 records in $CAL_RESILIENCE_DETAILS_DIR."""
    from cal_resilience.tier2 import Tier2ConfigError, Tier2Storage

    try:
        storage = Tier2Storage()
    except Tier2ConfigError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    facilities = storage.list_facilities()
    if not facilities:
        typer.echo(f"(no Tier 2 records found in {storage.base_dir})")
        return
    if not show_completeness:
        for bid in facilities:
            typer.echo(bid)
        return
    typer.echo(f"{'bldg_id':<10}  {'fields':>10}  {'completeness':>13}  last_review")
    typer.echo("-" * 60)
    for bid in facilities:
        detail = storage.load(bid)
        if detail is None:
            continue
        n = detail.populated_field_count()
        total = detail.total_field_count()
        pct = (n / total * 100.0) if total else 0.0
        review = detail.last_record_review.isoformat() if detail.last_record_review else "-"
        typer.echo(f"{bid:<10}  {n:>4} / {total:<3}  {pct:>11.1f}%  {review}")


@tier2_app.command("inspect")
def tier2_inspect(
    bldg_id: str = typer.Argument(..., help="Facility bldg_id"),
) -> None:
    """Show the full FacilityDetail record for one facility, formatted for humans."""
    from cal_resilience.tier2 import Tier2ConfigError, Tier2Storage

    try:
        storage = Tier2Storage()
    except Tier2ConfigError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    detail = storage.load(bldg_id)
    if detail is None:
        typer.echo(f"(no Tier 2 record for {bldg_id} in {storage.base_dir})")
        raise typer.Exit(code=1)

    typer.echo(f"=== Tier 2 Detail: {detail.bldg_id} ===")
    if detail.last_record_review:
        typer.echo(f"Last record review: {detail.last_record_review.isoformat()}")
    typer.echo(
        f"Populated fields: {detail.populated_field_count()} / " f"{detail.total_field_count()}"
    )
    typer.echo("")

    section_titles = {
        "building": "Building Characterization",
        "operational": "Operational Sensitivity",
        "earthquake": "Earthquake-Specific",
        "flood": "Flood and SLR",
        "wildfire": "Wildfire-Specific",
        "envelope": "Heat and Cold (Envelope/HVAC)",
        "resilience_systems": "Power and Water Resilience",
        "operations": "Operations and Maintenance",
        "insurance_history": "Insurance and Incident History",
    }
    for attr, title in section_titles.items():
        section = getattr(detail, attr)
        populated = [
            (name, getattr(section, name))
            for name in type(section).model_fields
            if getattr(section, name) is not None
        ]
        if not populated:
            continue
        typer.echo(f"{title}:")
        for name, fm_obj in populated:
            confidence = fm_obj.confidence.value
            typer.echo(
                f"  {name}: {fm_obj.value!r}  "
                f"[conf: {confidence}; src: {fm_obj.source[:60]}{'...' if len(fm_obj.source) > 60 else ''}]"
            )
        typer.echo("")
    if detail.interventions:
        typer.echo(f"Resilience interventions: {len(detail.interventions)}")
        for iv in detail.interventions:
            typer.echo(
                f"  {iv.intervention_id}: {iv.intervention_type.value} → "
                f"{iv.target_hazard} ({iv.status.value})"
            )


@tier2_app.command("compute-degree-days")
def tier2_compute_degree_days(
    bldg_id: str = typer.Option(..., "--bldg-id", help="Facility id, e.g. 'SITE-07'"),
    base_min: int = typer.Option(40, "--base-min", help="Minimum base temperature in F"),
    base_max: int = typer.Option(80, "--base-max", help="Maximum base temperature in F"),
    base_step: int = typer.Option(1, "--base-step", help="Step in F"),
    indicator_type: str = typer.Option(
        "both",
        "--indicator-type",
        help="'cdd', 'hdd', or 'both'",
    ),
    horizons: str = typer.Option(
        "baseline,mid_century,end_century",
        "--horizons",
        help="Comma-separated horizon ids from config/scenarios.yaml",
    ),
    aggregation: str = typer.Option(
        "both",
        "--aggregation",
        help=(
            "'monthly' (12 values per year per indicator), 'annual' "
            "(1 value per year), or 'both' (default). Annual rollup "
            "matches the Class 1 LEED workbook style; monthly is the "
            "standard energy-modeling resolution and aligns with TMY3 "
            "monthly summaries."
        ),
    ),
    portfolio_path: Path = typer.Option(
        Path("data/interim/portfolio_geocoded.parquet"),
        "--portfolio",
        help="Path to a geocoded Portfolio Parquet (carries lat/lon)",
    ),
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Output CSV path (default: data/processed/tier2/{bldg_id}_degree_days.csv)",
    ),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Compute facility-specific degree days at configurable base temperatures.

    Tier 2 / Class 2 facility-level energy resilience analysis. Output is a
    per-facility long-format CSV with columns
    (indicator, aggregation, horizon, year, month, percentile, value).
    Annual rows have month=NA; monthly rows carry month in 1-12.
    Methodologically separate from the Class 1 LEED workbook hazards
    (extreme_heat::cdd_65f, extreme_cold::hdd_65f) which continue to use
    the ASHRAE 65 F default and annual aggregation only.

    Wall-clock dominated by Cal-Adapt LOCA2-Hybrid tasmax/tasmin reads.
    Once the per-cell cache is warm, recomputing across base temperatures
    is sub-second.
    """
    import pandas as pd

    from cal_resilience import load_config
    from cal_resilience.data_sources.cal_adapt import CalAdaptSource
    from cal_resilience.hazards._climate_utils import to_fahrenheit
    from cal_resilience.portfolio.schema import Portfolio
    from cal_resilience.tier2.energy_indicators import (
        aggregate_to_percentiles,
        compute_degree_days_at_bases,
        generate_base_range,
    )

    configure_logging(log_level)

    if indicator_type not in {"cdd", "hdd", "both"}:
        raise typer.BadParameter(
            f"--indicator-type must be 'cdd', 'hdd', or 'both', got {indicator_type!r}"
        )
    if aggregation not in {"monthly", "annual", "both"}:
        raise typer.BadParameter(
            f"--aggregation must be 'monthly', 'annual', or 'both', got {aggregation!r}"
        )

    if not portfolio_path.exists():
        typer.echo(f"error: portfolio not found at {portfolio_path}", err=True)
        raise typer.Exit(code=1)

    portfolio = Portfolio.from_parquet(portfolio_path)
    facility = next((f for f in portfolio if f.bldg_id == bldg_id), None)
    if facility is None:
        typer.echo(
            f"error: bldg_id {bldg_id!r} not in portfolio at {portfolio_path}",
            err=True,
        )
        raise typer.Exit(code=1)
    if not facility.has_coordinates:
        typer.echo(
            f"error: facility {bldg_id} has no lat/lon - geocode the portfolio first",
            err=True,
        )
        raise typer.Exit(code=1)
    from cal_resilience.portfolio.coordinate_bounds import in_california

    if not in_california(facility.latitude, facility.longitude):
        typer.echo(
            f"error: facility {bldg_id} is at ({facility.latitude}, {facility.longitude}), "
            "outside California - correct the coordinate first",
            err=True,
        )
        raise typer.Exit(code=1)

    bases = generate_base_range(base_min, base_max, base_step)
    log.info(
        "compute-degree-days: bldg_id=%s lat=%.4f lon=%.4f bases=[%d..%d step %d, n=%d]",
        bldg_id,
        facility.latitude,
        facility.longitude,
        base_min,
        base_max,
        base_step,
        len(bases),
    )

    cfg = load_config()
    requested_ids = [h.strip() for h in horizons.split(",") if h.strip()]
    horizon_specs = [
        cfg.scenarios.horizons[h] for h in requested_ids if h in cfg.scenarios.horizons
    ]
    missing = [h for h in requested_ids if h not in cfg.scenarios.horizons]
    if missing:
        typer.echo(
            f"error: unknown horizon ids {missing!r}; "
            f"available: {sorted(cfg.scenarios.horizons)}",
            err=True,
        )
        raise typer.Exit(code=1)

    cal_adapt = CalAdaptSource()
    indicator_types: list[str] = ["cdd", "hdd"] if indicator_type == "both" else [indicator_type]

    all_rows: list[pd.DataFrame] = []
    for horizon in horizon_specs:
        log.info(
            "[%s] fetching tasmax+tasmin for %s (%d-%d)",
            horizon.id,
            horizon.scenario,
            horizon.start_year,
            horizon.end_year,
        )
        tasmax_k = cal_adapt.fetch_point_cached(
            variable="tasmax",
            lat=facility.latitude,
            lon=facility.longitude,
            scenario=horizon.scenario,
            start_year=horizon.start_year,
            end_year=horizon.end_year,
            timescale="daily",
            downscaling_method="Statistical",
        )
        tasmin_k = cal_adapt.fetch_point_cached(
            variable="tasmin",
            lat=facility.latitude,
            lon=facility.longitude,
            scenario=horizon.scenario,
            start_year=horizon.start_year,
            end_year=horizon.end_year,
            timescale="daily",
            downscaling_method="Statistical",
        )
        tmean_k = (tasmax_k + tasmin_k) / 2.0
        tmean_f = to_fahrenheit(tmean_k)

        for itype in indicator_types:
            degree_days = compute_degree_days_at_bases(
                tmean_f,
                bases,
                indicator_type=itype,  # type: ignore[arg-type]
                aggregation=aggregation,  # type: ignore[arg-type]
            )
            df = aggregate_to_percentiles(
                degree_days,
                indicator_type=itype,  # type: ignore[arg-type]
                percentiles=(
                    cfg.ensemble.percentiles.low,
                    cfg.ensemble.percentiles.median,
                    cfg.ensemble.percentiles.high,
                ),
            )
            df.insert(2, "horizon", horizon.id)
            all_rows.append(df)

    result = pd.concat(all_rows, ignore_index=True)

    if output is None:
        output = Path("data/processed/tier2") / f"{bldg_id}_degree_days.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(output, index=False)
    typer.echo(f"wrote {output} ({len(result)} rows)")
    typer.echo(
        f"  bldg_id={bldg_id} bases={len(bases)} indicators={indicator_types} "
        f"horizons={[h.id for h in horizon_specs]}"
    )


# ---------------------------------------------------------------------------
# Weather files subcommands — Cap-B EPW generation pipeline.
# ---------------------------------------------------------------------------
weather_app = typer.Typer(
    help=(
        "Cap-B weather-file commands: California Title 24 EPW generation "
        "from Cal-Adapt 5th-Assessment WRF data. See "
        "docs/methods/tmy_methodology.md for the methodology."
    )
)
app.add_typer(weather_app, name="weather")


@weather_app.command("list-zones")
def weather_list_zones() -> None:
    """Print the Title 24 climate zone registry (all cities, all tiers)."""
    from cal_resilience.weather_library import iter_all_cities

    typer.echo(
        f"{'zone':<6}  {'city':<22}  {'tier':<9}  {'station':<8}  "
        f"{'TMY3':<6}  {'lat':>8}  {'lon':>10}  {'elev (m)':>9}"
    )
    typer.echo("-" * 90)
    for zone in iter_all_cities():
        typer.echo(
            f"{zone.zone_label:<6}  {zone.city_name:<22}  {zone.tier:<9}  "
            f"{(zone.station_iata or '—'):<8}  "
            f"{(zone.tmy3_station_code or '—'):<6}  "
            f"{zone.latitude:>8.4f}  {zone.longitude:>10.4f}  "
            f"{zone.elevation_m:>9.1f}"
        )


@weather_app.command("validate")
def weather_validate(
    output_dir: Path = typer.Option(
        Path("data/processed/weather_library"),
        "--output-dir",
        "-o",
        help="Output directory containing generated EPWs",
    ),
    tolerance: float = typer.Option(
        0.15,
        "--tolerance",
        help=(
            "HDD/CDD fractional tolerance (default 0.15 = ±15%). "
            "Per proposal 0003 v2 open-question 3."
        ),
    ),
    method: str = typer.Option(
        "daily_mean",
        "--method",
        help=(
            "HDD/CDD calculation method: 'daily_mean' (NOAA convention, "
            "matches the CEC fixture) or 'hourly'."
        ),
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Print one line per EPW instead of just a summary.",
    ),
) -> None:
    """Validate every EPW in an output directory against the CEC fixture.

    For each EPW under ``--output-dir`` (recursively), runs the
    structural v8.4 round-trip check plus the HDD/CDD comparison
    against the bundled CEC fixture (when the EPW's city has a target).
    Prints a per-subdirectory pass/fail count plus an overall summary,
    and exits 1 if any EPW failed.

    Reads file_slug-encoded zone_id and city_name from the EPW filename
    (e.g. ``cz12_sacramento_mid_century.epw``) to drive the HDD/CDD
    target lookup.
    """
    import re

    from cal_resilience.weather_library import iter_all_cities
    from cal_resilience.weather_library.validators import validate_epw_file

    if method not in ("daily_mean", "hourly"):
        raise typer.BadParameter(f"unknown method {method!r}; use 'daily_mean' or 'hourly'")

    slug_to_zone: dict[str, tuple[int, str]] = {
        zone.file_slug: (zone.zone_id, zone.city_name) for zone in iter_all_cities()
    }
    epw_paths = sorted(output_dir.rglob("*.epw"))
    if not epw_paths:
        typer.echo(f"no EPWs found under {output_dir}")
        raise typer.Exit(code=1)

    typer.echo(f"validating {len(epw_paths)} EPWs under {output_dir}")
    by_subdir: dict[str, dict[str, int]] = {}
    total_ok = 0
    total_fail = 0
    total_no_target = 0

    for epw_path in epw_paths:
        match = re.match(
            r"^(cz\d{2}_[^_]+(?:_[^_]+)*?)_(baseline|mid_century|end_century)\.epw$", epw_path.name
        )
        if match is None:
            zone_id, city_name, horizon_label = None, None, None
        else:
            slug, horizon_label = match.group(1), match.group(2)
            mapped = slug_to_zone.get(slug)
            zone_id, city_name = mapped if mapped else (None, None)

        result = validate_epw_file(
            epw_path,
            zone_id=zone_id,
            city_name=city_name,
            horizon_label=horizon_label,
            tolerance=tolerance,
            method=method,  # type: ignore[arg-type]
        )

        subdir = epw_path.parent.name
        bucket = by_subdir.setdefault(subdir, {"ok": 0, "fail": 0, "no_target": 0})
        if result.ok:
            bucket["ok"] += 1
            total_ok += 1
        else:
            bucket["fail"] += 1
            total_fail += 1
        if result.hdd_cdd_validation is None:
            bucket["no_target"] += 1
            total_no_target += 1

        if verbose:
            tag = "ok" if result.ok else "FAIL"
            typer.echo(
                f"  [{tag}] {epw_path.name}: {'; '.join(result.issues) or 'all checks passed'}"
            )

    typer.echo()
    typer.echo(f"{'subdir':<12}  {'ok':>6}  {'fail':>6}  {'no_target':>9}")
    typer.echo("-" * 45)
    for subdir in sorted(by_subdir):
        c = by_subdir[subdir]
        typer.echo(f"{subdir:<12}  {c['ok']:>6}  {c['fail']:>6}  {c['no_target']:>9}")
    typer.echo("-" * 45)
    typer.echo(f"{'TOTAL':<12}  {total_ok:>6}  {total_fail:>6}  {total_no_target:>9}")

    if total_fail:
        raise typer.Exit(code=1)


@weather_app.command("status")
def weather_status(
    output_dir: Path = typer.Option(
        Path("data/processed/weather_library"),
        "--output-dir",
        "-o",
        help="Output directory to inspect",
    ),
) -> None:
    """Report coverage of the v0.1.x 207-EPW manifest in an output directory.

    Walks the manifest from ``default_v0_1_requests`` and classifies
    each request as ``ok`` (file exists and is at least 1 KB),
    ``missing`` (no file), or ``small`` (file present but suspiciously
    small, likely from a crashed prior run). Prints a per-subdirectory
    summary plus the count of pending requests.
    """
    from cal_resilience.weather_library import (
        default_v0_1_requests,
    )

    requests = default_v0_1_requests(output_dir)
    by_subdir: dict[str, dict[str, int]] = {}
    pending_count = 0
    for request in requests:
        subdir = request.output_path.parent.name
        bucket = by_subdir.setdefault(subdir, {"ok": 0, "missing": 0, "small": 0})
        path = request.output_path
        if not path.exists():
            bucket["missing"] += 1
            pending_count += 1
        elif path.stat().st_size < 1024:
            bucket["small"] += 1
            pending_count += 1
        else:
            bucket["ok"] += 1
    typer.echo(f"Manifest: {len(requests)} EPWs across {len(by_subdir)} subdirectories")
    typer.echo(f"Output root: {output_dir}")
    typer.echo()
    typer.echo(f"{'subdir':<12}  {'ok':>6}  {'missing':>8}  {'small':>6}  {'pending':>8}")
    typer.echo("-" * 50)
    for subdir in sorted(by_subdir):
        counts = by_subdir[subdir]
        pending = counts["missing"] + counts["small"]
        typer.echo(
            f"{subdir:<12}  {counts['ok']:>6}  {counts['missing']:>8}  "
            f"{counts['small']:>6}  {pending:>8}"
        )
    typer.echo("-" * 50)
    typer.echo(
        f"{'TOTAL':<12}  {sum(c['ok'] for c in by_subdir.values()):>6}  "
        f"{sum(c['missing'] for c in by_subdir.values()):>8}  "
        f"{sum(c['small'] for c in by_subdir.values()):>6}  "
        f"{pending_count:>8}"
    )


@weather_app.command("generate")
def weather_generate(
    output_dir: Path = typer.Option(
        Path("data/processed/weather_library"),
        "--output-dir",
        "-o",
        help="Where to write EPWs and provenance CSVs",
    ),
    resume: bool = typer.Option(
        False,
        "--resume",
        help=(
            "Skip requests whose target EPW already exists "
            "(at least 1 KB). Used for partial-run resumes."
        ),
    ),
    log_level: str = typer.Option(
        "INFO",
        "--log-level",
        help="Python logging level (DEBUG, INFO, WARNING, ERROR)",
    ),
) -> None:
    """Run the v0.1.x EPW pipeline: 65 cities x 3 horizons + 12 bridges = 207 EPWs.

    Wall clock is dominated by Cal-Adapt WRF reads via climakitae;
    plan on 30 to 60 minutes per request, so a full run is multiple
    days. The pipeline records each failure in the run report rather
    than aborting; the CLI exits 0 on a fully-complete run, 1 if any
    request failed. Use --resume to pick up a partial run without
    redoing already-written EPWs.
    """
    import climakitae  # local import — heavy dep

    from cal_resilience import __version__ as cal_resilience_version
    from cal_resilience.weather_library import WeatherLibraryPipeline

    configure_logging(log_level)

    pipeline = WeatherLibraryPipeline(
        output_root=output_dir,
        cal_resilience_version=cal_resilience_version,
        climakitae_version=getattr(climakitae, "__version__", "unknown"),
    )
    report = pipeline.run(resume=resume)
    typer.echo(f"ok: wrote {len(report.results)} EPWs to {output_dir}")
    if report.metadata_csv_path is not None:
        typer.echo(f"     metadata: {report.metadata_csv_path}")
    if report.summary_csv_path is not None:
        typer.echo(f"     summary:  {report.summary_csv_path}")
    if report.failures:
        typer.echo(
            f"warning: {len(report.failures)} request(s) failed:",
            err=True,
        )
        for failure in report.failures:
            typer.echo(
                f"  - zone CZ{failure.request.zone_id} {failure.request.horizon_label}: "
                f"{failure.error_type}: {failure.error_message}",
                err=True,
            )
        raise typer.Exit(code=1)


# ---------------------------------------------------------------------------
# Analytics subcommands — cross-cutting analyses over one or more portfolios.
# ---------------------------------------------------------------------------
analyze_app = typer.Typer(
    help=(
        "Cross-portfolio and portfolio-level analytics (proposal 0006). "
        "Operate on any two portfolios (an SPI agency subset, or a "
        "user-supplied file)."
    )
)
app.add_typer(analyze_app, name="analyze")


@analyze_app.command("cross-portfolio")
def analyze_cross_portfolio(
    primary_portfolio: str = typer.Option(
        ...,
        "--primary-portfolio",
        help="Primary portfolio: 'spi' or a portfolio file path "
        "(same values as `assess --portfolio`).",
    ),
    comparison_portfolio: str = typer.Option(
        ...,
        "--comparison-portfolio",
        help="Portfolio to compare against, same accepted values as " "--primary-portfolio.",
    ),
    agency: str | None = typer.Option(
        None,
        "--agency",
        help="Agency banner or literal SPI string, applied to whichever "
        "side resolves to 'spi'. Required when either side is 'spi'.",
    ),
    distance_km: float = typer.Option(
        0.5,
        "--distance-km",
        help="Max great-circle distance (km) for two facilities to count "
        "as the same physical site.",
    ),
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write the full analysis (summary + matched-pair metadata "
        "diffs) as JSON here. Omit to print just the summary.",
    ),
    no_geocode: bool = typer.Option(
        False,
        "--no-geocode",
        help="For a user locations file (.csv/.geojson/.xlsx) on either "
        "side: do not geocode address-only rows (coords-only, offline). "
        "Ignored for spi/parquet sources.",
    ),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Compare two portfolios: geographic overlap, metadata diffs, and gaps.

    Pairs facilities that sit within ``--distance-km`` of each other
    (1:1, nearest-first), diffs the metadata each source carries for the
    matched pairs (year built, square footage, property type, county),
    and reports which facilities are present in only one portfolio.

    Example (an SPI agency subset vs a user-supplied list of the same
    sites)::

        cal-resilience analyze cross-portfolio \\
            --primary-portfolio spi --agency DSH \\
            --comparison-portfolio ./my_sites.csv \\
            --output cross_portfolio.json
    """
    import json

    from cal_resilience.analytics.cross_portfolio import (
        compare_metadata,
        coverage_gap_analysis,
        find_geographic_overlap,
    )

    configure_logging(log_level)

    primary = _resolve_portfolio(primary_portfolio, agency=agency, geocode=not no_geocode)
    comparison = _resolve_portfolio(comparison_portfolio, agency=agency, geocode=not no_geocode)
    log.info(
        "cross-portfolio: primary=%d facilities, comparison=%d facilities",
        len(primary),
        len(comparison),
    )

    summary = coverage_gap_analysis(primary, comparison, distance_threshold_km=distance_km)
    pairs = find_geographic_overlap(primary, comparison, distance_threshold_km=distance_km)
    matched = [compare_metadata(pair) for pair in pairs]

    typer.echo(
        f"matched {summary['n_matched']} pair(s) within {distance_km} km "
        f"({summary['n_a_coordinated']} vs {summary['n_b_coordinated']} coordinated; "
        f"only-in-primary={len(summary['only_in_a'])}, "
        f"only-in-comparison={len(summary['only_in_b'])})"
    )

    if output is not None:
        result = {
            "primary_portfolio": primary_portfolio,
            "comparison_portfolio": comparison_portfolio,
            "agency": agency,
            "distance_km": distance_km,
            "summary": summary,
            "matched_pairs": matched,
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        typer.echo(f"wrote {output}")


def _run_portfolio_summary(
    *,
    portfolio_spec: str | None,
    agency: str | None,
    scenario: str,
    hazards: list[str] | None,
    by: str,
    horizon: str,
    output: Path | None,
    no_geocode: bool,
) -> None:
    """Shared body for the analytics roll-up commands: resolve scope, run the
    hazard pipeline, then group per-hazard scores by a facility dimension."""
    from cal_resilience.analytics import spi_summary

    cfg = load_config()
    portfolio_spec, agency = resolve_default_scope(portfolio_spec, agency, cfg)
    if portfolio_spec is None:
        _print_no_scope_prompt()
        raise typer.Exit(code=1)
    portfolio = _resolve_portfolio(portfolio_spec, agency=agency, geocode=not no_geocode)
    log.info("summarizing %d facilities (by %s, %s horizon)", len(portfolio), by, horizon)

    assessment = Pipeline(cfg).assess_portfolio(portfolio, scenario=scenario, hazards=hazards)
    try:
        rows = spi_summary.distribution(assessment, by=by, horizon=horizon)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    typer.echo(
        f"Per-hazard exposure by {by} on the {horizon} horizon "
        f"({len(assessment.facilities)} facilities assessed). "
        "Counts are per hazard — not a composite score:\n"
    )
    typer.echo(spi_summary.render_table(rows, by=by))
    if assessment.skipped:
        typer.echo(f"\nskipped (no coordinates): {len(assessment.skipped)}")
    if output is not None:
        spi_summary.write_csv(rows, output, by=by)
        typer.echo(f"\nwrote roll-up to {output}")


@analyze_app.command("agency-dashboard")
def analyze_agency_dashboard(
    portfolio_spec: str | None = typer.Option(
        None, "--portfolio", "-p", help="Portfolio source: 'spi' or a file path (as `assess`)."
    ),
    agency: str | None = typer.Option(
        None, "--agency", help="Agency banner or literal SPI string (as `assess`)."
    ),
    scenario: str = typer.Option("ssp3-7.0", "--scenario", "-s"),
    hazards: list[str] | None = typer.Option(
        None, "--hazard", "-h", help="Limit to these hazard ids (repeatable)."
    ),
    horizon: str = typer.Option(
        "service_life",
        "--horizon",
        help="Horizon to summarize on: 'service_life' (default) or 'current'.",
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the roll-up to this CSV."
    ),
    no_geocode: bool = typer.Option(False, "--no-geocode"),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Per-hazard exposure counts grouped by owning agency.

    Runs the scoped portfolio through the hazard pipeline and reports, for each
    agency and hazard, the count of facilities at low/medium/high (plus %high).
    Every row is a single hazard — cal-resilience does not produce a composite
    multi-hazard score. Example::

        cal-resilience analyze agency-dashboard --agency DSH -o reports/dsh.csv
    """
    configure_logging(log_level)
    _run_portfolio_summary(
        portfolio_spec=portfolio_spec,
        agency=agency,
        scenario=scenario,
        hazards=hazards,
        by="agency",
        horizon=horizon,
        output=output,
        no_geocode=no_geocode,
    )


@analyze_app.command("portfolio-summary")
def analyze_portfolio_summary(
    portfolio_spec: str | None = typer.Option(
        None, "--portfolio", "-p", help="Portfolio source: 'spi' or a file path (as `assess`)."
    ),
    agency: str | None = typer.Option(
        None, "--agency", help="Agency banner or literal SPI string (as `assess`)."
    ),
    by: str = typer.Option(
        "all",
        "--by",
        help="Group the roll-up by: 'all' (whole portfolio), 'agency', 'county', "
        "or 'property-type'.",
    ),
    scenario: str = typer.Option("ssp3-7.0", "--scenario", "-s"),
    hazards: list[str] | None = typer.Option(
        None, "--hazard", "-h", help="Limit to these hazard ids (repeatable)."
    ),
    horizon: str = typer.Option(
        "service_life",
        "--horizon",
        help="Horizon to summarize on: 'service_life' (default) or 'current'.",
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the roll-up to this CSV."
    ),
    no_geocode: bool = typer.Option(False, "--no-geocode"),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """Per-hazard exposure distribution grouped by a facility dimension.

    Like ``agency-dashboard`` but with a selectable ``--by`` grouping (the whole
    portfolio, county, or property type). Every row is a single hazard — no
    composite score. Example::

        cal-resilience analyze portfolio-summary --agency CDCR --by county -o out.csv
    """
    configure_logging(log_level)
    _run_portfolio_summary(
        portfolio_spec=portfolio_spec,
        agency=agency,
        scenario=scenario,
        hazards=hazards,
        by=by,
        horizon=horizon,
        output=output,
        no_geocode=no_geocode,
    )


@analyze_app.command("county-map")
def analyze_county_map(
    hazard: str = typer.Option(
        ...,
        "--hazard",
        "-h",
        help="The single hazard id to map (required). A choropleth shades each "
        "county by one scalar, so it shows exactly one hazard's %high — "
        "cal-resilience does not produce a composite multi-hazard score.",
    ),
    portfolio_spec: str | None = typer.Option(
        None, "--portfolio", "-p", help="Portfolio source: 'spi' or a file path (as `assess`)."
    ),
    agency: str | None = typer.Option(
        None, "--agency", help="Agency banner or literal SPI string (as `assess`)."
    ),
    scenario: str = typer.Option("ssp3-7.0", "--scenario", "-s"),
    horizon: str = typer.Option(
        "service_life",
        "--horizon",
        help="Horizon to map on: 'service_life' (default) or 'current'.",
    ),
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Output path. A '.png' suffix (default) renders a choropleth; a "
        "'.geojson' suffix exports a county FeatureCollection tagged with "
        "per-county %high for any GIS/web map. Defaults to "
        "reports/county_map_<hazard>_<horizon>.png.",
    ),
    no_geocode: bool = typer.Option(False, "--no-geocode"),
    log_level: str = typer.Option("INFO", "--log-level"),
) -> None:
    """California county choropleth of one hazard's %high exposure.

    Runs the scoped portfolio through the hazard pipeline, rolls the per-hazard
    scores up by county (reusing ``spi_summary.distribution(by="county")``),
    joins the counties to Census county polygons (fetched once and cached under
    ``data/interim/``), and shades each county by the **percent of its facilities
    scoring high** on ``--hazard``. One hazard per map — never a composite score
    (the "Cross-hazard consistency" principle). Example::

        cal-resilience analyze county-map --agency CDCR --hazard wildfire \\
            -o reports/cdcr_wildfire.png
    """
    from cal_resilience.analytics import county_map, spi_summary

    configure_logging(log_level)
    cfg = load_config()
    portfolio_spec, agency = resolve_default_scope(portfolio_spec, agency, cfg)
    if portfolio_spec is None:
        _print_no_scope_prompt()
        raise typer.Exit(code=1)
    portfolio = _resolve_portfolio(portfolio_spec, agency=agency, geocode=not no_geocode)
    log.info("county-map: %d facilities, hazard=%s, %s horizon", len(portfolio), hazard, horizon)

    assessment = Pipeline(cfg).assess_portfolio(portfolio, scenario=scenario, hazards=[hazard])
    try:
        rows = spi_summary.distribution(assessment, by="county", horizon=horizon)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if output is None:
        output = Path("reports") / f"county_map_{hazard}_{horizon}.png"

    try:
        result = county_map.render_county_map(rows, hazard=hazard, horizon=horizon, output=output)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    typer.echo(
        f"wrote {result.format.upper()} county map to {result.output} "
        f"({result.n_matched} county(ies) mapped for hazard '{hazard}' on the "
        f"{horizon} horizon — %high per county, not a composite score)."
    )
    if result.unmatched_counties:
        typer.echo(
            f"note: {len(result.unmatched_counties)} county(ies) had no boundary "
            f"match and were omitted: {', '.join(sorted(result.unmatched_counties))}"
        )


if __name__ == "__main__":  # pragma: no cover
    app()
