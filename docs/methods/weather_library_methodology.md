# Weather library methodology

cal-resilience's published California Future Weather Library
(`cal_resilience.weather_library`) is built on Cal-Adapt's 5th
Assessment WRF dynamical downscaling, processed with climakitae's TMY
weighted-month algorithm. The end-to-end methodology — variables,
ensemble handling, EPW layout, validation — lives in
[`tmy_methodology.md`](tmy_methodology.md). This document focuses on
the two methodological questions that external reviewers ask first:

1. **Bridge defensibility.** What does a "warming_level = 1.7 C TMY"
   actually represent, and on what grounds is it an acceptable
   stand-in for an SSP2-4.5 mid-century EPW that Cal-Adapt does not
   publish?
2. **Bias-correction exposure.** What is bias-corrected at the EPW
   output, what is not, and which user decisions does that affect?

Both correspond to long-running open questions in proposal 0003 v2
(Q2 on bias-correction documentation, Q5 on bridge framing). The
implementation decisions are recorded in the proposal; this
document is the methodology counterpart that external reviewers can
read in isolation.

## Bridge methodology defensibility

### What the bridge EPWs are

The v0.1.x library publishes:

- **195 primary EPWs**: 65 cities × 3 horizons (1985-2014 baseline,
  2031-2060 mid-century, 2070-2099 end-century) × SSP 3-7.0.
- **12 bridge EPWs**: 6 cities (Slate C) × mid-century × SSP 2-4.5
  and SSP 5-8.5. **No baseline or end-century bridges** — the bridge
  product is mid-century-only by design.

The Slate C cities (Eureka CZ 1, San Francisco CZ 3, Los Angeles CZ
9, Sacramento CZ 12, Brawley CZ 15, Bishop CZ 16) span California's
six primary climate regimes so a reviewer can see how the bridge
methodology behaves across climates without committing 65 × 2 = 130
additional EPWs to the bridge sub-library.

### Why bridges exist

Cal-Adapt's WRF dynamical-downscaling catalog publishes only
**Historical Climate** and **SSP 3-7.0**. SSP 2-4.5 and SSP 5-8.5
WRF runs do not currently exist; for the v0.1.x library to offer
any multi-SSP comparison at all, cal-resilience has to produce
those EPWs by an alternative method. We call that alternative
method a "bridge" because it bridges from the published SSP3-7.0
WRF catalog to the SSPs Cal-Adapt does not yet publish.

### The chosen bridge: climakitae's warming-level TMY

climakitae's `TMY` class exposes a `warming_level` parameter (degrees
Celsius from the pre-industrial reference period) that is
scenario-agnostic but reuses the same WRF dynamical downscaling and
the same TMY3 weighted-month algorithm used for the primary path.
A `warming_level = 2.0 C` TMY is "the typical year in the 30-year
window of any SSP scenario that crosses +2.0 C global mean warming."

We map mid-century to warming level via IPCC AR6 WGI Table 4.5
(multi-model mean of `tas` anomaly vs the 1850-1900 reference
period):

| Scenario | Mid-century (2031-2060) anomaly vs 1850-1900 | Bridge warming level |
|---|---|---|
| SSP 2-4.5 | +1.7 C | `warming_level = 1.7` |
| SSP 5-8.5 | +2.1 C | `warming_level = 2.1` |

(For comparison, SSP 3-7.0 mid-century is +2.0 C in the same table.
The SSPs have not diverged much by 2060, which is the empirical
fact that makes the bridge defensible in the first place.)

### Why this bridge over the alternatives

Three plausible bridges were considered:

| Bridge | Source | Cost to implement | What it represents |
|---|---|---|---|
| **warming_level (chosen)** | WRF dynamical downscaling | ~1 day | A typical year at the chosen warming level |
| LOCA2-Hybrid statistical | LOCA2-Hybrid 3 km daily + diurnal anomaly | ~2 weeks | A typical 2031-2060 year under SSP-X via statistical downscaling |
| Calendar-period morph | WRF SSP3-7.0 + monthly offsets from a GCM in the wanted SSP | ~3 days | A typical 2031-2060 year under SSP-X via WRF-then-morph |

The warming-level proxy is the cleanest of the three for v0.1.x:

- **Same physics, same downscaling**. Reuses Cal-Adapt's full
  35-variable WRF output. No novel daily-to-hourly disaggregation
  code, no LOCA2-Hybrid direct-S3 path, no introduction of a
  morphing step that contradicts the proposal's overall TMY-on-WRF
  posture (see [`tmy_methodology.md`](tmy_methodology.md), "Why TMY
  rather than morphing").
- **Same ensemble handling**. Bridges use the same 4-model median
  rule as the primary library.
- **Same validation**. Bridges pass through the same EPW structural
  and HDD/CDD validators as the primary library.

### What a reviewer should and should not conclude

The bridge EPWs **represent**:

- A typical year at the requested warming level, drawn from
  Cal-Adapt WRF's full California-specific dynamical-downscaling
  physics.
- A reasonable approximation of "an SSP 2-4.5 mid-century typical
  year" for **screening and comparing periods** at the
  mid-century horizon (not for design or sizing; see below), because the IPCC AR6 anomaly mapping
  identifies the warming level that an SSP-conditioned 2031-2060
  window would experience on average.

The bridge EPWs **do not represent**:

- A precise SSP 2-4.5 (or SSP 5-8.5) realisation. The warming-level
  proxy is scenario-agnostic by construction; it picks years where
  the global mean warming matches, not years that lie inside an
  SSP-conditioned trajectory.
- A reliable bridge for **end-century** horizons. The SSPs diverge
  substantially after 2060 in AR6 WGI Table 4.5 (SSP 2-4.5 +1.8 C
  vs SSP 5-8.5 +3.5 C by 2081-2100); the warming-level proxy at
  +2.1 C end-century for SSP 5-8.5 would only capture half of the
  SSP-divergence signal at that horizon, and the bridge product
  therefore deliberately omits end-century EPWs.
- An equivalence claim with the WeatherShift Weather File Module's
  morphed CMIP5 / RCP product. WeatherShift's morphing of TMY3
  observations is a different methodology that produces different
  output statistics. See `tmy_methodology.md` "Comparison with
  WeatherShift" for the methodological contrast.

### How the distinction is exposed in the output

- **EPW filename**: bridge EPWs use `ssp245` or `ssp585` in the
  scenario directory (`mid_century_ssp245/`, `mid_century_ssp585/`),
  distinct from the primary `mid_century/` path which is implicitly
  SSP 3-7.0.
- **EPW COMMENTS 2 header**: bridge EPWs add a
  `Methodology: warming_level=X.X C (climakitae bridge proxy);
  representativity_horizon=mid_century_2031_2060;
  ssp_anchor=ssp2-4.5`-style token. This makes the methodology
  visible to a reviewer inspecting the file, even though
  EnergyPlus itself ignores COMMENTS lines.
- **Bundled README**: the published library's `README.md`
  distinguishes primary vs bridge EPWs in its city-by-city table,
  with a link back to this document.

### v0.2+ trajectory

If Cal-Adapt publishes WRF SSP 2-4.5 or SSP 5-8.5 runs at any point,
the bridge sub-library is regenerated as primary EPWs with the
existing pipeline (no methodology change) and the warming-level
proxy retires. The pipeline accepts any scenario parameter
without modification; only the registry's scenario-to-source
mapping flips. The bridge methodology therefore has a built-in
exit path; it is not a permanent feature of the library.

A more ambitious v0.2+ option is the LOCA2-Hybrid statistical
bridge listed above. That would produce SSP-conditioned EPWs (not
warming-level-anchored) at the cost of introducing a daily-to-hourly
diurnal-anomaly disaggregation step. The decision to pursue it
depends on whether external reviewers find the warming-level proxy
acceptable for v0.1.x; the methodology document tracks the option
without committing to it.

## Bias-correction exposure

External reviewers ask, repeatedly: **"What is bias-corrected in
these EPWs, and what is not?"** The answer is non-trivial because
bias-correction enters at three different points in the pipeline,
each operating on different variables and against different
references. This section maps every EPW output variable to the
bias-correction status of its underlying WRF field, so a reviewer
can reason about what the EPW does and does not warrant.

### Where bias-correction enters

Three points in the pipeline:

1. **WRF a priori bias-adjustment** (upstream, baked into
   Cal-Adapt's dataset). Before WRF ingests a GCM, the GCM's
   climatological **monthly-mean temperature, moisture, horizontal
   wind, surface pressure and sea-surface temperature** fields are
   shifted to match the ERA5 reanalysis (1980–2014 climatology),
   and the same shifts are kept for the future period (Pierce et
   al. 2023, CEC data justification memo; Rahimi et al. 2024, GRL,
   which lists the variables; earlier versions of this memo named
   only temperature and wind). The correction
   acts on the boundary forcing, not on WRF's output: the 3 km
   hourly fields the TMY reads are WRF's own, with its own biases
   in means, variability and extremes. Cal-Adapt also publishes
   WRF runs with an *a posteriori* (post-downscaling) correction;
   the TMY does not use them.
2. **climakitae TMY weighted-month selection** (in our pipeline, no
   bias-correction). climakitae's `TMY` class selects "typical"
   calendar months from the bias-adjusted WRF output using the
   Sandia / NREL Finkelstein-Schafer weighted statistic; it does
   not introduce any additional bias-correction step.
3. **cal-resilience post-processing** (in our pipeline, no
   bias-correction). cal-resilience's EPW writer writes the
   climakitae-produced TMY directly to EPW format with unit
   conversion only (Celsius → EPW conventions, m/s → EPW
   conventions, etc.). No additional statistical adjustment.

The net result: **the only bias-correction in the pipeline is the
a priori step on the driving GCMs.** No EPW variable is corrected
against observations at the site or grid cell. Everything
downstream is selection and format conversion.

### Per-variable bias-correction status at the EPW output

| EPW variable | WRF source field | Upstream bias-corrected? | Reference dataset | Limitation reviewers should know |
|---|---|---|---|---|
| Dry-bulb temperature | Air Temperature at 2m (°C) | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | WRF's own 3 km output is not adjusted; means, diurnal range and extremes are WRF's. |
| Dew-point temperature | Derived from mixing ratio and pressure | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | Near-surface humidity is set by WRF's boundary-layer and land-surface physics; WRF's output is not adjusted. |
| Relative humidity | Derived from temperature, mixing ratio and pressure | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | Not evaluated in the literature for this dataset. In the library's station check, summer afternoons are drier than observed at inland stations and the coast has no sign in the daily mean. See note below. |
| Atmospheric pressure | Surface Pressure (Pa) | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | WRF's output is not adjusted. Elevation-driven first-order accuracy from WRF terrain. |
| Wind speed | Wind speed at 10m (m/s) | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | WRF's 10-m winds are not adjusted. Other WRF configurations over-predict light winds at coastal and valley stations and under-predict strong winds in complex terrain; the library's station check does not show the first at airports, and the ensemble median removes calm hours and strong winds from the files. See note below. |
| Wind direction | Wind direction at 10m (deg) | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | Inherited from WRF dynamics; no correction of WRF's output. |
| Global horizontal radiation (GHI) | Instantaneous downwelling shortwave at bottom (W/m²) | No | n/a | GHI inherits WRF cloud-cover skill and the ensemble median removes part of the cloud. In the library's check annual GHI is 4 to 25 % above the satellite-derived NSRDB typical year at every sampling point. See note below. |
| Direct normal radiation (DNI) | Shortwave surface downward direct normal irradiance (W/m²) | No | n/a | WRF-computed (not derived via Erbs decomposition); inherits cloud-cover skill. 12 to 44 % above the NSRDB typical year. See note below. |
| Diffuse horizontal radiation (DHI) | Shortwave surface downward diffuse irradiance (W/m²) | No | n/a | Same as DNI. 26 to 44 % below the NSRDB typical year. See note below. |
| Horizontal infrared from sky | Instantaneous downwelling longwave at bottom (W/m²) | No | n/a | Driven by WRF temperature, humidity, cloud fields. Not directly corrected. |
| Liquid precipitation depth | n/a (sentinel `999`) | n/a | n/a | Not populated; EPW consumers should not rely on the precipitation column. |
| Visibility, ceiling, sky cover | n/a (EPW defaults) | n/a | n/a | EPW conventional sentinels; not derived from WRF. |

The **summary that matters for external reviewers**: no EPW
variable is bias-corrected after downscaling. The driving GCMs'
monthly-mean state (temperature, moisture, wind, surface pressure,
sea-surface temperature) was corrected toward ERA5 before
WRF ran, which removes the large inherited biases the CEC found in
uncorrected runs; every EPW column is then dynamical-downscaling
output with format conversion, carrying WRF's own biases.
Users of the EPWs should weight their conclusions accordingly.

### Specific known biases users should know about

This section was rewritten on 2026-11-29 after a check of each
claim against the literature (#4). Read it with two limits in mind.

**What has been evaluated for this dataset.** The published
evaluations of the WRF runs behind Cal-Adapt (WUS-D3) cover
temperature, precipitation and snow, on the 9 km grid (Rahimi et
al. 2024, GMD; Adhikari et al. 2024). We found no paper that
quantifies its bias in near-surface humidity, 10 m wind or solar
radiation, and none that evaluates the 3 km California grid the
EPWs read. The wind, humidity and cloud statements below therefore
come from evaluations of **other WRF configurations** over
California and the western United States: other years, other
physics options, 3–4 km grids. They give a direction and a rough
size. They are not correction factors for these files.

**What the library's own check adds (2026-11-30).** The released
v0.1.2 baseline files were compared with station-based typical
years at 57 distinct station pairs for wind, humidity and daily
temperature range, and with the satellite-derived NSRDB typical
year for solar radiation (#4; method, tables and limits in
[`weather_library_validation.md`](../weather_library_validation.md),
"Field check of the v0.1.2 files"). Each item below now ends with
what that check found in the files. Where the files and the
literature disagree, the file result is the one that describes the
EPWs; it is a comparison with airport observations over a
different period, not a model evaluation. Two findings are new and
were in no earlier version of this section: the ensemble median
flattens day-to-day variability, and the solar columns are close
to a cloudless year.

**What changed.** Earlier versions of this section said WRF
under-predicts 10 m wind at the coast and over-predicts it at
passes and ridges, and that it over-predicts marine-layer humidity
because of its cloud microphysics. None of the three had a source.
The literature gives the opposite sign for both wind statements
and no settled sign for the third.

- **Temperature: cold in the mountains, damped daily range (in
  the files: damped in winter, too large in summer).** This
  is the one bias documented for the dataset itself. The 9 km
  downscaled GCMs are generally colder than PRISM, by as much as
  5 K in part of the year in some states, mostly over mountains
  and mostly in winter (Rahimi et al. 2024, GMD; those runs have
  no a priori correction). The daily temperature cycle and the
  mountain-to-plain contrast are both too small, and the same
  holds when the same model is driven by ERA5, so the cause is
  WRF's physics, which a correction of the driving GCM cannot be
  expected to remove (Adhikari et al. 2024). WRF/Noah-MP
  simulations of the western United States show a November–April
  cold bias in daily maximum temperature of 1.05–1.32 °C on
  average and up to 5.31 °C at high elevation, which snow-cover
  errors do not explain (Abolafia-Rosenzweig et al. 2025). For the
  EPWs the direct evidence is the library's own check against
  station-based TMYx files
  ([`weather_library_validation.md`](../weather_library_validation.md)):
  annual-mean dry-bulb has a mean bias of 0.00 °C over 63 stations
  and is within 1 °C at 51 of them, and the two large outliers
  (Bishop +4.89 °C, Sierra City −2.17 °C) are complex-terrain
  sites where the WRF cell's terrain differs from the town's, one
  warm and one cold. The field check of the same files tested the
  other two findings. The daily range is too small in winter at 51
  of 57 stations (median −1.8 °C), from warm nights (daily minimum
  +1.4 °C) more than cool days (daily maximum −0.4 °C), and too
  small all year at the 8 desert stations (−2.2 °C). In summer it
  is too **large** at 36 of the 43 coastal, inland-south and
  Central Valley stations (+1.2 to +2.5 °C by group): afternoons
  are warmer and nights cooler than observed. "Damped daily range"
  therefore describes these files in winter and in the desert, not
  in summer. The winter mountain cold bias could not be tested:
  three mountain stations are matched and two of them are the
  terrain outliers. Over all 57 stations the winter mean is
  +0.4 °C, not cold.
- **10 m wind at coastal and valley stations: too high in light
  winds in the literature; not shown by the files.** Evaluations of 4 km WRF against California surface
  stations agree on the sign. For May–June 2010 the mean bias was
  +1.7 m/s at coastal stations (observed mean 3.0 m/s), +1.2 m/s
  in Southern California and +1.3 m/s in the San Joaquin Valley
  (Fast et al. 2014, Table 4). Angevine et al. (2012) found every
  configuration they tested "biased toward higher wind speeds
  than observed". Zhao et al. (2011) and Hu et al. (2015) report
  the same over multi-year runs, concentrated in weak-wind and
  stagnation conditions, and Yver et al. (2013) found the summer
  sea breeze too strong at coastal sites. The field check does not
  find this in the EPWs. Mean wind is lower than observed at 18 of
  21 coastal airports (median −0.27 m/s, a ratio of 0.88), with
  more hours below 2 m/s, not fewer; the Central Valley has no
  consistent sign (5 stations higher, 7 lower); only the
  inland-south stations are higher (8 of 10, +0.18 m/s). Airport
  anemometers stand on open ground and a 3 km cell does not, so
  this does not contradict the cited evaluations. For the EPWs:
  do not assume that wind-driven natural ventilation and
  infiltration are over-stated; at coastal airports the files
  have less wind than was observed. Not bias-corrected.
- **10 m wind in complex terrain: strong winds too low.** The sign
  depends on the wind speed. Light winds are over-predicted (+0.2
  to +1.2 m/s across a 3.3 km ensemble over the intermountain
  West; Pan et al. 2018). Strong winds are under-predicted, most
  at lee-slope and canyon sites: the 3 km HRRR model, which is
  built on WRF, shows this over Wyoming and Colorado (Collins et
  al. 2024) and in Santa Ana events in Southern California (Seto
  et al. 2025). A 3 km grid smooths the terrain that produces gap
  flows and downslope windstorms; in simulations of Sundowner
  winds the bias also follows the surface roughness length the
  land-surface model assigns (Duine et al. 2019). No study
  evaluates a ~3 km WRF climate run at California mountain, ridge
  or pass stations. For the EPWs: wind peaks at exposed mountain
  and foothill stations (CZ 16, parts of CZ 14) are likely too
  low, and the typical-year selection removes extremes in any
  case. The field check could not test this, because the ensemble
  median (next item) lowers the strongest winds in every station
  group and only three mountain stations are matched. Not
  bias-corrected.
- **Calm hours, strong winds and temperature extremes: flattened
  by the ensemble median.** This comes from how the files are
  built, not from WRF. Each EPW is the hour-by-hour median of four
  simulations, variable by variable
  ([`tmy_methodology.md`](tmy_methodology.md), "Ensemble
  handling"), and the four do not have the same weather at the
  same calendar hour. A median of four keeps an event only where
  most of them have it at once. Against 57 stations: no file has a
  calm hour (the lowest hourly wind speed in a file is 0.1 to
  0.7 m/s; stations report calm in a median 21 % of hours); the
  99th percentile wind speed is 5.2 m/s against 8.2 m/s observed,
  lower at 54 stations; the day-to-day spread of dry bulb is 61 %
  of the stations', lower at all 57; the 1st percentile dry bulb
  is 1.7 °C milder and the 99th percentile 1.1 °C cooler. Applying
  the same median to four shifted copies of a station year
  reproduces most of the wind gap and all of the temperature gap:
  against that reference the files' temperature spread is 9 %
  larger and their 99th percentile dry bulb 1.2 °C higher, so the
  simulations are warmer at the top end than the stations and the
  median hides it. Annual and monthly means are not affected. For
  the EPWs: the files carry the typical year's means and cycles
  and understate its peaks. They are not suited to peak-load or
  equipment sizing, to counting calm or windy hours, or to reading
  individual weather events. The effect was inferred from the
  station side; no per-model files were kept from the v0.1.2 build
  to confirm it directly.
- **Marine-layer humidity and low cloud: no established
  direction.** We found no study that quantifies a systematic
  bias in low-cloud fraction or near-surface humidity for the
  California coast in a WRF climate run. What is documented is a
  mechanism, and it sits in the boundary-layer scheme, not the
  microphysics: tested against large-eddy simulation, WRF's
  boundary-layer schemes entrain too little dry air at cloud top
  and give a cooler, moister cloud-topped layer with more liquid
  water (Ghonima et al. 2017; Huang et al. 2013 find the same
  dependence on the boundary-layer scheme). Station comparisons do
  not show a matching wet bias: relative humidity was unbiased at
  coastal stations (+0.2 RH points) and low by 5.5–7.0 points in
  the San Joaquin Valley and Southern California in May–June 2010
  (Fast et al. 2014, Table 4), and a 9-year 4 km run
  under-predicted it generally (Hu et al. 2015). For the EPWs at
  coastal CZs (1, 3, 4, 5, 6, 7): do not assume a sign. The field
  check agrees for the daily mean (June–September relative
  humidity is higher at 10 of 21 coastal stations and lower at 11)
  and finds a daily pattern: at 15:00 the files are warmer
  (+1.5 °C) with relative humidity 10.8 points lower (19 of 21),
  and at 05:00 colder (−1.2 °C, all 21) with relative humidity 8.6
  points higher (18 of 21), while the 05:00 dew point agrees
  (−0.1 °C). The relative-humidity differences at the coast
  follow the temperature cycle more than the moisture content.
  Latent-load work should be validated against TMY3 observations
  at the same airport (`USA_CA_Oakland.Intl.AP.724930.tmy3` etc.).
- **Irrigated Central Valley: irrigation is not modelled; summer
  afternoons are too dry there and across inland California.** The
  WUS-D3 description lists the Noah-MP land-surface model and no
  irrigation scheme (Rahimi et al. 2024, GMD). Adding irrigation
  to WRF brought simulated Central Valley temperature and humidity
  closer to observations (Yang et al. 2017) and reduced dry biases
  in a Northern California forecast system (Carpenter et al.
  2024); in a summer comparison over the valley, Noah and Noah-MP
  did well on temperature and poorly on surface fluxes (Alexander
  et al. 2022). For the EPWs: at stations surrounded by irrigated
  land (CZ 11, 12, 13 and the Imperial Valley in CZ 15)
  growing-season humidity is likely too low and daytime
  temperature too high. The field check measures it: the
  June–September dew point at 15:00 is lower than observed at all
  12 Central Valley stations (median −5.3 °C, range −6.1 to −3.6),
  relative humidity is 8.9 points lower and dry bulb 1.2 °C higher
  (10 of 12). It does not show that irrigation is the cause. The
  same afternoon dryness appears at inland stations outside the
  irrigated valleys (Paso Robles −7.9 °C, Trona −6.1 °C, Riverside
  −4.6 °C) and at 54 of 57 stations statewide (median −3.0 °C),
  and it is small at the two Imperial Valley stations (Brawley
  −1.1 °C, El Centro −1.7 °C). Latent cooling loads from these
  files are therefore likely too low at inland stations in
  general. In the library's own validation Bakersfield (+1.55 °C)
  and Brawley (+1.53 °C) are the warmest annual-mean residuals
  outside the mountains; that fits this explanation and does not
  establish it.
- **GHI / DNI / DHI: not corrected; close to a cloudless year.**
  Solar radiation follows WRF's clouds, and no evaluation of this
  dataset's surface radiation was found. An earlier version of this
  item said the interior climates were less exposed and that the
  coastal error could go either way. The field check compared the
  files with the NSRDB typical year (GOES satellite record,
  1998–2022; Sengupta et al. 2018) at the 50 distinct sampling
  points, and the sign is the same everywhere. Annual GHI is above
  NSRDB at all 50 (median 11 %, range 4 to 25 %), DNI is above at
  all 50 (median 23 %, 12 to 44 %) and DHI is below at all 50
  (median 37 %, 26 to 44 %). The files' annual GHI is a median
  99 % of NSRDB's clear-sky GHI, where NSRDB's own all-sky total
  is 88 % of it. The difference is smallest in the desert (6 %)
  and largest on the far north coast (Klamath 25 %, Eureka 23 %),
  in spring everywhere (16 %) and in the southern Central Valley
  in winter, its fog season (up to 32 %). Two things are known
  about the cause. The ensemble median produces part of it: a
  cloudy hour in one simulation is replaced by the clearer value
  of the others, and the same step applied to the NSRDB year
  raises its GHI by 4 % and its DNI by 7 %. The remaining 6 % in
  GHI and 15 % in DNI is in the simulations or between the two
  periods; too little cloud and too little aerosol would both
  give more direct and less diffuse radiation, and this check
  does not separate them. NSRDB is satellite-derived, not
  measured, and against ground stations it runs about 5 % high in
  hourly GHI (Habte et al. 2017), so the files are above ground
  measurements by at least as much. For the EPWs: photovoltaic
  yield and solar gains computed from these files are biased
  high; cooling loads are biased high and heating loads low to
  the extent solar gains drive them. A comparison with measured
  radiation (CIMIS pyranometers) is left for a later release.

### How the bias-correction status is exposed in the output

The published library exposes the bias-correction status in two
places, from terse to detailed (an earlier version of this section
also described a `BiasCorrection` token in COMMENTS 1; the writer
has never emitted one):

1. **EPW COMMENTS 2 header**: a per-EPW provenance token that
   identifies the climakitae version, the WRF catalog version, and
   the warming-level (for bridges) or scenario (for primary
   EPWs) — so a reviewer can trace back to the dataset.
2. **Published-library README.md**: the Provenance section names
   the four simulations and their a priori bias adjustment and
   points back to this document; the per-variable status and the
   known biases are here, not in the README (an earlier version of
   this section described a "Bias-correction at a glance"
   subsection that the released README does not have).

### What this means for v0.1.x users

A v0.1.x user can rely on these EPWs for:

- **Calendar-period typical-year energy simulations** in California
  energy-modeling work where the focus is monthly-mean temperature
  and seasonal pattern (heating-degree-day /
  cooling-degree-day-dominated loads). The daily temperature range
  is within about 2 °C of observed at most stations, too small in
  winter and too large in summer.
- **Location-specific climate from a 3 km simulation** that
  WeatherShift's morphed-TMY3 output cannot represent: each file
  comes from the model's own cell for that place and period, not
  from a shifted airport record. An earlier version of this list
  named individual weather patterns here (Diablo and Santa Ana
  wind events, atmospheric-river footprints, Central Valley fog
  and heat-dome days). The ensemble-median files do not carry
  individual events (see the ensemble-median item above); a
  per-model file would.

A v0.1.x user should **not** rely on these EPWs for:

- Latent-load calculations without cross-validation against
  station observations: at the coast the sign is not established,
  and at inland stations summer afternoon dew point is 2 to 5 °C
  below observed.
- Wind-driven natural-ventilation or infiltration calculations
  without checking against station wind: the files have no calm
  hours and no strong winds, and mean wind is about 12 % below
  airport observations at the coast.
- Peak-load, equipment-sizing or design-day work: the hottest and
  coldest hours are milder than a station year's (99th percentile
  dry bulb −1.1 °C, 1st percentile +1.7 °C against 57 stations).
- Photovoltaic yield, daylighting or solar-gain-dominated loads
  without correction: annual GHI is about 11 % and DNI about 23 %
  above the satellite-derived NSRDB typical year, and the solar
  columns are close to those of a cloudless year.
- Site-specific risk underwriting; the library is a screening
  product (Arup Class 1 equivalent for weather-file inputs), not
  a Class 2/3 site report.

## References

Bias-correction and evaluation of the dataset:

* Rahimi, S., Huang, L., Norris, J., Hall, A., et al. (2024). *An
  overview of the Western United States Dynamically Downscaled
  Dataset (WUS-D3)*. Geoscientific Model Development, 17,
  2265–2286. https://doi.org/10.5194/gmd-17-2265-2024
* Rahimi, S., Huang, L., Norris, J., Hall, A., et al. (2024).
  *Understanding the Cascade: Removing GCM Biases Improves
  Dynamically Downscaled Climate Projections*. Geophysical
  Research Letters, 51, e2023GL106264.
  https://doi.org/10.1029/2023GL106264
* Adhikari, P., Geerts, B., Rahimi-Esfarjani, S., Smith, K., et al.
  (2024). *Evaluation of the Mountain Hydroclimate across the
  Western United States in Dynamically Downscaled Climate Models*.
  Journal of Hydrometeorology, 25, 1877–1894.
  https://doi.org/10.1175/JHM-D-24-0063.1
* Abolafia-Rosenzweig, R., He, C., Liu, C., Lin, T.-S., et al.
  (2025). *Snow Cover Plays a Non-Dominant Role in WRF/Noah-MP
  Simulated Surface Air Temperature Cold Biases Over the Western
  U.S.* Journal of Geophysical Research: Atmospheres, 130,
  e2025JD044191. https://doi.org/10.1029/2025JD044191

Near-surface wind:

* Angevine, W.M., Eddington, L., Durkee, K., Fairall, C., et al.
  (2012). *Meteorological Model Evaluation for CalNex 2010*.
  Monthly Weather Review, 140, 3885–3906.
  https://doi.org/10.1175/MWR-D-12-00042.1
* Fast, J.D., Allan, J., Bahreini, R., Craven, J., et al. (2014).
  *Modeling regional aerosol and aerosol precursor variability
  over California and its sensitivity to emissions and long-range
  transport during the 2010 CalNex and CARES campaigns*.
  Atmospheric Chemistry and Physics, 14, 10013–10060.
  https://doi.org/10.5194/acp-14-10013-2014
* Zhao, Z., Chen, S.-H., Kleeman, M.J., Tyree, M., et al. (2011).
  *The Impact of Climate Change on Air Quality–Related
  Meteorological Conditions in California. Part I: Present Time
  Simulation Analysis*. Journal of Climate, 24, 3344–3361.
  https://doi.org/10.1175/2011JCLI3849.1
* Hu, J., Zhang, H., Ying, Q., Chen, S.-H., et al. (2015).
  *Long-term particulate matter modeling for health effect studies
  in California – Part 1: Model performance on temporal and
  spatial variations*. Atmospheric Chemistry and Physics, 15,
  3445–3461. https://doi.org/10.5194/acp-15-3445-2015
* Yver, C.E., Graven, H.D., Lucas, D.D., Cameron-Smith, P.J., et
  al. (2013). *Evaluating transport in the WRF model along the
  California coast*. Atmospheric Chemistry and Physics, 13,
  1837–1852. https://doi.org/10.5194/acp-13-1837-2013
* Pan, L., Liu, Y., Knievel, J., Delle Monache, L., et al.
  (2018). *Evaluations of WRF Sensitivities in Surface Simulations
  with an Ensemble Prediction System*. Atmosphere, 9, 106.
  https://doi.org/10.3390/atmos9030106
* Collins, E., Lebo, Z.J., Cox, R., Hammer, C., et al. (2024).
  *Forecasting High Wind Events in the HRRR Model over Wyoming and
  Colorado. Part I: Evaluation of Wind Speeds and Gusts*. Weather
  and Forecasting, 39, 705–723.
  https://doi.org/10.1175/WAF-D-23-0036.1
* Seto, D., Jones, C., Siuta, D., Wagenbrenner, N., et al. (2025).
  *Evaluation of HRRR Wind Speed Forecast and WindNinja Downscaling
  Accuracy during Santa Ana Wind Events in Southern California*.
  Weather and Forecasting, 40, 525–541.
  https://doi.org/10.1175/WAF-D-24-0013.1
* Duine, G.-J., Jones, C., Carvalho, L.M.V., Fovell, R.G. (2019).
  *Simulating Sundowner Winds in Coastal Santa Barbara: Model
  Validation and Sensitivity*. Atmosphere, 10, 155.
  https://doi.org/10.3390/atmos10030155

Solar radiation reference:

* Sengupta, M., Xie, Y., Lopez, A., Habte, A., Maclaurin, G.,
  Shelby, J. (2018). *The National Solar Radiation Data Base
  (NSRDB)*. Renewable and Sustainable Energy Reviews, 89, 51–60.
  https://doi.org/10.1016/j.rser.2018.03.003
* Habte, A., Sengupta, M., Lopez, A. (2017). *Evaluation of the
  National Solar Radiation Database (NSRDB): 1998–2015*. NREL
  Technical Report NREL/TP-5D00-67722.
  https://www.osti.gov/biblio/1351859

Marine boundary layer and land surface:

* Ghonima, M.S., Yang, H., Kim, C.K., Heus, T., et al. (2017).
  *Evaluation of WRF SCM Simulations of Stratocumulus-Topped Marine
  and Coastal Boundary Layers and Improvements to Turbulence and
  Entrainment Parameterizations*. Journal of Advances in Modeling
  Earth Systems, 9, 2635–2653.
  https://doi.org/10.1002/2017MS001092
* Huang, H.-Y., Hall, A., Teixeira, J. (2013). *Evaluation of the
  WRF PBL Parameterizations for Marine Boundary Layer Clouds:
  Cumulus and Stratocumulus*. Monthly Weather Review, 141,
  2265–2271. https://doi.org/10.1175/MWR-D-12-00292.1
* Yang, Z., Dominguez, F., Zeng, X., Hu, H., et al. (2017).
  *Impact of Irrigation over the California Central Valley on
  Regional Climate*. Journal of Hydrometeorology, 18, 1341–1357.
  https://doi.org/10.1175/JHM-D-16-0158.1
* Alexander, G.A., Holmes, H.A., Sun, X., Caputi, D., et al.
  (2022). *Simulating land-atmosphere coupling in the Central
  Valley, California: Investigating soil moisture impacts on
  boundary layer properties*. Agricultural and Forest Meteorology,
  317, 108898. https://doi.org/10.1016/j.agrformet.2022.108898
* Carpenter, R.L., Gowan, T.A., Lillo, S.P., Strenfel, S.J., et
  al. (2024). *Improving a WRF-Based High-Impact Weather Forecast
  System for a Northern California Power Utility*. Atmosphere, 15,
  1244. https://doi.org/10.3390/atmos15101244

## Cross-references

- [`tmy_methodology.md`](tmy_methodology.md) — full v0.1 methodology
  and WeatherShift comparison. This document is the
  bias-correction + bridge supplement to that one.
- [`docs/proposals/0003-future-weather-library-and-site-screening.md`](../proposals/0003-future-weather-library-and-site-screening.md) — proposal 0003 v2.
  Closes proposal Q2 (bias-correction documentation) and Q5
  (bridge framing) of the open-questions section.
- [`cal_resilience/weather_library/bridge_tmy.py`](../../cal_resilience/weather_library/bridge_tmy.py) — implementation
  of the warming-level bridge generator.
- [`cal_resilience/weather_library/validators.py`](../../cal_resilience/weather_library/validators.py) — `validate_epw_file`
  and the `cal-resilience weather validate` CLI, which exercise
  both primary and bridge EPWs against the same structural and
  HDD/CDD contracts.
