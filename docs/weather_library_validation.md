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
6. **Annual mean dew point & RH** (report; coastal-flagged).
7. **Annual mean wind speed & GHI** (report only, low weight).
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
WRF fields and both sides carry known biases).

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
- Poor wind and GHI/DNI agreement — low-weight by design.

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
- COB sources / methodology:
  <https://climate.onebuilding.org/sources/default.html>
- pvlib `read_epw`:
  <https://pvlib-python.readthedocs.io/en/stable/reference/generated/pvlib.iotools.read_epw.html>
- Ladybug EPW:
  <https://github.com/ladybug-tools/ladybug/blob/master/ladybug/epw.py>
- Big Ladder Elements: <https://bigladdersoftware.com/projects/elements/>
- CBE Clima Tool: <https://clima.cbe.berkeley.edu/>
