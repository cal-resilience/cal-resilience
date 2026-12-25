# LOCA2-Hybrid bias exposure, per hazard

The hazards read **LOCA2-Hybrid** daily fields via direct-S3 Zarr
(`downscaling_method="Statistical"`, Architecture D — see
[`cal_adapt_data_acquisition.md`](cal_adapt_data_acquisition.md)), not WRF. This
memo names the **documented biases of those fields and which hazard is exposed to
each** — modelled on the per-variable table in
[`weather_library_methodology.md`](weather_library_methodology.md), which does the
same for the weather library's WRF fields.

**This is a statement of exposure, not a correction.** In the spirit of the
`unassessed_fraction` convention in [`water_supply_drought.md`](water_supply_drought.md),
it names the gap rather than papering over it. Correcting any bias is out of scope
(issue dev#247).

## What is bias-corrected, and what is not

**PresRat is the only bias-correction layer** (Pierce et al. 2015). The `cadcat`
Zarr stores are already PresRat-corrected at source; cal-resilience adds none
(`cal_adapt_data_acquisition.md` §"Bias adjustment"). PresRat is a
precipitation-anchored quantile method: it corrects the **distribution and mean**
of `pr`, and the temperature fields carry the LOCA statistical bias-correction to
the training observations. The **radiation and humidity fields are not
independently observationally bias-corrected** — they inherit the driving GCM and
downscaling skill.

## Per-variable exposure

> **Correction (2026-09, dev#332 / dev#340; supersedes the `rsds`, RH and `wspeed`
> readings below and the section "The one exposure that is a convention, not a
> field").** Those rows came from the NASA POWER comparison. The CIMIS
> ground-truth attribution reverses them. Against measured station data, the
> FAO-56 10 m→2 m wind adjustment is about right (+3.6% vs measured 2 m wind) and
> contributes about 0% of the mean ETo bias. LOCA2 solar runs high and e_a dry at
> station points, the opposite sign to POWER/CERES, whose offsets were the
> point-vs-areal artifact. The ETo high bias is a composite of warm (−2.2%),
> high-solar (−2.0%) and dry (−1.7…−2.4%) input biases, each about equal. See
> [`projected_eto_dataset.md`](projected_eto_dataset.md) §1 and
> [`nasa_power_assessment.md`](nasa_power_assessment.md); the size of the total
> is #23. The scored SPEI-12 uses Hargreaves-Samani PET
> ([`drought_spei.md`](drought_spei.md)), so the Penman-Monteith ETo bias reaches
> drought only through the reported, unscored Penman-Monteith companion.

| LOCA2 field | Obs. bias-corrected? | Documented bias | What a reviewer should know | Source |
|---|---|---|---|---|
| `pr` | Yes — PresRat | Atmospheric-river / frontal **intensification underestimated** | LOCA2 is systematically conservative on AR intensity; PresRat anchors the distribution but does not restore the intensification signal. A real low bias on the wettest events. | Baek 2024; Pierce 2015 |
| `tasmax` / `tasmin` | Yes — LOCA statistical BC | Small | Cross-checked against an independent reanalysis (NASA POWER/MERRA-2): regional daily-max **+0.3 °C**, daily-min **−0.9 °C**. Low residual. | `nasa_power_assessment.md` (use 1) |
| `rsds` (shortwave) | No | Marine-layer **low-cloud representation** | An independent cross-check vs CERES agrees inland (~−1 %); the apparent −6 % in coastal SoCal is a **point-vs-areal scale artifact** of the ~100 km comparison, not a field bias (LOCA2's 3 km grid *resolves* the marine-layer coast/inland gradient). | `nasa_power_assessment.md`; `weather_library_methodology.md` (marine layer) |
| `hursmax` / `hursmin` (RH) | No | Marine-layer **RH representation** (direction not established). **Trend: too moist; the observed long-term decline in RH is missing** (see below) | Coastal RH / `e_a` differences vs reanalysis share the solar gap's spatial signature and are likewise scale artifacts; inland, agreement. The trend bias is a separate matter: a per-cell baseline percentile removes a mean offset, not a missing drying trend. | `nasa_power_assessment.md`; `weather_library_methodology.md`; CEC-500-2026-028 App. C |
| `wspeed` (10 m) | No | Raw 10 m field: no observational BC. **Convention exposure:** the framework's FAO-56 10 m→2 m adjustment over-predicts `u2` by ~14.5 % (median; +48 % over mountain terrain). | This is a *use-convention* exposure, not a field bias — it enters only the Penman-Monteith path (ETo), biasing ETo ~+5 % high. It does **not** affect `high_wind`, which reads the raw 10 m field. | `nasa_power_assessment.md` (use 2, dev#317/dev#328) |
| Noah-MP runoff | Forced by PresRat-corrected LOCA2 | Inherits the `pr` AR/frontal low bias | Basin runoff is a downstream product of LOCA2 precip; the precip low bias propagates. | `water_supply_drought.md` |

## Per-hazard exposure

| Hazard | LOCA2 fields read | Biases inherited |
|---|---|---|
| **drought** (SPEI-12) | Scored: `pr`, `tasmax`, `tasmin` (Hargreaves-Samani PET). Reported, unscored Penman-Monteith companion: also `rsds`, `hursmax`, `hursmin`, `wspeed` | Scored: the `pr` AR/frontal low bias in the precipitation term and the temperature fields in the PET term. The Penman-Monteith ETo bias (see the correction above) reaches only the unscored companion. |
| **extreme_heat** | `tasmax` | Temperature (small). |
| **extreme_cold** | `tasmin` (with `tasmax`) | Temperature (small). |
| **high_wind** | `wspeed` (10 m) | The raw 10 m wind field only. **Not** exposed to the FAO-56 2 m adjustment — that is ETo-only. |
| **wildfire** | `tasmax`, `wspeed`, `pr`, `hursmin` (plus the static CAL FIRE FHSZ, a non-LOCA2 layer) | `pr` low bias (antecedent precipitation); temperature; marine-layer RH; **the missing RH drying trend, through VPD in the compound test: likely an understatement of future fire-weather days** (see below). |
| **water_supply** (v0.3 drought) | Noah-MP basin runoff (LOCA2-forced) + `pr` | `pr` AR/frontal low bias, propagated through runoff. |

`wildfire_smoke` is a stub (no LOCA2 read yet). The **static** hazards —
`flooding` (FEMA NFHL), `earthquake` (USGS NSHM), `sea_level_rise` (OPC + DEM),
`tsunami`/`landslides` (CGS), and the FHSZ portion of `wildfire` — read no LOCA2
and carry none of this exposure (their own source biases are out of scope here).

## Minimum humidity misses the observed drying trend (wildfire)

The Fifth Assessment Pyregence final report (CEC-500-2026-028, October 2026,
Appendix C, "Synthetic Relative Humidity Data") states that the downscaled,
bias-corrected projections used for the Fifth Assessment "systematically
overestimated near-surface moisture and failed to reproduce the observed
long-term decline in relative humidity across California's arid regions",
most of all in the dry season. Fire models calibrated to observed RH "produced
unrealistic declines in projected fire activity" when driven by the projected
RH, and "standard bias correction cannot resolve errors in long-term trends".
The project built a synthetic RH product for that reason.

The scored wildfire indicator, `compound_fire_weather_days`, reads LOCA2
`hursmin` through vapour pressure deficit
([`wildfire_methodology.md`](wildfire_methodology.md) Commitment 1). Its
thresholds are per-cell baseline percentiles, which remove a constant offset
but not a missing trend. So the projected count of compound days is **likely an
understatement**, in the same direction as the hot-model loss the reduced
ensemble already carries. The size has not been measured here; nothing is
corrected. The synthetic RH product would be the way to measure it; it has not
been obtained or checked.

## The one exposure that is a convention, not a field

> **Superseded** by the correction at the top of this memo: against CIMIS
> station data the wind adjustment contributes about 0% of the ETo bias, and
> scored SPEI uses Hargreaves PET. This section is kept as history.

The single largest ETo bias is **not** a LOCA2 field bias: it is the framework's
FAO-56 10 m→2 m wind adjustment (see the `wspeed` row). It accounts for essentially
all of the projected-ETo dataset's documented **+5.5 % high** vs CIMIS
([`projected_eto_dataset.md`](projected_eto_dataset.md) §1; dev#328), because the
apparent LOCA2 solar/humidity input biases proved to be scale artifacts. It is
recorded here because a reviewer reading a high SPEI-driven drought signal should
know the PET term is inflated by a use-convention, not by the climate data.

## The residual, and how it would be closed

The radiation and humidity rows rest on an *independent cross-check* (NASA POWER),
not ground truth — POWER is a reanalysis, not station observation. The clean
confirmation, and the only path to a defensible *correction* of the wind
convention, is comparison against **CIMIS station measurements** (Rs, wind, RH),
which measure the very fields at issue. That is a separate empirical step, not this
documentation.

## References

- Pierce, D. W., et al. (2015). Improved bias correction techniques for hydrological
  simulations of climate change (PresRat). *J. Hydrometeorology*.
- Baek, S. H., et al. (2024). Atmospheric-river intensification underestimation in
  downscaled projections. (Per `weather_library_methodology.md`.)
- California Energy Commission (2026). *Next Generation Science and Wildfire Risk
  Forecast Models for Enhanced Electricity Grid Resiliency (Pyregence)*, final
  project report CEC-500-2026-028, Appendix C.
  https://www.energy.ca.gov/sites/default/files/2026-10/CEC-500-2026-028.pdf
- Allen, R. G., et al. (1998). FAO-56 (the 10 m→2 m wind adjustment, eq. 47).
- [`cal_adapt_data_acquisition.md`](cal_adapt_data_acquisition.md) — PresRat provenance,
  the LOCA2 Zarr read.
- [`nasa_power_assessment.md`](nasa_power_assessment.md) — the independent input
  cross-checks (temperature, solar, humidity, wind) and the ETo-bias decomposition.
- [`weather_library_methodology.md`](weather_library_methodology.md) — the model for this
  table; marine-layer RH/cloud notes.
- [`water_supply_drought.md`](water_supply_drought.md) — Noah-MP runoff forcing.
