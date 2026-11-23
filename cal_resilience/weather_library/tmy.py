"""climakitae TMY generation wrapper for cal-resilience EPW pipeline.

Wraps :class:`climakitae.explore.typical_meteorological_year.TMY` so
the rest of the pipeline can request a Typical Meteorological Year
DataFrame for a (lat/lon, period, scenario) tuple without touching
climakitae directly. The wrapper:

* Constructs and runs the TMY workflow per request.
* Aggregates per-simulation TMYs into a single ensemble-aggregated
  DataFrame (default: median across the 4 bias-adjusted WRF
  models).
* Returns both the aggregated DataFrame *and* the per-simulation
  DataFrames so callers can choose whichever flavour fits the
  output need (the v0.1 EPW deliverable uses the median; v0.2
  may publish per-simulation EPWs alongside).

Methodology context
-------------------
TMY is the NREL TMY3-style weighted-month algorithm applied to
Cal-Adapt's WRF dynamical-downscaling hourly output. See
``docs/methods/tmy_methodology.md`` for the full rationale, the
comparison against WeatherShift, and the limitations.

The available WRF simulations and scenarios are fixed by climakitae:

* Simulations (4): ``WRF_EC-Earth3_r1i1p1f1``, ``WRF_MPI-ESM1-2-HR_r3i1p1f1``,
  ``WRF_TaiESM1_r1i1p1f1``, ``WRF_MIROC6_r1i1p1f1`` — these are the
  four bias-adjusted models that carry solar variables.
* Scenarios: ``Historical Climate`` (used for the 1961-1990
  baseline) and ``SSP 3-7.0`` (used for projection horizons).
  SSP 2-4.5 and SSP 5-8.5 are not in the WRF catalog.
"""

from __future__ import annotations

import functools
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    import pandas as pd

log = logging.getLogger(__name__)

# A full non-leap year is 8760 hours. climakitae's month-transition smoothing
# and the keep-first dedup can leave a TMY member a hair short or long
# (8759/8760/8783 observed). Any per-sim series within this many hours of a
# full year is treated as full-year TMY data and normalised to exactly 8760
# (see TMYGenerator._aggregate); smaller inputs (test fixtures) are not. One
# day of slack comfortably separates a ~8759-row TMY from a 24-row fixture.
_FULL_YEAR_SLACK_HOURS = 24


# Most hours a full-year member may lack on the canonical calendar and still be
# filled (by interpolation in time) rather than refused. climakitae can drop a
# few boundary hours (e.g. the last local hours of 31 December when the UTC
# record ends at midnight); a day or more missing is a data problem.
_MAX_FILLED_HOURS = 12


def canonical_calendar() -> pd.DatetimeIndex:
    """The 8760 hours of a non-leap year (2001), Jan 1 00:00 to Dec 31 23:00."""
    import pandas as pd

    return pd.date_range("2001-01-01 00:00", periods=8760, freq="h")


def _vector_wind_direction(members: dict[str, pd.DataFrame], method: str) -> np.ndarray:
    """Ensemble wind direction from the members' wind vectors.

    A median of angles is not a direction: 350 and 10 degrees have a median
    of 180. Each member's (speed, direction) becomes eastward and northward
    components, these are combined across members (mean for ``method ==
    "mean"``, otherwise the median, since a percentile of direction has no
    meaning), and the direction is taken from the combined vector.
    """
    rad = np.radians(
        np.column_stack([df[WIND_DIR_COLUMN].to_numpy(float) for df in members.values()])
    )
    ws = np.column_stack([df[WIND_SPEED_COLUMN].to_numpy(float) for df in members.values()])
    u, v = -ws * np.sin(rad), -ws * np.cos(rad)
    reduce = np.nanmean if method == "mean" else np.nanmedian
    ue, ve = reduce(u, axis=1), reduce(v, axis=1)
    return np.mod(np.degrees(np.arctan2(-ue, -ve)), 360.0)


def align_to_calendar(df: pd.DataFrame, label: str = "") -> tuple[pd.DataFrame, int]:
    """One member's TMY on the canonical calendar, keyed by (month, day, hour).

    Each TMY month comes from a different source year, so rows are matched on
    month, day and hour, never on position. 29 February is dropped (EPW
    typical years have 365 days), a repeated hour keeps its first row, and up
    to ``_MAX_FILLED_HOURS`` absent hours are interpolated in time. The
    ``time`` column is rebuilt on the calendar, keeping each month's source
    year. Returns ``(aligned, n_filled)``; raises if more hours are absent.

    A 29 February hour whose 28 February hour is absent moves back a day
    instead of being dropped. That is the shape a leap day removed in UTC
    leaves after the shift to local time (climakitae drops leap days before
    converting): 28 February 16-23 h local is gone and 29 February 16-23 h,
    which is 1 March 00-07 UTC, remains. climakitae's own EPW export moves
    those hours back for its no-leap model; this does it for any member.
    """
    import pandas as pd

    t = pd.to_datetime(df["time"], errors="coerce")
    feb29 = (t.dt.month == 2) & (t.dt.day == 29)
    feb28_hours = set(t[(t.dt.month == 2) & (t.dt.day == 28)].dt.hour)
    orphan = feb29 & ~t.dt.hour.isin(feb28_hours)
    t = t.where(~orphan, t - pd.Timedelta(days=1))
    keep = t.notna() & ~(feb29 & ~orphan)
    d = df.loc[keep.to_numpy()].copy()
    t = t[keep]
    key = pd.MultiIndex.from_arrays([t.dt.month, t.dt.day, t.dt.hour])
    d.index = key
    d = d[~d.index.duplicated(keep="first")]
    cal = canonical_calendar()
    want = pd.MultiIndex.from_arrays([cal.month, cal.day, cal.hour])
    present = want.isin(d.index)
    # nan-ok: counts a boolean mask, which has no NaN.
    n_missing = int((~present).sum())
    if n_missing > _MAX_FILLED_HOURS:
        raise ValueError(
            f"TMY member {label or '?'} lacks {n_missing} of 8760 calendar hours "
            f"(more than {_MAX_FILLED_HOURS}); refusing to fill"
        )
    years = pd.Series(t.dt.year.to_numpy(), index=key)
    years = years[~years.index.duplicated(keep="first")].reindex(want)
    out = d.reindex(want).reset_index(drop=True)
    numeric = out.select_dtypes(include="number").columns
    out[numeric] = out[numeric].interpolate(limit_direction="both")
    src_year = years.reset_index(drop=True).ffill().bfill().astype(int)
    out["time"] = [
        f"{y:04d}-{m:02d}-{dd:02d} {h:02d}:00"
        for y, m, dd, h in zip(src_year, cal.month, cal.day, cal.hour, strict=True)
    ]
    if n_missing:
        log.warning("TMY member %s: filled %d absent calendar hour(s)", label, n_missing)
    return out, n_missing


def _dedup_time_index(ds: Any) -> tuple[Any, int]:
    """Drop duplicate ``time`` coordinate values from an xarray object.

    Returns ``(deduped, n_dropped)``. Keeps the first occurrence of each
    timestamp. If there is no ``time`` dimension or no duplicates, the
    object is returned unchanged with ``n_dropped == 0``.
    """
    if "time" not in getattr(ds, "dims", ()):
        return ds, 0
    time_index = ds.get_index("time")
    dup_mask = time_index.duplicated(keep="first")  # True == later duplicate
    # nan-ok: counting a boolean duplicate mask, no missing data involved
    n_dropped = int(dup_mask.sum())
    if n_dropped:
        ds = ds.isel(time=np.flatnonzero(~dup_mask))
    return ds, n_dropped


_CLIMAKITAE_TIME_DEDUP_PATCHED = False


def _ensure_climakitae_time_dedup_patch() -> None:
    """Repair a deterministic climakitae TMY failure on duplicate timestamps.

    For certain WRF cells one of the per-catalog datasets climakitae
    loads carries duplicate ``time`` coordinate values. When climakitae
    concatenates the datasets (``data_load._merge_all`` -> ``xr.concat``),
    the alignment reindex raises::

        ValueError: cannot reindex or align along dimension 'time'
        because the (pandas) index has duplicate values

    which fails the whole TMY. Observed on the 2026-06-26 Step 8 run for
    ~15 cells (cz08_anaheim baseline, cz13_visalia baseline, ...) — a
    deterministic data defect, not a transient Cal-Adapt error, so it
    survives every retry. climakitae already special-cases a related
    duplicate-timestamp issue (the 12am/12pm LOCA2 shift) but only for
    daily *statistical* data, not the hourly *dynamical* WRF path the TMY
    uses.

    The duplicate timestamps surface at TWO xarray sites, so we wrap two
    climakitae functions:

    1. ``_process_dset`` — produces each per-catalog dataset that enters
       ``_merge_all``'s ``xr.concat`` (member alignment). One input
       dataset carries in-place duplicate times; dedup the inputs.
    2. ``read_catalog_from_select`` — returns each variable's fully
       assembled series. ``_merge_all`` concatenates historical +
       projection *along time*, which can introduce boundary duplicates
       that survive per-dataset dedup; those then break
       ``run_tmy_analysis``'s ``xr.merge`` of the per-variable series.
       Dedup the assembled output too.

    Both keep the first occurrence, are idempotent, and log a WARNING
    when a dedup actually fires so the substitution stays auditable.
    """
    global _CLIMAKITAE_TIME_DEDUP_PATCHED
    if _CLIMAKITAE_TIME_DEDUP_PATCHED:
        return

    # Each of the four wrapped targets is a climakitae internal whose presence
    # varies across versions. Guard every lookup with getattr so a build that
    # renamed or removed one degrades gracefully (that path's dedup simply does
    # not apply) instead of raising; the missing names are logged so the skew
    # is auditable.
    skipped: list[str] = []

    try:
        import climakitae.core.data_load as _ckd
    except ImportError:
        _ckd = None  # type: ignore[assignment]

    # 1. ``_process_dset`` — deduped per-dataset before the member concat.
    _orig_process_dset = getattr(_ckd, "_process_dset", None)
    if _orig_process_dset is not None:

        def _process_dset_time_deduped(ds_name, dset, selections):  # type: ignore[no-untyped-def]
            out = _orig_process_dset(ds_name, dset, selections)
            out, n_dropped = _dedup_time_index(out)
            if n_dropped:
                log.warning(
                    "climakitae time-dedup: dropped %d duplicate timestep(s) from "
                    "input dataset %s (keeping first occurrence) so the member "
                    "concat can align",
                    n_dropped,
                    ds_name,
                )
            return out

        _ckd._process_dset = _process_dset_time_deduped
    else:
        skipped.append("data_load._process_dset")

    # 2. ``read_catalog_from_select`` — the assembled variable, deduped before
    #    the TMY merge. It is imported by-name into data_interface (the caller
    #    ``retrieve`` holds its own bound reference), so rebind it where the
    #    call resolves and on the source module too.
    _orig_read_catalog = getattr(_ckd, "read_catalog_from_select", None)
    if _orig_read_catalog is not None:

        def _read_catalog_time_deduped(selections):  # type: ignore[no-untyped-def]
            out = _orig_read_catalog(selections)
            if out is None:
                return out
            out, n_dropped = _dedup_time_index(out)
            if n_dropped:
                var = getattr(out, "name", None) or "?"
                log.warning(
                    "climakitae time-dedup: dropped %d duplicate timestep(s) from "
                    "assembled variable %s (keeping first occurrence) so the TMY "
                    "merge can align",
                    n_dropped,
                    var,
                )
            return out

        _ckd.read_catalog_from_select = _read_catalog_time_deduped
        try:
            import climakitae.core.data_interface as _cki

            _cki.read_catalog_from_select = _read_catalog_time_deduped
        except ImportError:
            skipped.append("data_interface.read_catalog_from_select")
    else:
        skipped.append("data_load.read_catalog_from_select")

    # 3. ``TMY._load_single_variable`` — the common producer of each
    #    per-variable series that ``run_tmy_analysis`` feeds into its
    #    ``xr.merge``. The regular path reaches read_catalog_from_select
    #    (covered above), but the *bridge* (warming-level) path assembles its
    #    series through a different retrieval that bypasses it, so its boundary
    #    duplicates survive and break the merge. Deduping the method's output
    #    covers the merge inputs for BOTH paths.
    try:
        import climakitae.explore.typical_meteorological_year as _cktmy

        _tmy_cls = _cktmy.TMY
    except (ImportError, AttributeError):
        _tmy_cls = None
    _orig_load_single = getattr(_tmy_cls, "_load_single_variable", None)
    if _orig_load_single is not None:

        def _load_single_variable_deduped(self, var, units):  # type: ignore[no-untyped-def]
            out = _orig_load_single(self, var, units)
            out, n_dropped = _dedup_time_index(out)
            if n_dropped:
                log.warning(
                    "climakitae time-dedup: dropped %d duplicate timestep(s) from "
                    "TMY variable %s (keeping first occurrence) so run_tmy_analysis's "
                    "merge can align",
                    n_dropped,
                    var,
                )
            return out

        _tmy_cls._load_single_variable = _load_single_variable_deduped
    else:
        skipped.append("TMY._load_single_variable")

    if skipped:
        log.warning(
            "climakitae time-dedup: %d target(s) absent in this climakitae build, "
            "left un-wrapped: %s",
            len(skipped),
            ", ".join(skipped),
        )
    _CLIMAKITAE_TIME_DEDUP_PATCHED = True


_CLIMAKITAE_STANDARD_TIME_PATCHED = False
_CLIMAKITAE_WINDS_CHECKED = False
_CLIMAKITAE_EXACT_SIMULATIONS_PATCHED = False


def _source_of(sim: object) -> str:
    """Model (source_id) of a ClimateData simulation name, lower case:
    ``wrf_ucla_ec-earth3-veg_historical+ssp370_r1i1p1f1`` -> ``ec-earth3-veg``."""
    parts = str(sim).lower().split("_")
    return parts[2] if len(parts) > 2 else ""


def drop_lookalike_simulations(data, simulations=None):  # type: ignore[no-untyped-def]
    """Drop simulations whose model name merely contains a TMY model's name.

    climakitae 1.6's TMY maps its four simulations onto the loaded ones by
    substring: ``"ec-earth3" in name``, first hit wins. Its query loads every
    UCLA WRF model, and ``ec-earth3-veg`` contains ``ec-earth3``, so the order
    the models arrive in (it varies from run to run) decides whether the
    "EC-Earth3" member is EC-Earth3 or EC-Earth3-Veg, variable by variable.
    Removing the look-alikes leaves one candidate per TMY model. Simulations
    that match no TMY model by substring (and ERA5) are left as they are.

    Returns the data and the names dropped.
    """
    if simulations is None:
        simulations = DEFAULT_WRF_SIMULATIONS
    if data is None or "sim" not in getattr(data, "dims", {}):
        return data, []
    wanted = {s.split("_")[1].lower() for s in simulations}
    drop = [
        s
        for s in data["sim"].values
        if _source_of(s) not in wanted and any(w in _source_of(s) for w in wanted)
    ]
    if drop:
        data = data.sel(sim=[s for s in data["sim"].values if s not in drop])
    return data, [str(s) for s in drop]


def _ensure_climakitae_exact_simulation_match() -> None:
    """Make climakitae's TMY see one candidate per TMY model.

    The TMY module fetches every variable through ``ClimateData`` (imported by
    name); rebinding it to a subclass whose ``get`` applies
    :func:`drop_lookalike_simulations` removes EC-Earth3-Veg before the
    substring match can pick it as EC-Earth3. Fails loudly on a build without
    that name, rather than generating with the ambiguous match.
    """
    global _CLIMAKITAE_EXACT_SIMULATIONS_PATCHED
    if _CLIMAKITAE_EXACT_SIMULATIONS_PATCHED:
        return
    import climakitae.explore.typical_meteorological_year as _cktmy

    base = getattr(_cktmy, "ClimateData", None)
    if base is None:
        raise RuntimeError(
            "climakitae TMY no longer imports ClimateData; check how this build "
            "matches its four simulations before generating EPWs"
        )

    class _ExactSimulationClimateData(base):  # type: ignore[misc, valid-type]
        def get(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            data, dropped = drop_lookalike_simulations(super().get(*args, **kwargs))
            if dropped:
                log.info("TMY fetch: dropped look-alike simulation(s) %s", dropped)
            return data

    _cktmy.ClimateData = _ExactSimulationClimateData
    _CLIMAKITAE_EXACT_SIMULATIONS_PATCHED = True


WIND_DIR_COLUMN = "Wind direction at 10m"
WIND_SPEED_COLUMN = "Wind speed at 10m"


def _standard_utc_offset(lat: float, lon: float):
    """The site's standard-time UTC offset (no daylight saving).

    EPW hours are local *standard* time all year. The zone is looked up from
    the coordinates and its January offset taken, so a site in
    ``America/Los_Angeles`` gets UTC-8 in every month.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from timezonefinder import TimezoneFinder

    name = TimezoneFinder().timezone_at(lng=float(lon), lat=float(lat))
    if name is None:
        raise ValueError(f"no time zone found for lat={lat} lon={lon}")
    return ZoneInfo(name).utcoffset(datetime(2001, 1, 15))


def to_standard_time(data: Any, lon: Any = None, lat: Any = None) -> Any:
    """UTC ``time`` -> local standard time, the same offset every hour.

    Replaces climakitae's ``convert_to_local_time`` inside the TMY workflow.
    That function converts to the named zone (``America/Los_Angeles``), which
    observes daylight saving: the spring-forward hour vanishes and the
    fall-back hour repeats. A TMY built on that axis has an hour missing in
    March and months shifted by an hour, and EnergyPlus refuses the file
    (weather-library v0.1.0/v0.1.1 erratum). A fixed offset keeps every hour.
    """
    import pandas as pd

    if lat is None or lon is None:
        lat = float(np.asarray(data["lat"]).mean())
        lon = float(np.asarray(data["lon"]).mean())
    offset = _standard_utc_offset(lat, lon)
    data["time"] = (pd.DatetimeIndex(data["time"].values) + offset).astype("datetime64[ns]")
    return data


@functools.lru_cache(maxsize=1)
def _wrf_wind_store_paths() -> tuple[tuple[str, str, str], ...]:
    """``(source_id, variable_id, path)`` for every hourly 3 km WRF ``u10``/``v10``
    store in the data catalog climakitae reads."""
    import intake
    from climakitae.core.paths import DATA_CATALOG_URL

    df = intake.open_esm_datastore(DATA_CATALOG_URL).df
    rows = df[
        (df["activity_id"] == "WRF")
        & (df["table_id"] == "1hr")
        & (df["grid_label"] == "d03")
        & df["variable_id"].isin(["u10", "v10"])
    ]
    return tuple(zip(rows["source_id"], rows["variable_id"], rows["path"], strict=True))


def _ensure_climakitae_earth_relative_winds() -> None:
    """Fail unless climakitae's TMY derives wind direction from earth-relative
    winds, rotated exactly once.

    WRF writes 10 m winds relative to its Lambert conformal grid, turned about
    35 degrees from true north across California. Since 2026-10-16 the
    Cal-Adapt catalog serves ``u10``/``v10`` for the GCM-driven runs from
    already-rotated ``u10_earth``/``v10_earth`` stores (ERA5 still points at the
    grid-relative ones), and climakitae 1.6 uses them as they come.
    climakitae 1.5.x rotates whatever the catalog returns, so it would now
    rotate these winds a second time.
    """
    global _CLIMAKITAE_WINDS_CHECKED
    if _CLIMAKITAE_WINDS_CHECKED:
        return
    import climakitae.core.data_load as _ckload

    if hasattr(_ckload, "_get_Uearth"):
        raise RuntimeError(
            "this climakitae build rotates WRF winds itself, but the catalog now "
            "serves them earth-relative; use climakitae>=1.6 so they are not "
            "rotated twice"
        )
    sources = {sim.split("_")[1] for sim in DEFAULT_WRF_SIMULATIONS}
    paths = [(src, var, path) for src, var, path in _wrf_wind_store_paths() if src in sources]
    found = {src for src, _, _ in paths}
    grid_relative = [path for _, var, path in paths if f"/{var}_earth/" not in path]
    if found != sources or grid_relative:
        raise RuntimeError(
            "the data catalog no longer serves earth-relative u10/v10 for every "
            f"TMY simulation (missing: {sorted(sources - found)}, grid-relative: "
            f"{grid_relative}); wind directions would be about 35 degrees off"
        )
    _CLIMAKITAE_WINDS_CHECKED = True


def _ensure_climakitae_standard_time_patch() -> None:
    """Make climakitae's TMY work in local standard time (no DST).

    ``typical_meteorological_year`` imports ``convert_to_local_time`` by name
    and calls it on every variable it loads (climakitae 1.5.x); rebinding that
    name routes both the period and the warming-level paths through
    :func:`to_standard_time`. climakitae 1.6 converts with a fixed
    standard-time offset itself (``TMY._get_utc_offset_hours``, the January
    offset), so there is nothing to patch. Fails loudly if a build has
    neither: silently keeping DST is the defect this patch exists to prevent.
    """
    global _CLIMAKITAE_STANDARD_TIME_PATCHED
    if _CLIMAKITAE_STANDARD_TIME_PATCHED:
        return
    import climakitae.explore.typical_meteorological_year as _cktmy

    if hasattr(_cktmy, "convert_to_local_time"):
        _cktmy.convert_to_local_time = to_standard_time
    elif not hasattr(getattr(_cktmy, "TMY", None), "_get_utc_offset_hours"):
        raise RuntimeError(
            "climakitae TMY has neither convert_to_local_time nor "
            "TMY._get_utc_offset_hours; check how this build converts to local "
            "time before generating EPWs"
        )
    _CLIMAKITAE_STANDARD_TIME_PATCHED = True


# The four WRF simulations climakitae's TMY class includes by
# default — bias-adjusted models with solar variables.
DEFAULT_WRF_SIMULATIONS: tuple[str, ...] = (
    "WRF_EC-Earth3_r1i1p1f1",
    "WRF_MPI-ESM1-2-HR_r3i1p1f1",
    "WRF_TaiESM1_r1i1p1f1",
    "WRF_MIROC6_r1i1p1f1",
)


def simulation_slug(simulation_id: str) -> str:
    """Compact, filename-safe slug for a WRF simulation identifier.

    Drops the ``WRF_`` prefix and the ``_r<n>i<n>p<n>f<n>`` initial-
    condition-realisation suffix (a CMIP6 convention), lowercases,
    and replaces hyphens and dots with underscores so the result is
    safe for use in EPW file names on every common filesystem.

    Examples
    --------
    >>> simulation_slug("WRF_EC-Earth3_r1i1p1f1")
    'ec_earth3'
    >>> simulation_slug("WRF_MPI-ESM1-2-HR_r3i1p1f1")
    'mpi_esm1_2_hr'
    >>> simulation_slug("WRF_TaiESM1_r1i1p1f1")
    'taiesm1'
    >>> simulation_slug("WRF_MIROC6_r1i1p1f1")
    'miroc6'

    The slug is *not* a stable cross-version identifier — the full
    simulation id stays in EPW COMMENTS 2 as the auditable record.
    The slug exists purely to give per-model EPW filenames a readable,
    short identifier.
    """
    import re

    s = simulation_id.strip()
    if s.startswith("WRF_"):
        s = s[len("WRF_") :]
    # Drop the trailing _r1i1p1f1 / _r3i1p1f1 etc. realisation suffix.
    s = re.sub(r"_r\d+i\d+p\d+f\d+$", "", s)
    # Normalise filename-unsafe characters.
    s = s.replace("-", "_").replace(".", "_")
    return s.lower()


@dataclass(frozen=True)
class TMYResult:
    """A TMY generation result.

    Attributes
    ----------
    aggregated
        The single ensemble-aggregated 8760-row DataFrame consumed
        by the EPW writer.
    per_simulation
        Dict mapping simulation id -> per-simulation TMY DataFrame.
        Useful for reviewer-facing per-model EPW publication (v0.2).
    simulations_used
        Ordered tuple of simulation ids that contributed to
        ``aggregated``.
    aggregation_method
        How ``per_simulation`` was reduced to ``aggregated``
        (``"median"`` for v0.1).
    cell_latitude, cell_longitude, cell_elevation_m
        Best-effort record of the WRF grid cell climakitae actually
        selected (its centroid coords, and model-terrain elevation when
        available). Populated from the returned TMY object when the fields
        are exposed, else ``None``. Recorded to close the issue-#48 gap
        where the chosen cell was never captured; ``cell_elevation_m``
        (once populated by a single-point HGT lookup) is the input to the
        optional :func:`lapse_rate_adjust` correction.
    """

    aggregated: pd.DataFrame
    per_simulation: dict[str, pd.DataFrame]
    simulations_used: tuple[str, ...]
    aggregation_method: str
    cell_latitude: float | None = None
    cell_longitude: float | None = None
    cell_elevation_m: float | None = None


def lapse_rate_adjust(
    temps: pd.Series,
    *,
    cell_elevation_m: float,
    target_elevation_m: float,
    rate_c_per_km: float = 6.5,
) -> pd.Series:
    """Environmental-lapse-rate temperature correction for an elevation gap.

    Adjusts a dry-bulb temperature series sampled at the WRF cell's
    model-terrain elevation to a target (town) elevation:

        ``T_target = T_cell + rate * (cell_elevation_m - target_elevation_m) / 1000``

    When the cell sits *above* the town (``cell > target``) the town is
    warmer, so the correction is positive; below the town it is negative.
    ``rate_c_per_km`` defaults to the standard 6.5 C/km environmental lapse
    rate and is configurable for regional tuning.

    This is an **optional** complex-terrain correction (issue #48). It is
    inert until ``cell_elevation_m`` is known — that requires a single-point
    WRF orography (HGT) lookup for the sampled cell, which the pipeline does
    not yet perform. It does **not** address Bishop, whose warm bias is a
    WRF valley-representation issue (station == town, so the elevation gap is
    ~0); Bishop remains a documented known limitation.

    Notes
    -----
    Applied to dry-bulb only. Dependent humidity fields (dew point / RH) are
    left unchanged, so relative humidity shifts slightly with the correction;
    for the small residual gaps this targets that effect is second-order, but
    it is a limitation to revisit if the correction is ever applied to large
    gaps.
    """
    delta = rate_c_per_km * (cell_elevation_m - target_elevation_m) / 1000.0
    return temps + delta


class TMYGenerator:
    """Run climakitae's TMY workflow and aggregate the per-model output.

    Parameters
    ----------
    verbose
        Pass-through to climakitae's ``TMY(verbose=...)``. Default
        False to keep the pipeline log readable; flip to True when
        debugging an individual TMY run.
    """

    def __init__(self, verbose: bool = False) -> None:
        self.verbose = verbose

    def generate(
        self,
        latitude: float,
        longitude: float,
        period_start: int,
        period_end: int,
        ensemble_aggregation: str = "median",
    ) -> TMYResult:
        """Generate a TMY for the location and period.

        Parameters
        ----------
        latitude, longitude
            Coordinates of the representative weather station.
        period_start, period_end
            Calendar years bracketing the TMY period (inclusive).
            For the v0.1 deliverable: (1961, 1990) for baseline,
            (2031, 2060) for mid-century, (2070, 2099) for end-
            century.
        ensemble_aggregation
            How to reduce the per-simulation TMYs to a single
            DataFrame. Currently supports ``"median"`` (default,
            v0.1 convention) or ``"mean"``. v0.2 may add
            ``"per_simulation"`` to skip aggregation entirely.

        Returns
        -------
        TMYResult
            Carries both the aggregated DataFrame and the per-
            simulation DataFrames. The aggregated DataFrame has
            8760 rows of hourly weather data with columns for
            each WRF variable.
        """
        if ensemble_aggregation not in {"median", "mean"}:
            raise ValueError(
                f"unsupported ensemble_aggregation {ensemble_aggregation!r}; "
                f"v0.1 supports 'median' or 'mean'"
            )

        tmy = self._build_tmy(latitude, longitude, period_start, period_end)
        log.info(
            "TMY generation: lat=%.4f lon=%.4f period=%d-%d",
            latitude,
            longitude,
            period_start,
            period_end,
        )
        tmy.generate_tmy()  # runs load_all_variables, get_candidate_months,
        # run_tmy_analysis, export_tmy_data
        per_simulation = dict(tmy.tmy_data_to_export)
        if not per_simulation:
            raise RuntimeError(
                f"climakitae TMY produced no per-simulation data for "
                f"lat={latitude} lon={longitude} period={period_start}-{period_end}; "
                f"check the WRF catalog availability and the location's "
                f"presence in the California domain."
            )
        aggregated = self._aggregate(per_simulation, method=ensemble_aggregation)
        return TMYResult(
            aggregated=aggregated,
            per_simulation=per_simulation,
            simulations_used=tuple(per_simulation.keys()),
            aggregation_method=ensemble_aggregation,
        )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _build_tmy(
        self,
        latitude: float,
        longitude: float,
        period_start: int,
        period_end: int,
    ):  # -> climakitae TMY  (lazy-imported to avoid hard dep at module load)
        from climakitae.explore.typical_meteorological_year import TMY

        # Repair climakitae's deterministic duplicate-timestamp concat
        # failure before running the TMY (see the patch's docstring).
        _ensure_climakitae_time_dedup_patch()
        # EPW hours are local standard time; climakitae converts with DST.
        _ensure_climakitae_standard_time_patch()
        # Wind direction must come from earth-relative winds, rotated once.
        _ensure_climakitae_earth_relative_winds()
        # EC-Earth3 must not be matched to EC-Earth3-Veg.
        _ensure_climakitae_exact_simulation_match()

        return TMY(
            start_year=period_start,
            end_year=period_end,
            latitude=latitude,
            longitude=longitude,
            verbose=self.verbose,
        )

    @staticmethod
    def _aggregate(
        per_simulation: dict[str, pd.DataFrame],
        method: str,
    ) -> pd.DataFrame:
        # Methods: 'median', 'mean', or any 'p<N>' for percentile aggregation
        # at the Nth percentile (e.g. 'p17', 'p83'). Percentile aggregation
        # uses the same positional-alignment + numeric/non-numeric column
        # split as median/mean.
        """Reduce per-simulation TMYs to a single 8760-row DataFrame.

        Per the methodology doc: median across the 4 WRF models is
        the v0.1 convention. The methodology compromise is documented
        in ``docs/methods/tmy_methodology.md`` — taking median per
        (hour, variable) loses single-model coherence but represents
        the central ensemble tendency analogously to WeatherShift's
        50th-percentile output.

        Implementation notes:

        * climakitae's TMY DataFrames carry a mix of numeric weather
          variables and object-typed metadata columns (date strings,
          source-month tags). pandas ``groupby.median()`` and
          ``groupby.mean()`` raise on object dtypes, so this method
          aggregates the numeric columns only and carries non-numeric
          columns through unchanged from the first simulation.
          Per-sim metadata columns are assumed invariant or
          first-sim-representative.

        * climakitae's ``_smooth_month_transition_hours`` step can
          produce non-deterministic per-sim row counts. Observed
          values across runs of the same Sacramento 1985-2014
          baseline include 8759, 8760, and 8783 rows — the
          variability is the TMY3 month-selection picking different
          "typical" years on each run, which shifts the
          smoothing-output count by ±1 day or so. The EPW writer
          demands *exactly* 8760 rows, so this method:

            1. Resets each per-sim DataFrame to a positional
               ``RangeIndex`` (discards the per-sim time index;
               the EPW writer synthesises a canonical year from
               ``period_start`` if no DatetimeIndex is present).
            2. Truncates rows beyond 8760 (smoothing artifacts).
            3. Pads short sims to 8760 with NaN, then forward-fills
               numeric columns from the prior hour to avoid
               sentinel-value gaps mid-year.
            4. Aggregates positionally so cross-sim time-index
               variation never enters the calculation.

          Output is exactly 8760 rows with a ``RangeIndex(8760)``.
        """
        import pandas as pd

        if not per_simulation:
            raise ValueError("cannot aggregate an empty per-simulation dict")
        percentile_value: float | None = None
        if method in {"median", "mean"}:
            pass
        elif method.startswith("p") and method[1:].isdigit():
            percentile_int = int(method[1:])
            if not 0 < percentile_int < 100:
                raise ValueError(f"percentile method {method!r}: N must be in (0, 100)")
            percentile_value = percentile_int / 100.0
        else:
            raise ValueError(f"unsupported aggregation method {method!r}")

        # Canonical 8760-row positional alignment. The EPW writer
        # expects exactly this row count regardless of climakitae's
        # per-sim variation; positional groupby (RangeIndex level=1)
        # avoids cross-sim time-index mismatch entirely.
        canonical_n = 8760
        first_df = next(iter(per_simulation.values()))
        longest = max(len(df) for df in per_simulation.values())
        # Normalise real full-year TMY data to exactly 8760 rows. climakitae's
        # _smooth_month_transition_hours + the #22 keep-first dedup can leave a
        # member 8759/8760/8783 rows; the mixed case (some member >= 8760)
        # already padded short members up to 8760. Issue #50: on the
        # bridge/warming-level path a broader (CESM2-including) ensemble can
        # drop an extra boundary hour on *every* member, so ALL members come
        # out 8759 and the old ``min(8760, max_len)`` target collapsed to 8759,
        # which the EPW writer rejects. Any full-year-scale input (longest
        # within a day of 8760) is normalised UP to the canonical 8760 by the
        # existing forward-fill padding below; only genuinely small inputs
        # (e.g. 24-row test fixtures) fall back to the longest-member count so
        # they are not padded to 8760 with mostly-NaN rows.
        is_full_year = longest >= canonical_n - _FULL_YEAR_SLACK_HOURS
        target_n = canonical_n if is_full_year else longest
        aligned: dict[str, pd.DataFrame] = {}
        if is_full_year and all("time" in df.columns for df in per_simulation.values()):
            # Real TMY output: match members on the calendar, not on position
            # (a row offset in one member shifted every later hour against the
            # others in weather-library v0.1.0/v0.1.1).
            per_simulation = {
                k: align_to_calendar(df, label=k)[0] for k, df in per_simulation.items()
            }
        for k, df in per_simulation.items():
            df_reset = df.reset_index(drop=True)
            if len(df_reset) >= target_n:
                aligned[k] = df_reset.iloc[:target_n].copy()
            else:
                padded = df_reset.reindex(range(target_n))
                # Forward-fill numeric columns at the tail so a sim
                # that ended a few rows short doesn't introduce mid-
                # year sentinel-value gaps. Object columns stay NaN
                # at the padded positions; the non-numeric carry-
                # through from first_df fills them in below.
                for col in padded.select_dtypes(include="number").columns:
                    padded[col] = padded[col].ffill()
                aligned[k] = padded

        columns = first_df.columns
        numeric_columns = list(first_df.select_dtypes(include="number").columns)
        non_numeric_columns = [c for c in columns if c not in numeric_columns]

        # Aggregate numeric columns across simulations positionally.
        if numeric_columns:
            stacked = pd.concat(
                [df[numeric_columns] for df in aligned.values()],
                keys=list(aligned.keys()),
                axis=0,
            )
            grouped = stacked.groupby(level=1)
            if method == "median":
                agg_numeric = grouped.median()
            elif method == "mean":
                agg_numeric = grouped.mean()
            else:
                # percentile_value was set above for any 'p<N>' method.
                assert percentile_value is not None
                agg_numeric = grouped.quantile(percentile_value)
            if WIND_DIR_COLUMN in numeric_columns and WIND_SPEED_COLUMN in numeric_columns:
                agg_numeric[WIND_DIR_COLUMN] = _vector_wind_direction(aligned, method)
        else:
            agg_numeric = pd.DataFrame(index=pd.RangeIndex(target_n))

        # Carry non-numeric columns through unchanged from first sim.
        if non_numeric_columns:
            agg = pd.concat(
                [agg_numeric, aligned[next(iter(aligned))][non_numeric_columns]],
                axis=1,
            )
        else:
            agg = agg_numeric

        # Restore original column order; index is RangeIndex(target_n).
        return agg.reindex(columns=columns)
