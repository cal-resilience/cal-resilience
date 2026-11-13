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
  year" for **California-specific energy modeling** at the
  mid-century horizon, because the IPCC AR6 anomaly mapping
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
   climatological **monthly-mean temperature and wind** fields are
   forced to match the ERA5 reanalysis, and the same corrections
   are kept for the future period (Pierce et al. 2023, CEC data
   justification memo; Rahimi et al. 2024, GRL). The correction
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
| Dew-point temperature | Derived from mixing ratio and pressure | No (inherits the corrected large-scale temperature) | n/a | Humidity is WRF-physics-driven; not directly corrected. |
| Relative humidity | Derived from temperature, mixing ratio and pressure | No (inherits the corrected large-scale temperature) | n/a | WRF over-predicts RH in the Pacific marine layer; this propagates to the EPW. See note below. |
| Atmospheric pressure | Surface Pressure (Pa) | No | n/a | Pressure is a model field, not bias-corrected. Elevation-driven first-order accuracy from WRF terrain. |
| Wind speed | Wind speed at 10m (m/s) | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | WRF's 10-m winds are not adjusted; known to under-predict at coastal stations and over-predict in complex terrain. |
| Wind direction | Wind direction at 10m (deg) | Driving GCM only (monthly-mean climatology, a priori) | ERA5 (boundary forcing) | Inherited from WRF dynamics; no correction of WRF's output. |
| Global horizontal radiation (GHI) | Instantaneous downwelling shortwave at bottom (W/m²) | No | n/a | GHI inherits WRF cloud-cover skill. Pacific marine layer low-cloud underestimation is the known bias. |
| Direct normal radiation (DNI) | Shortwave surface downward direct normal irradiance (W/m²) | No | n/a | WRF-computed (not derived via Erbs decomposition); inherits cloud-cover skill. |
| Diffuse horizontal radiation (DHI) | Shortwave surface downward diffuse irradiance (W/m²) | No | n/a | Same as DNI. |
| Horizontal infrared from sky | Instantaneous downwelling longwave at bottom (W/m²) | No | n/a | Driven by WRF temperature, humidity, cloud fields. Not directly corrected. |
| Liquid precipitation depth | n/a (sentinel `999`) | n/a | n/a | Not populated; EPW consumers should not rely on the precipitation column. |
| Visibility, ceiling, sky cover | n/a (EPW defaults) | n/a | n/a | EPW conventional sentinels; not derived from WRF. |

The **summary that matters for external reviewers**: no EPW
variable is bias-corrected after downscaling. The driving GCMs'
monthly-mean temperature and wind were corrected toward ERA5 before
WRF ran, which removes the large inherited biases the CEC found in
uncorrected runs; every EPW column is then dynamical-downscaling
output with format conversion, carrying WRF's own biases.
Users of the EPWs should weight their conclusions accordingly.

### Specific known biases users should know about

These are documented in Cal-Adapt's About-the-Data and in the WRF
literature; cal-resilience inherits them.

- **Pacific marine layer relative humidity over-prediction.** WRF's
  cloud-microphysics parameterisation tends to over-predict
  low-cloud fraction in the California marine layer. This produces
  too-high relative humidity at coastal CZs (1, 3, 4, 5, 6, 7).
  This propagates to dew-point temperature via the RH-temperature
  relation; users running latent-load calculations against coastal
  EPWs should plan validation against TMY3 observations at the
  same airport (`USA_CA_Oakland.Intl.AP.724930.tmy3` etc.).
- **Coastal wind under-prediction at 10 m.** WRF 10-m wind speeds at
  coastal stations are known to under-predict observed wind. This
  affects natural-ventilation and infiltration-load calculations.
  Not bias-corrected.
- **Complex-terrain wind over-prediction.** WRF 10-m wind speeds at
  mountain stations (CZ 16, parts of CZ 14) tend to over-predict
  in passes and ridge stations where the WRF 3 km grid cannot
  resolve the terrain. Not bias-corrected.
- **GHI / DNI cloud-cover dependence.** Solar radiation columns are
  high-skill in California's clear-sky-dominant interior climates
  (CZ 12, 13, 14, 15) but inherit WRF's marine-layer low-cloud
  bias at the coast. The v0.2 validation roadmap includes a
  GHI cross-check against the satellite-derived CONUS GHI product;
  v0.1.x does not.

### How the bias-correction status is exposed in the output

The published library exposes the bias-correction status in two
places, from terse to detailed (an earlier version of this section
also described a `BiasCorrection` token in COMMENTS 1; the writer
has never emitted one):

1. **EPW COMMENTS 2 header**: a per-EPW provenance token that
   identifies the climakitae version, the WRF catalog version, and
   the warming-level (for bridges) or scenario (for primary
   EPWs) — so a reviewer can trace back to the dataset.
2. **Published-library README.md**: a dedicated "Bias-correction at
   a glance" subsection summarising the per-variable status above,
   plus the specific known biases, with a link back to this
   document.

### What this means for v0.1.x users

A v0.1.x user can rely on these EPWs for:

- **Calendar-period typical-year energy simulations** in California
  energy-modeling work where the focus is monthly-mean temperature,
  diurnal-cycle envelope, and seasonal pattern (heating-degree-day
  / cooling-degree-day-dominated loads).
- **California-specific extreme-pattern context** that WeatherShift's
  morphed-TMY3 output cannot represent (Diablo / Santa Ana wind
  events, atmospheric-river footprints, Central Valley fog and
  heat-dome days).

A v0.1.x user should **not** rely on these EPWs for:

- Latent-load calculations at coastal climate zones without
  cross-validation against TMY3 observations.
- Wind-driven natural-ventilation or infiltration calculations at
  coastal or complex-terrain stations without WRF-bias awareness.
- Site-specific risk underwriting; the library is a screening
  product (Arup Class 1 equivalent for weather-file inputs), not
  a Class 2/3 site report.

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
