# California Future Weather Library — sanity validation & comparison

Companion to the
[weather library release](weather_library_release.md). This document
defines how the generated EPWs are sanity-checked against an independent
reference and how the baseline and future horizons are compared against
each other. It records the reference source, the recommended tooling, and
the metric set. It **does not** fix the acceptance tolerances — those are
the open empirical decision in proposal 0003 v2 **Q3** and are left to a
deliberate calibration pass.

## Two references, and why the distinction matters

The library carries **two** independent yardsticks. Keeping them separate
is the whole point — one is internal to the framework, the other must be
genuinely external.

1. **Internal anchor — CEC HDD/CDD (already implemented).**
   `validators.validate_hdd_cdd_for_city` compares each generated EPW's
   computed Heating/Cooling Degree Days to the **CEC published**
   Title-24 reference values (`data/cec_hdd_cdd_ca.yaml`, 64 reference
   cities) at a **±15 %** tolerance.

2. **External sanity check — observation-based TMYx.**
   An independent comparison against **Climate.OneBuilding.Org (COB)
   TMYx** files, which are Typical Meteorological Years built from NOAA's
   **Integrated Surface Database (ISD)** hourly *station observations*
   (ISO 15927-4 selection; solar backfilled from ERA5). This is the
   observation-anchored reference a WRF-derived baseline should be tested
   against.

> **Do not use onebuilding's "California Climate Zones" (CTZ) folder as
> the independent reference.** Those CTZ files (CTZ2016 / CTZ2022 /
> CTZ2025, etc.) are the **CEC Title-24 reference weather years** — the
> same lineage as our internal CEC anchor. Validating against them would
> be circular. Use the **standard TMYx state folder**
> (`USA_CA_*_TMYx.*`) for the independent check; CTZ may be shown
> alongside only as a secondary "what the CEC uses" cross-reference.

## Reference acquisition (COB TMYx)

- **Vintage:** use **`TMYx.2009-2023`** as the primary comparand (a
  15-year window centred ~2016 — a reasonable recent-historical anchor to
  sit against the WRF 1985–2014 baseline). Optionally also pull
  `TMYx.2011-2025` to show the observation-side trend.
- **Location (state folder):**
  `https://climate.onebuilding.org/WMO_Region_4_North_and_Central_America/USA_United_States_of_America/`
  — California entries are named `USA_CA_...`.
- **Filename convention:**
  `USA_CA_<Location>.<ISD_ID>_TMYx.2009-2023.zip`, e.g.
  `USA_CA_San.Francisco.Intl.AP.724940_TMYx.2009-2023.zip`.
- **Each zip contains** the EPW plus a **STAT** file (already reports
  HDD/CDD, monthly means, and ASHRAE design temperatures — convenient for
  validation) and a **DDY** file (ASHRAE 2021 design conditions in
  EnergyPlus format).
- **Cost / licensing:** free, no registration. COB requests a citation —
  *Lawrie, L.K., Crawley, D.B. 2022. "Development of Global Typical
  Meteorological Years (TMYx)."* Underlying data is NOAA ISD (public
  domain) plus ERA5/Copernicus for solar (attribute Copernicus/ECMWF when
  solar is used).

### Station coverage

The check covers the subset of the 65 library locations that have a
co-located ISD station (major cities / airports) — this still spans every
terrain class and most Title-24 zones. Confirmed stations for the
recommended stress-test set:

| Location | Zone | ISD station | Terrain (stress role) |
|---|---|---|---|
| Eureka / Arcata AP | CZ1 | 725940 | coastal (fog, diurnal damping) |
| San Francisco Intl | CZ3 | 724940 | coastal |
| Sacramento Intl | CZ12 | 724839 | Central Valley (tightest-agreement anchor) |
| Fresno Yosemite Intl | CZ13 | 723890 | Central Valley |
| Los Angeles Intl | CZ6 | 722950 | coastal urban |
| Bishop | CZ16 | 724800 | high desert / mountain |
| Imperial County AP (Brawley) | CZ15 | 747185 | hot desert |
| Redding Muni | CZ11 | 725920 | interior north |

Small library sites without a co-located station (e.g. `trona`,
`hetch_hetchy`, `sierra_city`) are out of scope for the external check
and remain covered by the internal CEC anchor only.

## Recommended tooling

Build a **single reproducible Python script** that ingests, per location,
the `{baseline, TMYx reference, mid_century, end_century}` EPWs and emits
a tidy delta table — reused for **both** baseline-vs-reference and
baseline-vs-future comparisons.

- **Primary loader — `pvlib.iotools.read_epw`** (BSD-3-Clause). Returns a
  pandas `(DataFrame, metadata)`; ideal for looping over all 207 files
  and computing annual/monthly means, HDD/CDD, and percentiles with
  vectorized pandas.
- **Design conditions — `ladybug` (`ladybug.epw.EPW`)**. Parses the
  heating/cooling design conditions from the EPW header and can read the
  companion DDY/STAT, where the ASHRAE 99.6 % / 0.4 % design temps live.
  *License note:* ladybug is **AGPL-3.0**; importing it as a dependency
  does not relicense this repo, but if AGPL is a concern the design temps
  can be parsed directly from the DDY/STAT text instead.
- **Dependency status:** `pvlib` is declared under the optional
  `cal-resilience[weather-validation]` extra (keeps the core install
  lean); `scripts/compare_epw.py` uses it. `ladybug` (design conditions)
  can be added to the same extra if/when the design-temperature leg is
  wired in.
- **Manual spot-check tools** (a handful of representative sites, not the
  batch): **Big Ladder Elements** (desktop) and the **CBE Clima Tool**
  (web) for presentation-grade per-site figures.

Our own `cal_resilience.weather_library` already reads EPW dry-bulb and
computes HDD/CDD; the comparison harness can reuse that for the internal
CEC leg and add `pvlib` only for the external/full-field leg.

## Metric set

For each in-scope location, compute for **baseline vs TMYx.2009-2023**
(and reuse the same metrics for **baseline → mid → end** as deltas):

1. **Annual mean dry-bulb (°C)** — the primary test.
2. **12 monthly mean dry-bulb** — seasonal-cycle shape (correlation + max
   monthly deviation); catches sign / month-index bugs.
3. **HDD & CDD** (base 18.3 °C / 65 °F) — annual totals, difference and
   ratio.
4. **Dry-bulb percentiles** (1 / 50 / 99) + **mean diurnal range**.
5. **ASHRAE 99.6 % heating / 0.4 % cooling design dry-bulb** (from
   DDY/STAT).
6. **Annual mean dew point & RH** (report; coastal-flagged). Monthly
   means and the June–September 15:00 and 05:00 means are reported in
   the field check of the v0.1.2 files below.
7. **Annual mean wind speed & GHI** (report only, low weight). Seasonal
   means, the share of hours below 2 m/s and the 95th and 99th
   percentiles are in the same field check, with GHI, DNI and DHI
   against the NSRDB typical year.
8. **Elevation delta** (WRF cell vs station) as an explanatory covariate
   for temperature offsets. Emitted by `--batch` as the `wrf_elev_m`,
   `tmyx_elev_m`, and `d_elev_m` columns (read from the EPW header
   altitudes), so the temperature offset can be read alongside the
   elevation gap that drives it.

### Robustness ranking (most → least robust for this check)

Annual mean dry-bulb → monthly mean dry-bulb → HDD/CDD → dry-bulb
percentiles & diurnal range → design temps → dew point/RH → wind & solar.
**Gate** the sanity check on temperature and HDD/CDD; treat wind, solar,
and coastal RH as **informational only** (they share no source with the
WRF fields and both sides carry known biases). Informational does not
mean small: the field check of the v0.1.2 files below finds differences
in wind, humidity and solar radiation that are larger and more
consistent in sign than the temperature differences.

## Interpreting results — expected offset vs real bug

Present per-site deltas in one table, grouped by Title-24 zone **and**
terrain class (coastal / valley / desert / mountain) so legitimate
microclimate offsets aren't mistaken for defects.

**Expected / acceptable:**
- A modest warm offset in TMYx (more recent 2009–2023 window vs the
  1985–2014 baseline).
- Larger offsets at coastal (Eureka, SF), mountain (Bishop), and
  sharp-gradient sites — grid-cell averaging vs point station, and
  land/ocean cell mixing damping coastal diurnal range.
- Differing "typical" months and month-boundary discontinuities (two
  independent TMY selections) — compare distributions/means, not
  day-for-day.
- Poor wind and GHI/DNI agreement — low-weight by design. Measured for
  v0.1.2 in the field check below.

**Signals of a real problem:**
- Annual mean dry-bulb off by more than ~1.5–2 °C at a **non-coastal,
  low-relief** site (Sacramento, Fresno) — Valley sites should agree
  tightest; a large offset there points to cell-selection, unit, or
  TMY-weighting error rather than microclimate.
- Sign errors in the seasonal cycle, an off-by-one month index, or a
  constant offset consistent with a unit bug (°C↔°F, or a 273.15 K slip).
- The **same-direction** bias across all 16 zones larger than the
  base-period difference can explain — a pipeline-wide issue.
- Diurnal range collapsed toward zero (daily-mean data leaking into an
  hourly field) or flat-lined/clipped hourly values.

## Horizon-delta reporting (baseline → mid → end)

The same loader and metric set produce the intended headline output: for
each location, the **change** from baseline to mid-century and to
end-century (ΔDBT mean, ΔCDD/ΔHDD, Δdesign temps). This is the value
proposition of the library — a defensible, per-location climate signal —
and needs no external reference (it is internal, baseline-relative).

## Validation results (full set, 63 locations)

`scripts/compare_epw.py --batch scripts/tmyx_station_manifest.json
--tmyx-dir <downloaded TMYx>` compares every baseline EPW to its matched
observation-based TMYx.2009-2023 station. **63 of 65** locations matched
to a co-located or nearest ISD station; 2 are excluded (`cz01_fort_bragg`
and `cz16_hetch_hetchy` — their WRF cells are mis-placed and have no
representative station).

### v0.1.2

The same comparison on the 207 v0.1.2 files (climakitae 1.6.0, EC-Earth3
matched exactly):

| | v0.1.2 | v0.1.1 |
|---|---|---|
| Mean Δ (WRF − TMYx) | +0.00 °C | −0.03 °C |
| Median \|Δ\| | 0.61 °C | 0.57 °C |
| Within 1 °C | 51 / 63 | 49 / 63 |
| Within 1.5 °C | 58 / 63 | 60 / 63 |
| Within 2 °C | 61 / 63 | 61 / 63 |

The outliers are the same two: Bishop +4.89 °C (v0.1.1 +4.86) and Sierra
City −2.17 °C (−2.26). Next are LA Civic Center −1.74 °C (−1.80),
Bakersfield +1.55 °C (+1.45) and Brawley +1.53 °C (+1.45). Against v0.1.1
the annual mean temperature of a file moved by a median 0.04 °C (largest
0.29 °C).

Every v0.1.2 file was also checked before release:

- 8,760 rows in non-leap calendar order, a start day of week, time zone
  −8, no missing values and no global radiation at night;
- no hour with dew point above dry bulb or diffuse above global
  horizontal; direct normal × cos(zenith) + diffuse is 94–99 % of annual
  global horizontal (median 97 %);
- the 87 files whose locations share a WRF sampling point (42 groups) are
  identical within each group;
- ladybug-tools parses and round-trips all 207;
- EnergyPlus 26.2 annual runs: the one-zone example model and the PVWatts
  generator example run all 207 with no Severe or Fatal error. The ASHRAE
  90.1-2019 small office completes all 207; 73 report a zone that did not
  converge in warm-up, as 20 of 56 airport TMYx files do in the same model.

### Field check of the v0.1.2 files: wind, humidity, daily range, solar

The comparison above tests dry-bulb temperature. This section reports
the other fields an energy model reads and sets each result against what
[`weather_library_methodology.md`](methods/weather_library_methodology.md)
("Specific known biases users should know about") expects from the
literature (#4). It reads the released v0.1.2 baseline files and changes
nothing in them. Whether a finding calls for a change to the files is a
decision for a later release.

**What was compared.** `compare_epw.py --batch` with `--fields-csv` and
`--groups-csv` writes, for each matched station, the baseline-minus-station
difference in wind speed, dew point, relative humidity, daily temperature
range and dry bulb. Of the 63 matched locations, 57 are distinct pairs of
sampling point and station; locations that share both are counted once.
Stations are grouped by Title 24 zone the way the memo words its
expectations:

| Group | Zones | Stations |
|---|---|---|
| Coastal | CZ 1, 3, 4, 5, 6, 7 | 21 |
| North coast valleys | CZ 2 | 3 |
| Inland south | CZ 8, 9, 10 | 10 |
| Central Valley | CZ 11, 12, 13 | 12 |
| Desert | CZ 14, 15 | 8 |
| Mountain | CZ 16 | 3 |

In the tables below a cell is the median across the group's stations of
library minus station, followed in brackets by the number of stations
where the library is higher / lower (ties are in neither count).

**Two comparisons per station.** Each library file is the hour-by-hour
median of four simulations, variable by variable, and each simulation's
typical months come from its own years
([`tmy_methodology.md`](methods/tmy_methodology.md), "Ensemble
handling"). The four therefore carry different weather at the same
calendar hour. To separate what that median does from what the
simulations do, each baseline is compared twice: with the station file
as published, and with the station file after the same step (four copies
of the station year moved −11, −4, +4 and +11 days along the calendar,
then the hour-by-hour median of the four). The second comparison is
called "after the median step" below.

#### The four-model median removes calm hours, strong winds and part of the temperature extremes

All 57 stations. "Library" and "Station" are medians across stations;
the difference columns are medians of the per-station differences.

| Measure | Library | Station | Difference | Station after the median step | Difference |
|---|---|---|---|---|---|
| Share of hours with no wind | 0.00 | 0.21 | −0.21 (0/57) | 0.08 | −0.08 (0/57) |
| Mean wind speed (m/s) | 2.50 | 2.63 | −0.14 (22/35) | 2.48 | −0.01 (28/29) |
| 95th percentile wind speed (m/s) | 4.6 | 6.2 | −1.9 (4/53) | 5.4 | −0.5 (18/38) |
| 99th percentile wind speed (m/s) | 5.2 | 8.2 | −3.1 (3/54) | 6.5 | −0.8 (11/42) |
| Weather spread of wind speed (m/s) | 0.63 | 1.57 | −1.02 (0/57) | 0.85 | −0.26 (7/50) |
| Weather spread of dry bulb (°C) | 1.85 | 3.04 | −1.18 (0/57) | 1.70 | +0.14 (46/11) |
| 1st percentile dry bulb (°C) | 7.0 | 4.5 | +1.7 (47/9) | 5.8 | +0.3 (34/23) |
| 99th percentile dry bulb (°C) | 32.0 | 33.9 | −1.1 (17/39) | 31.4 | +1.2 (42/14) |

"Weather spread" is the standard deviation of the hourly values about
their mean for that month and hour of day, so the seasonal and daily
cycles are taken out and what is left is the day-to-day weather.

- **Wind.** No library file has a calm hour, and the lowest hourly speed
  in a file is 0.1 to 0.7 m/s (median 0.3). The highest hourly speed in a
  file is 5.1 to 12.4 m/s (median 6.9). The 99th percentile is 2 to 4 m/s
  below the stations in every group, at 54 of 57 stations. The day-to-day
  spread of wind speed is 38 % of the stations'. Most of this is the
  median: after the same step the station's 99th percentile falls from
  8.2 to 6.5 m/s and the remaining gap is −0.8 m/s. Stations report wind
  in whole knots and report light wind below their threshold as calm, so
  part of the 0.21 calm share is the instrument's; the absence of any
  hour below 0.1 m/s in the files is the median's.
- **Temperature.** The day-to-day spread of dry bulb is 61 % of the
  stations' (lower at all 57). The coldest hours are milder (1st
  percentile +1.7 °C, 47 of 57) and the hottest hours cooler (99th
  percentile −1.1 °C, 39 of 57). The median accounts for all of it:
  against the station year after the same step the spread is 9 % larger,
  not smaller, and the 99th percentile is 1.2 °C *higher* (42 of 57). The
  simulations themselves are therefore at least as variable as the
  stations and warmer at the top end; the median hides both.
- **Means survive.** Mean wind speed after the median step differs by
  −0.01 m/s (28 higher, 29 lower) and the annual mean dry bulb has no
  bias (v0.1.2 above).

A median of four keeps an event only where most of the four have it at
the same calendar hour. A wind storm, a calm night, a heat wave or a cold
snap that one simulation's typical month contains is replaced by the
ordinary conditions of the other three. The files therefore represent the
typical year's means and cycles and understate its peaks: they are not
suited to peak-load or equipment sizing, to counting calm or windy hours,
or to reading individual weather events. This is a property of how the
files are built, not of WRF, and no memo stated it before this check.
The per-model files the generator can already write
(`publish_per_model`) keep each simulation's own weather; none was kept
from the v0.1.2 build, so this check infers the effect from the station
side and has not confirmed it on per-model files.

#### Wind speed by group

| | Coastal | North coast valleys | Inland south | Central Valley | Desert | Mountain | All |
|---|---|---|---|---|---|---|---|
| Mean (m/s) | −0.27 (3/18) | +0.56 (2/1) | +0.18 (8/2) | −0.13 (5/7) | −0.21 (2/6) | +0.29 (2/1) | −0.14 (22/35) |
| Mean, after the median step | −0.19 (6/15) | +0.84 (2/1) | +0.33 (8/2) | +0.02 (6/6) | −0.01 (4/4) | +0.39 (2/1) | −0.01 (28/29) |
| Share of hours below 2 m/s | +0.08 (13/8) | −0.17 (0/3) | +0.04 (7/3) | +0.01 (7/5) | −0.03 (3/5) | −0.13 (0/3) | +0.01 (30/27) |
| 99th percentile (m/s) | −3.3 (0/21) | −2.7 (0/3) | −2.5 (2/8) | −3.0 (0/12) | −4.0 (0/8) | −2.1 (1/2) | −3.1 (3/54) |
| 99th percentile, after the median step | −1.6 (2/17) | −0.3 (1/2) | −0.8 (2/8) | −0.7 (2/8) | −0.3 (2/6) | +0.2 (2/1) | −0.8 (11/42) |

- **Expected: too high in light winds at coastal and valley stations.
  Not shown by the files.** Mean wind is lower than observed at 18 of 21
  coastal stations (median −0.27 m/s, a ratio of 0.88) and there are
  more hours below 2 m/s, not fewer. The Central Valley has no
  consistent sign (5 higher, 7 lower). Only the inland south is higher
  (8 of 10; all 10 in winter, +0.38 m/s). Calm coding lowers the station
  mean, so it does not explain a library mean that is lower still. The
  largest coastal shortfalls are at bay-side and ocean-front airports
  (San Francisco −1.48, Oakland −1.40, Los Angeles −1.07 m/s), which are
  open sites; a 3 km cell is not. The result describes these files
  against airport anemometers and does not contradict the cited model
  evaluations, most of which used other networks.
- **Expected: strong winds too low at mountain and foothill stations.
  Not testable.** The median lowers the 99th percentile by 2 to 4 m/s in
  every group, which hides any terrain effect. After the median step the
  desert (−0.3 m/s; CZ 14: Barstow −0.1, Trona +0.3, Twentynine Palms
  +0.3, Palmdale −1.9) and the three mountain stations (+0.2) show no
  shortfall. The coast keeps one (−1.6 m/s, lower at 17 of 21).

#### Humidity, June to September

Hours are the EPW's hour ending 15:00 and 05:00 local standard time.

| | Coastal | North coast valleys | Inland south | Central Valley | Desert | Mountain | All |
|---|---|---|---|---|---|---|---|
| Dew point 15:00 (°C) | −1.3 (2/19) | −3.0 (0/3) | −3.2 (1/9) | −5.3 (0/12) | −1.9 (0/8) | −2.0 (0/3) | −3.0 (3/54) |
| Relative humidity 15:00 (points) | −10.8 (2/19) | −5.2 (0/3) | −10.5 (1/9) | −8.9 (0/12) | −2.8 (0/8) | −5.0 (0/3) | −7.7 (3/54) |
| Dry bulb 15:00 (°C) | +1.5 (15/6) | +0.2 (2/1) | +1.3 (6/4) | +1.2 (10/2) | −0.7 (2/6) | +1.3 (2/1) | +1.2 (37/20) |
| Dew point 05:00 (°C) | −0.1 (10/11) | −0.2 (1/2) | +0.5 (6/4) | −1.1 (2/10) | −0.1 (4/4) | −0.4 (1/2) | −0.2 (24/33) |
| Relative humidity 05:00 (points) | +8.6 (18/3) | +7.1 (3/0) | +9.5 (8/2) | −2.7 (4/8) | −3.9 (3/5) | −9.2 (1/2) | +4.8 (37/20) |
| Dry bulb 05:00 (°C) | −1.2 (0/21) | −0.9 (0/3) | −1.3 (2/8) | −0.9 (4/8) | −0.2 (3/5) | +0.9 (2/1) | −0.9 (11/46) |
| Relative humidity, all hours (points) | −0.6 (10/11) | +0.4 (2/1) | −0.4 (4/6) | −6.4 (2/10) | −2.2 (3/5) | −5.1 (0/3) | −1.1 (21/36) |

The median step leaves these unchanged (15:00 dew point −3.0 °C as
published, −3.1 °C after it), so they are the simulations' own.

- **Expected: growing-season humidity too low in irrigated land (CZ 11,
  12, 13 and the Imperial Valley). Sign confirmed and sized in the
  Central Valley; the cause is not established.** Afternoon dew point is
  lower than observed at all 12 Central Valley stations, by a median
  5.3 °C (range −6.1 to −3.6; library 3.4 °C against 8.9 °C observed),
  with relative humidity 8.9 points lower and dry bulb 1.2 °C higher (10
  of 12). The same afternoon dryness appears at inland stations outside
  the irrigated valleys (Paso Robles −7.9 °C, Trona −6.1, Riverside
  −4.6, Burbank −4.1) and at 54 of 57 stations statewide, and it is
  small at the two Imperial Valley stations (Brawley −1.1 °C, El Centro
  −1.7). The check shows summer afternoons that are too dry across
  inland California. It cannot attribute that to the missing irrigation
  scheme.
- **Expected: no established sign at the coast. Confirmed for the daily
  mean; the daily cycle has one.** Summer relative humidity over all
  hours is higher at 10 coastal stations and lower at 11. By hour the
  files are warmer and drier in the afternoon (dry bulb +1.5 °C, relative
  humidity −10.8 points at 19 of 21) and colder and more humid before
  dawn (dry bulb −1.2 °C at all 21, relative humidity +8.6 points at 18
  of 21), while the dew point agrees at 05:00 (−0.1 °C). The
  relative-humidity differences at the coast follow the temperature
  cycle more than the moisture content.

#### Daily temperature range

| | Coastal | North coast valleys | Inland south | Central Valley | Desert | Mountain | All |
|---|---|---|---|---|---|---|---|
| Range, Dec–Feb (°C) | −1.3 (4/17) | −1.3 (0/3) | −4.1 (0/10) | −1.1 (2/10) | −2.6 (0/8) | −2.6 (0/3) | −1.8 (6/51) |
| Daily maximum, Dec–Feb | −0.3 (7/14) | +0.0 (2/1) | −1.4 (1/9) | −0.1 (6/6) | −0.4 (1/7) | −1.5 (1/2) | −0.4 (18/39) |
| Daily minimum, Dec–Feb | +0.9 (16/5) | +1.4 (3/0) | +2.5 (10/0) | +1.1 (9/3) | +2.2 (7/1) | +1.1 (2/1) | +1.4 (47/10) |
| Range, Jun–Aug (°C) | +1.7 (17/4) | −0.7 (1/2) | +1.2 (8/2) | +2.5 (11/1) | −0.5 (3/5) | −2.6 (1/2) | +1.4 (41/16) |
| Daily maximum, Jun–Aug | +1.1 (14/7) | −0.8 (1/2) | +1.0 (6/4) | +0.8 (10/2) | −1.0 (2/6) | +1.1 (2/1) | +0.8 (35/22) |
| Daily minimum, Jun–Aug | −1.0 (3/18) | −0.1 (0/3) | −1.4 (3/7) | −1.2 (3/9) | −0.8 (2/6) | +0.9 (2/1) | −1.0 (13/44) |
| Range, year (°C) | +0.2 (13/8) | −1.1 (0/3) | −1.5 (2/8) | +0.2 (7/5) | −2.2 (0/8) | −2.3 (1/2) | −0.4 (23/34) |

- **Expected: too small at all stations. True in winter; the opposite in
  summer at most stations.** In December to February the range is too
  small at 51 of 57 stations (median −1.8 °C; inland south −4.1 °C at
  all 10). Warm nights contribute more (daily minimum +1.4 °C, 47 of 57)
  than cool days (daily maximum −0.4 °C, 39 of 57; the same sign as the
  winter daily-maximum cold bias in the literature, and smaller). The
  desert is too small all year (−2.2 °C, all 8).
- In June to August the range is too **large** at 36 of the 43 coastal,
  inland-south and Central Valley stations (+1.2 to +2.5 °C by group):
  afternoons are warmer and nights cooler than observed. The median step
  narrows the range a little by itself, so against the station year
  after that step the summer excess is larger (+2.0 °C statewide, 46 of
  57).
- The station files cover 2009–2023 and the library 1985–2014. A warmer
  recent period would make the library look colder, so it does not
  explain the warm winter nights.

#### Winter dry bulb at mountain stations

**Expected: too cold. Not testable.** Three mountain stations are
matched, and two are the complex-terrain outliers of the annual
comparison: Bishop +4.4 °C, Mount Shasta 0.0 °C, Sierra City (against
the Blue Canyon station) −3.2 °C for the December to February mean. Over
all 57 stations the winter mean is +0.4 °C (40 higher, 17 lower), which
is not cold.

#### Solar radiation

**Reference.** Airport stations do not measure solar radiation. The
solar columns of the TMYx files come from the ERA5 reanalysis, so they
are a model estimate. Two references are used, neither a ground
measurement:

1. the TMYx (ERA5) column at the same 57 stations, from the station
   comparison above;
2. the National Solar Radiation Database typical year (NSRDB, GOES
   satellite record 1998–2022, v4.0.0 `tmy-2022`; Sengupta et al. 2018),
   read at the grid point nearest each file's WRF sampling point (0.4 to
   2.6 km away) by `scripts/compare_epw_nsrdb.py`. The 65 baseline files
   use 50 distinct sampling points and each point is counted once.

NSRDB is the better of the two: it sees clouds from satellite at 4 km.
Against ground stations its hourly GHI runs about 5 % high and its DNI
under 10 % high (Habte et al. 2017), so a library value above NSRDB is
above the ground measurements by at least as much. A check against
measured radiation (the CIMIS pyranometers) is left for later: those
stations are not the library's locations and need their own matching
and quality screening.

**Against the TMYx column** annual GHI is higher at all 57 stations, by
a median 182 kWh/m² (9 %; 82 to 270 kWh/m²).

**Against NSRDB**, the ratio library / NSRDB of the annual or seasonal
total (median across the group's points, range in brackets):

| Group | Points | GHI, year | GHI, Dec–Feb | GHI, Mar–May | GHI, Jun–Aug | GHI, Sep–Nov | DNI, year | DHI, year |
|---|---|---|---|---|---|---|---|---|
| Coastal | 20 | 1.13 (1.08–1.25) | 1.11 (1.07–1.17) | 1.17 (1.11–1.25) | 1.12 (1.05–1.31) | 1.11 (1.06–1.24) | 1.27 (1.21–1.44) | 0.63 (0.57–0.70) |
| North coast valleys | 1 | 1.14 | 1.16 | 1.20 | 1.09 | 1.13 | 1.28 | 0.63 |
| Inland south | 6 | 1.11 (1.10–1.15) | 1.13 (1.08–1.15) | 1.18 (1.14–1.19) | 1.08 (1.06–1.13) | 1.09 (1.08–1.13) | 1.25 (1.19–1.30) | 0.63 (0.61–0.67) |
| Central Valley | 12 | 1.10 (1.09–1.14) | 1.18 (1.03–1.32) | 1.15 (1.13–1.18) | 1.05 (1.04–1.07) | 1.08 (1.06–1.13) | 1.23 (1.17–1.39) | 0.65 (0.56–0.71) |
| Desert | 7 | 1.06 (1.04–1.07) | 1.07 (1.05–1.10) | 1.07 (1.04–1.08) | 1.05 (1.04–1.08) | 1.03 (1.03–1.06) | 1.17 (1.14–1.24) | 0.65 (0.60–0.66) |
| Mountain | 4 | 1.10 (1.08–1.12) | 1.08 (1.05–1.13) | 1.14 (1.10–1.19) | 1.08 (1.08–1.10) | 1.07 (1.03–1.12) | 1.22 (1.12–1.23) | 0.65 (0.62–0.74) |
| All | 50 | 1.11 (1.04–1.25) | 1.12 (1.03–1.32) | 1.16 (1.04–1.25) | 1.08 (1.04–1.31) | 1.09 (1.03–1.24) | 1.23 (1.12–1.44) | 0.63 (0.56–0.74) |

A sampling point shared by files in two zones is counted in the first
zone's group, which is why the groups here are smaller than the station
groups.

The library is above NSRDB in GHI and in DNI at all 50 points and below
it in DHI at all 50. In annual totals the medians are GHI 2,218 against
1,974 kWh/m², DNI 3,160 against 2,472 and DHI 302 against 471. The gap
is largest where and when there is most cloud: the far north coast
(Klamath 1.25, Eureka 1.23 for the year; 1.31 and 1.27 in June to
August), spring everywhere, and the southern Central Valley in winter,
its fog season (Visalia 1.32, Merced 1.26, Fresno 1.25). It is smallest
in the desert (Twentynine Palms 1.04).

**How much is the ensemble median, and how close to clear sky.** The
second table applies the median step to the NSRDB hourly year (as for
the stations above) and compares the library's annual GHI with NSRDB's
clear-sky GHI, the total a year without cloud would reach at that point.

| Group | GHI, after the median step | DNI, after the median step | DHI, after the median step | GHI / NSRDB clear-sky GHI |
|---|---|---|---|---|
| Coastal | 1.08 (1.05–1.20) | 1.18 (1.13–1.44) | 0.69 (0.60–0.75) | 0.98 (0.91–1.00) |
| North coast valleys | 1.09 | 1.21 | 0.69 | 0.95 |
| Inland south | 1.06 (1.05–1.09) | 1.16 (1.10–1.22) | 0.70 (0.66–0.74) | 0.99 (0.98–1.00) |
| Central Valley | 1.06 (1.05–1.10) | 1.17 (1.10–1.31) | 0.70 (0.60–0.79) | 0.98 (0.94–1.02) |
| Desert | 1.03 (1.01–1.04) | 1.11 (1.07–1.16) | 0.70 (0.66–0.74) | 1.00 (0.98–1.01) |
| Mountain | 1.05 (1.03–1.07) | 1.14 (1.05–1.15) | 0.71 (0.68–0.83) | 0.94 (0.91–0.99) |
| All | 1.06 (1.01–1.20) | 1.15 (1.05–1.44) | 0.70 (0.60–0.83) | 0.99 (0.91–1.02) |

- **The files' solar columns are close to a cloudless year.** The
  library's annual GHI is a median 99 % of NSRDB's clear-sky GHI (91 to
  102 %; above it at 8 of 50 points). NSRDB's own all-sky total is 88 %
  of its clear-sky total at the same points (73 to 95 %).
- **The ensemble median produces part of it.** A cloudy hour in one
  simulation is replaced by the clearer value of the others. Applied to
  the NSRDB year, the median step raises GHI by 4.2 % (2.2 to 6.0 %) and
  DNI by 6.7 %, and lowers DHI by 8.6 %. That is about 4 of the 11
  points of the GHI difference.
- **The rest is in the simulations or between the two periods.** After
  the median step the library is still above NSRDB at all 50 points: GHI
  by 6 % (1 to 20 %), DNI by 15 %, with DHI 30 % lower. This check does
  not show why. Too little cloud and too little aerosol in the
  simulations would both give more direct and less diffuse radiation.
  The periods also differ (1985–2014 against 1998–2022).

For the EPWs: annual GHI is about 11 % above the satellite-derived
typical year and DNI about 23 % above. Photovoltaic yield and solar
gains computed from these files are biased high; cooling loads are
biased high and heating loads low to the extent solar gains drive them.
The bias is largest on the north coast, in spring, and in the Central
Valley in winter.

#### Summary against the memo's expectations

| Field | Expected from the literature | In the v0.1.2 baseline files |
|---|---|---|
| 10 m wind, light-wind hours, coast and valley | Too high | Not shown. Coastal mean 0.27 m/s low at 18 of 21 airports; Central Valley no sign |
| 10 m wind, strongest hours, mountain and foothill | Too low | Not testable. The ensemble median lowers the 99th percentile 2–4 m/s everywhere |
| Coastal humidity | No established sign | No sign in the daily mean. Afternoons drier and warmer, pre-dawn hours more humid and colder |
| Growing-season humidity, irrigated land | Too low | Central Valley afternoon dew point 5.3 °C low at 12 of 12. Also low at 54 of 57 statewide, so irrigation is not shown to be the cause |
| Daily temperature range | Too small everywhere | Too small in winter (51 of 57) and in the desert. Too large in summer at 36 of 43 coastal, inland-south and Central Valley stations |
| Winter dry bulb, mountain | Too cold | Not testable (3 stations, 2 of them terrain outliers) |
| Solar radiation | Not evaluated | GHI 11 % above the NSRDB typical year (4–25 %), DNI 23 % above, DHI 37 % below, at all 50 sampling points; annual GHI is 99 % of NSRDB clear-sky GHI |
| Variability (not in the memo) | — | Calm hours and strong winds absent; day-to-day temperature spread 61 % of observed; produced by the four-model median |

#### Limits of this check

- **Period and selection.** The station years are 2009–2023 and the
  simulations 1985–2014, and each side picks its own typical months. A
  difference of a few tenths of a degree is within that.
- **Stations are airports.** Anemometers stand on open ground, calm is a
  reporting code, and a 3 km cell averages over land the airport does
  not represent. Many airports are in or beside cities, which warms
  their nights.
- **Groups follow zones.** CZ 4 includes stations well inland (Gilroy,
  Paso Robles) that count as coastal here, and CZ 11 includes foothill
  stations that count as Central Valley. The mountain and north coast
  valley groups have three stations each.
- **The median step is emulated.** Copies of one station year a week
  apart are not as independent as four simulations, so the emulation
  slightly understates the flattening. No per-model library files were
  available to test it directly.
- **Report only.** No tolerance is set and nothing gates on these
  results.

### Headline (v0.1.1)

Results reflect the **issue dev#48 true-town sampling** (post-regeneration;
the library is complete at **207/207**).

- **Mean Δ (WRF − TMYx) = −0.03 °C** — essentially **unbiased** across
  California.
- **median |Δ| = 0.57 °C**; **49/63 within 1 °C, 60/63 (95 %) within
  1.5 °C, 61/63 (97 %) within 2 °C.**
- **2 outliers > 2 °C** — **Bishop (+4.86)** and **Sierra City (−2.26)**,
  both complex-terrain *known limitations* (below). The pre-fix worst
  outlier, **Grass Valley (−3.55 → +0.16)**, is resolved by the dev#48 fix.

No systematic pipeline bias, and the Central Valley / desert / coastal
majority reproduce observed climate to within ~1 °C.

### By terrain

- **Central Valley (CZ12–13):** tight — Sacramento +0.78, Fresno +0.33,
  Stockton −0.17, Merced −0.48, Visalia −0.13; Bakersfield +1.45 is the
  warmest valley offset.
- **Deserts (CZ14–15):** within ~1.5 °C — Brawley +1.45, El Centro +1.26,
  Blythe −0.74, Needles −0.40, Twentynine Palms −0.05.
- **Coastal / urban (CZ1,3,5,6,7):** mostly within 1 °C, with a slight
  **cool** WRF tendency at dense-urban/coastal points — LA civic center
  −1.80 (urban heat island the WRF cell doesn't resolve), San Diego
  −1.28, LAX −1.33, San Francisco −0.92; Eureka +0.30.
- **Complex terrain (CZ11, CZ16):** after the dev#48 true-town fix — Grass
  Valley +0.16 (was −3.55), Mount Shasta +0.18 (was +1.56), Marysville
  +0.92, Auburn −1.05, Red Bluff −0.93 are acceptable; the two residual
  outliers are **Bishop** and **Sierra City** (below).

### The diagnostic (pre-fix): two outliers, one root cause

The pre-fix run had two > 2 °C outliers, both complex-terrain **grid-cell /
elevation mismatches** — opposite signs, same cause (this is what
motivated the dev#48 fix below):

- **Bishop (CZ16) +4.97 °C** — WRF cell warmer than the 1250 m station.
- **Grass Valley (CZ11) −3.55 °C** — WRF cell colder than the 730 m town.
  grass_valley *shared* its WRF cell with `sierra_city`; that shared cell
  (10.96 °C) matched Blue Canyon at ~1600 m (+0.23 °C) but was far too cold
  for the Grass Valley town.

Both traced to the WRF single-nearest-cell landing at a different elevation
than the target town in steep terrain. The **dev#48 fix resolves Grass
Valley** (−3.55 → +0.16 °C); the post-fix residuals are **Bishop** and
**Sierra City** (known limitations below). Either way this affects only the
**absolute** baseline; the horizon **deltas** are baseline-relative and
remain valid (a constant offset cancels), so the library's headline product
is unaffected.

### Fix (issue dev#48): decouple WRF sampling from the TMY3 station

The diagnosis found the dominant lever is not WRF physics but the
**sampling coordinate**: the pipeline sampled the WRF grid at the entry's
`latitude/longitude`, which for complex-terrain secondary sites is the
*snapped TMY3 station*, often tens of km away and at a very different
elevation than the town the entry names (Grass Valley and Sierra City both
sampled the identical Blue Canyon point → byte-identical baselines; Hetch
Hetchy sampled the Merced valley floor 98 km away). The fix adds
`sample_latitude / sample_longitude / sample_elevation_m` (+ provenance) to
`T24ClimateZone` and samples WRF at that **true-town** coordinate, while the
TMY3 station keeps its HDD/CDD-validation and EPW-header role. Town coords
are Mapbox-geocoded (rel 1.0, from `t24_cities_ca.yaml`; Hetch Hetchy is a
USGS GNIS override); town elevations are USGS EPQS 3DEP.

Populated for the 8 CZ11/CZ16 sites this pass. Sites whose sample
coordinate differs from the station will **regenerate to different
baselines** — materially for the far-snap sites (Grass Valley, Sierra City,
Auburn, Mount Shasta, Hetch Hetchy), negligibly for the near-station ones
(Red Bluff, Marysville, Bishop). **This change does not regenerate any
EPWs** — it only changes what a future run will produce.

**Complex-terrain known limitations (Bishop, Sierra City).** Two sites have
a residual absolute-baseline error that re-sampling at the town does **not**
fix — the WRF nearest-cell model terrain differs from the town, and only the
absolute value is affected (horizon **deltas** remain valid):

- **Bishop (warm sign).** Its station ≈ town, so re-sampling does not move
  it: the +4.97 °C is a WRF valley-representation issue (Owens Valley), not a
  sampling error.
- **Sierra City (cold sign).** The town sits in a deep North-Yuba canyon
  under the Sierra Buttes, so WRF's coarse nearest-cell at the town
  coordinate still lands on higher surrounding terrain. Re-sampling resolved
  the shared-cell defect (it no longer duplicates Grass Valley), but the
  town-sampled baseline comes out **≈ 8.47 °C vs ~12–13 °C expected** for the
  ~1275 m town. There is no co-located observation to validate it (Sierra
  City is out of scope for the TMYx `--batch`).

An *optional* lapse-rate correction
(`cal_resilience.weather_library.tmy.lapse_rate_adjust`, 6.5 °C/km,
configurable) is provided for a residual WRF-cell-vs-town gap, but it is
inert until the sampled cell's model-terrain (HGT) elevation is known — a
single-point WRF orography lookup, flagged as optional follow-up (no bulk
Cal-Adapt download). It does not address Bishop, and would need the cell HGT
to address Sierra City.

**Per-EPW location documentation.** Each generated EPW now self-documents
its true sampling location in the `COMMENTS 1` header line — site slug,
sampling town name, sampling lat/lon, sampling elevation, and a note that
WRF was sampled at the town while the TMY3 station remains the LOCATION-line
and HDD/CDD bias reference. The `LOCATION` line itself is unchanged (still
the TMY3 station); moving it to the town is a noted future option, not done
here. So anyone opening an EPW can see exactly where it represents.

**`comparison_metadata.csv` writer fixed.** The writer previously stamped
every row with the zone *reference* city (so all four CZ11 rows read "Red
Bluff", etc.). It now resolves the actual site per request and records the
true `city_slug` / `city_name`, the WRF `sample_latitude/longitude/`
`sample_elevation_m`, the separate TMY3 `station_*` columns, and
`wrf_cell_*` columns (populated once cell capture is wired). The
`summary_statistics.csv` writer got the same true-site fix. **The on-disk
CSVs are not rewritten by this change — they are stale until the EPWs are
regenerated** (Cal-Adapt step below), which refreshes them.

**Regeneration (run when adopting the fix, needs Cal-Adapt/WRF access).**
The sampling change is picked up automatically from the catalog — no flag
needed. The generation entrypoint `scripts/run_step8_epw_generation.py`
regenerates the full library (there is no per-city flag). To regenerate
only the affected slots, drive `scripts/retry_failed_epw_slots.py` with a
failures list naming the 8 CZ11/CZ16 slugs, or use
`scripts/smoke_test_one_epw.py` per slug. Always run under `conda run` so
`PROJ_DATA`/CRS stays intact:

```bash
# Full library (simplest; ~all slots). Targeted regen: see retry_failed_epw_slots.py.
conda run -n cal-resilience python scripts/run_step8_epw_generation.py
```

Affected slugs to regenerate: `cz11_grass_valley`, `cz11_auburn`,
`cz11_marysville`, `cz11_red_bluff`, `cz16_sierra_city`,
`cz16_mount_shasta`, `cz16_hetch_hetchy`, `cz16_bishop` (Bishop moves
negligibly). After regen, re-run the `--batch` sanity check and re-stamp
any recorded output hashes.

### Reproducibility

The slug → station mapping is committed at
`scripts/tmyx_station_manifest.json`. To reproduce: for each mapped
filename download its `.zip` (same base name, `.epw` → `.zip`) from the
COB `CA_California` standard-TMYx folder, extract to a directory, and run
the `--batch` command above.

The field check adds two outputs to the same command and one more
script:

```bash
python scripts/compare_epw.py --root <library> \
    --batch scripts/tmyx_station_manifest.json --tmyx-dir <downloaded TMYx> \
    --fields-csv fields.csv --groups-csv groups.csv
python scripts/compare_epw_nsrdb.py --root <library> \
    --csv solar.csv --groups-csv solar_groups.csv
```

`fields.csv` has one row per station and measure (library, station,
difference, and the station value and difference after the median
step); `groups.csv` has the group medians, ranges and sign counts quoted
above. The solar script reads the NSRDB typical-year file from NREL's
public data bucket without credentials and needs `s3fs` and `h5py`; it
takes about 20 minutes for the 65 baseline files.

## Open decision (proposal 0003 v2 Q3)

The **acceptance tolerances** for the external sanity check are
deliberately **not fixed here**. They are the empirical refinement Q3
calls for and should be set from an actual comparison pass, interpreted
through the terrain-class lens above. The existing internal **±15 %**
CEC HDD/CDD tolerance is a reasonable starting reference for the HDD/CDD
leg, but the temperature-offset gates (e.g. the ~1.5–2 °C Valley
threshold) should be confirmed against real deltas before being written
into a passing/failing test. The full-set results above already give
strong evidence — median |Δ| = 0.57 °C (v0.1.2: 0.61 °C), 92–95 % of
locations within 1.5 °C,
and the only 2 outliers being complex-terrain cell/elevation mismatches
(issue dev#48) rather than a temperature bias — which argues for a
**terrain-class-aware** gate (e.g. a tighter Valley/desert bound with an
explicit complex-terrain exception) rather than a single flat tolerance.
This document defines the *method* and the evidence; the *thresholds*
await maintainer direction.

## References

- Lawrie, L.K., Crawley, D.B. (2022). *Development of Global Typical
  Meteorological Years (TMYx).* climate.onebuilding.org.
- Sengupta, M., Xie, Y., Lopez, A., Habte, A., Maclaurin, G., Shelby, J.
  (2018). *The National Solar Radiation Data Base (NSRDB).* Renewable
  and Sustainable Energy Reviews, 89, 51–60.
  <https://doi.org/10.1016/j.rser.2018.03.003>
- Habte, A., Sengupta, M., Lopez, A. (2017). *Evaluation of the National
  Solar Radiation Database (NSRDB): 1998–2015.* NREL/TP-5D00-67722.
  <https://www.osti.gov/biblio/1351859>
- COB sources / methodology:
  <https://climate.onebuilding.org/sources/default.html>
- pvlib `read_epw`:
  <https://pvlib-python.readthedocs.io/en/stable/reference/generated/pvlib.iotools.read_epw.html>
- Ladybug EPW:
  <https://github.com/ladybug-tools/ladybug/blob/master/ladybug/epw.py>
- Big Ladder Elements: <https://bigladdersoftware.com/projects/elements/>
- CBE Clima Tool: <https://clima.cbe.berkeley.edu/>
