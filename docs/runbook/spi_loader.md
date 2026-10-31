# DGS State Property Inventory loader runbook

How to load the California Department of General Services'
Statewide Property Inventory (SPI) as a `cal-resilience` portfolio,
how the local cache works, and when / why to refresh it.

## What you get

`cal_resilience.portfolio.spi_loader.load_dgs_spi_portfolio()`
returns a `Portfolio` of `Facility` records mapped from SPI's
public FeatureServer. As of 2026-04-28 the live snapshot has:

* **26,152** state-owned structures across **107 agencies** and
  all **58 California counties**
* Total state-owned floor area ~296M sqft (~10.6 sq mi)
* `Yr_Built` populated 67% of structures (range 52-2026, median 1980)
* `Qty_of_Unit` (always SQUARE FEET) populated 100%
* Lat/lon and address populated 100%
* `JUDICIAL COUNCIL OF CALIFORNIA` agency: 118 structures (reachable
  through SPI like any other agency; see
  `notebooks/17_dgs_spi_reconnaissance.ipynb` for the SPI agency
  cross-reference)

## Quickstart

```python
from cal_resilience.portfolio.spi_loader import load_dgs_spi_portfolio

# Full SPI — every state-owned structure
pf = load_dgs_spi_portfolio()
print(f"{len(pf)} structures across {pf.summary()['counties']} counties")

# Filtered: one agency
parks = load_dgs_spi_portfolio(agency="PARKS")
print(f"Parks & Rec: {len(parks)} structures")

# Filtered: one county (case-insensitive substring match)
sac = load_dgs_spi_portfolio(county="sacramento")

# Combined filter
judicial_la = load_dgs_spi_portfolio(
    agency="JUDICIAL COUNCIL", county="LOS ANGELES",
)
```

The returned `Portfolio` is fully compatible with the rest of
`cal-resilience` — pass it to `Pipeline.assess_portfolio()`,
`to_leed_workbook()`, or any of the existing analytics rollups
exactly like any other loaded portfolio.

## Cache layout and TTL

The first call paginates through SPI's FeatureServer and writes a
GeoParquet snapshot under:

```
data/interim/dgs_spi/
├── structures.geoparquet      # FeatureServer/1, primary input
├── real_properties.geoparquet # FeatureServer/2, optional
└── leases.geoparquet          # FeatureServer/0, optional
```

This directory is gitignored. Default cache TTL is **7 days**;
subsequent calls within 7 days read directly from the GeoParquet.
After the TTL expires the next call re-fetches from the live
service and rewrites the cache.

To force a refresh:

```python
pf = load_dgs_spi_portfolio(refresh=True)
```

To use a different cache layout or TTL, build a custom `SpiSource`:

```python
from pathlib import Path
from cal_resilience.data_sources.dgs_spi import SpiSource, SpiCacheLocation

src = SpiSource(
    cache=SpiCacheLocation(
        structure=Path("/data/portable_cache/spi.geoparquet"),
    ),
    cache_ttl_seconds=24 * 60 * 60,   # 1 day
)
pf = load_dgs_spi_portfolio(source=src)
```

## Offline / disconnected use

The pipeline writes the cache after the first live fetch; once it
exists, subsequent loads do not need network access until the TTL
expires. To force fully-offline operation (no live attempts):

```python
src = SpiSource(allow_live_query=False)
pf = load_dgs_spi_portfolio(source=src)
```

If the cache is missing under that mode, the loader raises
`RuntimeError("SPI ... unavailable")` rather than silently
returning an empty portfolio.

## When to refresh

DGS edits the live layers daily-to-weekly based on agency
verification activity. Refresh the cache when:

* You're producing a release artifact and want to cite the freshest
  SPI snapshot.
* The current SPI cache is older than 7 days (the default TTL
  triggers a refresh automatically).
* DGS announces a major SPI methodology change or schema update.
* A specific facility you care about is missing from your cached
  data — DGS may have added it since the last refresh.

## Schema mapping notes

The 22-field SPI Structure layer maps to `Facility` as:

| `Facility` field | SPI source | Notes |
|---|---|---|
| `bldg_id` | `f"SPI-{Real_Property_Number}-{Structure_Number}"` | Unambiguous; won't collide with a property-list workbook's `01-A1` style |
| `bldg_name` | `Structure_Name` (fallback to `Real_Property_Name`) | |
| `service_location` | `Real_Property_Name` | The parent parcel name |
| `address`, `city`, `county`, `zip_code` | direct | County normalized to title case |
| `organization` / `title_holder` / `managing_party` | `Agency` | |
| `ownership` | always `"Owned"` | Structure layer is state-owned by definition |
| `property_type` | mapped from `Structure_Type` via `STRUCTURE_TYPE_TO_PROPERTY_TYPE` | Unmapped types fold to `"Other"` |
| `construction_year` | `Yr_Built` | ~67% populated |
| `building_gross_sf` | `Qty_of_Unit` | Defensive: only populated when `Unit_Type == "SQUARE FEET"` |
| `latitude`, `longitude` | direct | `geocoding_source = "dgs_spi"` |

SPI's `Structure_Type` taxonomy is much wider than `Facility`'s
9-value `property_type` enum (`Courthouse / Office / Jail /
Parking Lot / Parking Structure / Modular / Warehouse/Storage /
Land / Other`). Most SPI structures (laboratories, classrooms,
dormitories, residences, barns, sheds...) fold to `"Other"`. This
is intentional — the loader doesn't extend the existing enum, and
keeps the original `Structure_Type` available on the GeoDataFrame
for callers who want it. A v0.2 follow-up (Option B from the
reconnaissance) would surface `Structure_Type` as a Tier 2 sidecar
field.

## Related

* Reconnaissance notebook:
  `notebooks/17_dgs_spi_reconnaissance.ipynb` — endpoint discovery,
  schema inspection, SPI agency cross-reference.
* Adapter: `cal_resilience.data_sources.dgs_spi.SpiSource`.
* Loader: `cal_resilience.portfolio.spi_loader.load_dgs_spi_portfolio`.
* Source registry entry: `config/sources.yaml` -> `dgs_spi`.
