# California Future Weather Library — v0.1.2 release

A set of **207 EnergyPlus Weather (EPW) files** covering **65
representative California locations** across **all 16 Title-24 climate
zones**, for a historical baseline and mid/end-century climate horizons.
Each file is a Typical Meteorological Year (TMY) derived from Cal-Adapt's
5th Assessment WRF dynamical downscaling, processed with climakitae's
TMY3-style weighted-month algorithm.

The library is for **risk screening and comparing periods**: run the same
building model against a **baseline** and a **future** file and read the
change in annual energy use, heating and cooling degree-hours and seasonal
loads, without doing your own downscaling or morphing. It is not a design
weather file. Each file is a median of four simulations, which flattens the
extremes (see Known limitations), so peak-load, equipment-sizing and
design-day work need a single simulation's weather (Cal-Adapt publishes
per-model TMY files) or design conditions instead.

- **Methodology:** [`docs/methods/tmy_methodology.md`](methods/tmy_methodology.md)
  (end-to-end) and
  [`docs/methods/weather_library_methodology.md`](methods/weather_library_methodology.md)
  (bridge defensibility + bias-correction exposure).
- **Status:** v0.1.2 — **complete, 207/207.** The full SSP3-7.0 core
  (195) plus all 12 mid-century bridge overlays. The 8 CZ11/CZ16
  complex-terrain sites use the issue dev#48 true-town sampling.
- **v0.1.2 replaces v0.1.0 and v0.1.1. Replace all 207 files.** The earlier
  files left the `DATA PERIODS` start day blank, which EnergyPlus refuses,
  and carried daylight saving and 29 February in the time axis. v0.1.2 is
  the 8,760-hour non-leap calendar in Pacific Standard Time. See
  [`tmy_methodology.md`](methods/tmy_methodology.md) and the `CHANGELOG`.

---

## What's in the set

| Dimension | Value |
|---|---|
| Total EPW files | **207** |
| Distinct locations | **65** representative city sites |
| Title-24 climate zones | **16** (CZ1–CZ16), 4 sites per zone (CZ12 has 5) |
| Hourly records per file | 8,760 (full non-leap year) |
| Data fields written | 10 (see *EPW format* below) |

### Horizons and scenarios

| Folder | Scenario | Horizon | Period | Basis | Count |
|---|---|---|---|---|---|
| `baseline/` | Historical Climate | baseline | **1985–2014** | WRF historical | 65 |
| `ssp370/` | SSP3-7.0 | mid_century | **2031–2060** | WRF SSP3-7.0 | 65 |
| `ssp370/` | SSP3-7.0 | end_century | **2070–2099** | WRF SSP3-7.0 | 65 |
| `ssp245/` | SSP2-4.5 *(bridge)* | mid_century | 2031–2060 | warming-level **1.7 °C** proxy | 6 |
| `ssp585/` | SSP5-8.5 *(bridge)* | mid_century | 2031–2060 | warming-level **2.1 °C** proxy | 6 |

Every one of the 65 locations gets the 3 core files (baseline +
mid/end-century SSP3-7.0). The **12 bridge EPWs** cover 6 representative
locations spanning California's climate regimes — `eureka` (north
coast), `san_francisco` (coastal), `la_civic_center` (urban LA),
`sacramento` (Central Valley), `brawley` (desert), `bishop` (high
desert/mountain) — at SSP2-4.5 and SSP5-8.5 mid-century.

**Why "bridge."** Cal-Adapt's WRF product only publishes Historical and
SSP3-7.0 runs. To approximate the SSP2-4.5 / SSP5-8.5 pathways that LEED
v5 and users also want, the library requests the **global warming level**
that each pathway reaches at mid-century (1.7 °C / 2.1 °C, IPCC AR6 WG1
multi-model means) and pulls WRF at that warming level — same data, same
TMY algorithm, parameterized by *how warm* rather than *which scenario*.
Full rationale in
[`weather_library_methodology.md`](methods/weather_library_methodology.md).
End-century bridges are **not** included in v0.1.x.

### Locations by climate zone

| Zone | Representative sites |
|---|---|
| CZ1  | eureka, fort_bragg, klamath, scotia |
| CZ2  | napa, san_rafael, ukiah, willits |
| CZ3  | half_moon_bay, oakland, redwood_city, san_francisco |
| CZ4  | gilroy, paso_robles, san_jose, sunnyvale |
| CZ5  | lompoc, pismo_beach, san_luis_obispo, santa_maria |
| CZ6  | lax, long_beach, santa_barbara, torrance |
| CZ7  | chula_vista, la_mesa, oceanside, san_diego |
| CZ8  | anaheim, el_toro, long_beach, tustin |
| CZ9  | burbank, la_civic_center, pasadena, pomona |
| CZ10 | el_cajon, redlands, riverside, san_bernardino |
| CZ11 | auburn, grass_valley, marysville, red_bluff |
| CZ12 | concord, lafayette, merced, sacramento, stockton |
| CZ13 | bakersfield, fresno, porterville, visalia |
| CZ14 | barstow, palmdale, trona, twentynine_palms |
| CZ15 | blythe, brawley, el_centro, needles |
| CZ16 | bishop, hetch_hetchy, mount_shasta, sierra_city |

---

## File organization and naming

Files are foldered by scenario and named `{zone}_{city}_{horizon}.epw`:

```
data/processed/weather_files/v0_1_x/
├── baseline/   cz12_sacramento_baseline.epw       (Historical, 1985–2014)
├── ssp370/     cz12_sacramento_mid_century.epw    (SSP3-7.0, 2031–2060)
│               cz12_sacramento_end_century.epw    (SSP3-7.0, 2070–2099)
├── ssp245/     cz12_sacramento_mid_century.epw    (SSP2-4.5 bridge, 1.7 °C)
└── ssp585/     cz16_bishop_mid_century.epw        (SSP5-8.5 bridge, 2.1 °C)
```

> **The folder is significant.** SSP3-7.0 mid-century and the two bridge
> mid-century files share the same filename (`{city}_mid_century.epw`)
> and are disambiguated **only by their scenario folder**
> (`ssp370/` vs `ssp245/` vs `ssp585/`). Preserve the folder structure
> when redistributing.

---

## EPW format

Each file is a standard EPW: an 8-line header followed by 8,760 hourly
records. The library writes **10 meteorological fields** from the WRF
output:

`dry_bulb_C`, `dew_point_C`, `rh_pct`, `pressure_Pa`,
`ir_horizontal_Wm2`, `ghi_Wm2`, `dni_Wm2`, `dhi_Wm2`, `wind_dir_deg`,
`wind_speed_ms`.

Fields not derivable from the WRF variable set are written with the
EPW "missing" sentinel per the format spec.

Provenance is embedded in every file's header so a downstream user can
trace it without external metadata. Example (`baseline/cz12_sacramento_baseline.epw`):

```
LOCATION,SACRAMENTO (T24 CZ 12),CA,USA,Cal Resilience,CALRES_SAC,38.5000,-121.5000,-8.0,5.0
COMMENTS 1,Cal Resilience v0.1.0 TMY-on-WRF EPW. Source: California 5th Climate Change
  Assessment (Cal-Adapt) via climakitae v1.6.0. Scenario: Historical Climate. ...
COMMENTS 2,Methodology: TMY3 weighted-month selection per WRF simulation, then ensemble
  median across 4 simulations. Period: 1985-2014 (baseline). Simulations:
  WRF_EC-Earth3_r1i1p1f1;WRF_MPI-ESM1-2-HR_r3i1p1f1;WRF_TaiESM1_r1i1p1f1;WRF_MIROC6_r1i1p1f1.
  Generated: ... Methods doc: .../docs/methods/tmy_methodology.md
```

Bridge files additionally record the warming-level proxy, e.g.
`Bridge methodology: climakitae warming_level=1.7 C proxy (IPCC AR6
mid-century mean for SSP2-4.5)`.

---

## Methodology summary

- **Source data:** Cal-Adapt 5th Assessment **WRF dynamical downscaling**
  (California's Fifth Climate Change Assessment), accessed via
  **climakitae v1.6.0** (v0.1.0 and v0.1.1: v1.5.2).
- **Ensemble:** four bias-adjusted WRF simulations —
  **EC-Earth3** (r1i1p1f1), **MPI-ESM1-2-HR** (r3i1p1f1),
  **TaiESM1** (r1i1p1f1), **MIROC6** (r1i1p1f1) — aggregated by
  **ensemble median**.
- **TMY construction:** TMY3-style **weighted-month selection** per
  simulation, then median across simulations.
- **Rationale for the four models, the median aggregation, and the
  weighted-month algorithm:**
  [`tmy_methodology.md`](methods/tmy_methodology.md).
- **Bridge defensibility + bias-correction exposure:**
  [`weather_library_methodology.md`](methods/weather_library_methodology.md).

---

## Validation status

- **Internal anchor (implemented):** generated EPWs are validated against
  the **CEC published Heating/Cooling Degree-Day** reference values for
  the Title-24 climate-zone cities
  (`cal_resilience.weather_library.validators.validate_hdd_cdd_for_city`),
  at a **±15 %** tolerance. The CEC table carries 64 reference cities —
  nearly one per library location.
- **External sanity check (done):** an independent comparison of the
  **baseline** EPWs against observation-based COB TMYx.2009-2023 for **63
  of the 65 locations** gives a **near-zero mean bias (+0.00 °C)**, a median
  absolute difference of 0.61 °C and **58 of 63 sites within 1.5 °C**
  (v0.1.1: −0.03 °C, 0.57 °C, 60 of 63). The 2 largest outliers are
  documented complex-terrain known limitations (Bishop +4.89, Sierra City
  −2.17). Full method, results, and the
  reproducibility manifest are in
  [`weather_library_validation.md`](weather_library_validation.md). The
  pass/fail acceptance tolerances remain open (proposal 0003 v2 **Q3**).
- **Field check (done 2026-11-30, report only):** the v0.1.2 baseline
  files were compared with the same stations for wind, humidity and
  daily temperature range, and with the satellite-derived NSRDB typical
  year for solar radiation. The results are the first four items under
  *Known limitations*; tables and limits are in
  [`weather_library_validation.md`](weather_library_validation.md)
  ("Field check of the v0.1.2 files").

---

## Known limitations

- **The ensemble median flattens day-to-day weather.** Each file is the
  hour-by-hour median of four simulations whose typical months come from
  different years. The files have no calm hours (stations: 21 % of
  hours), a 99th percentile wind speed of 5.2 m/s against 8.2 m/s
  observed, and hottest and coldest hours about 1 to 2 °C milder than a
  station year. Means and the seasonal and daily cycles are kept. Do not
  use the files for peak-load or equipment sizing or for counting calm
  or windy hours.
- **Solar radiation is too high.** Annual GHI is 11 % above the NSRDB
  typical year (4 to 25 % by location), direct normal 23 % above and
  diffuse 37 % below, at every sampling point. Photovoltaic yield and
  solar gains from these files are biased high.
- **Summer afternoons are too dry inland.** The June–September dew point
  at 15:00 is a median 3.0 °C below observed (54 of 57 stations) and
  5.3 °C below in the Central Valley, so latent cooling loads are likely
  too low there.
- **Daily temperature range** is too small in winter (median −1.8 °C,
  mainly warm nights) and too large in summer at coastal, inland-south
  and Central Valley stations (+1.2 to +2.5 °C).
- **Single-nearest-cell** sampling at WRF native resolution — a grid-cell
  value, not a station observation. Coastal and complex-terrain sites can
  differ from a nearby station.
- **SSP coverage** is bounded by the WRF catalog: SSP3-7.0 is native;
  SSP2-4.5 / SSP5-8.5 are warming-level **bridges**, mid-century only.
- **No end-century bridges** in v0.1.x (would need additional warming-
  level rows and a methodology amendment).
- **Frontal precipitation** carries a known **low bias** in the
  underlying LOCA2/WRF family (Baek 2024) — atmospheric-river-driven
  extremes are conservative. See `weather_library_methodology.md`.
- These are **Class 1 screening** weather files. Site-specific studies
  (microclimate, urban heat island at building scale, extreme-event
  design) require additional work.

---

## Using the files

The EPWs are standard EnergyPlus format and load directly in EnergyPlus,
OpenStudio, and any EPW-aware tool (Ladybug Tools, DesignBuilder, IES-VE,
eQUEST via conversion). To compare a design across climate futures, run
the same model against the `baseline/` file and the matching
`ssp370/` mid/end-century file for the location, and difference the
results. Every file is built the same way, so the limitations above are
in the baseline and the future files alike. A difference between two
files should be less affected by them than either file's absolute
result; that has not been tested.

## Distribution

The 207 EPWs are distributed **as a versioned release artifact, not
committed to the repository** (proposal 0003 v2 **Q4**, resolved). They
are **not** in the git tree — `data/processed/*` stays gitignored, so
clones remain lean.

- **GitHub Release** —
  [`weather-library-v0.1.2`](https://github.com/cal-resilience/cal-resilience/releases/tag/weather-library-v0.1.2)
  carries `california-future-weather-library-v0.1.2.tar.gz` (38 MB,
  expands to ~340 MB in the `baseline/ ssp370/ ssp245/ ssp585/` layout
  above), plus `SHA256SUMS.txt` (per-file) and a bundle `README.md`.
- **Zenodo** — the same tarball is archived on Zenodo with a citable,
  permanent DOI: **<https://doi.org/10.5281/zenodo.24637942>** (see
  *Citation*). <https://doi.org/10.5281/zenodo.21361853> always resolves to
  the latest version.

To use the files: download and extract the tarball; the folder structure
matches the *File organization* section above. Regenerating them from
source instead is a `cal-resilience` weather-library run (see the methods
docs).

## Citation

If you use the California Future Weather Library, cite the data release:

> cal-resilience. (2026). *California Future Weather Library v0.1.2
> (207 EPW files)* [Data set]. Zenodo.
> <https://doi.org/10.5281/zenodo.24637942>

Also cite the framework (see the repository `README.md` *Citation*
section) and note the underlying Cal-Adapt / California 5th Climate Change
Assessment data source and the climakitae TMY tooling.

## License

- **Framework code and documentation:** BSD 3-Clause (see `LICENSE`).
- **The weather-library EPW data:** **CC-BY-4.0** (Creative Commons
  Attribution 4.0). Reuse freely *with attribution* — cite this data
  release (and its Zenodo DOI) and credit the underlying **Cal-Adapt /
  California 5th Climate Change Assessment** source and the **climakitae**
  TMY tooling.

Cal-Adapt does not publish a single blanket license (terms vary by
dataset); CC-BY-4.0 with the attribution above is the chosen, conservative
basis for these derived weather files.
