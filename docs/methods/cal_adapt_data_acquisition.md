# Cal-Adapt data acquisition

cal-resilience consumes Cal-Adapt's 5th California Climate Change
Assessment LOCA2-Hybrid daily climate data via direct S3 access
(Architecture D), reading PresRat-corrected Zarr stores at the
published 1/32° (~3 km) grid resolution. This document covers
*what* cal-resilience reads, *how* it samples the grid, *why* this
methodology was chosen, and *what limitations* apply.

For the higher-level architecture and runbook context, see:

* [`ARCHITECTURE.md`](../../ARCHITECTURE.md) §6 / [`docs/ROADMAP.md`](../ROADMAP.md) — version-by-version trajectory
* [`docs/runbook/full_portfolio_prefetch.md`](../runbook/full_portfolio_prefetch.md) — operational instructions
* [`notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb`](../../notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb) — the recon that established Architecture D
* `scripts/validate_arch_d_parity.py` — regenerates the multi-cell parity report

## Spatial methodology — single-nearest-cell at native grid resolution

cal-resilience uses **single-nearest-cell sampling at LOCA2-Hybrid
native grid resolution** as its canonical spatial methodology. Each
facility is mapped to the LOCA2-Hybrid grid cell whose center is
nearest the facility's reported coordinate, and the climate data
for that cell is the framework's input for all subsequent hazard
computation.

This methodology aligns the framework's spatial precision with the
LOCA2-Hybrid grid's published resolution (1/32° ≈ 3 km at
California latitudes). The framework does not interpolate
sub-cell or average across adjacent cells; the grid cell is the
unit of spatial precision.

In code, the canonical sampling happens in two places:

* `cal_resilience.data_sources._cal_adapt_zarr.fetch_point_via_zarr`
  uses `xr.open_zarr(zarr_url).sel(lat=lat, lon=lon, method="nearest")`
  to select the single nearest cell, then collapses the per-GCM
  ensemble to a `(time, simulation)` DataArray.
* `cal_resilience.data_sources.cal_adapt.snap_to_loca2_cell` snaps
  any (lat, lon) to its enclosing LOCA2-Hybrid 1/32° cell index,
  giving the cell-key the on-disk cache uses. Two facilities inside
  the same 3 km cell collapse to the same cache entry.

### Why single-nearest-cell

The LOCA2-Hybrid downscaling produces values *at the grid cell*
as the unit of representation; the cell is the smallest unit at
which the dataset's PresRat correction has a defined meaning.
Sub-cell interpolation introduces information not present in the
source data; multi-cell averaging blends information across grid
cells without methodological justification at the screening
risk-class level (Arup Class 1).

Cell-keyed caching is a second, practical reason. Two facilities
in the same 3 km cell — common in dense urban portfolios, where
downtown LA can contain six courthouses
in one cell — produce a single fetch instead of six. The
cell-keyed cache reduces a 423-facility cold prefetch by ~30-40%
(see [the prefetch runbook](../runbook/full_portfolio_prefetch.md)).

### Migration from the pre-Architecture D bbox-and-mean pattern

Earlier iterations of cal-resilience invoked climakitae's regional
subset API (`climakitae.core.data_interface.get_data`) with a
0.03° half-width bounding box around each facility's coordinate
and an unweighted spatial mean over the cells the box returned.
This produced an emergent 2x2-cell averaging that varied with the
facility's position relative to LOCA2-Hybrid cell boundaries.

The bbox-and-mean pattern was not a deliberate methodological
choice. It was an emergent consequence of two coupled
implementation details:

1. climakitae's `get_data` is a regional-subset API. It accepts
   `latitude=(lat0, lat1)` and `longitude=(lon0, lon1)` bounds and
   returns whatever cells fall in the supplied box; it does not
   provide a documented point-query path. The 0.03° half-width was
   a workaround so that a single nearest cell was always captured.
2. cal-resilience's `cal_resilience.hazards._climate_utils.reduce_to_point`
   collapses the multi-cell result with an unweighted xarray
   `.mean()` over the spatial dims. climakitae's own
   cosine-weighted helper (`climakitae.util.utils.area_average`)
   was never invoked, so the lat-cosine area weighting appropriate
   for gridded data at varying latitudes was lost.

Climakitae publishes no documented bbox-averaging methodology — the
package supplies a regional-subset API and an opt-in cosine-weighted
area average; the package's own TMY workflow comments
(`climakitae.explore.typical_meteorological_year`) explicitly frame
small bounding boxes as a workaround "to pull smaller dataset
without warnings", not as a spatial method. The 2x2 averaging
cal-resilience inherited was therefore not a climakitae convention
to defer to. See the methodology investigation status memo at
the out-of-tree project-owner note `climakitae_spatial_subsetting_methodology.md`
for the verification.

The Architecture D migration enabled direct single-nearest-cell
selection via `xr.open_zarr(...).sel(lat=lat, lon=lon, method="nearest")`,
which is deterministic, reproducible, explicitly aligned with
the published grid resolution, and makes the cell-keyed cache
correctly collapse multiple facilities in the same cell to a
single fetch. As of the v0.1.0 release, this is the framework's
canonical methodology.

The cache was rebuilt at the v0.1.0 release boundary (commit
`e3a3899` and the active D-prefetch under `screen
cal-resilience-prefetch`) so that all facility cells reflect
single-nearest-cell sampling. The pre-D climakitae cells (5D
shape `(scenario, simulation, time, lat, lon)`, 618 files / 6.66
GB) were removed from the warm cache; the active prefetch refilled
them as 2D `(time, simulation)` post-D cells under the canonical
methodology.

## Bias adjustment — PresRat (Pierce et al. 2015)

The LOCA2-Hybrid Zarr stores on Cal-Adapt's S3 bucket
(`s3://cadcat/`) are already PresRat-corrected (Pierce et al. 2015)
at the 0.0625° hybrid grid. cal-resilience reads these
bias-adjusted values directly and performs no additional
adjustment. The Zarr-store metadata (`bias_correction` and
`loca_post_ds_bc_id` attributes) records the PresRat provenance
on every store; the recon notebook 18 confirms that both the
climakitae path and the direct_s3 path read the same PresRat-
corrected source data.

## Variable coverage

| Variable | Units | LOCA2-Hybrid coverage |
|---|---|---|
| `tasmax` | K | Daily maximum temperature at 2 m |
| `tasmin` | K | Daily minimum temperature at 2 m |
| `pr`     | kg m⁻² s⁻¹ | Daily precipitation flux |
| `wspeed` | m s⁻¹ | Daily 10 m wind speed |

The framework's hazard library uses these four variables across
the LOCA2-Hybrid ensemble (62 simulations for `tasmax`/`tasmin`/`pr`,
38 simulations for `wspeed`, 46 simulations for the historical
period). The full per-GCM list is loaded lazily from the
`cae-zarr.csv` catalog at first fetch.

## Architecture D — direct S3 access

### Loop order: why the prefetch is spec-major

Both orders fetch identical bytes and write identical per-cell cache files. Only
the number of store-opens differs, and the payload is a single grid point per
open — so the runtime *is* the opens.

```mermaid
flowchart TB
    subgraph CM["cell-major (superseded)"]
        direction TB
        C1["for each cell (1,514)"] --> C2["for each spec (21)"]
        C2 --> C3["open every per-GCM store (~65)"]
        C3 --> C4["read ONE point"]
        C4 --> C5["2.07M opens<br/>against ~1,365 distinct stores"]
    end

    subgraph SM["spec-major (current)"]
        direction TB
        S1["for each spec (21)"] --> S2["for each cell-batch (<=200)"]
        S2 --> S3["open every store ONCE"]
        S3 --> S4["read the whole batch"]
        S4 --> S5["~10,920 opens"]
    end

    style C5 fill:#5f1f1f,color:#fff
    style S5 fill:#1f4e5f,color:#fff
```

Measured cold on one instance, same parallelism, same 38 cells: **28 h 55 m →
2 h 08 m, a 13.5×**. Less than the reduction in opens, because the long
extended-SPEI specs are payload-bound rather than open-bound.

Cost scales per **batch-pass**, not per cell — a 200-point read costs barely more
than a 5-point one. Extrapolating per-cell overstates statewide by roughly 5×.

### Phase 0 — off-grid resolution

LOCA2 is masked to land, so a coordinate over water snaps to a cell whose every
value is NaN. About 1% of a real portfolio.

```mermaid
flowchart TD
    A["cache the probe spec<br/>tasmax historical 1961-1990"] --> B{"cell has<br/>finite data?"}
    B -->|yes| OWN["sample its own cell"]
    B -->|no| D{"user declared<br/>a substitute?"}
    D -->|yes| USE["use it — explicit,<br/>needs no distance justification"]
    D -->|no| E{"land cell within<br/>one ring (~3 km)?"}
    E -->|yes| NEAR["nearest land cell<br/>displacement recorded"]
    E -->|no| OFF["off_grid_no_data<br/>Pattern-A hazards report NA"]

    USE --> W["write off_grid_substitutes.yaml"]
    NEAR --> W
    OFF --> W
    W --> RG["regroup, then prefetch<br/>the SUBSTITUTE cells"]

    style OFF fill:#5f1f1f,color:#fff
    style RG fill:#1f4e5f,color:#fff
```

Two properties are load-bearing. **The probe runs after its spec is cached**, or
every probe is a live fetch. And **the census is written, not re-derived**: the
assessment reads the same answer the prefetch acted on, so the two cannot
diverge and leave the assessment fetching a cell nobody warmed.

The cap is a methodological claim, not a tuning knob. A displacement smaller than
the grid spacing sits inside the method's own resolution; beyond that it is a
substitution, and the framework refuses. The substitute moves the **climate
sampling point only** — flood, landslide and seismic overlays use the building's
real coordinate, because 3 km is nowhere near inside a FEMA zone's resolution.

cal-resilience reads LOCA2-Hybrid Zarr stores directly from
Cal-Adapt's S3 bucket using lazy `xr.open_zarr` with anonymous
credentials. This bypasses climakitae's intake-esm wrapper and
provides four concrete improvements:

1. **3-8x faster per-fetch** than the climakitae path. Notebook 18
   measured 76-125 s for a 1-cell × 30-year subset under direct_s3
   versus 5-15 min typical for the climakitae path with multi-hour
   stalls in the tail. A full-portfolio Pattern A prefetch dropped
   from "two overnight sessions" to "one workday" (see
   [prefetch runbook](../runbook/full_portfolio_prefetch.md)).
2. **No `cae-collection.json` catalog endpoint dependency.** The
   2026-04-26 catalog endpoint outage that produced 633 cascading
   errors during a prefetch is no longer a failure mode under
   direct_s3.
3. **Deterministic spatial selection.** `xr.open_zarr(...).sel(...,
   method="nearest")` is byte-deterministic for identical inputs,
   with no implicit averaging.
4. **Same Zarr stores climakitae uses.** Both architectures read
   the same PresRat-corrected source data, so the parity test is
   meaningful (and, when run on post-D cache cells against fresh
   post-D fetches, returns floating-point-precision agreement).

The legacy climakitae path remains selectable via
`CalAdaptSource(fetch_backend="climakitae")` for hourly / monthly /
WRF cases the direct_s3 path doesn't yet cover, and as an emergency
rollback during v0.1.x. Default behavior since 2026-04-30 is
`fetch_backend="direct_s3"`.

## Forward considerations — polygon-aware applications

> **Decided 2026-10-09:** the rules for assessing areas are now set in
> [`tract_surface.md`](tract_surface.md) (proposal 0012), which supersedes the
> candidate options sketched below. In short: Pattern A computes indicators per
> cell and run, then weights them to the area (population-weighted primary,
> area-weighted alongside, never a mean of daily series). Pattern B/C reports the
> share of population and area in each class. The sketch is kept as the record of
> the options considered.

The single-nearest-cell methodology is correct for **point-based**
assessment, where each facility has a single (lat, lon) coordinate
and the question is "what climate value applies to this point?".

For **polygon-aware** applications — assessing a polygon-shaped
site footprint, an agency's combined real-property polygon, or a
county-scale aggregation — the framework needs a polygon-to-cell
aggregation rule. Polygon-aware assessment is out of scope for
v0.1.0; it's part of the proposal 0003 v2 Capability A v0.4 polygon-aware
site screening (see [`docs/proposals/`](../proposals/)).

When polygon-aware work begins, cal-resilience commits to
**explicit, deliberate aggregation choices documented per hazard
pattern**, not emergent behavior. The candidate aggregation rules,
sketched here for forward reference and not implemented in v0.1.0:

* **Pattern A (continuous-ensemble) hazards** can sensibly support
  a configurable choice among (a) cosine-weighted area mean across
  cells overlapping the polygon — climakitae's `area_average`
  helper is already cosine-weighted, so this is a one-line wrapper;
  (b) worst-case per cell, identifying the polygon-bounded cell
  whose hazard value is most severe; or (c) centroid sampling,
  reducing the polygon to its centroid and using single-nearest-cell.
  Each method answers a different question ("typical climate over
  the polygon" vs "worst climate within the polygon" vs
  "centroid-equivalent point assessment"), so the choice should be
  surfaced explicitly in the assessment output's provenance.

* **Pattern B / Pattern C (deterministic-spatial) hazards** have a
  natural polygon-aware analog of the categorical class output:
  *percentage of polygon area in hazard zone*. cal-resilience
  computes this via geometric intersection between the polygon
  and the authoritative hazard layer (FEMA NFHL, FHSZ, OPC SLR,
  CGS landslide MS58, CGS tsunami). Where the point-based
  assessment says "facility is in High FHSZ", the polygon-based
  assessment says "47% of polygon area is in High FHSZ".

External polygon-aware applications building on cal-resilience in
v0.3+ should consult this section before extending the framework's
spatial methodology and surface any conflict to the methodology
research workflow ([`contributor_research_workflow.md`](contributor_research_workflow.md)).

## Limitations

* **Single-nearest-cell ignores horizontal gradients.** In
  steep-gradient terrain — Sierra Nevada elevation transitions,
  the Humboldt coastal-inland boundary, urban heat islands — the
  cell containing the facility may differ by ~1-2 K from the cell
  one grid step away. The framework reports the cell value
  faithfully; consumers wanting to characterise the gradient must
  fetch neighboring cells deliberately.
* **No sub-cell elevation correction.** A facility at 800 m
  elevation in a 3 km cell whose mean elevation is 500 m receives
  the cell's downscaled value, not an elevation-adjusted one.
  Sub-cell elevation correction is out of scope for v0.1.0 and
  belongs to Tier 2 (Class 2) data when site-specific topography
  is documented per facility.
* **PresRat is the only bias correction layer.** cal-resilience
  applies no further bias adjustment beyond what Cal-Adapt
  publishes. Hazard-specific calibration (e.g., heat-wave
  thresholds against a local reference period) is a Tier 2 (v0.2)
  concern, not a v0.1 scope item.

## References

* Pierce, D.W., Cayan, D.R., Thrasher, B.L. (2014). Statistical
  downscaling using localized constructed analogs (LOCA).
  *Journal of Hydrometeorology* 15(6): 2558-2585.
* Cal-Adapt Analytics Engine, *About the Data*.
  https://analytics.cal-adapt.org/data/about
* Notebook 18 reconnaissance:
  [`notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb`](../../notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb)
* Spatial methodology investigation:
  out-of-tree project-owner note `climakitae_spatial_subsetting_methodology.md`
* Multi-cell parity validation: regenerated by
  `scripts/validate_arch_d_parity.py` (report written under `data/notes/`,
  not tracked).
* Pre-D cache wipe (2026-05-01): 618 climakitae 5D cells removed
  (`scripts/identify_pre_d_cells.py` / `scripts/wipe_pre_d_cells.py`).
* Post-D pre-`e2904a4` cache wipe (2026-05-05): 331 direct_s3 cells
  removed after the LOCA2 timestamp-floor fix in commit `e2904a4`. Produced
  ad-hoc — no `scripts/identify_*` tool targets this manifest schema; a
  future identify-stale-cells generalization (v0.2 chore) would replace it.
