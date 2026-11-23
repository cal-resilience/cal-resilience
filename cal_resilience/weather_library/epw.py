"""EnergyPlus Weather (EPW) file writer for cal-resilience.

Takes an aggregated 8760-row TMY DataFrame produced by
:class:`cal_resilience.weather_library.tmy.TMYGenerator`, a Title 24
climate zone descriptor, and a generation request; writes a
syntactically valid EPW file with cal-resilience-specific T24
framing in the LOCATION header and full provenance in COMMENTS 2.

The data-row layout follows the EnergyPlus EPW v8.4 specification
(EnergyPlus Auxiliary Programs manual, section 2.13 "Weather Data
File Contents"). The slots cal-resilience does not have data for
(extraterrestrial radiation, illuminance, sky cover, visibility,
ceiling height, present weather, precipitable water, aerosol
optical depth, snow depth, days since last snow, albedo, liquid
precipitation) are filled with the EPW spec's standard
missing-data sentinels.

This writer is intentionally independent of ``climakitae`` so the
file-format layer can be unit-tested without the heavy weather-data
dependency. ``climakitae``'s own ``write_tmy_file(file_ext='epw')``
served as the EPW-spec reference (column order, sentinel values,
data-source flag string) — see ``docs/methods/tmy_methodology.md``
for the methodology comparison.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    import pandas as pd

    from cal_resilience.weather_library._types import EPWGenerationRequest
    from cal_resilience.weather_library.climate_zones import T24ClimateZone

log = logging.getLogger(__name__)

# California is wholly within Pacific Time. EPW files use the
# standard (non-DST) UTC offset — DST is applied by the simulator,
# not encoded in the file. See EnergyPlus Aux Programs manual sec
# 2.9 ("Time Zone").
PACIFIC_STANDARD_TIME_OFFSET_HOURS: float = -8.0

# Threshold above which the EPW writer adds a "snap notice" to COMMENTS 1
# warning that the data is from a station some distance from the city.
# Set at 10 km — coarse enough that small intra-airport / intra-station
# offsets (the v0.1 reference airports all snap to themselves within
# ~2-3 km) don't trigger an alarmist notice, but tight enough that real
# methodology-relevant gaps surface. The 5 entries currently above this
# threshold are Hetch Hetchy (97.9 km), Fort Bragg (62.7 km), Scotia
# (55.5 km), Mt Shasta (53.8 km), Auburn (40.5 km), plus a handful in the
# 10-30 km band. See proposal 0003 v2 addendum decision 7.
SNAP_DISTANCE_NOTICE_KM: float = 10.0

# climakitae TMY column name -> EPW slot key.
# Slot keys correspond to the EPW field names below.
TMY_COLUMN_TO_EPW_SLOT: dict[str, str] = {
    "Air Temperature at 2m": "dry_bulb_C",
    "Dew point temperature": "dew_point_C",
    "Relative humidity": "rh_pct",
    "Surface Pressure": "pressure_Pa",
    "Instantaneous downwelling longwave flux at bottom": "ir_horizontal_Wm2",
    "Instantaneous downwelling shortwave flux at bottom": "ghi_Wm2",
    "Shortwave surface downward direct normal irradiance": "dni_Wm2",
    "Shortwave surface downward diffuse irradiance": "dhi_Wm2",
    "Wind direction at 10m": "wind_dir_deg",
    "Wind speed at 10m": "wind_speed_ms",
}

# EPW data-source / uncertainty flags string (section 2.13).
# "?9" repeated for each populated variable: data-source-unknown,
# uncertainty-unknown. Matches what climakitae emits.
EPW_DATA_SOURCE_FLAGS: str = "?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9?9"

# EPW spec missing-data sentinels (section 2.13). Filled into slots
# cal-resilience does not have direct WRF data for.
EPW_MISSING_RADIATION = 9999  # extraterrestrial radiation slots
EPW_MISSING_ILLUMINANCE = 999900  # illuminance slots, lux
EPW_MISSING_LUMINANCE = 9999  # zenith luminance, cd/m2
EPW_MISSING_VISIBILITY = 9999  # visibility, km
EPW_MISSING_CEILING = 99999  # ceiling height, m
EPW_MISSING_PRESWEATHOBS = 9
EPW_MISSING_PRESWEATHCODES = 999999999
EPW_MISSING_PRECIP_WATER = 999  # precipitable water, mm
EPW_MISSING_AEROSOL = 0.999  # aerosol optical depth, thousandths
EPW_MISSING_SNOW_DEPTH = 999  # snow depth, cm
EPW_MISSING_DAYS_LAST_SNOW = 99
EPW_MISSING_ALBEDO = 999
EPW_MISSING_LIQ_PRECIP_DEPTH = 999  # mm
EPW_MISSING_LIQ_PRECIP_RATE = 99  # hr

# Cloud-cover sentinel: cal-resilience follows climakitae's
# convention of writing 5/10ths (50%) as the placeholder, since
# Cal-Adapt currently has no cloud-cover product. v0.2 may add a
# satellite-derived cloud-cover assist pass.
EPW_CLOUD_COVER_PLACEHOLDER = 5

# Order of fields in an EPW data row (35 fields total). Source:
# EnergyPlus Aux Programs manual section 2.13.
EPW_FIELD_ORDER: tuple[str, ...] = (
    "year",
    "month",
    "day",
    "hour",
    "minute",
    "data_source_flags",
    "dry_bulb_C",
    "dew_point_C",
    "rh_pct",
    "pressure_Pa",
    "exthorrad",  # missing
    "extdirrad",  # missing
    "ir_horizontal_Wm2",
    "ghi_Wm2",
    "dni_Wm2",
    "dhi_Wm2",
    "glohorillum",  # missing
    "dirnorillum",  # missing
    "difhorillum",  # missing
    "zenlum",  # missing
    "wind_dir_deg",
    "wind_speed_ms",
    "totskycvr",  # placeholder
    "opaqskycvr",  # placeholder
    "visibility",  # missing
    "ceiling_hgt",  # missing
    "presweathobs",  # missing
    "presweathcodes",  # missing
    "precip_wtr",  # missing
    "aerosol_opt_depth",  # missing
    "snowdepth",  # missing
    "days_last_snow",  # missing
    "albedo",  # missing
    "liq_precip_depth",  # missing
    "liq_precip_rate",  # missing
)


@dataclass(frozen=True)
class EPWHeaderRecords:
    """The 8 EPW header lines, exposed for testing and provenance audit."""

    location: str
    design_conditions: str
    typical_extreme_periods: str
    ground_temperatures: str
    holidays_dst: str
    comments_1: str
    comments_2: str
    data_periods: str

    def to_lines(self) -> list[str]:
        """Return the 8 header lines in EPW spec order, each newline-terminated."""
        return [
            self.location + "\n",
            self.design_conditions + "\n",
            self.typical_extreme_periods + "\n",
            self.ground_temperatures + "\n",
            self.holidays_dst + "\n",
            self.comments_1 + "\n",
            self.comments_2 + "\n",
            self.data_periods + "\n",
        ]


class EPWWriter:
    """Write a TMY DataFrame to a syntactically valid EPW file.

    Parameters
    ----------
    cal_resilience_version
        Used in COMMENTS 2 for provenance. Pulled from the package
        ``__version__`` by :class:`WeatherLibraryPipeline`.
    climakitae_version
        Used in COMMENTS 2 to record which TMY-engine version
        produced the underlying per-simulation TMYs. Pulled from
        ``climakitae.__version__`` at pipeline runtime.
    methods_doc_url
        URL embedded in COMMENTS 2 pointing readers at the full
        methodology. Defaults to the GitHub-hosted methods doc.
    """

    DEFAULT_METHODS_URL = (
        "https://github.com/cal-resilience/cal-resilience/blob/main/docs/methods/tmy_methodology.md"
    )

    def __init__(
        self,
        cal_resilience_version: str,
        climakitae_version: str,
        methods_doc_url: str | None = None,
    ) -> None:
        self.cal_resilience_version = cal_resilience_version
        self.climakitae_version = climakitae_version
        self.methods_doc_url = methods_doc_url or self.DEFAULT_METHODS_URL

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def write(
        self,
        tmy_df: pd.DataFrame,
        zone: T24ClimateZone,
        request: EPWGenerationRequest,
        simulations_used: tuple[str, ...],
        ensemble_aggregation: str,
        output_path: Path,
        generated_at: datetime | None = None,
    ) -> EPWHeaderRecords:
        """Write the EPW file. Returns the header records for audit/tests.

        Parameters
        ----------
        tmy_df
            8760-row DataFrame from :class:`TMYGenerator`. Columns
            must include the climakitae TMY variable names
            (``Air Temperature at 2m`` etc.). Index is either a
            ``DatetimeIndex`` or ``RangeIndex``; the writer
            generates wall-clock timestamps from
            ``request.period_start`` if there is no datetime info.
        zone
            Title 24 climate zone descriptor — drives the LOCATION
            line and the filename slug.
        request
            Generation descriptor (zone id, horizon, scenario,
            period bounds). Used in headers and round-tripped to
            the result record.
        simulations_used
            WRF simulation identifiers that contributed to the
            ensemble. Embedded in COMMENTS 2.
        ensemble_aggregation
            How the per-simulation TMYs were combined. Embedded in
            COMMENTS 2 for reviewer-facing audit.
        output_path
            Where to write the .epw file. Parent directory must
            exist.
        generated_at
            Optional override for the COMMENTS 2 timestamp; default
            is the call's wall-clock time in UTC. Tests pin this
            for byte-stable output.

        Returns
        -------
        EPWHeaderRecords
            The 8 header lines, exposed so callers / tests can
            assert on individual records without re-parsing the
            file.
        """

        if len(tmy_df) != 8760:
            raise ValueError(
                f"EPW writer expects an 8760-row TMY DataFrame, got "
                f"{len(tmy_df)}. (climakitae's TMY produces 8760 rows by "
                f"construction; check the upstream TMY generation step.)"
            )

        if generated_at is None:
            generated_at = datetime.now(tz=UTC)

        headers = self._build_headers(
            zone=zone,
            request=request,
            simulations_used=simulations_used,
            ensemble_aggregation=ensemble_aggregation,
            generated_at=generated_at,
        )

        rows = self._format_data_rows(
            tmy_df=tmy_df,
            period_start=request.period_start,
        )

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="ascii", newline="\n") as f:
            f.writelines(headers.to_lines())
            f.writelines(row + "\n" for row in rows)

        log.info(
            "wrote EPW: %s (zone=CZ%d, horizon=%s, period=%d-%d, sims=%d)",
            output_path,
            zone.zone_id,
            request.horizon_label,
            request.period_start,
            request.period_end,
            len(simulations_used),
        )
        return headers

    # ------------------------------------------------------------------
    # Header construction
    # ------------------------------------------------------------------
    def _build_headers(
        self,
        zone: T24ClimateZone,
        request: EPWGenerationRequest,
        simulations_used: tuple[str, ...],
        ensemble_aggregation: str,
        generated_at: datetime,
    ) -> EPWHeaderRecords:
        # LOCATION line: T24 framing is the methodology hook a
        # reviewer reads first. Format:
        #   LOCATION,<NAME>,<state>,<country>,<source>,<WMO>,<lat>,<lon>,<TZ>,<elev>
        location_name = f"{zone.city_name.upper()} (T24 {zone.zone_label})"
        wmo_placeholder = f"CALRES_{zone.station_iata}"
        location = ",".join(
            [
                "LOCATION",
                location_name,
                zone.state,
                "USA",
                "Cal Resilience",
                wmo_placeholder,
                f"{zone.latitude:.4f}",
                f"{zone.longitude:.4f}",
                f"{PACIFIC_STANDARD_TIME_OFFSET_HOURS:.1f}",
                f"{zone.elevation_m:.1f}",
            ]
        )

        # We do not derive ASHRAE design conditions or typical/extreme
        # periods at this layer. Empty-list spec entries follow the
        # EnergyPlus convention for unset header records.
        design_conditions = "DESIGN CONDITIONS,0"
        typical_extreme = "TYPICAL/EXTREME PERIODS,0"
        ground_temperatures = "GROUND TEMPERATURES,0"
        holidays_dst = "HOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0"

        scenario_label = request.scenario or "Historical Climate"
        comments_1 = (
            f"COMMENTS 1,Cal Resilience v{self.cal_resilience_version} "
            f"TMY-on-WRF EPW. Source: California 5th Climate Change "
            f"Assessment (Cal-Adapt) via climakitae "
            f"v{self.climakitae_version}. Scenario: {scenario_label}. "
            f"Title 24 climate zone: {zone.zone_label} ({zone.city_name})."
        )
        # Per Decision 7 (proposal 0003 v2 addendum), surface the snap
        # distance for any city whose nearest TMY3 station is more than
        # SNAP_DISTANCE_NOTICE_KM away. The data here is the station's
        # climate, not the city's, and a reader should see that caveat
        # at the EPW level rather than discovering it from the methodology
        # doc only. 10 km is the documented threshold.
        if zone.snap_distance_km is not None and zone.snap_distance_km > SNAP_DISTANCE_NOTICE_KM:
            comments_1 += (
                f" Snap notice: nearest TMY3 station "
                f"({zone.station_name}, USAF {zone.tmy3_station_code}) is "
                f"{zone.snap_distance_km:.1f} km from {zone.city_name}'s "
                f"centroid; this EPW represents climate at the station, "
                f"not at the city."
            )

        # WRF sampling-location provenance (issue #48). Record exactly where
        # the WRF grid was sampled so anyone opening the EPW sees the location
        # it represents. The LOCATION header line and HDD/CDD validation stay
        # anchored to the TMY3 station (the bias reference); this note carries
        # the true sampling coordinate, which for re-sampled complex-terrain
        # sites is the town rather than the station.
        comments_1 += (
            f" WRF sampling location: {zone.file_slug} - {zone.city_name} "
            f"({zone.wrf_sample_latitude:.4f}, {zone.wrf_sample_longitude:.4f}), "
            f"elev {zone.wrf_sample_elevation_m:.1f} m."
        )
        if zone.sample_latitude is not None:
            comments_1 += (
                f" WRF was sampled at this town coordinate; the LOCATION header "
                f"and HDD/CDD validation use the TMY3 station "
                f"({zone.station_name}, USAF {zone.tmy3_station_code}) as the "
                f"bias reference (issue #48). Source: {zone.sample_coord_source}."
            )
        else:
            comments_1 += " Sampling coordinate = TMY3 station (station ~= town)."

        sim_listing = ";".join(simulations_used) if simulations_used else "(none)"
        timestamp = generated_at.replace(microsecond=0).isoformat()
        # Per proposal 0003 v2 Decision 8, bridge-scenario EPWs surface
        # the warming-level proxy in COMMENTS 2 so external reviewers
        # see that the (scenario, period) framing is a methodology
        # bridge rather than a native SSP-scenario TMY.
        bridge_marker = ""
        if request.scenario in {"ssp2-4.5", "ssp5-8.5"}:
            from cal_resilience.weather_library.bridge_tmy import warming_level_for_bridge

            try:
                wl = warming_level_for_bridge(request.scenario, request.horizon_label)
                bridge_marker = (
                    f" Bridge methodology: climakitae warming_level={wl:.1f} C proxy "
                    f"(IPCC AR6 mid-century mean for {request.scenario.upper()})."
                )
            except KeyError:
                bridge_marker = (
                    f" Bridge methodology: climakitae warming_level proxy "
                    f"for {request.scenario.upper()} (warming level not "
                    f"mapped for horizon={request.horizon_label})."
                )
        comments_2 = (
            f"COMMENTS 2,Methodology: TMY3 weighted-month selection per "
            f"WRF simulation, then ensemble {ensemble_aggregation} across "
            f"{len(simulations_used)} simulations.{bridge_marker} Period: "
            f"{request.period_start}-{request.period_end} "
            f"({request.horizon_label}). Simulations: {sim_listing}. "
            f"Generated: {timestamp}. Methods doc: {self.methods_doc_url}"
        )

        # Per EPW spec, DATA PERIODS line: 1 period, 1 record/hour, name
        # 'Data', start day of week, start 1/ 1, end 12/31. EnergyPlus
        # refuses a blank start day ("Invalid Start Day of Week"), which every
        # v0.1.0/v0.1.1 file had; 'Sunday' is the convention of published TMY
        # files (a simulation's RunPeriod sets its own start day).
        data_periods = "DATA PERIODS,1,1,Data,Sunday,1/ 1,12/31"

        return EPWHeaderRecords(
            location=location,
            design_conditions=design_conditions,
            typical_extreme_periods=typical_extreme,
            ground_temperatures=ground_temperatures,
            holidays_dst=holidays_dst,
            comments_1=comments_1,
            comments_2=comments_2,
            data_periods=data_periods,
        )

    # ------------------------------------------------------------------
    # Data row formatting
    # ------------------------------------------------------------------
    def _format_data_rows(
        self,
        tmy_df: pd.DataFrame,
        period_start: int,
    ) -> list[str]:
        """Format the 8760-row TMY DataFrame into EPW data lines."""
        import pandas as pd

        df = tmy_df.copy()
        synth_year: int | None = None

        # Normalize the time axis. climakitae's per-simulation TMY
        # outputs carry a "time" column; the aggregated DataFrame
        # may have lost it during pd.concat. Both shapes are
        # handled below.
        if "time" in df.columns:
            time_index = pd.to_datetime(df["time"]).reset_index(drop=True)
        elif isinstance(df.index, pd.DatetimeIndex):
            time_index = pd.Series(df.index).reset_index(drop=True)
        else:
            # Synthesise wall-clock timestamps from period_start: the
            # year column carries period_start uniformly, matching
            # climakitae's behaviour for non-warming-level TMYs. The
            # per-month source year is NOT recorded anywhere: the
            # data-source-and-uncertainty field is the constant
            # EPW_DATA_SOURCE_FLAGS ("?9" = unknown). Recording it is
            # issue #24.
            # Built on a non-leap year so a leap period_start cannot add
            # 29 February; the year column is period_start (below).
            time_index = pd.Series(pd.date_range("2001-01-01 00:00", periods=8760, freq="h"))
            synth_year = period_start

        # Defensive NaT handling. Observed on the 2026-06-26 Step 8 run:
        # 14 of 48 failures raised pandas IntCastingNaNError ("Cannot
        # convert non-finite values (NA or inf) to integer") from the
        # dt.year.astype(int) call below because some climakitae TMY
        # outputs (concentrated on the WRF Historical baseline) carry
        # NaT rows in the "time" column. Rather than fail the whole
        # EPW write we fall back to the synthesised canonical-year
        # range: EPW files are TMY, so the calendar year is a
        # placeholder anyway (the per-month source year is not
        # recorded; see above). The fallback is only taken when NaT
        # is actually present.
        if time_index.isna().any():
            # nan-ok: counting NaT rows is the intent
            n_nat = int(time_index.isna().sum())
            log.warning(
                "TMY time column contains %d NaT of %d rows; "
                "substituting synthesised %d-01-01 canonical-year range "
                "so the EPW write can complete.",
                n_nat,
                len(time_index),
                period_start,
            )
            # Built on a non-leap year so a leap period_start cannot add
            # 29 February; the year column is period_start (below).
            time_index = pd.Series(pd.date_range("2001-01-01 00:00", periods=8760, freq="h"))
            synth_year = period_start

        # The rows must be the 8760 hours of a non-leap year in order, in local
        # standard time: EnergyPlus stops at a missing hour and skips 29
        # February. Refuse to write anything else.
        expected = list(
            zip(
                *(
                    getattr(pd.Series(pd.date_range("2001-01-01", periods=8760, freq="h")).dt, a)
                    for a in ("month", "day", "hour")
                ),
                strict=True,
            )
        )
        got = list(zip(time_index.dt.month, time_index.dt.day, time_index.dt.hour, strict=True))
        if got != expected:
            first = next(i for i, (g, e) in enumerate(zip(got, expected, strict=True)) if g != e)
            raise ValueError(
                f"TMY rows are not the 8760-hour calendar: row {first} is "
                f"month/day/hour {got[first]}, expected {expected[first]} "
                f"(a missing or repeated hour, daylight saving, or 29 February)"
            )

        # Build the per-row time fields. EPW hour is 1-24, not 0-23.
        years = time_index.dt.year.astype(int)
        if synth_year is not None:
            years = pd.Series([synth_year] * len(time_index))
        months = time_index.dt.month.astype(int)
        days = time_index.dt.day.astype(int)
        hours = (time_index.dt.hour + 1).astype(int)
        minutes = time_index.dt.minute.astype(int)

        # Pull TMY variables into our slot keys. Columns that aren't
        # present (e.g. truncated TMY runs in tests) are filled with
        # the per-slot missing sentinel.
        slots: dict[str, pd.Series] = {}
        for tmy_col, slot_key in TMY_COLUMN_TO_EPW_SLOT.items():
            if tmy_col in df.columns:
                slots[slot_key] = df[tmy_col].reset_index(drop=True)
            else:
                slots[slot_key] = pd.Series(
                    [_missing_for_slot(slot_key)] * len(df),
                )

        dew, dhi, n_dew, n_dhi = clamp_dew_point_and_diffuse(
            slots["dry_bulb_C"].to_numpy(),
            slots["dew_point_C"].to_numpy(),
            slots["ghi_Wm2"].to_numpy(),
            slots["dhi_Wm2"].to_numpy(),
        )
        slots["dew_point_C"] = pd.Series(dew)
        slots["dhi_Wm2"] = pd.Series(dhi)
        if n_dew or n_dhi:
            log.info(
                "clamped %d hour(s) of dew point to dry bulb and %d of diffuse to global",
                n_dew,
                n_dhi,
            )

        # Stitch fields in EPW order. Per-row formatting decisions
        # match climakitae's _epw_format_data so files written by
        # the two implementations are diff-comparable.
        rows: list[str] = []
        for i in range(len(df)):
            fields: list[str] = [
                str(int(years.iloc[i])),
                str(int(months.iloc[i])),
                str(int(days.iloc[i])),
                str(int(hours.iloc[i])),
                str(int(minutes.iloc[i])),
                EPW_DATA_SOURCE_FLAGS,
                _format_value(slots["dry_bulb_C"].iloc[i], 1),
                _format_value(slots["dew_point_C"].iloc[i], 1),
                _format_value(slots["rh_pct"].iloc[i], 0),
                _format_value(slots["pressure_Pa"].iloc[i], 0),
                str(EPW_MISSING_RADIATION),  # exthorrad
                str(EPW_MISSING_RADIATION),  # extdirrad
                _format_value(slots["ir_horizontal_Wm2"].iloc[i], 0),
                _format_value(slots["ghi_Wm2"].iloc[i], 0),
                _format_value(slots["dni_Wm2"].iloc[i], 0),
                _format_value(slots["dhi_Wm2"].iloc[i], 0),
                str(EPW_MISSING_ILLUMINANCE),
                str(EPW_MISSING_ILLUMINANCE),
                str(EPW_MISSING_ILLUMINANCE),
                str(EPW_MISSING_LUMINANCE),
                _format_value(slots["wind_dir_deg"].iloc[i], 0),
                _format_value(slots["wind_speed_ms"].iloc[i], 1),
                str(EPW_CLOUD_COVER_PLACEHOLDER),
                str(EPW_CLOUD_COVER_PLACEHOLDER),
                str(EPW_MISSING_VISIBILITY),
                str(EPW_MISSING_CEILING),
                str(EPW_MISSING_PRESWEATHOBS),
                str(EPW_MISSING_PRESWEATHCODES),
                str(EPW_MISSING_PRECIP_WATER),
                f"{EPW_MISSING_AEROSOL:.3f}",
                str(EPW_MISSING_SNOW_DEPTH),
                str(EPW_MISSING_DAYS_LAST_SNOW),
                str(EPW_MISSING_ALBEDO),
                str(EPW_MISSING_LIQ_PRECIP_DEPTH),
                str(EPW_MISSING_LIQ_PRECIP_RATE),
            ]
            assert len(fields) == len(EPW_FIELD_ORDER), (
                f"EPW field count mismatch: built {len(fields)} fields, "
                f"spec requires {len(EPW_FIELD_ORDER)}"
            )
            rows.append(",".join(fields))

        return rows


def clamp_dew_point_and_diffuse(
    dry_bulb: np.ndarray,
    dew_point: np.ndarray,
    ghi: np.ndarray,
    dhi: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, int, int]:
    """Cap dew point at dry bulb and diffuse at global horizontal radiation.

    The ensemble median is taken per variable, so in an hour where the
    four models disagree the median dew point can exceed the median dry
    bulb, and the median diffuse can exceed the median global (coastal fog
    hours). Neither is physical. Missing-value sentinels (dew point/dry
    bulb >= 99, radiation >= 9999) and NaN are left as they are.

    Rounding preserves order, so clamping rounded values (a written EPW)
    gives the same fields as clamping before formatting.

    Returns the clamped dew point and diffuse, and the number of hours
    changed in each.
    """
    dry_bulb = np.asarray(dry_bulb, dtype=float)
    dew = np.asarray(dew_point, dtype=float).copy()
    ghi = np.asarray(ghi, dtype=float)
    dhi = np.asarray(dhi, dtype=float).copy()
    with np.errstate(invalid="ignore"):
        dew_fix = (dry_bulb < 99) & (dew < 99) & (dew > dry_bulb)
        dhi_fix = (ghi < EPW_MISSING_RADIATION) & (dhi < EPW_MISSING_RADIATION) & (dhi > ghi)
    dew[dew_fix] = dry_bulb[dew_fix]
    dhi[dhi_fix] = ghi[dhi_fix]
    # nan-ok: counting True values in boolean masks; no data is summed
    return dew, dhi, int(dew_fix.sum()), int(dhi_fix.sum())


def _missing_for_slot(slot_key: str) -> int | float:
    """Return the EPW-spec missing sentinel for a populated-data slot.

    Slots cal-resilience normally fills (temperature, humidity,
    pressure, radiation, wind) get standard EPW sentinels when the
    upstream TMY is missing the column; this is a defensive case
    rather than a normal-operation path.
    """
    if slot_key in {"dry_bulb_C", "dew_point_C"}:
        return 99.9
    if slot_key == "rh_pct":
        return 999
    if slot_key == "pressure_Pa":
        return 999999
    if slot_key in {"ghi_Wm2", "dni_Wm2", "dhi_Wm2", "ir_horizontal_Wm2"}:
        return EPW_MISSING_RADIATION
    if slot_key == "wind_dir_deg":
        return 999
    if slot_key == "wind_speed_ms":
        return 999
    return 9999


def _format_value(value: float, decimals: int) -> str:
    """Format a numeric EPW field, preserving integer-ness where appropriate.

    EPW data rows are space-conscious; we keep one decimal for
    temperatures and wind speed, zero decimals for RH/pressure/
    radiation. NaN passes through as the corresponding missing
    sentinel — but TMY DataFrames produced by climakitae should not
    contain NaNs by construction.
    """
    import math

    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "9999"
    if decimals == 0:
        return str(round(float(value)))
    return f"{float(value):.{decimals}f}"
