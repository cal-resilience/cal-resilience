# Proposal 0007 — Water supply drought (v0.3)

| | |
|---|---|
| Status | Implemented and scored in the statewide runs; Block 9 verdicts recorded in `docs/methods/water_supply_drought_calibration.md`; refinement continues in proposal 0008 |
| Date | 2026-05-05 |
| Target release | v0.3 (Phase C — external accountability release) |
| Target effort | 4-6 contributor-weeks of focused implementation |
| Prerequisites | v0.1.0 release; v0.1.x patches stable; Block 9 Elicit research complete |
| Author | cal-resilience contributors |
| Cross-references | proposal 0003 v2 (Future Weather Library v0.1.x; Capability A polygon-aware site screening v0.4); proposal 0004 (Phase C publication); `docs/ROADMAP.md` v0.3 section |

## Summary

Cal-resilience v0.3 introduces water-supply drought as a parallel hazard alongside the existing climatic drought (SPEI-12) indicator. Where SPEI-12 captures local atmospheric moisture deficit at the facility, water-supply drought captures water availability at the facility's source watershed(s). For most California facilities — particularly those served by Sierra-fed surface water systems — water-supply drought is the more decision-relevant indicator. The current SPEI-only methodology systematically under-flags coastal-California water-supply risk; the prototype 8 analysis empirically demonstrated this for Sacramento (SPEI-12 stays at 0.0 across all horizons even though the broader Sacramento Basin is meaningfully drying).

The proposal builds on three pieces of reconnaissance that resolved the substantive data-availability questions: cal-Adapt's Noah-MP/VIC hybrid simulations publish 142 California water-supply gauges at daily resolution with per-basin Kling-Gupta Efficiency (KGE) calibration against observed natural flow; SWRCB's State Drinking Water System Area Boundaries Layer (SABL) provides 4,612 verified water-system service-area polygons accessible via anonymous public ArcGIS REST; and a curated `config/water_supply_sources.yaml` bridges the published facility-to-utility chain into the published utility-to-source-basin chain via per-utility Urban Water Management Plan review.

The architecture is a one-shot bulk download (~70 GB across 14 LOCA2-forced GCMs × 4 scenarios + 4 WRF-forced GCMs × SSP370) plus a SABL polygon cache (~50-100 MB) plus the curated YAML mapping. Three new hazard indicators (April-1 SWE percentile, annual runoff deficit, soil moisture deficit) join the LEED workbook alongside the retained SPEI-12 climatic drought. KGE bands and SABL boundary verification status surface in the workbook as model-skill metadata.

## Motivation

### The methodological gap

Cal-resilience v0.1.0 ships with SPEI-12 as the framework's drought indicator. SPEI-12 is methodologically sound for climatic drought (precipitation deficit relative to evapotranspiration), but it has a structural gap: it captures atmospheric moisture conditions at the facility coordinate, not water availability at the facility's water source.

The prototype 8 analysis surfaced this empirically. Sacramento's SPEI-12 stays at 0.0 across all horizons under SSP3-7.0 because Sacramento's local climate doesn't shift much. But the Sacramento Basin's water supply is increasingly stressed under the same scenario — Sierra snowpack collapse, earlier runoff timing, and reservoir storage challenges combine to produce real water-supply drought even when local climate doesn't. The current methodology cannot see this signal.

The same methodological gap affects:

- **San Francisco / Bay Area facilities** served by Hetch Hetchy (Tuolumne basin) — local marine climate stays stable; Sierra snowpack collapse reduces supply
- **Los Angeles facilities** served by LADWP (Owens Valley + Colorado + State Water Project) — local desert climate doesn't shift much; multiple upstream supply systems face independent stresses
- **San Diego facilities** served by State Water Project + Colorado River imports — coastal Mediterranean climate stays stable; imported water supplies face systemic risk
- **All facilities served by groundwater-dependent supplies** — local climate may be stable; groundwater depletion under SGMA-prioritized basins captures the relevant signal

For LEED v5 climate resilience screening, water-supply drought is at least as relevant as climatic drought, and arguably more relevant for California's water-supply realities.

### The opportunity

Cal-Adapt's 5th Climate Change Assessment publishes the data needed to fill this gap: Noah-MP/VIC hybrid simulations at daily resolution across 142 California water-supply basins, calibrated against observed natural flow, accessible via Architecture D's direct S3 pattern. The reconnaissance work has resolved the substantive data-availability questions. What remains is methodology validation (Block 9 Elicit research) and implementation (this proposal).

### Why v0.3 specifically

Water supply attribution is a Phase C deliverable for two reasons:

1. **External accountability.** Phase C ships the framework's first methodologically substantive external publication (per proposal 0004). Including water-supply drought alongside SPEI-12 makes the framework's drought methodology layered and defensible rather than partial. External methodology reviewers can engage with both indicators on their methodological merits.

2. **The methodology depends on Phase B foundations.** The Tier 2 framework (released in v0.1.0) provides the facility metadata structure that water-supply attribution extends. Future Weather Library work (v0.1.x Capability B per proposal 0003 v2) establishes the WRF model selection patterns that water-supply work mirrors. Polygon-aware site screening (v0.4 Capability A per proposal 0003 v2) is methodologically adjacent but not blocking — water-supply v0.3 ships before Capability A. v0.3 builds on the v0.1.x and v0.2 foundation; earlier release timing would force concurrent foundation work.

## Scope

### What v0.3 ships

**Three new hazard indicators** in `cal_resilience/hazards/water_supply.py`:

1. **April-1 SWE percentile** for snow-fed source basins. The April-1 snowpack measurement is conventional for California water-supply analysis (DWR's snow surveys, USGS's Cooperative Snow Surveys, and CDCR/DSH sustainability roadmaps all reference April-1 percentiles). Methodology: rank the projected April-1 SWE for each horizon against the historical (1953-2014) distribution; classify low/medium/high based on the percentile relative to historical thresholds.

2. **Annual runoff deficit** for rain-fed and mixed-source basins. Methodology: compute the projected annual runoff at each horizon against the historical mean; classify deficit magnitude.

3. **Soil moisture deficit** for soil-moisture-dependent applications (agriculture-adjacent buildings, landscaping infrastructure, groundwater recharge dependence). Methodology: top-layer SOIL_M anomaly relative to historical baseline. Shipped **unbanded** — see the thresholds section. `SOIL_M_Top_Layer` is the right variable for *this* indicator, which measures surface and agricultural drought; a *recharge* signal would want `SOIL_M_Integrated` instead, since recharge is water passing below the root zone (dev#163 recon).

**Threshold calibration — Q9.5 RESOLVED (null result).** Block 9 surveyed 34
sources (1990-2025) and found **no codified California agency threshold** for
SWE or runoff drought: no DWR/CDFW cutoff, no tiered low/medium/high framework,
and the closest analog (USDM D0-D4) has never been mapped to California
percentiles. There is nothing pending. The cutoffs are retained unchanged and
**relabelled from "provisional, pending research" to "project convention,
literature-informed"** — the earlier wording implied an external answer was
coming, which was misleading. The April-1 SWE high band at the 30th percentile
does have a published anchor (Hatchett & McEvoy 2020's below-30th-percentile
snow-drought definition, aligned with the USDM D-scale); the 70th-percentile
"low" edge is convention and is labelled as such. See
`docs/methods/water_supply_drought_calibration.md`.

**Retained SPEI-12 climatic drought** in `cal_resilience/hazards/drought.py`. No methodology change. SPEI-12 continues to capture atmospheric moisture deficit; the new indicators capture water availability. Both indicators ship in the LEED workbook as separate rows, not combined.

**Three new data adapters** in `cal_resilience/data_sources/`:

1. `_swrcb_sabl.py` — caches the SABL polygon set (one-time download via the ArcGIS REST API at ~50-100 MB), exposes `find_water_system(lat, lon) -> SablFeature`. Polygons are stable; refresh annually or on-demand via cache invalidation.

2. `_noah_mp_basins.py` — bulk-downloads `Summarized_Basins_*.nc` per (forcing, gcm, scenario) and exposes `fetch_basin_timeseries(gage_id, variable, scenario, period) -> xr.DataArray`. Cache layout: `data/interim/noah_mp_basins/{forcing}/{gcm}/{scenario}/{realization}/Summarized_Basins.nc`. ~74 GB total cache size at full coverage.

3. `_water_supply_sources.py` — loads `config/water_supply_sources.yaml` (the manually-calibrated PWS-to-basin map) and applies the lookup chain: SABL feature → primary basin + secondary basins.

**Curated reference data** at `config/water_supply_sources.yaml`:

```yaml
# California water utility → Noah-MP basin attribution
# Calibrated against per-utility Urban Water Management Plans (UWMPs)
# Source basins are Noah-MP GageIDs from Summarized_Basins_*.nc

CA0103009:  # SFPUC City Distribution Division
  utility_name: "City and County of San Francisco - SFPUC"
  primary_basin: "TLG"  # Tuolumne River at La Grange (Hetch Hetchy)
  secondary_basins: []  # Bay Area local watersheds; not Noah-MP basins
  source_mix_caveat: "97% Hetch Hetchy/Tuolumne; 3% local; v0.3 covers primary"
  uwmp_reference: "SFPUC 2020 UWMP, Section 6.2"

CA1910001:  # LADWP
  utility_name: "Los Angeles Dept. of Water and Power"
  primary_basin: "OwensRiver"  # representative Owens Valley basin
  secondary_basins: ["BigPine", "Bishop", "MtnLaws"]
  source_mix_caveat: "~40% Owens Valley aqueduct (covered); ~30% Colorado (uncovered); ~30% SWP (uncovered)"
  uwmp_reference: "LADWP 2020 UWMP, Section 3.1"

# ... ~50-80 additional entries covering the pilot portfolio facilities
```

**Attribution rule — Q9.1 RESOLVED: weighted multi-source (B2).** Block 9
surveyed 80 sources (1987-2026) and found **no published methodology** for
collapsing multi-source attribution into one facility score; the field solves
the adjacent problem with simulation-optimization (CALFEWS, WaterPaths, CALVIN).
The two partial analogs both weight by share (Gonzales & Ajami 2015; Zaniolo et
al. 2017), so B2 is kept and this proposal's original single-primary default is
rejected. The pilot set straddles the boundary the literature draws — SFPUC at
0.97 Tuolumne would pass an "overwhelming majority" test, LADWP at 0.40 modelled
Owens against 0.60 Colorado/SWP emphatically would not — and one rule must serve
both.

`secondary_basins` are therefore **weighted, not caveats**, and the shipped
schema uses an explicit `sources:` list with per-source `share`. Confidence
stops at medium-high: the specific B2 formula has no published validation, and
portfolio theory (Kidson et al. 2009; Wolff 2008) says a linear weighted sum
discards inter-source correlation and diversification effects. That caveat is
carried in the output provenance, and the sensitivity analysis the literature
recommends is tracked as dev#164.

**Indicator computation** in `cal_resilience/hazards/water_supply.py`. For each facility:

1. Look up SABL feature via point-in-polygon
2. Look up primary basin (and secondary basins) via `water_supply_sources.yaml`
3. Fetch Noah-MP time series for primary basin via `_noah_mp_basins.py`
4. Compute three indicators (April-1 SWE percentile, annual runoff deficit, soil moisture deficit)
5. Classify low/medium/high per [BLOCK 9 Q9.5 verdict]
6. Surface KGE band and SABL verification status as model-skill metadata

**LEED workbook integration** in `cal_resilience/output/leed.py`. New rows for each water-supply indicator. Each row shows score + KGE band + SABL verification status. **KGE band convention — Q9.2/Q9.3/Q9.8 RESOLVED.** No California agency
KGE acceptability standard exists either (Q9.2), so the shipped ladder is a
four-way split founded on the only published western-US Noah-MP/VIC edges (Su,
Lettenmaier, Pan & Bass 2024, HESS 28:3079): **good >= 0.5 / marginal 0.3-0.5 /
weak -0.41-0.3 / poor < -0.41**, with `non-calibrated` as a fifth state. The
edges live in `config/thresholds.yaml::water_supply_drought.kge_bands` rather
than in code (dev#125).

The band is **descriptive, never an accept/reject gate** — no band excludes a
basin from the B2 sum. Non-calibrated basins are **retained with a flag, never
suppressed** (Q9.3), following Molin et al. (2023): roughly +38% predictive
uncertainty and -17% NSE versus calibrated, still preferable to exclusion.

### What v0.3 does NOT ship

Four deferrals were recorded at drafting. **Two have since been resolved and
shipped in v0.3** and are struck through below; the remaining two stand.

**1. ~~Multi-source weighted attribution (v0.4 work)~~ — RESOLVED, shipped in v0.3.** Q9.1 settled the methodology (weighted multi-source, B2; see Scope above) and the implementation landed with it. Utilities carry a `sources:` list with per-source `share`, and the B2 expected-impact sum weights modelled basins by share. This is no longer deferred work.

**2. ~~Groundwater-dependent facility methodology (v0.4 work)~~ — LARGELY RESOLVED, shipped in v0.3.** A `kind: groundwater` source is now scored by a parallel DWR SGMA / Bulletin-118 band resolved by basin number, corroborated by observed groundwater-level decline and DWR InSAR subsidence, and surfaced in its own `groundwater_*` provenance block. It is deliberately **never folded into the B2 surface sum** (Q9.6). What remains deferred is narrower than the original entry: the Noah-MP `SOIL_M` recharge overlay (dev#163), tracked under the v0.4 umbrella dev#152. As of 2026-08-18 that overlay is **blocked rather than merely unbuilt** — groundwater sources are keyed by B118 basin number and `SOIL_M` by Noah-MP GageID, and no crosswalk exists or can be derived from a product that carries no geometry. See [`../contributor_research/soil_moisture_recharge_overlay_recon.md`](../contributor_research/soil_moisture_recharge_overlay_recon.md).

**3. Imported water from outside California (out of v0.3 scope).** The Colorado River for MWD; the State Water Project for various Southern California utilities. These imports represent substantial fractions of supply for many California facilities but Noah-MP doesn't model them. v0.3 surfaces these as "imported-supply caveat" in the indicator layer; cal-resilience cannot project drought for imports. External methodology reviewers should note this is a methodological compromise inherent to using California-only hydrologic modeling.

**4. Reservoir-system operations modeling (out of cal-resilience scope).** SWP/CVP allocation modeling, reservoir routing, contractual delivery patterns — all substantive but require DWR's CalSim integration. Cal-resilience operates at the basin-aggregated runoff level, not the reservoir-operations level. Out of scope; future work might integrate CalSim outputs as a separate data layer.

## Architecture

### Data flow

```
Facility (lat, lon)
        │
        ▼  point-in-polygon vs SABL polygon cache
SABL feature (PWSID, WATER_SY_1, OWNER_TYPE, BOUNDARY_T, VERIFIED_S)
        │
        ▼  lookup via config/water_supply_sources.yaml
{
  primary_basin: "TLG",
  secondary_basins: ["DNP", "MIL"],
  source_mix_caveat: "...",
  uwmp_reference: "..."
}
        │
        ▼  index into Noah-MP Summarized_Basins_*.nc
Time series at primary basin (single-source v0.3)
weighted average across primary + secondaries (multi-source v0.4)
        │
        ▼  compute indicators
April-1 SWE percentile, annual runoff deficit, soil moisture deficit
        │
        ▼  classify low/medium/high per Block 9 thresholds
Hazard scores + KGE band + SABL verification
        │
        ▼  LEED workbook output
Water Supply Drought row(s) with score + model-skill metadata
```

### Cache structure

```
data/interim/
├── cal_adapt_cache/                    # existing v0.1.x cache
│   └── {single-nearest-cell NetCDF files}
├── noah_mp_basins/                     # new v0.3 cache
│   ├── LOCA2/
│   │   ├── ACCESS-CM2/
│   │   │   ├── historical/r1i1p1f1/Summarized_Basins.nc
│   │   │   ├── ssp245/r1i1p1f1/Summarized_Basins.nc
│   │   │   ├── ssp370/r1i1p1f1/Summarized_Basins.nc
│   │   │   └── ssp585/r1i1p1f1/Summarized_Basins.nc
│   │   └── ... (14 GCMs)
│   └── WRF/
│       └── {4 GCMs}/ssp370/r1i1p1f1/Summarized_Basins.nc
└── swrcb_sabl/                         # new v0.3 cache
    ├── sabl_polygons.parquet            # cached SABL features
    └── sabl_metadata.json               # download date, feature count, schema
```

### Prefetch architecture

Unlike LOCA2-Hybrid prefetch (per-cell-zarr fetch loop), Noah-MP basin prefetch is a one-shot bulk download. Operationally:

```python
# scripts/prefetch_noah_mp_basins.py
for forcing in ['LOCA2', 'WRF']:
    gcms = LOCA2_GCMS if forcing == 'LOCA2' else WRF_GCMS
    scenarios = ['historical', 'ssp245', 'ssp370', 'ssp585'] if forcing == 'LOCA2' else ['ssp370']
    for gcm in gcms:
        for scenario in scenarios:
            download_basin_file(forcing, gcm, scenario, realization='r1i1p1f1')
```

At 13 MB/s anonymous-S3 download (observed during reconnaissance), single-threaded prefetch is ~90 minutes. With 4-8 parallel downloads, <30 minutes wall-clock. No worker-stall pathology; no S3 contention with the LOCA2-Hybrid prefetch (different bucket prefixes).

### Indicator computation pattern

In-memory pandas/xarray over the 142-basin × N-day matrix per scenario per GCM. No worker pool, no streaming chunks, no S3 round-trips at scoring time:

```python
# cal_resilience/hazards/water_supply.py (pseudo-code)
def assess_water_supply_drought(facility, horizon, scenario):
    # Layer 1: facility → utility
    sabl_feature = SwrcbSablSource().find_water_system(facility.lat, facility.lon)

    # Layer 2: utility → source basin
    source_mapping = WaterSupplySources().lookup(sabl_feature.PWSID)
    primary_basin = source_mapping.primary_basin

    # Layer 3: basin → time series (across ensemble)
    basin_source = NoahMpBasinsSource()
    swe_series = basin_source.fetch_basin_timeseries(
        gage_id=primary_basin,
        variable='SNEQV',
        scenario=scenario,
        period=horizon,
        forcing='LOCA2',
    )
    runoff_series = basin_source.fetch_basin_timeseries(
        gage_id=primary_basin, variable='RNFRATE', scenario=scenario, period=horizon, forcing='LOCA2',
    )
    soil_m_series = basin_source.fetch_basin_timeseries(
        gage_id=primary_basin, variable='SOIL_M_Top_Layer', scenario=scenario, period=horizon, forcing='LOCA2',
    )

    # Compute indicators per ensemble member
    april_1_swe_percentile = compute_april_1_swe_percentile(swe_series)
    annual_runoff_deficit = compute_runoff_deficit(runoff_series)
    soil_moisture_deficit = compute_soil_moisture_anomaly(soil_m_series)

    # Classify against Block 9 thresholds
    score = classify_water_supply_drought(
        swe_percentile=april_1_swe_percentile,
        runoff_deficit=annual_runoff_deficit,
        soil_moisture_deficit=soil_moisture_deficit,
        thresholds=BLOCK_9_VERDICT_THRESHOLDS,
    )

    # Surface model-skill metadata
    kge = basin_source.get_basin_kge(primary_basin)
    return WaterSupplyDroughtAssessment(
        score=score,
        kge_band=classify_kge_band(kge),
        sabl_verified=sabl_feature.VERIFIED_S == 'Verified',
        source_mix_caveat=source_mapping.source_mix_caveat,
        primary_basin=primary_basin,
    )
```

## Methodology

### Spatial methodology

cal-resilience inherits the v0.1.0 single-nearest-cell methodology for facility-to-grid-cell mapping, but extends it for facility-to-watershed mapping. The chain is:

1. **Facility coordinate to SABL polygon**: point-in-polygon. Boundary verification status (`VERIFIED_S`) flagged in output.
2. **Utility (PWSID) to source basin**: explicit lookup table calibrated against UWMPs. Multi-source utilities use single-primary-source attribution v0.3, weighted multi-source attribution v0.4.
3. **Basin to projected indicators**: direct read from Noah-MP Summarized_Basins file. No spatial interpolation; the basin-aggregated values are the input data.

This chain is methodologically cleaner than HUC10-based aggregation would be — basins represent operational water-supply infrastructure (reservoir-inflow gauges + GAGES-II + DWR/CALFEWS sites), not arbitrary geographic subdivisions. The methodology aligns with how California's water-supply system is actually organized.

### Bias correction

Noah-MP/VIC outputs are bias-calibrated per basin against observed natural flow. The Kling-Gupta Efficiency (KGE) metric is published in the netCDF global attributes; 120/142 basins are calibrated, median KGE 0.52 (q25=0.38, q75=0.70). Cal-resilience consumes the calibrated outputs directly and surfaces the KGE alongside indicator scores. **No additional bias correction layer is added.**

The methodology distinguishes three KGE bands:

- **Good (KGE ≥ 0.5)**: 68/120 calibrated basins. Indicator scores rendered with full confidence.
- **Marginal (0 ≤ KGE < 0.5)**: 32/120 calibrated basins. Indicator scores rendered with caveat flag.
- **Poor (KGE < 0)**: 20/120 calibrated basins. Indicator scores rendered with strong caveat flag.
- **Non-calibrated**: 22/142 descriptive-only basins. Indicator scores either suppressed or rendered with strongest caveat flag (decision pending Block 9 Q9.3 verdict).

### Threshold calibration

The low/medium/high classification thresholds for each indicator are determined by Block 9 Q9.5 (literature review of California water-supply drought thresholds) and Q9.7 (CDCR/DSH sustainability roadmap crosswalk). The proposal commits to threshold transparency: whatever thresholds are adopted, they are documented in the methods doc with literature citations.

Likely directions (subject to Block 9 verdicts):

- **April-1 SWE percentile thresholds**: low = ≥ 70th percentile (above-average snowpack); medium = 30-70th percentile; high = < 30th percentile (below-average snowpack)
- **Annual runoff deficit thresholds**: low = < 10% below historical mean; medium = 10-25% below; high = > 25% below
- **Soil moisture deficit thresholds**: **RESOLVED 2026-08-18 — none. The
  indicator ships unbanded, and that is the decision, not a pending state.**
  Block 9 did not cover soil moisture: Q9.5 surveyed SWE and runoff and found
  no codified California agency threshold even for those, so there is nothing
  to inherit for a third variable it never examined. The two alternatives were
  both rejected. Reusing the runoff cutoffs (0.20/0.30) is cheap and gives
  matching "fraction of total supply" units, but it asserts that a 20%
  soil-moisture deficit means what a 20% runoff deficit means — a hydrological
  claim nobody has checked. Banding on the indicator's own statewide
  distribution (terciles, or percentile-of-baseline as the SWE indicator does)
  would be defensible as a *relative* statement, but it is a calibration pass
  wanting its own memo, and it is not what a reader of a "low/medium/high"
  column would assume the band meant. So the indicator reports its fractional
  deficit with the standard 17/50/83 primary and 5/95 overlay brackets and no
  classification, carrying an explicit `banding_status` in provenance. This
  follows the calibration memo's posture throughout: state that no external
  authority exists rather than manufacture one. Revisit only via the
  own-distribution route, and only with a memo behind it.

### LOCA2-vs-WRF dual-forcing sensitivity

Noah-MP runs with both LOCA2-Hybrid and WRF forcing. LOCA2-forced is available across 14 GCMs × 4 scenarios; WRF-forced is available across 4 GCMs × SSP370 only. v0.3 uses LOCA2-forced as the primary ensemble (broader scenario coverage) and reports LOCA2-vs-WRF divergence at SSP370 as a built-in sensitivity check. The framework can flag basins where LOCA2-vs-WRF divergence exceeds a threshold (e.g., > 25% in mean annual runoff) as "high forcing sensitivity" alongside the KGE band.

The SHA/ORO ~40% precipitation high-bias finding from reconnaissance is the canonical motivating case. Block 9 Q9.4 surfaces this as a specific methodology question; the dual-forcing comparison empirically characterizes the residual bias.

## Effort estimate

| Subtask | Effort |
|---|---|
| `_swrcb_sabl.py` adapter (ArcGIS REST query + polygon cache + nearest-fallback) | 3-5 days |
| `_noah_mp_basins.py` adapter (bulk download + xr.open_dataset + concat) | 3-5 days |
| `_water_supply_sources.py` + `config/water_supply_sources.yaml` (calibration against UWMPs) | 3-4 days for prototype mapping; +5-7 days to scale to the full pilot portfolio (~50-80 PWSes) |
| `hazards/water_supply.py` indicator module (3 indicators + classification + KGE surfacing) | 5-7 days |
| LEED workbook integration (new rows, KGE band rendering, SABL verification surfacing) | 2-3 days |
| Tests + smoke + walkthrough notebook | 3-5 days |
| Methods doc (`docs/methods/water_supply_drought.md`) | 2-3 days |

**Combined: 26-39 days of focused work ≈ 4-6 contributor-weeks** for v0.3 first cut.

The estimate is bounded by:

- Substantive remaining work being implementation rather than data assembly or methodology research
- Block 9 verdicts informing threshold calibration (~3-4 hours synthesis post-Elicit)
- Active prefetch work coexists with v0.3 cache buildout (~30 min wall-clock for parallel Noah-MP bulk download)

## Dependencies

### Hard dependencies (must complete before v0.3 implementation begins)

1. **v0.1.0 release.** Tier 2 framework, single-nearest-cell methodology, Architecture D as default — all foundational.
2. **v0.1.x patches stable.** SPI repositioning, Future Weather Library Capability B (per proposal 0003 v2). Not directly involved but methodologically adjacent.
3. **Block 9 Elicit research complete.** 6-10 Elicit hours + 3-4 hours synthesis. Threshold calibration, multi-source attribution methodology, KGE band convention all depend on Block 9 verdicts.

### Soft dependencies (informative but not blocking)

1. **v0.4 polygon-aware site screening Capability A** (per proposal 0003 v2). Methodology adjacency for portfolio-vs-site evaluation. Not blocking — Capability A ships after v0.3. The v0.1.5 site selection prototype handles point-based site screening for v0.3 users.
2. **External methodology review** (per proposal 0004 Phase C). External review informs Phase C publication framing of the layered drought methodology.

### Independent work (parallel-safe)

1. **Active D-prefetch rebuild.** Different cache, different S3 paths, no contention.
2. **Other v0.3 work.** LA County pilot, Phase C publication preprint (per proposal 0004) — all parallel-safe with water-supply work. Polygon-aware Capability A site screening is v0.4 work (per proposal 0003 v2), not v0.3.

## Risk and mitigation

### Risk: Block 9 verdicts diverge from anticipated thresholds

**Mitigation**: the implementation is structured so that threshold calibration is a configuration, not a hardcode. `config/water_supply_drought_thresholds.yaml` parameterizes the low/medium/high cutoffs. Block 9 verdicts inform the YAML; later threshold revisions (e.g., from external review) are configuration changes rather than code changes.

### Risk: SABL polygon coverage gaps for small water systems

**Mitigation**: the reconnaissance identified DWR's `i07 Water Shortage Vulnerability Small Water Systems` layer for small systems below SABL's coverage. v0.3 ships with SABL-only coverage and surfaces "small system without SABL coverage" as a flag; v0.4 integrates the small-systems layer as a fallback for SABL gaps.

### Risk: UWMP-derived source mapping has inconsistencies

**Mitigation**: `config/water_supply_sources.yaml` is treated as a versioned, reviewable artifact. Each entry includes a `uwmp_reference` field citing the specific UWMP section. External methodology reviewers can verify any individual entry against the published UWMP. Inconsistencies surface as issues against the YAML.

### Risk: imported-water caveat is not surfaced clearly enough in workbook output

**Mitigation**: the LEED workbook's water-supply-drought row carries a `source_mix_caveat` field that renders in the output. For multi-source utilities (SFPUC, EBMUD, MWDSC, LADWP), the caveat explicitly states which fraction of supply is covered by the v0.3 methodology. Phase C publication (per proposal 0004) explicitly documents this as a known methodological compromise.

### Risk: facility-to-utility mapping fails for facilities outside SABL coverage

**Mitigation**: the SABL adapter implements a nearest-utility fallback for unmatched coordinates with a warning flag. v0.3 ships with explicit handling of "no SABL match" cases (e.g., new construction sites, facilities in unincorporated areas with mutual water companies). The fallback produces a "best effort" indicator score with reduced confidence.

## Validation

### Empirical validation

1. **Sacramento case (canonical motivating case)**: under v0.3 methodology, Sacramento facilities should show clear water-supply drought signal under SSP3-7.0 by 2070-2090, even though SPEI-12 stays at 0.0. The April-1 SWE percentile for the American River basin (FOL) should drop substantially. Successful validation = water-supply-drought score reflects the snowpack-loss signal that SPEI-12 cannot see.

2. **Bay Area case**: SF Civic Center facilities should show water-supply drought signal driven by Tuolumne basin (TLG) projections, even though local SPEI stays stable. Validation matches the well-documented Hetch Hetchy snowpack-loss expectation.

3. **LA case**: LADWP facilities should show water-supply drought signal driven by Owens Valley projections, with explicit caveat that this represents only ~40% of LADWP's supply.

4. **CDCR/DSH crosswalk** (per proposal 0004 Track 2): validate that v0.3's April-1 SWE percentile thresholds for the Sierra basins reproduce the threshold values cited in CDCR (35 institutions) and DSH (5 hospitals) sustainability roadmaps. Crosswalk validation grounds external accountability.

### Sensitivity analysis

1. **LOCA2-vs-WRF dual-forcing comparison** at SSP370 against the same 4 GCMs. Documents residual forcing-method bias as part of the v0.3 publication.

2. **KGE sensitivity** — produce a separate output where only KGE ≥ 0.5 basins are scored vs. all calibrated basins vs. all 142 basins. Documents the impact of KGE thresholding on portfolio-level results.

## Open questions for Block 9

The proposal commits to specific architectural choices but leaves seven methodology questions to Block 9 Elicit research:

1. **Q9.1**: Multi-source weighted vs single-primary-source attribution methodology. Determines whether `secondary_basins` are weighted in v0.3 or surfaced as caveats.
2. **Q9.2**: KGE threshold convention for "acceptable model skill". Determines whether KGE ≥ 0.5 is the operational cutoff or some alternative.
3. **Q9.3**: Treatment of non-calibrated descriptive-only basins. Exclude entirely vs include with caveats vs interpolate.
4. **Q9.4**: Characterization of LOCA2-Hybrid Sierra precipitation high-bias. Empirical comparison via dual-forcing (cal-resilience-internal) plus literature review (Block 9).
5. **Q9.5**: Threshold calibration for water-supply drought scoring. April-1 SWE percentile cutoffs and runoff deficit cutoffs.
6. **Q9.6**: Compound (climatic + supply) drought scoring methodology. Separate indicators (v0.3 default) vs combined score vs hierarchy.
7. **Q9.7**: CDCR/DSH crosswalk validation (per proposal 0004 Track 2). Specific thresholds, reference periods, source basins to match.
8. **Q9.8**: Per-basin model-skill metadata surfacing in published hazard products.

Each question's verdict informs a specific implementation choice. Block 9 research and v0.3 implementation can begin in parallel; v0.3 PR finalization waits on Block 9 verdicts.

## Summary of decisions

| Decision area | v0.3 commitment |
|---|---|
| Data source for hydrology projections | Noah-MP/VIC hybrid via Cal-Adapt S3 (basin-aggregated) |
| Spatial granularity | 142 California water-supply basins |
| Bias correction | Per-basin KGE published; no additional layer |
| Facility-to-utility data source | SWRCB SABL via ArcGIS REST |
| Utility-to-source-basin mapping | Curated `config/water_supply_sources.yaml` (UWMP-calibrated) |
| Multi-source attribution | Single-primary-source v0.3; weighted multi-source v0.4 |
| Groundwater-dependent facilities | Flagged in v0.3; SGMA integration in v0.4 |
| Imported water (Colorado, SWP) | Caveat flag in v0.3; out of cal-resilience scope |
| Forcing arms | LOCA2-forced primary; WRF-forced sensitivity at SSP370 |
| Indicators | April-1 SWE percentile, annual runoff deficit, soil moisture deficit |
| SPEI-12 climatic drought | Retained unchanged; reported alongside water-supply indicators |
| Compound drought scoring | Separate indicators v0.3; composability in v0.4+ |
| LEED workbook integration | New rows; KGE band + SABL verification surfaced as model-skill metadata |
| Threshold calibration | Configuration-driven; populated from Block 9 verdicts |

## Cross-references

- `docs/proposals/0003-future-weather-library-and-site-screening.md` — proposal 0003 v2; Future Weather Library (v0.1.x Capability B) provides the WRF model selection patterns water-supply work mirrors; polygon-aware Capability A (v0.4) is methodology-adjacent for v0.3 polygon-aware water-supply work
- `docs/proposals/0004-phase-c-publication-plan.md` — external accountability framing; Track 2 (CDCR/DSH crosswalk) directly informs v0.3 validation methodology
- `docs/methods/drought_spei.md` — existing climatic drought methodology (retained unchanged; new water-supply indicators are parallel)
- `docs/ROADMAP.md` v0.3 section — release positioning
