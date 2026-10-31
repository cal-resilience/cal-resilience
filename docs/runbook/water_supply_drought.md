# Runbook — water-supply drought hazard

How to **run** the source-attributed water-supply drought hazard and read its
output. For the *methodology* (why source attribution, the B2 rule, the
groundwater branch), see
[`docs/methods/water_supply_drought.md`](../methods/water_supply_drought.md) and
its calibration companion
[`water_supply_drought_calibration.md`](../methods/water_supply_drought_calibration.md).

This hazard scores drought at a facility's **water source** (the Sierra
watershed its utility draws from) rather than at the facility coordinate — the
signal the local SPEI-12 `drought` hazard structurally misses for coastal
California supply systems (SF → Hetch Hetchy; LA → Owens Valley + imports;
Sacramento → American River). The two are **separate workbook rows, never
blended**.

---

## 1. Status: a default v0.3 row (cache-gated)

`water_supply_drought` is `ca_material: true` in `config/hazards.yaml` as of the
v0.3 release, so it is part of a **default** assessment. It is still reachable on
its own with `--hazard water_supply_drought`.

**A default run needs the offline caches, or it cleanly skips.** Because the
required sources (Noah-MP basins + SABL polygons) are slow and intermittently
hang when queried live, a default run whose offline caches are **not built**
drops water-supply from the run — recorded in `PortfolioAssessment.skipped_hazards`
with a "run the prefetch script" reason — rather than attempting live calls per
facility. Build the caches (§2) to score it. An explicit `--hazard
water_supply_drought` run is **not** gated this way (you asked for it → it runs,
live if needed).

Two other realities to set expectations before you run:

- **Mapping coverage is statewide.** `config/water_supply_sources.yaml` plus the
  eAR-derived small-system tier map **~2,641 water systems** (every UWMP filer,
  the surface utilities, and the sub-UWMP small-system tail). A facility whose
  utility is still not in the config resolves its PWSID via SABL / DWR i07 but
  then reports as **not assessed — unmapped PWSID**; a run is the fastest way to
  produce the exact PWSID list to add next (see §5).
- **The score is a lower bound.** B2 sums only the *modelled* (Noah-MP) source
  basins; imported supply (Colorado, SWP) is surfaced as an explicit
  `unassessed_fraction` (with an `import_context` pointer), never counted as zero
  risk.

---

## 2. Prerequisites

| Dependency | What it is | How it resolves |
|---|---|---|
| conda env `cal-resilience` | PROJ/CRS + geopandas/xarray | `conda run -n cal-resilience …` (required — CRS breaks otherwise) |
| **Noah-MP basin cache** | per-`(forcing,gcm,scenario)` `Summarized_Basins.nc` (~56–59 GB) | `scripts/prefetch_noah_mp_basins.py`; cached under `data/interim/noah_mp_basins/` |
| **SWRCB SABL** | PWSID service-area polygons (facility → PWSID) | offline GeoParquet if present (`scripts/prefetch_swrcb_sabl.py`), else **live ArcGIS** (slow, may hang) |
| **DWR i07 small systems** | sub-SABL small-system polygons (facility → PWSID when SABL misses) | offline GeoParquet if present (`scripts/prefetch_dwr_small_systems.py`), else **live ArcGIS** |
| **DWR SGMA / B118** | groundwater basin priority (groundwater + groundwater-primary utilities) | offline GeoParquet if present, else **live ArcGIS** |

**Build the SGMA cache before scoring groundwater utilities.** The live DWR SGMA
endpoint is slow and intermittently times out, and groundwater-primary scoring
queries it per basin — so without the cache, facilities silently degrade to
"gw basin unresolved" whenever DWR is down (a UC run lost ~470 facilities this
way). Build the deterministic offline cache once:

```bash
conda run -n cal-resilience python scripts/prefetch_dwr_sgma.py
```

It writes ~515 basins to `data/interim/dwr_sgma/sgma_basins.geoparquet`
(gitignored, ~11 MB). After that the adapter reads the cache and scoring is
endpoint-independent and reproducible.

The Noah-MP cache is the one large prerequisite. Build it once:

```bash
conda run -n cal-resilience python scripts/prefetch_noah_mp_basins.py
```

**Build the SABL cache too, for any real portfolio.** The live SABL endpoint is
slow and intermittently *hangs* (a UC re-run stalled 30 min at 0 CPU on a live
SABL socket). Build the offline cache once so facility→PWSID resolution is fast
and deterministic:

```bash
conda run -n cal-resilience python scripts/prefetch_swrcb_sabl.py
```

It writes ~4,985 service areas to `data/interim/swrcb_sabl/sabl_polygons.geoparquet`
(gitignored).

**Build the DWR i07 small-systems cache** if the portfolio has facilities on the
small systems below SABL coverage (small mutuals, mobile-home parks,
unincorporated systems). When SABL cannot place a facility the hazard falls
through to the i07 layer (precedence SABL verified > i07 > nearest); without the
cache each SABL miss hits the live i07 endpoint. Build it once:

```bash
conda run -n cal-resilience python scripts/prefetch_dwr_small_systems.py
```

It writes ~4,993 small-system polygons to
`data/interim/dwr_small_systems/i07_small_systems.geoparquet` (gitignored). With
the Noah-MP, SGMA, SABL, and i07 caches all built, a run touches no
live endpoint. Without a cache, each source falls back to its live ArcGIS endpoint
(SABL point-in-polygon is memoized per PWSID, so whole utilities collapse to one
lookup — but the live path is the one that hangs).

---

## 3. Run it

Against a single SPI agency (pre-geocoded — no geocoding step):

```bash
conda run -n cal-resilience cal-resilience assess \
    --agency CDCR \
    --hazard water_supply_drought \
    --output   data/processed/cdcr_water_supply.xlsx \
    --water-supply-csv data/processed/cdcr_water_supply.csv \
    --geojson  data/processed/cdcr_water_supply.geojson
```

`--water-supply-csv` writes the source-attribution table (one row per facility
with the PWSID / source mix / B2 + B1 scores / groundwater band / not-assessed
reason). Note `--summary-csv` is different — it is the *generic* per-hazard LEED
summary, not the water-supply table.

Against your own locations file (`.csv` / `.geojson` / `.xlsx` / `.parquet`):

```bash
conda run -n cal-resilience cal-resilience assess \
    --portfolio /path/to/sites.csv \
    --hazard water_supply_drought \
    --output data/processed/my_water_supply.xlsx
```

Notes:
- Add more `--hazard` flags to run water supply alongside others
  (e.g. `--hazard drought --hazard water_supply_drought` to see the local vs
  source-attributed pair side by side).
- `--scenario` defaults to `ssp3-7.0`; the current/service-life horizons come
  from `config/portfolio.yaml`.
- A judicial-branch portfolio is reached the neutral way, as an ordinary SPI
  agency: `--agency "JUDICIAL COUNCIL OF CALIFORNIA"`.

---

## 4. Read the output

Three surfaces carry the same extraction (`scoring/leed_v5.py::extract_water_supply`);
none of it feeds LEED columns 5–7.

### The "Water Supply" workbook sheet

One row per facility. Columns, left to right:

| Column | Meaning |
|---|---|
| `PWSID` / `utility` | the resolved public water system |
| `SABL match` | `verified`/`provisional` + how the polygon matched (`contains` / `nearest`) |
| `modelled_frac` | fraction of total supply from Noah-MP-modelled basins (what B2 scores) |
| `unassessed_frac` | fraction from imports (Colorado/SWP) — **not** scored, a coverage gap |
| `modelled_basins` / `imports` | the source mix with shares |
| **`B2 current` / `B2 service_life`** | the headline: expected runoff deficit as a **fraction of total supply**, banded low/medium/high |
| `B2 bracket [p17,p50,p83]` | the ensemble bracket around the median |
| `B1 conditional (band)` | companion: deficit **of the modelled supply only** (renormalized within `modelled_frac`); reads *"of the supply we can model"* and can be higher than B2 — never confuse it for a whole-utility number |
| `per-basin deficit` | option-D per-basin sub-scores (a diversified utility's tail stays visible) |
| `KGE band` | Noah-MP model skill at the worst basin — **descriptive**, not a pass/fail gate |
| **`groundwater_frac` / `groundwater band` / `groundwater basins`** | the **parallel** SGMA signal (see below) |
| `caveat / not-assessed reason` | the source-mix caveat, or why the facility could not be assessed |

### The groundwater columns are a *parallel* signal

If a mapped utility draws groundwater (a `kind: groundwater` source), the
`groundwater band` is the DWR SGMA basin-prioritization band (worst-of across the
utility's groundwater sources), resolved by B118 basin number. It is reported
**alongside — never folded into — the B2 headline**, because aquifer storage is a
storage quantity structurally distinct from surface runoff (calibration memo
Q9.6). A utility that draws no groundwater shows `—`.

### Groundwater-primary rows

A utility with **no modelled surface basin but a groundwater source** is scored on
the groundwater band as its **headline**: the hazard's Current / Service-Life
score *is* the SGMA band, the B2 columns read `NA`, and the extraction carries
`primary_signal: groundwater`. This is the source-appropriate signal for the ~half
of California's UWMP utilities that are groundwater-dominant — used instead of the
surface headline, never blended. (It needs the mapping's groundwater source to
carry a real B118 basin number; a generic `groundwater` label degrades with
"basin did not resolve".)

### Not-assessed rows are the point, not an error

A facility with `B2 = NA` and a reason in the last column is a visible coverage
gap, one of:
- `no SABL service-area match` — new construction or a sub-SABL small system;
- `PWSID <id> not in water_supply_sources.yaml` — the utility isn't mapped yet
  (R3);
- `all supply … is unassessed imports` — a fully import-dependent utility Noah-MP
  cannot model.

### CSV / GeoJSON

`--water-supply-csv` writes the same table (one row per facility with a
water-supply result, degraded rows included). `--geojson` attaches the full
extraction — including per-source groundwater detail and the B1 bracket — under
each feature's `water_supply` property.

---

## 5. The one-agency pilot loop (drives R3)

Because coverage is a pilot seed, the highest-value first run is a **coverage
map**: point the hazard at one agency and read off which PWSIDs its facilities
resolve to but that aren't mapped yet.

1. **Run** an agency (CDCR / DSH) as in §3.
2. **Read the not-assessed reasons.** Every `PWSID <id> not in
   water_supply_sources.yaml` row names a utility to add. The `pwsid` column is
   populated even on not-assessed rows (SABL resolved it before the mapping
   miss), so the `--water-supply-csv` table is already the worklist — group by
   `pwsid`, rank by facility count, map the biggest first.
3. **Map those PWSIDs** — add each to `config/water_supply_sources.yaml` with its
   UWMP source basins + allocation shares (the R3 task; helper scaffolding in
   `scripts/build_water_supply_map.py` and `scripts/derive_water_supply_shares.py`).
4. **Re-run** the same command — the newly-mapped facilities now score.

This converts a coverage gap into a concrete, verifiable data-assembly backlog
instead of a guess at which utilities matter.

---

## 6. Troubleshooting

- **CRS / PROJ errors** — you didn't run under `conda run -n cal-resilience`.
- **Every facility not-assessed with an unmapped-PWSID reason** — expected until
  R3 grows the map; see §5.
- **Slow first run** — SABL live lookups + the first Noah-MP reads; both are
  cached/memoized, so re-runs are fast. If the Noah-MP cache is absent the run
  fails fast — build it (§2).
- **A groundwater band shows `—` where you expected a value** — the utility has
  no `kind: groundwater` source in the mapping, or its B118 basin number didn't
  resolve; check the source entry and that SGMA is reachable.
