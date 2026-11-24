"""Validators for cal-resilience-produced EPW files.

Five validators, all callable in isolation against a single EPW (no
network, no Cal-Adapt traffic). Use them via the Python API, or via
the ``cal-resilience weather validate`` CLI subcommand which walks
an output directory and aggregates results across all written EPWs.

1. :func:`validate_epw_structure` — round-trip parse the EPW file at
   ``path`` and check the EnergyPlus v8.4 structural contract: 8
   header lines followed by exactly 8760 hourly data records, each
   data record having 35 comma-separated fields with the first four
   integer fields (year, month, day, hour) matching the calendar
   sequence Jan 1 hour 1 through Dec 31 hour 24. Replaces an
   external ``building-energy/epw`` round-trip dependency.

2. :func:`compute_hdd_cdd_f` — compute annual Heating Degree-Days and
   Cooling Degree-Days at the given base temperature (default 65 F,
   the Title 24 / ASHRAE convention) from an EPW's hourly dry-bulb
   temperature series. Pure-pandas; no climakitae.

3. :func:`validate_hdd_cdd` — compare computed HDD/CDD against an
   expected target (caller-supplied) and return a pass/fail with the
   absolute and relative delta. Tolerance defaults to 15% per
   proposal 0003 v2 open question 3.

4. :func:`validate_hdd_cdd_for_city` — thin wrapper that auto-looks up
   the expected HDD/CDD target from the bundled CEC fixture
   (``cec_hdd_cdd_ca.yaml``) by ``(zone_id, city_name)``. For entries
   flagged ``suspect_duplicate`` in the fixture the comparison is
   skipped (both targets become ``None``) and the result reports only
   the computed values.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pandas as pd

from cal_resilience.weather_library.cec_hdd_cdd import lookup_cec_target

DegreeDayMethod = Literal["hourly", "daily_mean"]
DEFAULT_DEGREE_DAY_METHOD: DegreeDayMethod = "hourly"

log = logging.getLogger(__name__)

# EPW v8.4 structural constants
EPW_HEADER_LINES: int = 8
EPW_HOURS_PER_YEAR: int = 8760
EPW_DATA_FIELDS_PER_ROW: int = 35

# Title 24 / ASHRAE convention base for HDD/CDD
DEFAULT_DEGREE_DAY_BASE_F: float = 65.0


# --------------------------------------------------------------------------- #
# Result types
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class EpwStructuralResult:
    """Outcome of :func:`validate_epw_structure`.

    ``ok`` is True iff every structural invariant passes. ``issues`` is
    a tuple of human-readable strings — empty when ``ok`` is True.
    """

    path: Path
    ok: bool
    header_line_count: int
    data_line_count: int
    fields_per_data_row_min: int | None
    fields_per_data_row_max: int | None
    first_data_row_calendar: tuple[int, int, int, int] | None
    last_data_row_calendar: tuple[int, int, int, int] | None
    issues: tuple[str, ...]


@dataclass(frozen=True)
class HddCddResult:
    """Outcome of :func:`compute_hdd_cdd_f`. All values in degree-days
    on the EPW's calendar year (always 8760 hours, no leap-year adjustment)."""

    base_f: float
    hdd_f: float
    cdd_f: float
    hours_used: int


@dataclass(frozen=True)
class HddCddValidation:
    """Outcome of :func:`validate_hdd_cdd`.

    Per-metric pass: ``True`` if the computed value is within
    ``tolerance`` of the expected target. ``None`` per-metric pass
    when the expected target was not supplied (caller-side decision
    to skip that comparison)."""

    computed: HddCddResult
    expected_hdd_f: float | None
    expected_cdd_f: float | None
    tolerance: float
    hdd_pct_delta: float | None
    cdd_pct_delta: float | None
    hdd_pass: bool | None
    cdd_pass: bool | None

    @property
    def ok(self) -> bool:
        """True iff every supplied target passed. None targets are skipped."""
        return all(p is not False for p in (self.hdd_pass, self.cdd_pass))


# --------------------------------------------------------------------------- #
# Validator 1: EPW structural round-trip
# --------------------------------------------------------------------------- #


def validate_epw_structure(path: str | Path) -> EpwStructuralResult:
    """Round-trip parse an EPW file and check the EnergyPlus v8.4 contract.

    Failures are collected, not raised — the caller gets a structured
    result and can decide whether to abort. This is by design: a
    validation pass may want to surface multiple issues before halting.

    A missing file is the one exception: ``FileNotFoundError`` propagates.
    """
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    issues: list[str] = []
    header_lines = lines[:EPW_HEADER_LINES]
    if len(header_lines) < EPW_HEADER_LINES:
        issues.append(
            f"file has only {len(header_lines)} header lines; EPW v8.4 "
            f"requires exactly {EPW_HEADER_LINES} (LOCATION, DESIGN "
            f"CONDITIONS, TYPICAL/EXTREME PERIODS, GROUND TEMPERATURES, "
            f"HOLIDAYS/DAYLIGHT SAVINGS, COMMENTS 1, COMMENTS 2, "
            f"DATA PERIODS)"
        )

    data_lines = lines[EPW_HEADER_LINES:]
    # Trim a trailing empty line (common from text editors)
    if data_lines and data_lines[-1] == "":
        data_lines = data_lines[:-1]

    if len(data_lines) != EPW_HOURS_PER_YEAR:
        issues.append(
            f"data line count is {len(data_lines)}; EPW v8.4 requires "
            f"exactly {EPW_HOURS_PER_YEAR} (one hourly record per "
            f"non-leap calendar year)"
        )

    field_counts: list[int] = []
    for row in data_lines:
        field_counts.append(len(row.split(",")))
    if field_counts and (
        min(field_counts) != EPW_DATA_FIELDS_PER_ROW or max(field_counts) != EPW_DATA_FIELDS_PER_ROW
    ):
        bad_rows = sum(1 for n in field_counts if n != EPW_DATA_FIELDS_PER_ROW)
        issues.append(
            f"{bad_rows} of {len(field_counts)} data rows have a field "
            f"count != {EPW_DATA_FIELDS_PER_ROW} (observed range "
            f"{min(field_counts)}..{max(field_counts)})"
        )

    first_cal = None
    last_cal = None
    if data_lines:
        try:
            first = data_lines[0].split(",")
            first_cal = (int(first[0]), int(first[1]), int(first[2]), int(first[3]))
        except (ValueError, IndexError) as e:
            issues.append(f"first data row date parse failed: {e}")
        try:
            last = data_lines[-1].split(",")
            last_cal = (int(last[0]), int(last[1]), int(last[2]), int(last[3]))
        except (ValueError, IndexError) as e:
            issues.append(f"last data row date parse failed: {e}")

        # EPW uses hour 1..24 (not 0..23) and starts Jan 1 hour 1
        if first_cal is not None and (first_cal[1], first_cal[2], first_cal[3]) != (1, 1, 1):
            issues.append(
                f"first data row has month/day/hour = "
                f"{first_cal[1]}/{first_cal[2]}/{first_cal[3]}; EPW v8.4 "
                f"requires Jan 1 hour 1 (1/1/1)"
            )
        if last_cal is not None and (last_cal[1], last_cal[2], last_cal[3]) != (12, 31, 24):
            issues.append(
                f"last data row has month/day/hour = "
                f"{last_cal[1]}/{last_cal[2]}/{last_cal[3]}; EPW v8.4 "
                f"requires Dec 31 hour 24 (12/31/24)"
            )

        issues.extend(_calendar_issues(header_lines, data_lines))

    return EpwStructuralResult(
        path=path,
        ok=not issues,
        header_line_count=len(header_lines),
        data_line_count=len(data_lines),
        fields_per_data_row_min=min(field_counts) if field_counts else None,
        fields_per_data_row_max=max(field_counts) if field_counts else None,
        first_data_row_calendar=first_cal,
        last_data_row_calendar=last_cal,
        issues=tuple(issues),
    )


_WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")


def _calendar_issues(header_lines: list[str], data_lines: list[str]) -> list[str]:
    """What EnergyPlus refuses: a blank or invalid start day of week, and rows
    that are not the 8760 hours of a non-leap year in order (a missing or
    repeated hour from daylight saving, or 29 February)."""
    import pandas as pd

    issues: list[str] = []
    dp = next((h for h in header_lines if h.startswith("DATA PERIODS")), None)
    if dp is not None:
        fields = dp.split(",")
        day = fields[4].strip() if len(fields) > 4 else ""
        if day not in _WEEKDAYS:
            issues.append(
                f"DATA PERIODS start day of week is {day!r}; EnergyPlus requires a "
                f"weekday name (e.g. Sunday)"
            )
    cal = pd.date_range("2001-01-01", periods=EPW_HOURS_PER_YEAR, freq="h")
    want = list(zip(cal.month, cal.day, cal.hour + 1, strict=True))
    try:
        got = [tuple(int(x) for x in r.split(",")[1:4]) for r in data_lines]
    except ValueError as e:
        return [*issues, f"month/day/hour parse failed: {e}"]
    feb29 = sum(1 for m, d, _ in got if (m, d) == (2, 29))
    if feb29:
        issues.append(f"{feb29} rows dated 29 February (a typical year has 365 days)")
    bad = next((i for i, (g, w) in enumerate(zip(got, want, strict=False)) if g != w), None)
    if bad is not None:
        issues.append(
            f"row {bad + 1} is month/day/hour {got[bad]}, expected {want[bad]}: the "
            f"rows are not the contiguous 8760-hour calendar in standard time"
        )
    return issues


# --------------------------------------------------------------------------- #
# Validator 2: HDD/CDD computation
# --------------------------------------------------------------------------- #


def compute_hdd_cdd_f(
    tmy_df: pd.DataFrame,
    *,
    base_f: float = DEFAULT_DEGREE_DAY_BASE_F,
    dry_bulb_column: str = "Air Temperature at 2m",
    method: DegreeDayMethod = DEFAULT_DEGREE_DAY_METHOD,
) -> HddCddResult:
    """Compute annual HDD and CDD in degree-Fahrenheit-days.

    Two conventions are supported via ``method``:

    * ``"hourly"`` (default) — sum hourly temperature excursions below
      (HDD) or above (CDD) ``base_f`` and divide by 24 to convert
      hours to days. Captures sub-daily variation: a day with a hot
      afternoon and cool morning contributes to *both* HDD and CDD.
      Matches the convention climakitae uses internally on its WRF
      hourly output.

    * ``"daily_mean"`` — for each calendar day take the mean of the 24
      hourly dry-bulb temperatures, then HDD_day = max(0, base_f -
      T_mean) and CDD_day = max(0, T_mean - base_f). Matches the
      NOAA NCDC convention used to compute the published HDD/CDD
      values in the CEC Building Climate Zones guide (see
      ``cec_hdd_cdd_ca.yaml``). On high-diurnal Central Valley /
      desert stations the two methods diverge by 10-30% on CDD; on
      mild coastal stations the divergence is smaller.

    ASHRAE / Title 24 convention is base 65 F; alternative bases
    (50 F, 55 F, 60 F) are accepted via ``base_f`` for callers
    comparing against non-standard published tables.

    The dry-bulb temperature column defaults to climakitae's WRF
    field name. Other EPW writers may use different column names —
    pass ``dry_bulb_column`` to override. Temperature must already be
    in degrees Fahrenheit (the EPW data row format is Celsius, so
    callers reading raw EPWs should convert first; the cal-resilience
    TMY DataFrame is in Celsius too — see ``_convert_to_fahrenheit``
    helper used in the caller).

    ``HddCddResult.hours_used`` is non-NaN-hour count under both
    methods; the daily-mean reduction is computed downstream from
    that hourly series.

    Raises
    ------
    ValueError
        If the dry-bulb column is missing, the series is empty, or
        ``method`` is not one of the supported values.
    """
    if dry_bulb_column not in tmy_df.columns:
        raise ValueError(
            f"column {dry_bulb_column!r} not in DataFrame; available: " f"{list(tmy_df.columns)}"
        )
    series = tmy_df[dry_bulb_column]
    if series.empty:
        raise ValueError(f"column {dry_bulb_column!r} is empty")
    # nan-ok: counting present hours is the intent
    hours_used = int(series.notna().sum())

    if method == "hourly":
        deficit = (base_f - series).clip(lower=0)
        surplus = (series - base_f).clip(lower=0)
        # nan-ok: an all-NaN column yields 0 here, but `hours_used` above
        # reports 0 alongside it, so the absence is stated rather than hidden.
        # The weakest of these markers -- if that pairing is ever dropped, this
        # becomes a real instance of the #199 class.
        hdd_f = float(deficit.sum() / 24.0)
        # nan-ok: as above -- hours_used reports the absence
        cdd_f = float(surplus.sum() / 24.0)
    elif method == "daily_mean":
        values = series.to_numpy(dtype=float)
        n = len(values)
        # Group into 24-hour blocks; the final partial block (if any)
        # is dropped so a leap-year-trimmed 8760-row TMY behaves the
        # same as an 8760-row WRF-derived TMY.
        full_days = n // 24
        hdd_f = 0.0
        cdd_f = 0.0
        for d in range(full_days):
            block = values[d * 24 : (d + 1) * 24]
            # NaN-tolerant mean (NaN != NaN, so v == v filters them out)
            good = block[block == block]
            if good.size == 0:
                continue
            t_mean = float(good.mean())
            if t_mean < base_f:
                hdd_f += base_f - t_mean
            else:
                cdd_f += t_mean - base_f
    else:  # pragma: no cover — Literal type catches this at lint time
        raise ValueError(f"unknown method {method!r}; supported: 'hourly', 'daily_mean'")

    return HddCddResult(
        base_f=float(base_f),
        hdd_f=hdd_f,
        cdd_f=cdd_f,
        hours_used=hours_used,
    )


# --------------------------------------------------------------------------- #
# Validator 3: HDD/CDD vs published values
# --------------------------------------------------------------------------- #


def validate_hdd_cdd(
    tmy_df: pd.DataFrame,
    *,
    expected_hdd_f: float | None,
    expected_cdd_f: float | None,
    tolerance: float = 0.15,
    base_f: float = DEFAULT_DEGREE_DAY_BASE_F,
    dry_bulb_column: str = "Air Temperature at 2m",
    method: DegreeDayMethod = DEFAULT_DEGREE_DAY_METHOD,
) -> HddCddValidation:
    """Compute HDD/CDD then compare to expected targets within tolerance.

    Either expected value can be ``None`` to skip that comparison
    (e.g. when the CEC guide publishes one but not the other for a
    given city). ``tolerance`` is a fraction: 0.15 = ±15%, matching
    proposal 0003 v2 open question 3.

    For comparisons against the CEC HDD/CDD lookup table (which uses
    the NOAA NCDC daily-mean convention), pass ``method='daily_mean'``
    so the computed values match the published target's methodology.
    """
    computed = compute_hdd_cdd_f(
        tmy_df, base_f=base_f, dry_bulb_column=dry_bulb_column, method=method
    )

    def _check(actual: float, expected: float | None) -> tuple[float | None, bool | None]:
        if expected is None:
            return None, None
        if expected == 0:
            # No reasonable percent-delta when expected is zero — treat as
            # pass only if actual is also zero.
            return (0.0 if actual == 0 else float("inf"), actual == 0)
        delta_pct = (actual - expected) / expected
        return delta_pct, abs(delta_pct) <= tolerance

    hdd_delta, hdd_pass = _check(computed.hdd_f, expected_hdd_f)
    cdd_delta, cdd_pass = _check(computed.cdd_f, expected_cdd_f)

    return HddCddValidation(
        computed=computed,
        expected_hdd_f=expected_hdd_f,
        expected_cdd_f=expected_cdd_f,
        tolerance=tolerance,
        hdd_pct_delta=hdd_delta,
        cdd_pct_delta=cdd_delta,
        hdd_pass=hdd_pass,
        cdd_pass=cdd_pass,
    )


def validate_hdd_cdd_for_city(
    tmy_df: pd.DataFrame,
    *,
    zone_id: int,
    city_name: str,
    tolerance: float = 0.15,
    base_f: float = DEFAULT_DEGREE_DAY_BASE_F,
    dry_bulb_column: str = "Air Temperature at 2m",
    method: DegreeDayMethod = "daily_mean",
) -> HddCddValidation:
    """Validate HDD/CDD against the bundled CEC fixture by city.

    Looks up the published HDD/CDD target via
    :func:`cal_resilience.weather_library.cec_hdd_cdd.lookup_cec_target`
    using ``(zone_id, city_name)`` and delegates to
    :func:`validate_hdd_cdd`. Suspect entries return ``None`` from
    the lookup, so the comparison is skipped and the result reports
    only the computed values (per-metric pass is ``None``,
    :attr:`HddCddValidation.ok` is ``True``).

    Defaults to ``method='daily_mean'`` because the CEC fixture
    targets were computed under the NOAA NCDC daily-mean convention
    -- comparing against them under the hourly convention introduces
    a 10-30% systematic bias on high-diurnal stations. Pass
    ``method='hourly'`` explicitly if you want the older behavior.

    Pass ``base_f`` other than 65 F only if you have a published
    target at that alternate base; the bundled CEC fixture is all
    base-65 F values.
    """
    target = lookup_cec_target(zone_id, city_name)
    expected_hdd = target.hdd_f if target is not None else None
    expected_cdd = target.cdd_f if target is not None else None
    return validate_hdd_cdd(
        tmy_df,
        expected_hdd_f=expected_hdd,
        expected_cdd_f=expected_cdd,
        tolerance=tolerance,
        base_f=base_f,
        dry_bulb_column=dry_bulb_column,
        method=method,
    )


EPW_DRY_BULB_COL_INDEX: int = 6  # year,month,day,hour,minute,uncert,dry_bulb_C,...
EPW_DRY_BULB_COLUMN_NAME: str = "Air Temperature at 2m"


@dataclass(frozen=True)
class EpwFileValidation:
    """Combined structural + HDD/CDD outcome for a single EPW on disk.

    ``ok`` is True iff every applicable check passed: structural
    validation, and (if a CEC target was available) HDD/CDD within
    tolerance. When no CEC target is available (the EPW's city has no
    fixture entry or is flagged suspect), ``hdd_cdd_validation`` is
    None and ``ok`` reflects the structural result alone.
    """

    path: Path
    zone_id: int | None
    city_name: str | None
    horizon_label: str | None
    structural: EpwStructuralResult
    hdd_cdd_validation: HddCddValidation | None
    issues: tuple[str, ...]

    @property
    def ok(self) -> bool:
        if not self.structural.ok:
            return False
        return not (self.hdd_cdd_validation is not None and not self.hdd_cdd_validation.ok)


def _read_epw_dry_bulb_fahrenheit(path: Path) -> pd.DataFrame:
    """Parse an EPW data section's dry-bulb column (Celsius at index 6)
    and return an 8760-row DataFrame in Fahrenheit, ready for
    :func:`compute_hdd_cdd_f` and friends.

    Skips the 8 header lines and reads up to 8760 data rows. NaN-tolerant.
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    data_rows = lines[EPW_HEADER_LINES : EPW_HEADER_LINES + EPW_HOURS_PER_YEAR]
    hourly_f: list[float] = []
    for row in data_rows:
        parts = row.split(",")
        if len(parts) <= EPW_DRY_BULB_COL_INDEX:
            hourly_f.append(float("nan"))
            continue
        try:
            t_c = float(parts[EPW_DRY_BULB_COL_INDEX])
        except ValueError:
            hourly_f.append(float("nan"))
            continue
        hourly_f.append(t_c * 9.0 / 5.0 + 32.0)
    return pd.DataFrame({EPW_DRY_BULB_COLUMN_NAME: hourly_f})


def validate_epw_file(
    path: str | Path,
    *,
    zone_id: int | None = None,
    city_name: str | None = None,
    horizon_label: str | None = None,
    tolerance: float = 0.15,
    base_f: float = DEFAULT_DEGREE_DAY_BASE_F,
    method: DegreeDayMethod = "daily_mean",
) -> EpwFileValidation:
    """Run the full validator suite against a single EPW file on disk.

    Combines :func:`validate_epw_structure` and (when ``zone_id`` and
    ``city_name`` are provided) :func:`validate_hdd_cdd_for_city`.
    Returns a single :class:`EpwFileValidation` with the merged outcome.

    When ``zone_id`` / ``city_name`` are omitted, only the structural
    check runs (still useful for a quick sanity sweep on a generated
    output directory).

    ``horizon_label`` is informational only; it's carried through to
    the result for downstream grouping but does not affect the checks
    themselves.

    Defaults to ``method='daily_mean'`` to match the bundled CEC
    fixture's NOAA NCDC convention; see :func:`validate_hdd_cdd_for_city`.
    """
    path = Path(path)
    structural = validate_epw_structure(path)

    hdd_cdd_validation: HddCddValidation | None = None
    issues: list[str] = list(structural.issues)

    if zone_id is not None and city_name is not None:
        try:
            tmy_df = _read_epw_dry_bulb_fahrenheit(path)
            hdd_cdd_validation = validate_hdd_cdd_for_city(
                tmy_df,
                zone_id=zone_id,
                city_name=city_name,
                tolerance=tolerance,
                base_f=base_f,
                dry_bulb_column=EPW_DRY_BULB_COLUMN_NAME,
                method=method,
            )
            if hdd_cdd_validation.hdd_pass is False:
                issues.append(
                    f"HDD off target by {hdd_cdd_validation.hdd_pct_delta * 100:+.1f}% "
                    f"(tolerance ±{tolerance * 100:.0f}%)"
                )
            if hdd_cdd_validation.cdd_pass is False:
                issues.append(
                    f"CDD off target by {hdd_cdd_validation.cdd_pct_delta * 100:+.1f}% "
                    f"(tolerance ±{tolerance * 100:.0f}%)"
                )
        except (ValueError, FileNotFoundError) as e:
            issues.append(f"HDD/CDD check skipped: {e}")

    return EpwFileValidation(
        path=path,
        zone_id=zone_id,
        city_name=city_name,
        horizon_label=horizon_label,
        structural=structural,
        hdd_cdd_validation=hdd_cdd_validation,
        issues=tuple(issues),
    )


__all__ = [
    "DEFAULT_DEGREE_DAY_BASE_F",
    "DEFAULT_DEGREE_DAY_METHOD",
    "EPW_DATA_FIELDS_PER_ROW",
    "EPW_DRY_BULB_COLUMN_NAME",
    "EPW_DRY_BULB_COL_INDEX",
    "EPW_HEADER_LINES",
    "EPW_HOURS_PER_YEAR",
    "DegreeDayMethod",
    "EpwFileValidation",
    "EpwStructuralResult",
    "HddCddResult",
    "HddCddValidation",
    "compute_hdd_cdd_f",
    "validate_epw_file",
    "validate_epw_structure",
    "validate_hdd_cdd",
    "validate_hdd_cdd_for_city",
]
