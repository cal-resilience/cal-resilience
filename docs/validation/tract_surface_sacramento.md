# Tract surface validation: Sacramento County

Proposal 0012, PR 6. This is a one-county run of the tract pipeline (gather,
then per-cell indicators, then tract aggregation), checked against the
per-building path and against its own arithmetic. The rules being tested are
in [`tract_surface.md`](../methods/tract_surface.md).

**Result: every gate passes.** Section 2 sets out what each gate covered, and
section 6 says where the run fell short of the plan.

| | |
|---|---|
| Date | 2026-11-13 |
| Code | `478e5a3` (store and layer manifests) |
| LOCA2 catalog | `cae-zarr.csv`, sha256 `5a3489077c61965e…` |
| Machine | EC2, us-west-2 |
| Slice | Sacramento County (FIPS 067): 363 tracts, 1,585,055 residents (2020), 333 LOCA2 cells |
| Variables | `tasmax`, `tasmin`, `pr`, `wspeed`, `hursmin`; historical and SSP3-7.0; 143 runs |
| Horizons | 1961-1990, 2031-2060, 2070-2099 |
| Building results | run-018 (`statewide-run-018`) |
| Tool | `scripts/validate_tract_slice.py` (`areas/validate.py`) |

## 1. Commands

```
python scripts/gather_loca2_land.py ~/sac_store --county 067 --workers 8
python scripts/compute_cell_indicators.py ~/sac_store ~/sac_layer --workers 16 --timing --summary
python scripts/aggregate_tracts.py ~/sac_store ~/sac_layer ~/sac_tracts --county 067 --run-id=sac-check-1
CELL_PARITY_LIMIT=200 python -m pytest -q -k real tests/test_gridded_engine.py tests/test_gridded_engine_4b.py
python -m pytest -q tests/test_gridded_gather.py
python scripts/validate_tract_slice.py ~/sac_store ~/sac_layer ~/sac_tracts \
    --title "Sacramento County (067)" --expect-population 1585055 \
    --facility-summary statewide_summary.csv --facility-coords statewide.geojson \
    --parity "V2 gather=passed" --parity "V3 kernel=passed"
```

The gather read all 143 runs, with none failed. The aggregation wrote all 13
artifacts.

## 2. Gates

| Check | What it tests | Result | Evidence |
|---|---|---|---|
| V2 gather | The store holds what the building path reads | pass | 12 gather tests, on synthetic catalogs (see section 6) |
| V3 kernel | The per-cell engine gives the building path's results | pass | 5 real-data tests, LOCA2 cell cache, 0 skipped, 30 min 53 s |
| V4 pipeline | A building on its own cell has its cell's category | pass | 954 buildings × 4 hazards, 0 mismatches |
| V6 order of operations | A tract inside one cell equals that cell | pass | 59 tracts × 5 hazards = 295 comparisons, 0 mismatches |
| V7 weights | Weights reconcile and nobody is lost or counted twice | pass | 363 tracts; population 1,585,055 exactly; no weight sum off; coverage never above 1 |
| V8 governing metric | Every category names the indicator that set it | pass | 3,630 tract rows (both weightings) and 1,665 cell rows, none missing |
| V10 spread | The spread within a tract is ordered | pass | 26,136 rows, 0 out of order |

### V3: real-data kernel parity

The engine ran on a store built from the warm per-cell LOCA2 cache. Each cell
was compared with the building path's `assess()` at the cell centre, and every
indicator value, category and agreement had to match.

| Test | Hazard | Cells |
|---|---|---|
| `test_gridded_engine.py` | extreme heat | up to 40 cached cells |
| `test_gridded_engine_4b.py` | extreme cold, high wind, drought | up to 200 cached cells each (`CELL_PARITY_LIMIT=200`) |
| `test_gridded_engine_4b.py` | wildfire compound | the cached cells that have all four compound variables, up to 200 |

The real-data run sets are included: HadGEM3-GC31-LL is historical only, some
GCMs have no `r1i1p1f1`, and `wspeed` has a smaller ensemble.

### V4: buildings against their cells

V4 used 954 buildings whose climate is sampled at their own cell, on one of
the 333 slice cells. That count includes buildings in neighbouring counties
that share a border cell.

| Hazard | Compared | Equal |
|---|---|---|
| Extreme heat | 954 | 954 |
| Extreme cold | 954 | 954 |
| High wind | 954 | 954 |
| Drought (reported, not gated) | 954 | 954 |

Drought is reported, not gated. The building's Hargreaves term uses the site's
latitude, while the cell's uses the cell centre's. No category differed on
that account in Sacramento.

Wildfire is excluded. A building's wildfire category also carries the fire
hazard zone and the 0-500 m terms (`tract_surface.md` section 7).

## 3. Coverage

| | Count |
|---|---|
| Slice cells outside the store | 0 |
| Cells masked in LOCA2 (no data) | 0 |
| Tracts below the 0.5 coverage floor | 0 |
| Tracts using a substitute cell | 0 |
| NA tracts | 0 |

This holds for all five hazards under both weightings. The Delta's water area
did not leave any tract short of LOCA2 data. The masked-cell rules (substitute
cell and the NA floor) were therefore not exercised here; the synthetic tests
cover them.

## 4. Category shares (V9, report only)

End-century (2070-2099), SSP3-7.0, median category. The "buildings" row is the
897 run-018 buildings inside Sacramento's tracts.

| Hazard | Unit | Low | Medium | High | n |
|---|---|---|---|---|---|
| Extreme heat | cells | 0 | 2.7% | 97.3% | 333 |
| | tracts (population) | 0 | 0 | 100% | 363 |
| | tracts (area) | 0 | 0 | 100% | 363 |
| | buildings | 0 | 4.0% | 96.0% | 897 |
| Extreme cold | cells | 100% | 0 | 0 | 333 |
| | tracts (population) | 100% | 0 | 0 | 363 |
| | tracts (area) | 100% | 0 | 0 | 363 |
| | buildings | 100% | 0 | 0 | 897 |
| High wind | cells | 84.7% | 15.3% | 0 | 333 |
| | tracts (population) | 99.4% | 0.6% | 0 | 363 |
| | tracts (area) | 99.4% | 0.6% | 0 | 363 |
| | buildings | 95.9% | 4.1% | 0 | 897 |
| Drought | cells | 11.4% | 88.6% | 0 | 333 |
| | tracts (population) | 16.0% | 84.0% | 0 | 363 |
| | tracts (area) | 16.0% | 84.0% | 0 | 363 |
| | buildings | 23.5% | 76.5% | 0 | 897 |
| Wildfire (compound only for cells and tracts) | cells | 2.4% | 15.6% | 82.0% | 333 |
| | tracts (population) | 0 | 7.4% | 92.6% | 363 |
| | tracts (area) | 0 | 5.5% | 94.5% | 363 |

No tract or cell is NA. Building wildfire categories are not shown: they are
the worst of the fire hazard zone, the 0-500 m measure and the compound
indicator, so they are not comparable with the tract's compound-only category.

**Weighting divergence.** These are tracts where the population and area
weightings give different median categories at any horizon:

| Hazard | Tracts |
|---|---|
| Extreme heat | 9 |
| Extreme cold | 18 |
| High wind | 0 |
| Drought | 4 |
| Wildfire | 34 |

At end-century, heat and cold are the same under both weightings (all high,
all low), so their divergences fall at the earlier horizons. Wildfire has 27
medium tracts by population and 20 by area.

**Bands.** The heat bands (15 and 30 days, `extreme_heat_thresholds.md`) were
fitted to buildings. In Sacramento they put every tract at high by
end-century, and cold puts every tract at low. Those are the plan's risk R8
(bands misfit for tracts and cells). As the plan specifies, the misfit is
disclosed here and the bands are not refitted.

### Buildings against their own tract (context, not a gate)

Rows are the building's category; columns are its tract's (population
weighting, end-century). There are 897 buildings in 363 tracts.

| Hazard | Building | Tract low | Tract medium | Tract high |
|---|---|---|---|---|
| Drought | low | 175 | 36 | 0 |
| | medium | 25 | 661 | 0 |
| Extreme cold | low | 897 | 0 | 0 |
| Extreme heat | medium | 0 | 0 | 36 |
| | high | 0 | 0 | 861 |
| High wind | low | 860 | 0 | 0 |
| | medium | 1 | 36 | 0 |

A tract is a weighted mean over its cells. A building on a cell that differs
from its neighbours can therefore sit in a tract of another category. That
accounts for the 36 medium-heat buildings in high-heat tracts and the 61
buildings whose drought category differs from their tract's. V4 confirms
these buildings match their own cells.

### Tract median against the cells' range (report only)

89.9% of the 26,136 tract indicator rows have their median inside the range
of their cells' medians. That is not guaranteed: the tract value is the median
over GCMs of a weighted mean, which need not lie between the cells' own
medians (`areas/validate.py`, V10). The 2,640 rows outside the range break
down as extreme heat 954, drought 842, wildfire 469, extreme cold 213 and high
wind 162.

## 5. Size and timing

| | Sacramento | Statewide (43,490 land cells), extrapolated linearly |
|---|---|---|
| Gather, 143 runs, 8 workers | 4 min 37 s | about 24 min (fit from Sacramento and San Bernardino) |
| Store, 5 variables | 3.19 GB (9.6 MB per cell) | about 417 GB |
| Engine seconds per cell | 1.49 (drought 1.38, wildfire 0.044, heat 0.041, cold 0.024, wind 0.004) | about 1.1 h at 16 workers |
| Engine peak memory | 3.06 GB | not measured |

The gather time matches the 2026-11-03 benchmark (4 min 36 s). The statewide
gather estimate comes from that benchmark's two-county fit: about 267 s fixed
plus 0.027 s per cell.

The statewide store, at about 417 GB, is above the proposal's estimate of
250-370 GB. Size the statewide gather's volume for about 0.5 TB.

## 6. What this run did not cover

- **V2 was synthetic in this run.** The gather tests check the store against
  the building path's fetch on synthetic catalogs. The real comparison, S3
  gather against the per-cell cache, was made at PR 3 (dev#392): 3 runs × 27
  cells, 81 of 81 identical. It was not repeated on the Sacramento store.
- **V3 used cached cells, not all 333 slice cells.** The plan asked for the
  engine against the building path on every Sacramento cell. The tests compare
  the cells in the warm building cache, up to the limits in section 2, which
  are spread across the state.
- **V4 used run-018 building results, not a fresh run at `478e5a3`.** The plan
  asked for a fresh run so that code differences could not hide a mismatch.
  All 954 buildings matched anyway, so run-018 and the current engine agree
  for these hazards.
- **V5 (SPEI fitted once) was not run.** It was measured on 3 cells earlier
  and is not part of `validate_tract_slice.py`.
- **Coastal behaviour is untested here.** Sacramento is inland, and no cell in
  the slice is masked (section 3).
- **Pattern B/C tract shares are not checked here** (fire hazard zone,
  tsunami, flood, sea level rise, earthquake). They come from static layers
  and are computed separately (PR 7).

## 7. Correction made to the tool

The first report put all 26,285 run-018 buildings into the building row of the
category shares, and into the "substituted or off grid" list, not just
Sacramento's. `areas/validate.py` now restricts the building rows to the
slice: V9 uses the buildings inside the slice's tracts. V4 lists only
buildings in the slice's tracts or on its cells. The shares in section 4 are
the corrected ones. The gates were unaffected: V4 had already compared only
buildings on slice cells.
