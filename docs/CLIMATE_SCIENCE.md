# The climate science behind cal-resilience

cal-resilience produces LEED v5 climate resilience workbook outputs for California building portfolios. Every hazard projection it emits — extreme heat days, drought severity, high-wind frequency, wildfire smoke exposure, precipitation extremes — ultimately traces back to **LOCA2-Hybrid**, a 3 km daily CMIP6 downscaled climate product. This document explains what LOCA2-Hybrid is, where it comes from, and why it represents roughly seventy years of scientific and institutional work. The intended reader is a building engineer, sustainability lead, LEED reviewer, or climate-adjacent technologist: technically literate, not a climate scientist.

## 1. From Phillips 1956 to coupled Earth System Models

The first general circulation model (GCM) that recognizably resembles modern climate models was Norman **Phillips' 1956 quasi-geostrophic experiment** at the Institute for Advanced Study — a two-level hemispheric atmosphere that reproduced mid-latitude jets and eddies over thirty simulated days. **Manabe & Wetherald (1967)** at NOAA's Geophysical Fluid Dynamics Laboratory (GFDL) used a one-dimensional radiative–convective model with explicit CO₂, water vapor and ozone radiative physics to produce the first credible CO₂-doubling estimate (~2.4 °C). **Manabe & Bryan (1969)** coupled an atmosphere and ocean GCM for the first time — the AOGCM paradigm.

Through the 1970s–80s, foundational modeling centers consolidated: **NCAR** (Boulder, USA, CCM → CESM2); **GFDL** (Princeton, Manabe lineage → CM4/ESM4); **UK Met Office Hadley Centre** (founded 1990, HadCM2/3 → HadGEM3/UKESM1); **Max Planck Institute Hamburg** (ECHAM → MPI-ESM1.2); **NASA GISS** (Models I/II → ModelE2); plus IPSL (France), CCCma (Canada), MIROC (Japan), CSIRO (Australia), BCC/CAS (China), NCC (Norway), and DOE's E3SM. Resolution evolved from hundreds of kilometers in CMIP1 to ~25–100 km in CMIP6.

## 2. How a climate model is actually built

A GCM is at heart a discretized numerical solution of the **primitive equations** — conservation of momentum, mass, energy, and water — on a rotating sphere. The atmosphere is divided into a three-dimensional grid (typically 1°–2° horizontally, 30–100 vertical levels from surface to ~80 km altitude), and time advances in discrete steps of minutes. The numerical core ("dynamical core" or "dycore") integrates these equations forward in time. Different modeling centers use different dycores — spectral transform (UK Met Office Unified Model), finite-volume (GFDL FV3), finite-element/icosahedral (DWD/MPI ICON), cubed-sphere (NCAR CESM SE) — but all are solving the same underlying physics.

**Parameterizations** handle everything the grid cannot resolve. A 100 km grid cell contains thousands of individual cumulus clouds, billions of raindrops, and a turbulent boundary layer none of which can be represented as discrete entities. Parameterizations estimate the *aggregate* effect of these sub-grid processes from grid-scale variables. The major schemes:

- **Radiative transfer** (e.g., RRTMG): how solar and infrared radiation propagate through the atmosphere, interact with greenhouse gases, clouds, and aerosols.
- **Convection** (Tiedtke, Zhang-McFarlane, Kain-Fritsch): how warm moist air rises and produces rain in clouds smaller than the grid box.
- **Cloud microphysics** (Morrison-Gettelman, P3): how water droplets, ice crystals, and snow form and grow.
- **Planetary boundary layer** (YSU, MYNN): turbulent mixing in the lowest ~1 km.
- **Land surface** (Noah-MP, CLM, JULES, ORCHIDEE): soil moisture, vegetation, snowpack, runoff.
- **Ocean mixing** (KPP, GFDL MOM, NEMO): vertical and horizontal heat and tracer transport.

Each modeling center couples atmosphere, ocean, sea ice, land surface, and (in ESMs) biogeochemistry — terrestrial carbon cycle, ocean biogeochemistry, atmospheric chemistry, dynamic vegetation — through a **coupler** (OASIS, CESM CPL7, GFDL FMS). The full simulation reflects the interaction of ~10 coupled component models, each with its own time step and grid.

**Tuning and calibration.** Once built, the model is tuned — parameter values within plausible physical ranges are adjusted — to bring the simulated climate into agreement with observational targets: top-of-atmosphere radiation balance (within ~1 W/m²), ENSO frequency and amplitude, the ITCZ position, the jet stream, sea ice extent. Tuning is an art, not a science; documentation has improved substantially in CMIP6 versus earlier phases (Hourdin et al. 2017).

**The simulation protocol** for a CMIP6 contribution is standardized:

1. **Pre-industrial control (piControl)**: integrate the coupled system for **≥500 years** (often 1000+) at constant 1850 forcing until quasi-equilibrium. Establishes natural variability baseline.
2. **Historical (1850–2014)**: integrate from piControl initial state with **observed time-varying forcings** — well-mixed GHGs, tropospheric and stratospheric aerosols (CEDS emissions, MACv2-SP), volcanic stratospheric aerosols (Toohey & Sigl 2017), solar irradiance variability (Matthes et al. 2017), and land-use change (LUH2). Multiple realizations with perturbed initial conditions sample internal variability.
3. **Scenarios (2015–2100, optionally extended to 2300)**: integrate forward under ScenarioMIP forcing (see Section 3).

Producing one full CMIP6 contribution — DECK experiments plus historical plus scenarios plus contributions to endorsed MIPs — costs roughly **1–10 million CPU-hours** at a national supercomputing center. The CMIP6 archive totals roughly **20–40 petabytes**.

## 3. Forcing scenarios: from CO₂ doubling to the SSP-RCP matrix

Climate models project the future climate **given an assumed pathway of greenhouse gases, aerosols, and land use**. The history of that pathway specification is itself a story of increasing sophistication.

**Pre-IPCC era (1970s–1980s)**: equilibrium climate sensitivity experiments simply doubled CO₂ from ~280 to ~560 ppm and ran to steady state. Useful for sensitivity studies; useless for projecting actual future climate.

**IS92 (1992)**: the first formal IPCC scenario set — six pathways IS92a–IS92f, parameterized by population, economic growth, energy intensity, and emissions. Used in the IPCC Second Assessment (1996). Now of historical interest only.

**SRES (Special Report on Emissions Scenarios, 2000)**: four socioeconomic storylines for the IPCC Third Assessment and Fourth Assessment:

- **A1**: rapid economic growth, low population growth, rapid technology spread. Subdivided into A1FI (fossil-intensive), A1B (balanced), A1T (non-fossil).
- **A2**: regionalized world, slower convergence, higher population.
- **B1**: rapid transition to service/information economy, environmental sustainability emphasis.
- **B2**: regional sustainability, intermediate population and growth.

SRES drove CMIP3. Its central limitation: scenarios were derived from storylines → emissions → carbon-cycle models → concentrations, a slow sequential model-dependent chain.

**RCPs (Representative Concentration Pathways, 2011)**: a paradigm inversion. **Moss et al. (2010)** proposed defining scenarios by their **radiative forcing target at 2100**, then asking integrated-assessment modelers to produce socioeconomic pathways consistent with that forcing:

| RCP | 2100 forcing | Character | IAM |
|-----|---|---|---|
| RCP2.6 | 2.6 W/m² | Aggressive mitigation, net-negative late century | IMAGE |
| **RCP4.5** | 4.5 W/m² | Stabilization, moderate mitigation | MiniCAM/GCAM |
| RCP6.0 | 6.0 W/m² | Slow stabilization | AIM |
| **RCP8.5** | 8.5 W/m² | High baseline, no climate policy | MESSAGE |

RCPs drove CMIP5 (Taylor et al. 2012) and AR5. Their advantage: forcing pathways were specified up front, ensuring all models received identical concentrations. Their limitation: no socioeconomic context. RCP8.5 specifically was developed by Riahi et al. (2011) as a *high* baseline, not necessarily the most likely no-policy outcome.

**SSPs (Shared Socioeconomic Pathways, 2017)**: O'Neill et al. (2014, 2016, 2017) restored socioeconomic storylines and crossed them with RCP forcing pathways to produce a scenario *matrix*:

- **SSP1: Sustainability ("green road")** — international cooperation, low inequality, low resource intensity.
- **SSP2: Middle of the road** — extension of historical trends.
- **SSP3: Regional rivalry ("rocky road")** — nationalism, high inequality, slow technology. High challenge to both mitigation and adaptation.
- **SSP4: Inequality** — highly stratified development.
- **SSP5: Fossil-fueled development** — rapid growth driven by fossil energy.

The CMIP6 ScenarioMIP **Tier 1** experiments:

| Scenario | Forcing | SSP narrative | Role |
|---|---|---|---|
| **SSP1-1.9** | 1.9 W/m² | Sustainability, 1.5 °C target | Aspirational mitigation |
| **SSP1-2.6** | 2.6 W/m² | Sustainability, 2 °C target | Strong mitigation (RCP2.6 analog) |
| **SSP2-4.5** | 4.5 W/m² | Middle-of-the-road | Central reference (RCP4.5 analog) |
| **SSP3-7.0** | 7.0 W/m² | Regional rivalry, no policy | **High-end no-policy baseline** |
| **SSP5-8.5** | 8.5 W/m² | Fossil-fueled, no policy | Stress test (RCP8.5 analog) |

**The RCP8.5 / SSP5-8.5 controversy.** **Hausfather & Peters (2020)**, *Nature* 577:618–620, argued that RCP8.5 — originally a high-emissions baseline — became implausible as the *expected* trajectory once coal consumption began to decline in the late 2010s. They proposed treating RCP8.5 / SSP5-8.5 as **stress tests** rather than business-as-usual baselines. SSP3-7.0 was introduced in CMIP6 as the new "high-end, no-policy" reference. Subsequent work (Schwalm et al. 2020, Pielke & Ritchie 2021) has continued the debate; the operational consensus is that **SSP5-8.5 remains useful as a high-impact stress scenario** even if its emissions pathway is unlikely.

cal-resilience uses **SSP2-4.5, SSP3-7.0, and SSP5-8.5** — the central, high-end-plausible, and stress-test trio. This mirrors the LOCA2-Hybrid distribution choice for California's 5th Assessment.

**Concentration-driven versus emission-driven.** CMIP6 scenarios are by default *concentration-driven*: ScenarioMIP prescribes time-varying atmospheric concentrations of CO₂, CH₄, N₂O, etc., and each model responds. A subset of ESMs additionally run *emission-driven* configurations where the carbon cycle responds dynamically to prescribed *emissions*; this adds carbon-cycle uncertainty to the projection spread. cal-resilience consumes outputs from concentration-driven runs, the standard configuration.

### 3.8 The CMIP7 transition: ScenarioMIP-CMIP7

The successor to CMIP6 has now been formally specified. **Van Vuuren et al. (2026)**, *Geosci. Model Dev.* 19:2627–2656, published the ScenarioMIP-CMIP7 protocol on 7 April 2026 after a multi-year design process. Three things change materially from the SSP-RCP matrix that drives cal-resilience today.

**Seven scenarios, named by emission character.** CMIP7 abandons the SSPx-y.z naming. The new set is **H (High), HL (High-to-Low), M (Medium), ML (Medium-to-Low), L (Low), VL (Very Low), and LN (Low-to-Negative)** — all Tier 1. Temperature outcomes are no longer baked into scenario names; they will be *determined* by the ESM runs and reported as ranges. The H scenario is explicitly designed to produce forcing *below* SSP5-8.5, formalizing the Hausfather & Peters (2020) critique. The HL and LN scenarios — high-then-rapid-mitigation and low-with-deeper-overshoot respectively — are genuinely new shapes for studying reversibility and overshoot dynamics that CMIP6 did not cleanly represent. The L, VL, and LN scenarios together cover the Paris-Agreement range with different overshoot characteristics.

**Emission-driven by default for CO₂.** Most CMIP7 simulations will run with prescribed CO₂ *emissions* rather than prescribed *concentrations*, letting each ESM's carbon-cycle representation determine atmospheric CO₂. Other GHGs (CH₄, N₂O, halocarbons) remain concentration-prescribed. This adds carbon-cycle feedback uncertainty to the multi-model spread — making CMIP7 ensembles wider, more honest about Earth-system uncertainty, but harder to interpret than CMIP6's concentration-driven runs. cal-resilience users encountering CMIP7-based products in the future should expect a wider ensemble envelope as a feature, not a bug.

**Long-term extensions to 2500 AD.** Where CMIP6 scenarios extended to 2300, CMIP7 extends to 2500. The H-ext and VL-ext extensions are Tier 1; the others are Tier 2. This matters for cal-resilience Pattern C (sea level rise and other slow-response hazards) where the multi-century commitment is the policy-relevant horizon.

**Timeline.** Tier-1 ESM simulations begin in **spring 2026**; additional simulations follow in June 2026. Downscaled CMIP7 products at LOCA2-comparable resolution will take additional years to produce — realistically **2028 to 2030** for first national-scale CMIP7 statistical downscaling products, and **2030+** for California-tuned hybrid statistical–dynamical successors to LOCA2-Hybrid. cal-resilience will therefore remain on CMIP6 SSP-driven LOCA2-Hybrid for the foreseeable future. When CMIP7-based California products do emerge, the framework will need to handle wider ensembles, new scenario shapes (especially HL and LN overshoot trajectories), and explicit accounting for CDR-driven land-use change in the input forcing.

## 4. CMIP and the IPCC cycle

The **World Climate Research Programme (WCRP)** was founded in 1980. Its **Working Group on Coupled Modelling (WGCM)** launched the **Coupled Model Intercomparison Project (CMIP)** in 1995, coordinated by **PCMDI** at LLNL. Each CMIP phase feeds an **IPCC Assessment Report (AR)**:

| Phase | Years | Scenarios | Resolution | IPCC AR |
|---|---|---|---|---|
| CMIP3 | 2005–07 | SRES A1B, A2, B1 | ~250 km | AR4 (2007) |
| CMIP5 | 2011–14 | RCP 2.6/4.5/6.0/8.5 | ~100–200 km | AR5 (2013–14) |
| CMIP6 | 2016–present | SSP1-1.9/1-2.6/2-4.5/3-7.0/5-8.5 | ~25–100 km | AR6 (2021–22) |
| CMIP7 | 2026– | H/HL/M/ML/L/VL/LN | TBD | AR7 (late 2020s) |

CMIP6 (Eyring et al. 2016, *GMD* 9:1937–1958) is the largest organized climate-modeling experiment in history: ~100 models from ~50 modeling centers, ~190 experiments across DECK + historical + 23 CMIP6-Endorsed MIPs. Output is distributed via the **Earth System Grid Federation (ESGF)** (Cinquini et al. 2014) — a peer-to-peer federation of ~25–33 data nodes hosting ~20–40 PB.

**The "hot model" problem.** CMIP6 climate sensitivities span 1.8–5.6 K, considerably wider than CMIP5's 2.1–4.7 K. About one-quarter of CMIP6 models — CanESM5 (~5.6 K), UKESM1-0-LL (~5.4 K), CESM2 (~5.2 K), HadGEM3-GC31-LL — have **equilibrium climate sensitivity (ECS) above the entire CMIP5 range**. Hausfather et al. (2022, *Nature*) showed that the raw CMIP6 multi-model mean overshoots the observationally constrained IPCC AR6 "assessed warming." AR6's likely ECS range narrowed to 2.5–4.0 K. The practical implication: do not naively average all CMIP6 models. LOCA2 and LOCA2-Hybrid use curated subsets — typically following **Mahony et al. (2022)**, who selected an 8-model North-American ensemble screened on model genealogy, historical performance, and ECS plausibility.

## 5. The downscaling problem and two solution families

A GCM grid cell at 100 km treats San Francisco Bay, the Coast Ranges, and the Central Valley as a single number. For portfolio-scale resilience analysis at building or campus scale, we need information at roughly **1–10 km**. Bridging that gap is the **downscaling problem**, with two solution families.

**Dynamical downscaling** runs a high-resolution regional climate model (RCM) — most commonly **WRF** (Skamarock et al. 2008), or RegCM, CCAM, NHRCM — nested inside a GCM, with the GCM providing time-varying lateral boundary conditions. This is process-based, physically consistent, and resolves orographic precipitation, sea breezes, and mesoscale convection. Its cost is high: dynamical downscaling at convection-permitting 3 km costs ~10²–10³× a statistical run, limiting ensembles to a few GCMs. The **CORDEX** program (Giorgi, Jones & Asrar 2009) coordinates dynamical downscaling globally; **NA-CORDEX** covers North America, **EURO-CORDEX** Europe.

**Statistical downscaling** trains statistical relationships between coarse GCM and fine-scale observed climate over a historical period, then applies the learned mapping to future projections. It is cheap (hours–days per model-scenario), so the full CMIP ensemble can be downscaled. Its central assumption — **stationarity** — is that the relationship learned in the historical period will hold under future climate. This assumption is well-defended for marginal distributions of temperature; it is increasingly questionable for snow-albedo transitions, novel climates, and shifting circulation regimes.

**Hybrid approaches** — most notably the UCLA Hall group's work (Walton et al. 2015, *J. Climate*) and now LOCA2-Hybrid — train the statistical analog library on **dynamically downscaled WRF output** rather than on raw historical observations, partially relaxing the stationarity assumption by allowing the analog library to encode physically-resolved future weather patterns.

## 6. The bias-correction family tree

The methodological lineage that produced LOCA2-Hybrid spans roughly twenty years.

**BCSD — Bias-Correction and Spatial Disaggregation** (Wood et al. 2002, 2004). The seminal approach: empirical-CDF quantile mapping at the GCM grid, then spatial disaggregation by scaling a randomly-drawn historical fine-scale monthly pattern. Used in NASA's **NEX-GDDP-CMIP6**.

**BCCA — Bias-Correction and Constructed Analogs** (Maurer & Hidalgo 2008; Maurer et al. 2010). Replaces the scaling step with a **constructed analog**: each coarse GCM day is approximated as a linear combination of historical observed days. Inherits spatial coherence from observed patterns but damps extremes through linear averaging.

**BCCAQ — Bias-Correction Constructed Analogs Quantile-mapping** (Cannon et al. 2015; Werner & Cannon 2016). Layers daily quantile mapping on top of BCCA to recover damped extremes. Used in Canada's **CanDCS-U6**.

**QDM — Quantile Delta Mapping** (Cannon, Sobie & Murdock 2015, *J. Climate*). Quantile mapping that **preserves the model-projected change at every quantile**, not just the mean. The conceptual breakthrough behind most modern bias correction. Used in Climate Impact Lab's **CIL-GDPCIR** product.

**MBCn — Multivariate Bias-Correction with N-pdf transform** (Cannon 2018, *Climate Dynamics*). Generalizes QDM to **multiple variables jointly**, preserving inter-variable dependence (e.g., joint Tmin/Tmax/precipitation statistics). Iterative: random rotation → 1-D QDM on each axis → inverse rotation, repeated to convergence. Used in CanDCS-M6.

**LOCA — Localized Constructed Analogs** (Pierce, Cayan & Thrasher 2014, *J. Hydrometeorology*). The major California-relevant breakthrough. Instead of a global linear combination of analogs, LOCA searches for analog days in a **localized neighborhood** around each target grid cell, then selects the single best-matching local analog. This preserves daily extremes (no averaging), orographic gradients (different cells can pick different analogs), and wet-day frequency. **LOCA was the primary statistical downscaling product for the U.S. Fourth National Climate Assessment (2018)**.

**PresRat — Precipitation Sensitivity Ratio** (Pierce et al. 2015, *J. Hydrometeorology*). A precipitation-specific bias correction that preserves the GCM-projected ratio of change in mean precipitation, the change at every quantile, and the change in wet-day frequency. Critical for California's **atmospheric-river**-driven extreme rainfall.

**LOCA2** (Pierce, Cayan & Feldman 2023, *J. Hydrometeorology*). Updates to LOCA: improved training data, ensemble bias correction, expanded GCM coverage (27 CMIP6 models at 6 km across North America). **LOCA2 is the primary statistical downscaling product for NCA5 (2023)**.

**LOCA2-Hybrid**. The Cal-Adapt product for California's 5th Climate Change Assessment. Combines LOCA2 statistical methods with **UCLA WRF dynamical downscaling at 3 km** (the **WUS-D3** dataset; Rahimi et al. 2024, *Geosci. Model Dev.*). The WRF runs serve as the analog library, replacing pure historical observations and allowing the analog pool to reflect physically-resolved future weather patterns. PresRat handles precipitation extremes. **This is the data backbone of cal-resilience.**

Related but distinct lineages include **MACA** (Abatzoglou & Brown 2012, University of Idaho), **STAR-ESDM** (Hayhoe et al. 2024, NCA5 partner product), **ISIMIP3BASD** (Lange 2019), and **ClimateNA** (Wang et al. 2016). Cal-resilience uses LOCA2-Hybrid because it is the highest-resolution, California-tuned, CMIP6-current product available.

## 7. Why California is uniquely well-served

LOCA2-Hybrid exists because California has institutionalized climate science across three pillars.

**Legislative scaffolding.** Schwarzenegger's **EO S-3-05 (2005)** mandated biennial science updates. **AB 32 (2006)** funded the Greenhouse Gas Reduction Fund. **AB 2800 (2016)** created the Climate-Safe Infrastructure Working Group. **SB 1320 (2020)** codified the California Climate Change Assessment in statute. The CEC's EPIC program and CNRA's Core Climate Research fund the science.

**University of California ecosystem.** Scripps (Pierce/Cayan/Dettinger) for LOCA and PresRat; UCLA (Hall group) for WUS-D3 WRF dynamical downscaling; UCSD CW3E (Ralph) for atmospheric-river science; UC Merced (Bales, Westerling) for snowpack and wildfire; Lawrence Berkeley National Lab (Risser, Collins) for downscaling and validation; UC Berkeley GIF for the Cal-Adapt portal.

**Cloud-native data infrastructure.** Cal-Adapt's **Analytics Engine** (operated by Eagle Rock Analytics) hosts LOCA2-Hybrid on AWS as **Pangeo-style Zarr stores** at `s3://cadcat/loca2/aaa-ca-hybrid/`. The **climakitae** Python library wraps `xarray + dask` for geographic subsetting, derived-index computation, and warming-level analysis. cal-resilience's `xarray.open_zarr` access pattern is exactly the intended use case.

## 8. The scale of producing this data

A single CMIP6 GCM realization costs roughly **1–10 million CPU-hours** on national supercomputers — NCAR Derecho, DOE Perlmutter, ECMWF Atos, JAMSTEC Earth Simulator, DKRZ Levante, UK Met Office Cray. The CMIP6 archive is ~20–40 PB across ~25–33 ESGF nodes. Statistical downscaling adds thousands of CPU-hours per model-scenario; dynamical downscaling adds millions. WUS-D3 consumed on the order of **10⁷ core-hours**. Bias correction requires gridded observational baselines — **PRISM** (Oregon State), **Livneh L15** (NCEI), **Daymet** (ORNL), **ERA5** reanalysis (ECMWF/Copernicus) — each itself a decades-long, federally-funded scientific product.

Funding is overwhelmingly public-good: NSF, DOE, NASA, NOAA, UK Met Office, ECMWF, JMA, BoM, DKRZ, plus state agencies and philanthropic actors like CarbonPlan and Climate Impact Lab. **No private organization could replicate this stack from scratch**, which is why open-access, peer-reviewed, multi-decade institutional products like LOCA2-Hybrid are the trustworthy substrate for resilience analysis.

## 9. Honest discussion of uncertainty

Three sources of uncertainty are irreducible (Hawkins & Sutton 2009, *BAMS*):

1. **Internal variability** dominates near-term (≤2030) regional projections — the climate "weather" of the planet. Mitigated by using multiple ensemble members.
2. **Model uncertainty** dominates mid-century. Mitigated by multi-model ensembles, weighted or screened (e.g., Mahony et al. 2022 8-model subset).
3. **Scenario uncertainty** dominates late-century. Cal-resilience handles this by running multiple SSPs (typically SSP2-4.5, SSP3-7.0, SSP5-8.5) and reporting per-scenario results.

The **cascade of uncertainty** compounds through downscaling and impact models. A single (GCM, member, scenario) projection for 2030 California is dominated by chance, not signal. Best practice — and cal-resilience's design — is to use the **ensemble** with appropriate ECS screening and to report results at **global warming levels** (2 °C, 3 °C, 4 °C) where time-axis uncertainty is largest.

## Key references

- Cannon, A.J., Sobie, S.R., Murdock, T.Q. (2015). *J. Climate* 28: 6938–6959. doi:10.1175/JCLI-D-14-00754.1
- Cannon, A.J. (2018). *Climate Dynamics* 50: 31–49. doi:10.1007/s00382-017-3580-6
- Eyring, V. et al. (2016). *Geosci. Model Dev.* 9: 1937–1958. doi:10.5194/gmd-9-1937-2016
- Hausfather, Z., Peters, G.P. (2020). *Nature* 577: 618–620. doi:10.1038/d41586-020-00177-3
- Hausfather, Z. et al. (2022). *Nature* 605: 26–29. doi:10.1038/d41586-022-01192-2
- Hawkins, E., Sutton, R. (2009). *BAMS* 90: 1095–1107. doi:10.1175/2009BAMS2607.1
- Mahony, C.R. et al. (2022). *Int. J. Climatology* 42: 5871–5891. doi:10.1002/joc.7566
- Maraun, D. et al. (2010). *Rev. Geophys.* 48: RG3003. doi:10.1029/2009RG000314
- Moss, R.H. et al. (2010). *Nature* 463: 747–756. doi:10.1038/nature08823
- O'Neill, B.C. et al. (2016). *Geosci. Model Dev.* 9: 3461–3482. doi:10.5194/gmd-9-3461-2016
- Pierce, D.W., Cayan, D.R., Thrasher, B.L. (2014). *J. Hydrometeor.* 15: 2558–2585. doi:10.1175/JHM-D-14-0082.1
- Pierce, D.W. et al. (2015). *J. Hydrometeor.* 16: 2421–2442. doi:10.1175/JHM-D-14-0236.1
- Pierce, D.W., Cayan, D.R., Feldman, D.R., Risser, M.D. (2023). *J. Hydrometeor.* 24: 951–975. doi:10.1175/JHM-D-22-0194.1
- Rahimi, S. et al. (2024). *Geosci. Model Dev.* 17: 2265–2286. doi:10.5194/gmd-17-2265-2024
- Riahi, K. et al. (2017). *Global Environ. Change* 42: 153–168. doi:10.1016/j.gloenvcha.2016.05.009
- Van Vuuren, D.P. et al. (2011). *Climatic Change* 109: 5–31. doi:10.1007/s10584-011-0148-z
- Van Vuuren, D.P. et al. (2026). *Geosci. Model Dev.* 19: 2627–2656. doi:10.5194/gmd-19-2627-2026
- Walton, D. et al. (2015). *J. Climate* 28: 4597–4617. doi:10.1175/JCLI-D-14-00196.1
- Wood, A.W. et al. (2004). *Climatic Change* 62: 189–216.
