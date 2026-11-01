# NASA POWER — what it is good for here, and what it is not

NASA POWER (Prediction of Worldwide Energy Resources, Langley Research Center)
publishes meteorology and solar irradiance as Analysis-Ready Cloud-Optimized
Zarr on anonymous S3, CC BY 4.0. This memo records why cal-resilience reads it
as a **cross-check** and not as a hazard input, so the question is not
re-litigated from scratch.

Adapter: `cal_resilience/data_sources/_nasa_power.py`, registered `nasa_power`.

## What it is

Verified against the store's own consolidated metadata rather than the
documentation:

| | |
|---|---|
| meteorology | `merra2` collection, **0.5° × 0.625°** (361 × 576) — MERRA-2 native, ~55 km |
| solar | `syn1deg` collection, **1.0° × 1.0°** — CERES SYN1deg / GEWEX SRB / FLASHFlux, ~100 km |
| coverage | see below — the time axes lie |
| access | `fsspec.get_mapper(url)` + `xr.open_zarr(consolidated=True)`, no AWS account |
| lineage | reanalysis + satellite — **historical only, today** |

Meteorology variables include `T2M`, `T2M_MIN`, `T2M_MAX`, `T2MDEW`, `RH2M`,
`QV2M`, `WS2M` and `WS10M` with MIN/MAX/RANGE variants, `PRECTOTCORR`,
`EVPTRNS`, `HDD18_3`, `CDD18_3`.

### Two things the stores do not tell you honestly

**The time axes are pre-allocated and NaN-filled.** The daily `merra2` axis runs
to 2029-12-31; `last_available.json` at the bucket root reports real data
through **2026-07-31**. That is 1,249 trailing days of nothing, and
`.sel(time=slice(...))` returns them at full length without complaint. A
validation run against that tail would report either perfect agreement or none,
and neither reads as an error. The adapter therefore bounds every request by the
manifest and raises `PowerCoverageError` rather than clipping — `ds.time[-1]` is
a lie by construction and must never be the bound.

**Solar is two stores with a seam, not one record from 1984.** The POWER *API*
presents 1984-present by stitching GEWEX SRB to CERES SYN1deg. The Zarr does
not:

| store | grid | real data |
|---|---|---|
| `merra2` | 0.5° × 0.625° | 1981-01-01 → 2026-07-31 |
| `syn1deg` | 1.0° | **2001-01-01** → 2026-06-29 |
| `srb` | 1.0° | 1984-01-01 → **2000-12-31, frozen** |

Consequence for use (1) below: LOCA2 historical ends 2014, so a syn1deg-only
solar cross-check gets **2001–2014, fourteen years**. Reaching back to 1984
means splicing across a sensor-lineage change at 2001-01-01 — almost exactly
mid-window, the worst possible place for a trend comparison. `srb` is reachable
as its own collection and is **never auto-spliced**; joining them is a caller's
explicit decision.

## The adapter's reads were checked against POWER's own API

Not assumed. The Zarr store and the REST API are independent paths to the same
data, so one validates the other. Same point (38.5, -121.7), same ten days of
2000, four variables:

| | T2M, days 1-5 |
|---|---|
| POWER REST API | 7.57, 5.74, 7.65, 7.18, 7.53 |
| this adapter, via Zarr | 7.57, 5.74, 7.65, 7.18, 7.53 |

Exact, and likewise for `WS2M`, `WS10M`, `RH2M`. That confirms four things that
were otherwise only assertions: the right collection, the right **LST** time
axis (the store name encodes it and nothing had checked it), units already in
°C rather than LOCA2's Kelvin, and correct nearest-cell snapping.

One difference worth knowing: the API echoes back the coordinate you *asked
for*. The adapter reports the cell it actually read — here `(38.5, -121.875)`,
a **15 km** displacement the API does not surface.

**The check also found a bug**, which is the better argument for doing it.
`last_available.json` is not uniformly shaped: alongside seven per-collection
dicts it carries a scalar `updated` timestamp. The parser called `.get()` on
that, raised, and — because the parse is wrapped in a try/except — degraded to
"range check skipped", quietly surrendering the NaN-tail protection it exists
to provide. It appeared to work only because `merra2` is parsed before
`updated` in insertion order. One reordering of that JSON would have made the
guard inert with no symptom.

## Why it is not a scoring input

The framework scores on LOCA2-Hybrid at 1/32° — about 3 km — and samples the
single nearest cell (`cal_adapt_data_acquisition.md`). Against that:

| | resolution | vs LOCA2, by area |
|---|---|---|
| POWER meteorology | ~55 km | ~300× coarser |
| POWER solar | ~100 km | ~1,000× coarser |

One POWER solar cell spans the width of the Central Valley. Sampling it per
building would be a category error dressed as data.

**This is enforced, not just asserted.** No module under `cal_resilience/hazards/`
imports the adapter, `config/hazards.yaml` does not name it, `describe()` carries
`scoring_eligible: False` alongside both resolutions, and
`tests/test_data_source_nasa_power.py` walks the hazard package's AST to keep it
that way. A docstring drifts; an import check does not.

## Why it is worth having anyway

POWER's value is **independence**. It is a different lineage — reanalysis plus
satellite, not downscaled CMIP6 — estimating the same fields.

1. **dev#247 is open.** The ETo validation tests the *implementation* against CIMIS
   station inputs and, in `projected_eto_dataset.md`'s own words, "is NOT a
   validation of the LOCA2 inputs the framework actually runs on, and cannot
   be." POWER can cross-check those inputs at regional aggregate scale, which
   point stations cannot.

   **Measured** (2026-09, `scripts/crosscheck_power_vs_loca2_temp.py`) — a first,
   temperature-only slice, since temperature is the LOCA2 driver already cached
   historically (solar and humidity are not). Over 36 POWER cells covering
   ~18,600 SPI structures, 1991–2014 (LOCA2 ensemble median vs POWER
   `T2M_MAX`/`T2M_MIN`), the LOCA2 inputs agree with the independent MERRA-2
   reanalysis to within about a degree: daily-max **+0.3 °C** (facility-weighted;
   cell range −4.6…+4.2), daily-min **−0.9 °C** (−3.3…+2.0) — LOCA2 nights run
   slightly cooler. A nonzero mean is expected from the ~55 km vs ~3 km scale gap
   and a different lineage, not error; the point is that the LOCA2 fields the
   framework actually runs on are independently corroborated at regional scale —
   which the CIMIS implementation test cannot do. POWER/MERRA-2 is itself a
   reanalysis, not station observation, so this is agreement between two
   independent estimates, a cross-check and **not** a validation against ground
   truth (which dev#247 still needs and POWER cannot supply).

   **Solar** (`scripts/crosscheck_power_vs_loca2_solar.py`) is the second driver,
   and the one the memo most wanted: `rsds` constrains the Penman-Monteith
   ensemble. LOCA2 `rsds` is not cached, so this pulled it from S3 for 7 POWER
   cells (~7,600 SPI structures), 2005–2014, against the 1° `syn1deg` (CERES)
   store — both downwelling shortwave in W m⁻². LOCA2 runs **−14 W m⁻² (−6%)**
   below CERES facility-weighted (cell range −2…−11 %, largest in Southern
   California; the Bay Area agrees to ~1 %). A low shortwave signal is worth
   knowing — it would push computed ETo slightly low — but CERES is
   satellite-derived at ~100 km, not station observation, and part of the gap is
   the ~3 km vs ~100 km scale, so this is a cross-check signal, not a validated
   bias.

   **Humidity** (`scripts/crosscheck_power_vs_loca2_humidity.py`) is the third and
   softest driver. LOCA2 publishes `hursmax`/`hursmin`, not a mean, so this compares
   LOCA2 `(hursmax+hursmin)/2` against POWER mean `RH2M` (both %) over 5 cells
   (~6,100 structures), 2005–2014: LOCA2 runs **+5 RH points** above POWER
   (facility-weighted; range −3…+10). Two caveats dominate the reading:
   `(hursmax+hursmin)/2` tends to *overestimate* the true daily-mean RH, so part of
   the +5 is arithmetic, not a wet bias; and RH is not the `e_a` term
   Penman-Monteith actually consumes. An `e_a` comparison is the real follow-on.

   Taken together the three drivers point the same way for ETo, and against the
   observed sign: temperature ≈, solar low (−6 %) and RH high (+5 pts) would each
   *lower* computed ETo — yet the dataset's documented bias vs CIMIS is +5.5 %
   *high*. That tension is what the dev#325 solar investigation and an `e_a` check
   are for.

   > **Correction (2026-09, dev#332 / dev#340 — supersedes the decomposition and the
   > "Resolved" paragraph below).** Those two paragraphs concluded, from NASA POWER,
   > that the FAO-56 wind adjustment "essentially *is* the high bias" and that LOCA2
   > solar/RH were scale artifacts. The CIMIS *ground-truth* attribution reverses
   > this. Against measured station data: the FAO-56 wind adjustment is ~correct
   > (**+3.6%** vs CIMIS 2 m wind) and contributes **≈0% to the mean ETo bias** (but
   > ±25% per-station scatter over complex terrain — a site error, not a portfolio
   > bias); LOCA2 solar runs **+4.9% high** (not low) and e_a **−7.2% dry** (not
   > moist) — the **opposite sign** to POWER/CERES, whose offsets were the
   > point-vs-areal artifact. The high bias is a **composite**: warm (−2.2%),
   > high-solar (−2.0%, robust to a 2005–2014 legacy-station filter) and dry (−1.7…
   > −2.4%, partly CIMIS oasis siting) — each ~equal, from the LOCA2 *inputs*, not
   > the wind convention. POWER, a reanalysis, is not ground truth and mis-signed
   > both solar and humidity; CIMIS (measured) is the anchor. See
   > `scripts/eto_attribution_cimis_groundtruth.py` and dev#341 for the magnitude.

   **Decomposed** (2026-09, `scripts/eto_bias_decomposition.py`, dev#328) —
   propagating each offset through the framework's own Penman-Monteith on a real
   LOCA2 daily set (Davis, 2010–2014): correcting the LOCA2 input to its
   cross-check value moves ETo by **wind −5.2 %**, **solar +2.3 %**, **RH +4.5 %**,
   and **+0.7 % all three together**. Two readings turn on whether solar/RH are
   real or artifact: the FAO-56 **wind** over-prediction alone lowers ETo by 5.2 %,
   almost exactly the observed +5.5 % *high* — so if solar/RH are proxy/scale
   artifacts (solar's point-vs-areal, dev#325; RH's `(hursmax+hursmin)/2`
   overestimate), the wind adjustment (dev#317) essentially *is* the high bias. If all
   three offsets are real they nearly cancel (+0.7 %), leaving the +5.5 % to the
   convention/implementation or the CIMIS comparator. Either way **wind is the one
   term with the sign and magnitude to explain the high bias**, which is why
   resolving solar/RH real-vs-artifact is the pivot (dev#325, `e_a`).

   **Resolved: solar/RH are largely scale artifacts, so wind is the driver.** The
   `e_a` cross-check (`scripts/crosscheck_power_vs_loca2_ea.py`, dev#327) and the
   solar gap share a spatial signature — both tiny in the Central Valley (solar
   −1 %, `e_a` +3 %) and large in coastal Southern California (solar −7…−9 %, `e_a`
   +30–35 %). A scale-control (`scripts/crosscheck_solar_scale_control.py`, dev#325)
   nails it: sampling LOCA2 `rsds` from the San Diego coast inland *within one
   CERES cell*, it climbs 219→240 W m⁻² (coast −10 % vs CERES → inland −1 %), and
   even a 3-point areal mean halves the gap. The coastal facility point
   undersamples the ~100 km cell's sunnier, drier interior — LOCA2's 3 km grid
   *resolves* a marine-layer coast/inland gradient the coarse POWER/CERES cells
   average away. So the solar and RH "biases" are mostly **point-vs-areal scale
   artifacts, not real LOCA2 input errors**: inland, where there is no coastal
   gradient, LOCA2 and POWER agree. That removes the two low-ETo pushes as real,
   and leaves the **wind adjustment (dev#317) as the standing explanation for the
   +5.5 % high** — a bias in the framework's own convention (FAO-56 10 m→2 m over
   complex/coastal terrain), not in the LOCA2 inputs. The clean confirmation is
   CIMIS station Rs (ground truth), which POWER cannot supply (dev#247).

   POWER's `EVPTRNS` is actual ET, not reference ETo, so it is a separate
   cross-check rather than a driver comparison, and is left for later.

2. **Wind height — the most concrete offer.** LOCA2 publishes 10 m wind only,
   and `hazards/_penman_monteith.py` adjusts it to 2 m by FAO-56 eq. 47, an
   adjustment the memo flags as "least reliable over complex terrain — much of
   California." POWER carries **both `WS2M` and `WS10M`**, so that adjustment's
   error can be measured instead of assumed.

   **Measured** (2026-09, `scripts/measure_power_wind_adjustment.py`). Two runs
   against POWER daily wind. First a six-site terrain-spread check: the empirical
   `WS2M`/`WS10M` ratio ran **0.51–0.79** against FAO-56's fixed **0.748**, the error
   tracking terrain — −5.4% at exposed Point Reyes, +12–16% across the valley and
   desert, **+48% at South Lake Tahoe** (mountain). Then a portfolio-weighted sweep
   over the **SPI structure layer** — 100 unique POWER cells covering **97% of the
   ~26,000 state structures**, facility-weighted (one ~55 km POWER cell holds many
   structures that LOCA2 resolves separately, so the sweep samples per cell, not per
   facility). FAO-56 over-predicts the 2 m wind by a **median +14%** — matching the
   six-site figure — rising monotonically with elevation: **+14%** below 50 m, +25%
   to 200 m, +48% to 500 m, and **~+85% above 1,000 m**. The facility-weighted *mean*
   (+33%) is inflated by a tail of high-elevation, low-absolute-wind cells where the
   percentage explodes, so the median and the elevation banding are the robust reads.
   The comparator is POWER's own (MERRA-2) modelled profile — independent, not ground
   truth — but the size and terrain-dependence show a per-timestep constant is the
   wrong shape for this quantity, and quantify the exposure `_penman_monteith.py`'s
   adjustment carries into projected ETo over the complex terrain that is much of
   California.

3. **`EVPTRNS`** is an independent evapotranspiration estimate.

## Two limitations, not worked around

**No `RH2M_MIN` / `RH2M_MAX`.** POWER's daily meteorology has mean `RH2M` only —
confirmed across all 77 arrays in the store. ASCE Penman-Monteith needs both
bounds. They are derivable FAO-56 style from `T2MDEW` with `T2M_MIN`/`T2M_MAX`,
but a derived RHmin is not an observation, and the adapter will not present one
as such. `T2MDEW` is exposed; the derivation belongs to whoever owns it.

**POWER wind is documented as unsuitable for ETo** in peer-reviewed comparisons,
even where its temperature, solar and humidity are usable. Use (2) above is
about measuring *our* adjustment, never about adopting POWER wind.

## The MCP server — official, and useful for a different job

**<https://power.larc.nasa.gov/ai/mcp>** — `v1.0.0-beta`, MCP protocol
`2025-03-26`. Seven tools: `get_daily_data`, `get_hourly_data`,
`get_monthly_data`, `get_climatology_data`, `get_point_statistics`,
`get_last_available`, `get_parameter`. No authentication.

(An earlier draft of this memo said no official server existed. That was wrong —
the page is not search-indexed, and absence of results was mistaken for absence
of the thing. A third-party wrapper also exists and is *not* what this is.)

**It does not belong in the pipeline**, for reasons that have nothing to do with
provenance now that it is first-party. A hazard assessment must be cache-first,
offline-reproducible and re-runnable years later against identical bytes; a live
call at query time is none of those, and the Zarr store gives the same data in
bulk without the round trip. The adapter stays the pipeline's route.

**It is genuinely useful for exploratory work**, which is a different job. Two
of its tools answer questions that cost several web fetches each while writing
this memo: `get_last_available` returns the coverage manifest the adapter now
hardcodes a URL for, and `get_parameter` would have settled the missing
`RH2M_MIN`/`RH2M_MAX` question in one call. Anyone assessing POWER
interactively should attach it; nothing in `cal_resilience/` should depend on
it.

## The future-climate product

**Update (2026-09-30): it is live and documented, not a roadmap.** POWER now
publishes it as [Future Climate Projections](https://power.larc.nasa.gov/docs/methodology/data/sources_future/) —
downscaled, bias-corrected **NEX-GDDP-CMIP6** curated by NASA's RASI workgroup:
a **22-model** subset, SSP scenarios, ~25 km daily, **2015–2100**, and it
**includes solar** (the projected `rsds` cross-check is in reach, dev#319).

But it is **not reachable by the paths this adapter uses**, confirmed by test:
it is **not in the ARCO Zarr manifest** (`last_available.json` lists only the
seven historical sources), and the **standard temporal API has no future data**
(a 2050 daily request clamps to now; monthly 422s — so it does not surface via the
MCP `get_daily_data`/`get_monthly_data` either).

**The access path is the underlying dataset itself.** POWER *curates and points
to* NEX-GDDP-CMIP6; the data lives on **AWS Open Data, public and anonymous** —
`s3://nex-gddp-cmip6` (us-west-2, NetCDF, CC0), reachable with `anon=True` /
`--no-sign-request`, no credential chain, exactly like the POWER Zarr. Verified
2026-09-30: the bucket lists per model (`ACCESS-CM2`, `CESM2`, …), and `rsds` is
present per model/scenario/variant at
`NEX-GDDP-CMIP6/{model}/{scenario}/{variant}/rsds/rsds_day_{model}_{scenario}_{variant}_gn_{year}.nc`
(one file per year, 2015–2100). So the projected-`rsds` cross-check needs **no
POWER API and no special catalog** — read NEX-GDDP-CMIP6 direct, an independent
CMIP6 downscaling (NEX/BCSD) against LOCA2's projected `rsds`. 25 km is still ~70×
LOCA2 by area, so it stays a cross-check, not a scoring input.

**First cut** (2026-09, `scripts/crosscheck_nex_gddp_vs_loca2_rsds.py`, dev#334) —
the first *projected* solar cross-check there has ever been for these inputs.
LOCA2 (`ssp3-7.0`) vs NEX-GDDP `ssp370` at 2045–2054, three CA cells: LOCA2 runs
**−11 % below** NEX. But this is **one NEX model (ACCESS-CM2) against the LOCA2
ensemble median**, so the magnitude is confounded by model choice — ACCESS-CM2
may simply sit on the sunny end of the CMIP6 spread — and a **multi-model NEX
mean is required** before it says anything about a real projected-solar bias. The
consistent negative sign echoes the historical solar finding; that is all it
supports. Against CIMIS ground truth (dev#340, correction above), LOCA2 solar
runs high at station points, a real −2.0% share of the ETo bias; whether a
projected solar bias exists is what the multi-model comparison (#20) has to show.

The original relay from the POWER team (2026-09-22), kept for provenance:

| | |
|---|---|
| content | CMIP6 projections to 2100, CONUS plus Alaska and Hawaii |
| resolution | **25 km** |
| scenarios | 3 |

| | |
|---|---|
| content | CMIP6 projections to 2100, CONUS plus Alaska and Hawaii |
| resolution | **25 km** |
| scenarios | 3 |
| ensemble | a 22-model subset with limited statistics, plus 6 models with fuller output |
| variables | daily temperature and precipitation, **solar irradiance**, and further parameters aimed at building-performance assessment |
| downscaling | **NASA Earth Exchange (NEX), Ames** — i.e. NEX-GDDP-CMIP6 lineage, consistent with 25 km ≈ 0.25° |
| status | bias corrections being assessed; then incorporation into the POWER tool, then RETScreen coordination |
| timeline | 3–6 months |
| delivery | POWER API certainly; a DAV-like interface hoped for; near-real-time by a special API command at 4–5 days' lag, as RETScreen Expert uses. Details undetermined |

NEX also plan to improve their downscaling ahead of CMIP7.

**What this changes: less than it first appears.** 25 km is a real improvement
on POWER's current ~55 km meteorology and ~100 km solar, but against a 3 km
scoring grid it is still roughly 70× coarser by area. It does not become a
hazard input for a building-scale screen.

**What it does change** is use (1). A projected — not merely historical —
independent estimate of **solar irradiance** is directly interesting, because
`rsds` is one of the variables that collapses the Penman-Monteith ensemble from
15 GCMs to 9 (8 under SSP3-7.0), and it currently has no independent projected
cross-check at all.

Two practical notes for when it lands:

* Delivery is described as **API-first**, not Zarr. The adapter reads Zarr, so
  an API-only release would need a second access path. Worth confirming before
  assuming the existing code reaches it — and worth asking whether the
  projections will surface through the MCP's `get_daily_data`, since that would
  make them explorable long before a Zarr store exists.
* `POWER_STORES` is a dict keyed by collection precisely so a third entry can be
  added without restructuring.

The POWER team invited early testers for the release. Taking that up is cheap
and would put a projected-solar cross-check in reach ahead of general
availability.

### For the POWER team: what Cal-Adapt actually did

They raised a question worth answering precisely, because the common
assumption is wrong. **Cal-Adapt publishes two independent downscaled products,
and this framework scores on the statistical one, not WRF.**

| | WRF (dynamical) | LOCA2-Hybrid (statistical) |
|---|---|---|
| GCMs | 4 | 15 |
| scenarios | ssp370 only | ssp245 / ssp370 / ssp585 |
| resolution | 3 km (9 km outer) | 1/32° ≈ 3 km |
| used here for | the TMY / EPW weather library only | **every Pattern-A hazard** |

All eight Pattern-A call sites pass `downscaling_method="Statistical"`.
WRF's 4-GCM subset is selected on Mahony et al. (2022) North American
performance plus ECS spread (`tmy_methodology.md`, "Why these 4 GCMs"), and
dynamical downscaling costs roughly 10⁴× statistical per model-year, which is
why the subset is small. The 15-GCM commitment is `ensemble_handling.md`
decision 3.

So: not one model, and not a WRF ensemble — a 15-member *statistical*
ensemble for hazards, with a separate 4-member dynamical set used only to
generate weather files.

## What would have to be true for POWER to score here

Recorded so the bar is explicit rather than rediscovered:

* resolution at or near the LOCA2 grid — single-digit km, not 25;
* `rsds`, humidity **bounds** and wind together, since Penman-Monteith needs all
  three and the missing RH bounds are today's blocker;
* a documented bias correction against surface observations over California
  specifically;
* and a reason to prefer it over LOCA2-Hybrid, which is already the framework's
  committed source and is California-tuned.

Meeting the first three would make it a strong validation source. The fourth is
a higher bar and nothing currently suggests it.
