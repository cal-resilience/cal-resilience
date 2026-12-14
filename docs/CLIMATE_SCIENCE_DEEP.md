# Methodological reference for cal-resilience's climate data dependency

This document is the peer-review-quality methodological reference for the LOCA2-Hybrid Cal-Adapt CMIP6 dataset that cal-resilience consumes. It is written for climate scientists, methodology reviewers, LEED v5 technical reviewers familiar with climate modeling, and engineers conducting due diligence on the framework's data assumptions. Familiarity with statistical downscaling and GCM evaluation is assumed.

The narrative arc traces the data dependency from its physical foundations (Phillips 1956, Manabe & Wetherald 1967) through the construction of modern Earth System Models, the evolution of forcing scenarios from CO₂-doubling to the SSP-RCP matrix and the CMIP7 successor, the CMIP institutional architecture, the downscaling problem, the bias-correction family tree (BCSD → LOCA2 → LOCA2-Hybrid), the "hot model" problem and its operational mitigations, the stationarity assumption and its failure modes, the role of internal variability versus forced response, and finally the specific known limitations of LOCA2-Hybrid for California impact applications.

## 1. Foundations: GCMs and the coupled modeling enterprise

The first general circulation model is generally credited to **Phillips (1956)**, *QJRMS* 82: 123–164 — a two-level hemispheric quasi-geostrophic atmosphere with linearized diabatic heating and friction, integrated for ~31 simulated days. **Manabe & Wetherald (1967)**, *J. Atmos. Sci.* 24: 241–259, established the radiative-convective equilibrium framework with fixed relative humidity, yielding ~2.36 K surface warming for CO₂ doubling — the first quantification of the water-vapor feedback. **Manabe & Bryan (1969)**, *J. Atmos. Sci.* 26: 786–789, performed the first coupled atmosphere-ocean GCM run at GFDL. **Hansen et al. (1983)**, *Mon. Wea. Rev.* 111: 609–662, established GISS Model II; **Hansen et al. (1988)** used it to project the three scenarios presented to the U.S. Senate.

Through the 1980s–90s, coupled AOGCMs proliferated at GFDL (CM2/3/4), NCAR (CCM → CESM2), the UK Met Office Hadley Centre (HadCM2/3 → HadGEM3/UKESM1), the Max Planck Institute Hamburg (ECHAM → MPI-ESM1.2), NASA GISS (ModelE), IPSL, CNRM, CCCma, MIROC, BCC, and CSIRO. Flux corrections common in the 1990s were largely abandoned by the early 2000s. The conceptual shift from **equilibrium climate sensitivity** experiments (slab/mixed-layer ocean, abrupt-CO₂ doubling) to **transient coupled simulations** (Cubasch et al. 1992; Stouffer & Manabe 1993) was completed by CMIP3 and is now codified in CMIP6's DECK experiments.

## 2. Constructing a modern Earth System Model

### 2.1 The primitive equations

The atmospheric component solves the **hydrostatic primitive equations** — Navier-Stokes with the hydrostatic approximation, conservation of mass and water, and the thermodynamic equation. In a height coordinate, schematically:

**Momentum:** $\frac{D\mathbf{v}}{Dt} = -\frac{1}{\rho}\nabla p - g\hat{\mathbf{k}} - 2\mathbf{\Omega} \times \mathbf{v} + \mathbf{F}$

**Continuity:** $\frac{\partial \rho}{\partial t} + \nabla \cdot (\rho \mathbf{v}) = 0$

**Thermodynamic:** $\frac{DT}{Dt} - \frac{1}{\rho c_p}\frac{Dp}{Dt} = \frac{Q}{c_p}$

**Water continuity:** $\frac{Dq}{Dt} = S_q$

where $\mathbf{F}$ aggregates parameterized friction, $Q$ aggregates parameterized diabatic heating (radiation + latent heat release + sensible heat exchange), and $S_q$ is the parameterized water source/sink. Ocean components solve analogous equations with seawater equation of state. Non-hydrostatic dycores (used at km-scale) retain the vertical momentum equation.

### 2.2 The dynamical core

The dycore discretizes and integrates the primitive equations. Major dycore families used in CMIP6:

- **Spectral transform** (UK Met Office UM historically, ECHAM, IFS, CanESM): triangular truncation in spherical harmonics for the horizontal, finite-difference vertical.
- **Finite-volume** (GFDL FV3, formerly CAM-FV in NCAR CESM2): cubed-sphere grid, conservation of mass and tracers by construction. Used in NOAA's UFS.
- **Finite-element / unstructured** (DWD/MPI ICON, NCAR MPAS, E3SM): triangular or hexagonal meshes, supports variable resolution.
- **Semi-Lagrangian** (UM, IFS components, NEMO ocean): trajectory-based, allows larger time steps.

Vertical coordinates: pressure, sigma, hybrid sigma-pressure (most common), height. Number of levels: 30–100. Time steps: ~10–30 minutes for CMIP6 atmospheric configurations.

### 2.3 Parameterizations

The major parameterization schemes in modern ESMs:

- **Radiative transfer**: RRTMG (most CMIP6 models), Edwards-Slingo (UM), Fu-Liou. COSP for satellite-equivalent diagnostics.
- **Deep convection**: Tiedtke mass-flux (most European models), Zhang-McFarlane (NCAR), Kain-Fritsch, ARSCM. The single largest source of model spread.
- **Shallow convection**: Park-Bretherton, EDMF.
- **Cloud microphysics**: Morrison-Gettelman (NCAR), P3 (two-moment), WSM (WRF).
- **Planetary boundary layer**: YSU (non-local), MYJ/MYNN (TKE-based), CLUBB (Cloud Layers Unified By Binormals, NCAR CESM2).
- **Land surface (LSM)**: Noah-MP, CLM5, JULES, ORCHIDEE, CABLE, ISBA-CTRIP. ESM versions add dynamic vegetation, carbon-nitrogen biogeochemistry.
- **Ocean vertical mixing**: KPP, Mellor-Yamada variants, GLS. Tidal mixing, diurnal cycle.
- **Sea ice**: CICE (most CMIP6 models), SI3 (NEMO), GELATO (CNRM). Multi-category thickness, dynamic and thermodynamic, melt ponds.
- **Atmospheric chemistry** (ESM): MOZART, CAM-Chem, UKCA, INCA.
- **Aerosols** (ESM): MAM4 (modal), GLOMAP (sectional), SPRINTARS. Cloud-aerosol interactions through ACI parameterizations.

The atmospheric component alone may contain 20–30 distinct parameterization modules, each with O(10) tunable parameters.

### 2.4 Coupling

A modern ESM couples ≥6 component models through a coupler. Major couplers:

- **OASIS3-MCT** (CERFACS): IPSL, CNRM, MPI, EC-Earth.
- **CPL7 / CMEPS** (NCAR CESM, E3SM): conservative regridding, time-averaging, exchange grids.
- **FMS coupler** (GFDL): flux-based.

Coupling time steps are typically hourly to daily.

### 2.5 Tuning

Standard tuning targets (Hourdin et al. 2017, *BAMS* 98:589):

- Top-of-atmosphere net radiation balance: ~0 W/m² (closer to +0.6 W/m² accounting for ocean heat uptake).
- Tropical mean precipitation: ~3 mm/day.
- ENSO amplitude and frequency.
- ITCZ position ("double ITCZ" problem persists).
- Northern Hemisphere jet position.
- Arctic sea ice extent seasonal cycle.
- AMOC strength: ~17 Sv.

CMIP6 introduced the **ES-DOC** framework to capture model configuration and tuning systematically.

### 2.6 Simulation protocol

CMIP6 contributions follow a standardized experimental sequence (Eyring et al. 2016):

1. **piControl** (DECK): ≥500 years (often 1000+) at 1850 forcing.
2. **abrupt-4×CO₂** (DECK): 150 years. Used for ECS estimation via Gregory regression.
3. **1pctCO₂** (DECK): 150 years. Used for TCR estimation.
4. **AMIP** (DECK): atmosphere-only with prescribed SSTs 1979–2014.
5. **Historical (1850–2014)** with CMIP6 forcing protocol:
   - Well-mixed GHG concentrations (Meinshausen et al. 2017).
   - Aerosols: CEDS emissions inventory (Hoesly et al. 2018) or MACv2-SP optical properties.
   - Volcanic stratospheric aerosols (Toohey & Sigl 2017).
   - Solar irradiance variability (Matthes et al. 2017).
   - Land use change (LUH2, Hurtt et al. 2020).
6. **Scenarios (2015–2100)** under ScenarioMIP forcing (Section 3).

Cost: ~1–10 million CPU-hours per institution.

## 3. Forcing scenarios: SA90 → IS92 → SRES → RCPs → SSPs → CMIP7 ScenarioMIP

### 3.1 Pre-formal era (1970s–1980s)

Early sensitivity experiments simply doubled CO₂ from ~280 to ~560 ppm and ran to equilibrium. This 2×CO₂ paradigm dominates the literature through the 1980s and remains the basis for the **equilibrium climate sensitivity (ECS)** metric.

### 3.2 SA90 and IS92 (1990–1992)

For the IPCC First Assessment (1990), Scenario A90 (SA90) was developed by Working Group I. For the 1992 Supplementary Report and the Second Assessment (1996), the **IS92** scenarios — six pathways IS92a–IS92f — varied population, economic growth, energy intensity, and emissions. IS92a became the default "business-as-usual" reference.

### 3.3 SRES (1996–2000, applied to CMIP3 / AR4)

The IPCC **Special Report on Emissions Scenarios** (Nakićenović et al. 2000) developed four socioeconomic storylines:

- **A1** (rapid growth, low population, rapid tech): A1FI, A1B, A1T sub-scenarios.
- **A2** (regionalized, slow convergence, high population growth ~15 billion by 2100).
- **B1** (rapid transition to service/information economy, environmental sustainability).
- **B2** (regional sustainability, intermediate).

CMIP3 focused on A1B, A2, B1. SRES drove AR4 (2007). Central limitation: storyline → emissions → concentrations → forcing → response was a sequential model-dependent chain.

### 3.4 RCPs (2007–2011, applied to CMIP5 / AR5)

**Moss et al. (2010)**, *Nature* 463:747–756, proposed a paradigm inversion: define scenarios by 2100 radiative forcing target, then have integrated-assessment modelers produce socioeconomic pathways *consistent with* that forcing. The four RCPs (Van Vuuren et al. 2011, *Climatic Change* 109:5–31 special issue):

| RCP | 2100 forcing | Peak/2100 CO₂eq | Character | IAM | Reference |
|-----|---|---|---|---|---|
| **RCP2.6** | 2.6 W/m² | Peak ~3 W/m², ~490 ppm | Aggressive mitigation, net-negative late century | IMAGE | Van Vuuren et al. 2011 |
| **RCP4.5** | 4.5 W/m² stabilization | ~650 ppm CO₂eq | Stabilization, moderate mitigation | MiniCAM/GCAM | Thomson et al. 2011 |
| **RCP6.0** | 6.0 W/m² stabilization | ~850 ppm CO₂eq | Slow stabilization | AIM | Masui et al. 2011 |
| **RCP8.5** | 8.5 W/m² rising | ~1370 ppm CO₂eq | High baseline, no climate policy | MESSAGE | Riahi et al. 2011 |

RCPs drove CMIP5 (Taylor, Stouffer & Meehl 2012, *BAMS* 93:485) and AR5 (2013–14). Defined precisely enough that GCMs in different countries received identical concentration pathways, enabling clean intercomparison. The number after "RCP" denotes the approximate 2100 radiative forcing in W/m²; RCP2.6 peaks at ~3 W/m² and declines.

### 3.5 SSPs (2014–2017, applied to CMIP6 / AR6)

O'Neill et al. (2014 *Climatic Change*; 2017 *GEC* 42:169) restored socioeconomic context and crossed it with RCP forcing levels:

- **SSP1 — Sustainability ("Taking the Green Road")**: low population, high education, low resource intensity, strong international cooperation.
- **SSP2 — Middle of the Road**: continuation of historical trends.
- **SSP3 — Regional Rivalry ("A Rocky Road")**: nationalism, high inequality, slow technology, high population growth in developing world. **High challenge to both mitigation and adaptation**.
- **SSP4 — Inequality ("A Road Divided")**: highly stratified development.
- **SSP5 — Fossil-fueled Development ("Taking the Highway")**: rapid fossil-driven growth, high mitigation but low adaptation challenge.

Each SSP is paired with one or more RCP-equivalent forcing levels (**Riahi et al. 2017**, *GEC* 42:153–168). The ScenarioMIP protocol (O'Neill et al. 2016, *GMD* 9:3461):

**Tier 1 (CMIP6 required)**:

| Scenario | Forcing | Role |
|---|---|---|
| **SSP1-2.6** | 2.6 W/m² | Sustainability + strong mitigation; CMIP5 RCP2.6 analog |
| **SSP2-4.5** | 4.5 W/m² | Middle-of-the-road; CMIP5 RCP4.5 analog; AR6 central reference |
| **SSP3-7.0** | 7.0 W/m² | Regional rivalry, no policy; **new high-end no-policy baseline** |
| **SSP5-8.5** | 8.5 W/m² | Fossil-fueled stress test; CMIP5 RCP8.5 analog |

**Tier 2**:

| Scenario | Forcing | Role |
|---|---|---|
| **SSP1-1.9** | 1.9 W/m² | 1.5 °C target (post-Paris Agreement) |
| **SSP4-3.4** | 3.4 W/m² | Inequality + moderate mitigation |
| **SSP4-6.0** | 6.0 W/m² | Inequality + low mitigation |
| **SSP5-3.4-OS** | 3.4 W/m² overshoot | Late mitigation, negative emissions |

Not all SSP-forcing combinations are feasible: SSP3-1.9 is infeasible (cannot achieve aggressive mitigation under regional rivalry); SSP1-8.5 is infeasible.

### 3.6 The RCP8.5 / SSP5-8.5 controversy

**Hausfather & Peters (2020)**, *Nature* 577:618–620, argued that RCP8.5 — originally a high baseline, not the most likely no-policy outcome — became implausible as an *expected* trajectory once global coal consumption began to decline in the late 2010s. RCP8.5 / SSP5-8.5 require coal expansion through the 21st century at rates inconsistent with current observed trends. They proposed treating SSP5-8.5 as a **stress test** rather than business-as-usual.

The counter-arguments (Schwalm et al. 2020, *PNAS* 117:19656; Pielke & Ritchie 2021):

1. RCP8.5 has tracked observed cumulative CO₂ emissions reasonably well through the 2010s despite its high asymptote.
2. Earth System feedbacks (permafrost CH₄, biosphere carbon loss) could push 2100 concentrations higher than IAM pathways predict.
3. SSP5-8.5 remains valuable as a high-impact stress scenario for resilience planning, where overestimating risk is preferable to underestimating it.

Operational consensus: **SSP3-7.0 is the new "high-end no-policy" reference**, while **SSP5-8.5 remains useful as a stress test**, especially because near-term (≤2050) forcing differs little from other scenarios — the scenario signal emerges only late century. cal-resilience adopts the **SSP2-4.5, SSP3-7.0, SSP5-8.5 trio** standard for California's 5th Assessment.

### 3.7 Concentration-driven versus emission-driven runs

CMIP6 scenarios are by default **concentration-driven**: ScenarioMIP prescribes atmospheric concentrations of CO₂, CH₄, N₂O, plus emissions of short-lived climate forcers. The atmosphere responds; the carbon cycle is diagnosed but does not feed back.

A subset of ESMs runs **emission-driven** configurations (CMIP6 esm-hist, esm-ssp585) where the model receives only emissions and computes resulting concentrations dynamically through coupled carbon-cycle response. This adds **carbon-cycle uncertainty** to the projection spread, typically widening it by 10–30% for end-of-century CO₂. Emission-driven runs are more honest physically but more expensive and less standardized.

LOCA2-Hybrid, like virtually all impact-assessment products, consumes outputs from **concentration-driven** runs.

### 3.8 The CMIP7 transition: ScenarioMIP-CMIP7 (Van Vuuren et al. 2026)

The ScenarioMIP-CMIP7 protocol was formally published on 7 April 2026 (Van Vuuren et al. 2026, *Geosci. Model Dev.* 19:2627–2656). It is a substantial methodological departure from the SSP-RCP matrix that has framed CMIP5 and CMIP6, in four respects that matter for cal-resilience's long-term roadmap.

**Departure 1 — Seven scenarios named by emission character, not forcing level.**

| Scenario | Tier | Primary design criterion | Long-term character |
|---|---|---|---|
| **H** (High) | 1 | Emissions as high as plausible given climate-policy rollback | Expected forcing *below* SSP5-8.5; no return to net-zero this century |
| **HL** (High-to-Low) | 1 | H trajectory through ~2070, then rapid mitigation to net-zero CO₂ by 2100 | Large overshoot followed by deep mitigation |
| **M** (Medium) | 1 | Current (2025) policies frozen indefinitely | Reference / counterfactual |
| **ML** (Medium-to-Low) | 1 | Delayed mitigation, net-zero CO₂ by 2100, net-negative thereafter | Moderate overshoot, 1.5°C on multi-century scale |
| **L** (Low) | 1 | Likely (>66% probability) below 2°C at all times | No return to 1.5°C this century; net-zero GHG before 2100 |
| **VL** (Very Low) | 1 | 1.5°C at end of century; overshoot as low as plausible | Rapid emission decline; sustained net-negative CO₂ |
| **LN** (Low-to-Negative) | 1 | 1.5°C by end of century with *higher* overshoot than VL | Delayed deep mitigation; large net-negative CO₂ for reversibility study |

Three conceptual breaks from CMIP6: (i) scenarios are no longer prescribed by 2100 forcing — temperature outcomes are *determined* by ESM runs and reported as ranges; (ii) the high end (H) is deliberately *below* SSP5-8.5, formalizing Hausfather & Peters (2020); (iii) HL and LN encode novel temporal shapes — high-then-rapid-decline and deep-overshoot-with-reversal respectively — that CMIP6 did not cleanly represent.

**Departure 2 — Emission-driven mode as the default for CO₂.** CMIP6 ScenarioMIP runs were concentration-driven: ESMs received prescribed atmospheric CO₂ time series. CMIP7 ScenarioMIP requests **most simulations be run in CO₂-emission-driven mode**, letting each ESM's carbon-cycle representation determine resulting concentrations. Other well-mixed GHGs (CH₄, N₂O, halocarbons) remain concentration-prescribed in the core experiments. This is a substantive uncertainty expansion: carbon-cycle feedbacks — temperature-CO₂ feedback, nitrogen limitation, permafrost carbon, vegetation response — vary substantially across ESMs, and emission-driven runs let that variation propagate into projection spread. Concentration-driven variants of H, M, and L will be available as Tier 2 for ESMs without active carbon-cycle capability, with concentrations taken from FaIR/MAGICC emulator medians (Nicholls et al. 2025).

The implication for downstream products like LOCA2-Hybrid is non-trivial. When eventual CMIP7-based statistical downscaling products emerge, the underlying GCM ensemble spread will include carbon-cycle uncertainty in addition to the climate-sensitivity spread that already drives the hot-model problem. Bias correction methods designed against concentration-driven CMIP6 ensembles (PresRat, QDM, LOCA2's modified-Livneh training) will need re-evaluation against the emission-driven ensemble. The Mahony et al. (2022) North American 8-model subset would also need redefinition — current screening criteria address ECS plausibility but not carbon-cycle feedback strength.

**Departure 3 — Extensions to 2500 AD.** CMIP6 extensions terminated at 2300. CMIP7 extends to **2500 AD**, with H-ext and VL-ext as Tier 1 and the others as Tier 2. The extensions are decoupled from IAM outputs and follow narrative-based emission/concentration trajectories designed to achieve temperature stabilization (or, in the LN-ext "climate reversal" case, restoration toward pre-industrial). For cal-resilience this matters principally for Pattern C: sea level rise commitment, ice sheet response, and other slow-response hazards have multi-century timescales that 2300-truncated CMIP6 extensions did not adequately capture. The LN-ext scenario in particular — maintaining −25 GtCO₂/yr net removal through 2200 to achieve cumulative net-zero CO₂ by 2300 — is the first widely-coordinated multi-model experiment specifically designed to address climate-reversibility questions.

**Departure 4 — Explicit CDR-aware scenario design.** CMIP7 scenarios encode carbon dioxide removal (CDR) explicitly across BECCS, DACCS, afforestation/reforestation, enhanced weathering, biochar, soil sequestration, and ocean-based CDR. The IAM-vs-ESM division of labor is now codified: gridded land-use change for afforestation/reforestation is passed to ESMs for process-based carbon-uptake modeling, while BECCS-related carbon storage is provided as IAM-computed emissions input because most ESMs cannot currently represent BECCS crop physiology and capture efficiency. For cal-resilience this matters indirectly — Pattern B (wildfire, land cover) inputs to future CMIP7-based California products will reflect substantially different land-use trajectories under the seven CMIP7 scenarios than under the SSP-RCP framework, particularly for VL and LN where extensive afforestation/reforestation is part of the mitigation portfolio.

**Timeline and cal-resilience implications.** ESM simulations of Tier-1 scenarios begin in **spring 2026**; additional scenarios in **June 2026**. Initial ESM output for the impact-research community is expected by **mid-2026**, IPCC AR7 in the late 2020s. The Vulnerability, Impacts and Adaptation (VIA) research timeline is acknowledged in the protocol as "quite constrained." Realistic estimates for cal-resilience-relevant downstream products:

- **2027–2028**: First CONUS-scale LOCA2-style CMIP7 statistical downscaling products at 6 km (extrapolating from the LOCA1→LOCA2 production timeline of ~4 years between CMIP5 release and LOCA2 CMIP6 release).
- **2029–2030+**: First California-tuned hybrid statistical–dynamical successor to LOCA2-Hybrid at 3 km, contingent on UCLA WRF dynamical downscaling of the CMIP7 ensemble (analogous to WUS-D3 for CMIP6) and Scripps LOCA team adaptation of PresRat and modified-Livneh training to emission-driven inputs.
- **2030+**: Cal-Adapt Sixth California Climate Change Assessment (analogous to the 5th Assessment's adoption of LOCA2-Hybrid), assuming continued state legislative support.

cal-resilience will therefore remain on **CMIP6 SSP-driven LOCA2-Hybrid for the foreseeable future** — at minimum through 2028, more realistically through 2030. The CMIP7 transition will require architectural changes when it arrives: handling wider ensemble envelopes (carbon-cycle feedback), new scenario shapes (overshoot trajectories with reversibility characteristics absent in CMIP6), explicit accounting for CDR-driven land use in input forcings, and re-evaluated GCM screening criteria. None of these requires action now, but cal-resilience's roadmap should anticipate a methodological refresh circa v3.x to v4.0 aligned with whatever CMIP7-based California product becomes available.

## 4. CMIP institutional architecture

The **World Climate Research Programme (WCRP)**, established in 1980, oversees its **Working Group on Coupled Modelling (WGCM)** — the body that conceived CMIP at a Scripps workshop in October 1994. Coordination is hosted by **PCMDI** at Lawrence Livermore National Laboratory.

| Phase | Years | Forcings | Resolution | IPCC linkage |
|---|---|---|---|---|
| CMIP1 | 1995–96 | Control runs only | ~T21–T42 | – |
| CMIP2 | 1997 | 1% yr⁻¹ CO₂ | – | – |
| CMIP3 | 2005–07 | SRES A2, A1B, B1 | ~250 km | AR4 (2007) |
| CMIP5 | 2011–14 | RCP 2.6/4.5/6.0/8.5 | ~100–200 km | AR5 (2013–14) |
| CMIP6 | 2016– | SSP1-1.9/1-2.6/2-4.5/3-7.0/5-8.5 | ~25–100 km | AR6 (2021–22) |
| CMIP7 | 2026– | H/HL/M/ML/L/VL/LN | TBD | AR7 (late 2020s) |

CMIP6 structure (Eyring et al. 2016): **DECK** entry-card experiments + **CMIP historical** (1850–2014) + **23 CMIP6-Endorsed MIPs**, including ScenarioMIP, HighResMIP, AerChemMIP, C4MIP, DAMIP, GeoMIP, ISMIP6, PMIP, RFMIP, SIMIP, VolMIP, and CORDEX.

Distribution is via the **Earth System Grid Federation (ESGF)** (Cinquini et al. 2014, *FGCS* 36:400–417), a peer-to-peer federation of ~25–33 data nodes. CMIP6 published volume: ~20 PB (Petrie et al. 2021, *GMD* 14:629–644); total including replicas ~30–40 PB. Standards stack: **CF Conventions**, **CMOR**, PrePARE, controlled vocabularies.

## 5. The "hot model" problem and observational constraints

Zelinka et al. (2020), *GRL* 47:e2019GL085782, documented CMIP6 effective ECS spanning **1.8–5.6 K** versus CMIP5's 2.1–4.7 K. About one-quarter of CMIP6 models have ECS ≥ 4.7 K. The high tail is driven primarily by strengthened positive shortwave low-cloud feedbacks, especially over the Southern Ocean, related to treatment of supercooled liquid in mixed-phase clouds.

High-ECS ("hot") CMIP6 models (Zelinka et al. 2020 effective sensitivity):

- CanESM5 ≈ 5.62 K
- CIESM ≈ 5.67 K
- HadGEM3-GC31-LL ≈ 5.55 K
- UKESM1-0-LL ≈ 5.36 K
- E3SM-1-0 ≈ 5.32 K (reduced to ~4 K in v2)
- CESM2 ≈ 5.16 K
- KACE-1-0-G ≈ 4.93 K

Multiple independent observational constraints reject the high tail. **Sherwood et al. (2020)**, *Rev. Geophys.* 58:e2019RG000678, integrate process feedbacks, the historical instrumental record, and paleoclimate in a Bayesian framework, yielding a 66% range of 2.6–3.9 K. **Tokarska et al. (2020)**, *Sci. Adv.* 6:eaaz9549, exploit the emergent constraint of simulated vs observed 1981–2017 warming trends (R = 0.82 in CMIP6), reducing projected end-of-century warming by ~14–16% relative to the raw multi-model median. **IPCC AR6 WG1** narrowed assessed ECS to **likely 2.5–4.0 K, very likely 2.0–5.0 K, best estimate 3.0 K**.

**Hausfather et al. (2022)**, *Nature* 605:26–29, codified the operational response:

1. For **time-axis analyses**, screen or weight CMIP6 by TCR within 1.4–2.2 K or by ECS within 2.5–4.0 K.
2. For **warming-level analyses** (GWL = 2/3/4 °C), the full ensemble may be retained because excessive ECS becomes a *timing* rather than a *magnitude* issue.

**Mahony et al. (2022)**, *Int. J. Climatology* 42:5871, operationalized this for North America with a 13-model representative ensemble and an **8-model general-purpose subset** screening for genealogical independence, historical performance, and ECS plausibility: **ACCESS-ESM1-5, CNRM-ESM2-1, EC-Earth3, GFDL-ESM4, GISS-E2-1-G, MIROC6, MPI-ESM1-2-HR, MRI-ESM2-0**. LOCA2-Hybrid uses a Mahony-style screened subset with additional California-specific evaluation.

## 6. The downscaling problem

Raw GCMs at O(100 km) cannot resolve California's coastal range, Sierra crest, Central Valley, or coastal marine boundary layer. The "double penalty" (Maraun et al. 2010, *Rev. Geophys.* 48:RG3003): (i) coarse grids cannot resolve decision-relevant features; (ii) systematic biases from GCM physics propagate to any downstream product.

**Dynamical downscaling** uses a regional climate model (RCM) nested inside a GCM with time-varying lateral boundary conditions. Major RCMs: WRF (Skamarock et al. 2008), RegCM (Giorgi 1989/1990), CCAM (CSIRO), NHRCM (JMA), REMO (MPI). WRF is the dominant choice for North America. Convection-permitting Δx ≤ 4 km configurations explicitly resolve deep convection, dramatically improving the diurnal cycle and sub-daily extremes. Computational cost is 10²–10³× statistical downscaling. The **CORDEX** framework (Giorgi, Jones & Asrar 2009) coordinates RCM experiments globally; CORDEX-CMIP6 (2020 protocol) includes convection-permitting Flagship Pilot Studies.

**Statistical downscaling** trains a transfer function over a historical period. Variants: Perfect Prognosis, Model Output Statistics, bias correction + spatial disaggregation (BCSD/BCCA/LOCA family), stochastic weather generators. The foundational assumption is **stationarity of the transfer function** — testable only via perfect-model designs (Dixon, Lanzante et al. GFDL series 2016–2021; Maraun et al. 2017, 2019).

**Hybrid statistical–dynamical** approaches (Walton et al. 2015, *J. Climate*; Walton et al. 2020, *JGR-Atmos*) train statistical analog libraries on dynamically-downscaled output rather than raw observations. **LOCA2-Hybrid** is the operational instance.

## 7. The bias-correction methodology family tree

### 7.1 BCSD (Wood et al. 2002, 2004)

Three steps:

1. Aggregate observations to GCM grid; compute monthly climatology.
2. Bias-correct monthly GCM at GCM scale via quantile mapping:
   $$x_{\text{BC}}(t) = F_{\text{obs},m,i}^{-1}\!\left(F_{\text{mod},m,i}(x_{\text{mod}}(t))\right)$$
   with detrend → quantile-map → re-trend protocol.
3. Spatial disaggregation: scale a randomly-drawn historical fine-scale monthly pattern by the bias-corrected coarse anomaly.

Deployment: **NEX-GDDP-CMIP6** (Thrasher et al. 2022, *Sci. Data* 9:262), **NEX-DCP30-CMIP6**, USBR archives. Limitations: monthly→daily disaggregation cannot generate novel daily sequences; daily extremes are damped; spatial covariance is stationary.

### 7.2 BCCA (Maurer & Hidalgo 2008; Maurer et al. 2010)

Replaces BCSD's scaling with a **constructed analog** following van den Dool (1994):

$$\mathbf{T} \approx \sum_{i=1}^{K} w_i \mathbf{A}_i, \quad \hat{\mathbf{w}} = \arg\min_{\mathbf{w}} \|\mathbf{T} - \mathbf{A}\mathbf{w}\|_2^2 + \lambda \|\mathbf{w}\|_2^2$$

Inherits spatial coherence from historical observations but damps extremes through linear averaging.

### 7.3 QDM — Quantile Delta Mapping (Cannon, Sobie & Murdock 2015)

Let $\tau = F_{\text{mod}}^{\text{fut}}(x_{\text{mod}}^{\text{fut}})$. For ratio variables (precipitation):

$$x_{\text{corr}} = F_{\text{obs}}^{-1}(\tau) \cdot \frac{x_{\text{mod}}^{\text{fut}}}{F_{\text{mod}}^{\text{hist},-1}(\tau)}$$

For additive variables (temperature):

$$x_{\text{corr}} = F_{\text{obs}}^{-1}(\tau) + \left[x_{\text{mod}}^{\text{fut}} - F_{\text{mod}}^{\text{hist},-1}(\tau)\right]$$

| Method | Mean bias | Variance | Trend (mean) | Trend (extremes) |
|---|---|---|---|---|
| Standard QM | matches obs | matched | distorted | distorted |
| Delta change | matched | uncorrected | preserved | not represented |
| **QDM** | matched | matched | **preserved** | **preserved per quantile** |

### 7.4 MBCn — Multivariate Bias Correction (Cannon 2018)

Generalizes QDM to N-variable joint distributions via the Pitié-Kokaram-Dahyot N-dimensional PDF transfer algorithm: random rotation → 1-D QDM per axis → inverse rotation, iterated to convergence. Preserves marginals AND the joint copula. Deployment: CanDCS-M6, CarbonPlan cmip6-downscaling.

### 7.5 LOCA (Pierce, Cayan & Thrasher 2014)

LOCA's two-step departure from BCCA's global-linear-combination pathology:

1. **Candidate pool**: For target fine-grid cell $s$, identify the regional pool of historical days matching the GCM field over the region where coarse-scale observations are positively correlated with the local point. Retain ~30 best-matching candidates.
2. **Local analog selection**: Among 30 candidates, pick the *single* day whose pattern in the local neighborhood around $s$ best matches the GCM day at $s$.

Bias correction uses **PresRat** for precipitation and EDCDFm for temperature. Native CONUS+NAm resolution 1/16° (~6 km). LOCA was the primary statistical downscaling product for **NCA4 (2018)**.

The localization is critical for California: orographic precipitation enhancement, rain-shadow patterns, marine-vs-interior dichotomies, and Sierra crest gradients all rely on neighboring cells being free to select different analog days.

### 7.6 PresRat (Pierce et al. 2015)

Three components:

**Step 1 — EDCDFm ratio kernel** (analogous to QDM ratio variant).

**Step 2 — Zero-day preservation**: After bias correction, reset the smallest $Z_{gf} \cdot N$ values to zero so the model-projected dry-day frequency change is preserved.

**Step 3 — Mean-correction factor**: Apply a multiplicative scalar $K$ such that the bias-corrected ensemble's projected change in mean precipitation matches the raw GCM-projected change ratio.

**Clausius–Clapeyron context.** Saturation specific humidity scales at ~7%/K, providing a thermodynamic floor on extreme precipitation. Observed sub-daily extremes can scale super-CC at ~10–14%/K. PresRat anchors *change* to the GCM signal at each quantile but cannot create realistic super-CC behavior absent in the parent GCM.

### 7.7 LOCA2 (Pierce et al. 2023)

Updates: precipitation training dataset replaced with "unsplit Livneh" (Pierce et al. 2021) to remove temporal-window splitting that damped extreme tails; **ensemble bias correction** for models with many ensemble members so extreme-tail behavior grows with sample size; expanded GCM coverage (27 CMIP6 models at 6 km, central Mexico–southern Canada); 3 SSPs (245/370/585); up to 10 ensemble members per model. v20240915 addresses a 5–10% weakness in 99.9th-percentile summer precipitation over the desert Southwest. LOCA2 is the primary statistical downscaling product for **NCA5 (2023)**.

### 7.8 LOCA2-Hybrid

The California-specific hybrid product backing cal-resilience. Replaces LOCA2's historical-observation analog library with a library drawn from **UCLA WRF dynamical downscaling at 3 km** (driven by ERA5 historical and by GCMs for future; the **WUS-D3** dataset of Rahimi et al. 2024, *GMD* 17:2265). Coarse GCM days at end of century are downscaled by selecting analog days from a library that is itself end-of-century WRF output, allowing the analog pool to reflect physically-resolved future weather patterns — a partial defense against the stationarity assumption.

Specifications:
- Native resolution: 3 km (~1/32°) on WRF California Lambert Conformal grid.
- Historical: 1950–2014; projections 2015–2100.
- Scenarios: SSP2-4.5, SSP3-7.0, SSP5-8.5.
- Variables: tasmin, tasmax, pr, specific humidity, RHmax/RHmin, 10-m wind speed and U/V components, surface downwelling solar radiation; hourly station temperatures at 32+ stations.
- GCM set: Mahony-style North-American subset with Krantz et al. (2021) California-domain evaluation.
- Storage: ~12.7 TB on `s3://cadcat/loca2/aaa-ca-hybrid/`.
- PresRat applied to precipitation.

### 7.9 Method comparison

| Method | Native res | Trend (quantile) | Multivariate | Spatial coherence | Comp. cost |
|---|---|---|---|---|---|
| BCSD | 1/8° monthly | Partial (monthly) | No | Inherited from hist. | Low |
| BCCA | 1/8° daily | Partial | Partial | Analog-based | Medium |
| BCCAQv2 | 10 km daily | Yes (QDM stage) | Partial | Analog + reorder | Medium–High |
| QDM | Native obs | **Yes** | No | None (point-wise) | Very low |
| MBCn | Native obs | Yes (per var) | **Yes** (N-D PDF) | Limited | High |
| LOCA v1 | 6 km daily | Yes (PresRat) | Partial | High (local pool) | High |
| LOCA2 | 6 km daily | Yes (PresRat v2) | Partial → improved | High | High |
| **LOCA2-Hybrid** | **3 km daily** | **Yes** | Partial (WRF lib) | Very high (WRF) | Very high |
| MACA | 4 km daily | Conditional | Partial | High (multivariate) | Medium–High |
| STAR-ESDM | Station/grid | Yes (decomposed) | No | Low (per cell) | Low |

## 8. Stationarity assumption and failure modes

All distribution-based statistical downscaling assumes the transfer function learned during training remains valid under future forcing. Perfect-model evaluations identify four well-characterized failure modes.

**Snow-albedo feedback transitions.** In the 1500–2500 m Sierra Nevada, the rain–snow transition migrates upward under warming. QM-based methods encode a historical snow regime that no longer applies. The bifurcation in the joint $(T, P)$ distribution at the snow line is fundamentally non-stationary; statistical downscaling treats it as static.

**Storm-track and atmospheric-river shifts.** Poleward storm-track displacement and altered AR landfall latitude change the conditional distribution $P(\text{precip} | x_{\text{large-scale}})$. Analog pools sampled 1950–2014 may not contain the synoptic configurations driving future AR landfalls. LOCA2-Hybrid's WRF-augmented library partially addresses this for patterns that WRF generates under SSP3-7.0 boundary conditions.

**Novel (no-analog) climates.** When future GCM daily values exceed any historical day, QM extrapolates outside training. LOCA's single-analog selection faces a hard limit: a constructed analog cannot create what isn't in the historical record. Projected 45–50 °C Central Valley days under SSP5-8.5 lack natural-analog support. LOCA2-Hybrid mitigates where WRF provides the relevant patterns.

**Synoptic-to-mesoscale relationship shifts.** Increasing convective fraction of precipitation, weakening mid-latitude stratiform contribution, and organization shifts in mesoscale convective systems render the large-scale→fine-scale mapping non-stationary.

**Maraun's inflation critique** (Maraun 2013, *J. Climate* 26:2137–2143): when QM is applied across a scale mismatch, it does not generate new sub-grid variability; it inflates existing coarse-grid variance. This misrepresents temporal autocorrelation, inflates small-catchment flood risk, and corrupts trends in extreme precipitation.

## 9. Internal variability versus forced response

**Hawkins & Sutton (2009)** decomposed projection uncertainty into three sources:

- **Internal variability (IV)** — near time-invariant in absolute magnitude.
- **Model uncertainty (M)** — grows slowly through the 21st century.
- **Scenario uncertainty (S)** — grows rapidly, dominating late century.

**Deser et al. (2012)** using a 40-member CCSM3 ensemble showed that at mid-to-high latitudes IV dominates the spread of decadal projections. **Lehner et al. (2020)** revisited the partition using single-model initial-condition large ensembles (SMILEs).

**Decision-relevant heuristics for cal-resilience users**:

- **2030 horizon**: IV dominates. Single (GCM, member) realizations are misleading.
- **2050 horizon**: M and IV comparable; S becomes relevant for high-warming pathways.
- **2080–2100**: S dominates for temperature; IV remains substantial for precipitation extremes.

The cascade of uncertainty compounds at every step. cal-resilience handles this by ingesting the multi-scenario LOCA2-Hybrid ensemble (SSP2-4.5, SSP3-7.0, SSP5-8.5) and surfacing scenario-stratified results.

## 10. Known limitations of LOCA2-Hybrid for California

**Snowpack physics.** Snow accumulation depends on the joint $(T, P, \text{radiation})$ distribution and on snowmelt timing. Even with WRF-trained analog patterns, the snow-albedo feedback is non-stationary in transition zones. Recommend pairing with physics-based snow models for snowpack-sensitive impacts.

**Marine layer fog.** Coastal stratus, marine inversion, and summer fog occur at scales of hundreds of meters, governed by the SST–coastal-jet–capping-inversion system. WRF at 3 km partially resolves this; statistical downscaling cannot create fog absent from the coarse GCM. Coastal humidity and visibility projections require caution.

**Atmospheric river extremes.** PresRat preserves quantile-wise change ratios, but *individual* AR landfalls — duration, integrated vapor transport, landfall latitude — are not units that analog frameworks operate on. Spatial-temporal coherence of an extreme AR event across 24–96 hours is only approximate.

**Wildfire weather indices.** FWI, ERC, Hot-Dry-Windy compound multiple downscaled variables; biases compound nonlinearly. ERC depends on cumulative drying — sequence and joint variability of T, RH, wind, radiation — exactly the multivariate consistency that univariate-then-reordered downscaling struggles to preserve.

**Compound events.** Heat-drought concurrence, fire-then-rain debris-flow sequencing, and rain-on-snow flooding are not directly preserved. Training-period co-occurrence statistics are inherited; non-stationary tail dependence is not.

**No-analog unprecedented heat.** A 50 °C Central Valley day in 2080 has no California analog 1950–2014. LOCA's single-best-analog selection plus EDCDFm/PresRat extrapolation produces a value, but its physical realism is unverifiable.

**Hot-model contamination.** Residual ECS-driven warm bias may persist even with Mahony-style screening. Late-century results should be reported at **global warming levels** where time-axis ambiguity is reduced.

## 11. Computational and institutional scale

Per Balaji et al. (2017) CPMIP and Acosta et al. (2024) *GMD* 17:3081, a single CMIP6 production GCM at ~100 km atmosphere/~25 km ocean costs ~10⁵–10⁶ core-hours per simulated century; the full DECK + scenario suite is ~1–10 million CPU-hours per model. CMIP6 across all institutions: ~190 experiments, ~40,000 simulated years, ~40 PB raw output.

HPC platforms: **NCAR Cheyenne → Derecho (19.87 PF SP)**, **DOE Perlmutter**, **ECMWF Atos**, **JAMSTEC Earth Simulator**, **UK Met Office Cray XC40 → Microsoft Azure**, **DKRZ Levante**, **NCI Gadi**.

Downscaling cost orders:
- Statistical (LOCA2 per GCM-scenario): ~10³–10⁴ core-hours.
- Dynamical (WRF 3 km, 1980–2100): ~10⁶ core-hours per GCM-scenario.
- WUS-D3 ensemble: ~10⁷ core-hours.

Storage:
- CMIP6 archive: ~20–40 PB across ~25–33 ESGF nodes.
- LOCA2 CONUS: hundreds of TB.
- LOCA2-Hybrid California: ~12.7 TB at `s3://cadcat/loca2/aaa-ca-hybrid/`.
- WUS-D3 on AWS `wrf-cmip6-noversioning`: tens of TB.
- NEX-GDDP-CMIP6: ~600 TB.

Observational baselines required for bias-correction training:
- **Livneh L15** (Livneh et al. 2015, *Sci. Data* 2:150042).
- **Pierce et al. 2021** "unsplit Livneh" — for LOCA2.
- **PRISM** (Oregon State, since 1991).
- **Daymet** (ORNL, 1 km North America).
- **ERA5** (Hersbach et al. 2020, *QJRMS* 146:1999).

Funding model: U.S. federal (NSF for NCAR, DOE for E3SM, NASA for GISS/NEX, NOAA for GFDL); international ministerial (UK Met Office, ECMWF, JMA, BoM/CSIRO, DKRZ); state (California CEC EPIC, CNRA — 5th CCCA ~\$5M core for 15 projects); philanthropic (CarbonPlan, Climate Impact Lab, Pangeo via NSF EarthCube + Sloan).

## 12. Conclusions for cal-resilience users

LOCA2-Hybrid is the most rigorously developed regional climate projection product available for California in 2026. Its data backbone — LOCA2 statistical methods, PresRat precipitation bias correction, WRF-derived analog library at 3 km, Mahony-style screened CMIP6 GCM subset — represents the converged state of statistical-downscaling methodology after twenty years of peer-reviewed development by the Scripps LOCA team, the UCLA Hall group, and PCIC/ECCC/Climate Impact Lab method developers.

For cal-resilience's three hazard patterns:

- **Pattern A** (continuous ensemble-driven: extreme heat, drought, extreme cold, high wind, and wildfire's compound fire-weather days; wildfire smoke is not assessed, as Cal-Adapt publishes no PM2.5 projection) is the natural application domain of LOCA2-Hybrid.
- **Pattern B** (deterministic categorical: wildfire, landslides, flooding, earthquake) inherits LOCA2-Hybrid only as a forcing for compound-event derived indices.
- **Pattern C** (deterministic spatial binary: tsunami, sea level rise) draws on separate static hazard layers; SLR couples to global CMIP6 ice-sheet projections (CMIP6 ISMIP6 + AR6 SROCC).

cal-resilience emits the best climate-resilience screening estimates that current open science can support, with documented limitations (snow physics, marine fog, AR extremes, compound events, hot-model residuals, stationarity assumptions). Users should consume its outputs as institutionally-grounded screening intelligence — not as deterministic forecasts.

The CMIP7 transition (Section 3.8) will arrive in the 2028–2030 timeframe and will require architectural adaptation but not foundational rework. The methodological lineage from Phillips 1956 through Manabe-Wetherald 1967, the CMIP coordination from 1995, the BCSD-to-LOCA2 bias-correction tree, and the UC institutional ecosystem are stable. cal-resilience's data dependency rests on a foundation that has been built and validated over seven decades and is institutionally durable.

## Comprehensive references

- Abatzoglou, J.T., Brown, T.J. (2012). *Int. J. Climatology* 32: 772–780. doi:10.1002/joc.2312
- Acosta, M.C. et al. (2024). *Geosci. Model Dev.* 17: 3081–3098. doi:10.5194/gmd-17-3081-2024
- Balaji, V. et al. (2017). *Geosci. Model Dev.* 10: 19–34. doi:10.5194/gmd-10-19-2017
- Cannon, A.J. (2018). *Climate Dynamics* 50: 31–49. doi:10.1007/s00382-017-3580-6
- Cannon, A.J., Sobie, S.R., Murdock, T.Q. (2015). *J. Climate* 28: 6938–6959. doi:10.1175/JCLI-D-14-00754.1
- Cinquini, L. et al. (2014). *FGCS* 36: 400–417. doi:10.1016/j.future.2013.07.002
- Deser, C. et al. (2012). *Climate Dynamics* 38: 527–546. doi:10.1007/s00382-010-0977-x
- Eyring, V. et al. (2016). *Geosci. Model Dev.* 9: 1937–1958. doi:10.5194/gmd-9-1937-2016
- Gergel, D.R. et al. (2024). *Geosci. Model Dev.* 17: 191–227. doi:10.5194/gmd-17-191-2024
- Hansen, J. et al. (1983). *Mon. Wea. Rev.* 111: 609–662.
- Hausfather, Z., Peters, G.P. (2020). *Nature* 577: 618–620. doi:10.1038/d41586-020-00177-3
- Hausfather, Z. et al. (2022). *Nature* 605: 26–29. doi:10.1038/d41586-022-01192-2
- Hawkins, E., Sutton, R. (2009). *BAMS* 90: 1095–1107. doi:10.1175/2009BAMS2607.1
- Hayhoe, K. et al. (2024). *Earth's Future* 12: e2023EF004107. doi:10.1029/2023EF004107
- Hersbach, H. et al. (2020). *QJRMS* 146: 1999–2049. doi:10.1002/qj.3803
- Hoesly, R.M. et al. (2018). *GMD* 11: 369–408. doi:10.5194/gmd-11-369-2018
- Hourdin, F. et al. (2017). *BAMS* 98: 589–602. doi:10.1175/BAMS-D-15-00135.1
- Hurtt, G.C. et al. (2020). *GMD* 13: 5425–5464. doi:10.5194/gmd-13-5425-2020
- IPCC AR6 WG1 (2021). Cambridge University Press. doi:10.1017/9781009157896
- Lange, S. (2019). *GMD* 12: 3055–3070. doi:10.5194/gmd-12-3055-2019
- Lehner, F. et al. (2020). *Earth System Dynamics* 11: 491–508. doi:10.5194/esd-11-491-2020
- Livneh, B. et al. (2015). *Scientific Data* 2: 150042. doi:10.1038/sdata.2015.42
- Mahony, C.R. et al. (2022). *Int. J. Climatology* 42: 5871–5891. doi:10.1002/joc.7566
- Manabe, S., Bryan, K. (1969). *J. Atmos. Sci.* 26: 786–789.
- Manabe, S., Wetherald, R.T. (1967). *J. Atmos. Sci.* 24: 241–259.
- Maraun, D. (2013). *J. Climate* 26: 2137–2143. doi:10.1175/JCLI-D-12-00821.1
- Maraun, D. et al. (2010). *Rev. Geophys.* 48: RG3003. doi:10.1029/2009RG000314
- Masui, T. et al. (2011). *Climatic Change* 109: 59–76. doi:10.1007/s10584-011-0150-5
- Maurer, E.P., Hidalgo, H.G. (2008). *HESS* 12: 551–563.
- Matthes, K. et al. (2017). *GMD* 10: 2247–2302. doi:10.5194/gmd-10-2247-2017
- Meinshausen, M. et al. (2017). *GMD* 10: 2057–2116. doi:10.5194/gmd-10-2057-2017
- Moss, R.H. et al. (2010). *Nature* 463: 747–756. doi:10.1038/nature08823
- Nakićenović, N. et al. (2000). IPCC Special Report on Emissions Scenarios. Cambridge University Press.
- Nicholls, Z. et al. (2025). CMIP7 ScenarioMIP historical timeseries for harmonisation and simple climate model workflow. *Zenodo*. doi:10.5281/zenodo.17527153
- O'Neill, B.C. et al. (2014). *Climatic Change* 122: 387–400. doi:10.1007/s10584-013-0905-2
- O'Neill, B.C. et al. (2016). *GMD* 9: 3461–3482. doi:10.5194/gmd-9-3461-2016
- O'Neill, B.C. et al. (2017). *Global Environ. Change* 42: 169–180. doi:10.1016/j.gloenvcha.2015.01.004
- Petrie, R. et al. (2021). *GMD* 14: 629–644. doi:10.5194/gmd-14-629-2021
- Phillips, N.A. (1956). *QJRMS* 82: 123–164. doi:10.1002/qj.49708235202
- Pielke, R., Ritchie, J. (2021). *Energy Research & Social Science* 72: 101890. doi:10.1016/j.erss.2020.101890
- Pierce, D.W., Cayan, D.R., Maurer, E.P., Abatzoglou, J.T., Hegewisch, K.C. (2015). *J. Hydrometeor.* 16: 2421–2442. doi:10.1175/JHM-D-14-0236.1
- Pierce, D.W., Cayan, D.R., Thrasher, B.L. (2014). *J. Hydrometeor.* 15: 2558–2585. doi:10.1175/JHM-D-14-0082.1
- Pierce, D.W., Cayan, D.R., Feldman, D.R., Risser, M.D. (2023). *J. Hydrometeor.* 24: 951–975. doi:10.1175/JHM-D-22-0194.1
- Rahimi, S. et al. (2024). *GMD* 17: 2265–2286. doi:10.5194/gmd-17-2265-2024
- Riahi, K. et al. (2011). *Climatic Change* 109: 33–57. doi:10.1007/s10584-011-0149-y
- Riahi, K. et al. (2017). *Global Environ. Change* 42: 153–168. doi:10.1016/j.gloenvcha.2016.05.009
- Sanderson, B.M. et al. (2024). The need for carbon-emissions-driven climate projections in CMIP7. *Geosci. Model Dev.* 17: 8141–8172. doi:10.5194/gmd-17-8141-2024
- Schwalm, C.R., Glendon, S., Duffy, P.B. (2020). *PNAS* 117: 19656–19657. doi:10.1073/pnas.2007117117
- Sherwood, S.C. et al. (2020). *Rev. Geophys.* 58: e2019RG000678. doi:10.1029/2019RG000678
- Skamarock, W.C. et al. (2008). NCAR Tech. Note NCAR/TN-475+STR. doi:10.5065/D68S4MVH
- Taylor, K.E., Stouffer, R.J., Meehl, G.A. (2012). *BAMS* 93: 485–498. doi:10.1175/BAMS-D-11-00094.1
- Thomson, A.M. et al. (2011). *Climatic Change* 109: 77–94. doi:10.1007/s10584-011-0151-4
- Thrasher, B. et al. (2022). *Scientific Data* 9: 262. doi:10.1038/s41597-022-01393-4
- Tokarska, K.B. et al. (2020). *Sci. Adv.* 6: eaaz9549. doi:10.1126/sciadv.aaz9549
- Toohey, M., Sigl, M. (2017). *Earth Syst. Sci. Data* 9: 809–831. doi:10.5194/essd-9-809-2017
- Van Vuuren, D.P. et al. (2011). *Climatic Change* 109: 5–31. doi:10.1007/s10584-011-0148-z
- Van Vuuren, D.P. et al. (2026). *Geosci. Model Dev.* 19: 2627–2656. doi:10.5194/gmd-19-2627-2026
- van den Dool, H.M. (1994). *Tellus A* 46: 314–324.
- Walton, D. et al. (2015). *J. Climate* 28: 4597–4617. doi:10.1175/JCLI-D-14-00196.1
- Wang, T., Hamann, A., Spittlehouse, D., Carroll, C. (2016). *PLOS ONE* 11: e0156720. doi:10.1371/journal.pone.0156720
- Wood, A.W. et al. (2004). *Climatic Change* 62: 189–216. doi:10.1023/B:CLIM.0000013685.99609.9e
- Zelinka, M.D. et al. (2020). *GRL* 47: e2019GL085782. doi:10.1029/2019GL085782
