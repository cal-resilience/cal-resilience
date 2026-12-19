# Portfolio sources

cal-resilience operates on California building portfolios. The
framework is portfolio-agnostic: any schema-matching input source
works, and two input paths ship built-in — the DGS State Property
Inventory (**SPI**, the default) and an arbitrary **user-supplied
locations file** (CSV / GeoJSON / Excel / Parquet). This memo
documents what each source is, when to use it, how the SPI-as-default
decision is now a config value, and how the agency-aggregation layer
bridges parent-organization names to the per-institution rows the
underlying data publishes.

Both resolve through a single seam,
`cal_resilience.portfolio.resolve.resolve_portfolio`, shared by the
`assess` / `analyze` CLI commands and the prefetch script, so the
accepted sources and the default behavior are defined in exactly one
place.

## DGS State Property Inventory (SPI) — primary

The California Department of General Services publishes the Statewide
Property Inventory through a public ArcGIS Web AppBuilder app. The
underlying ESRI FeatureServer is public, read-only, and exposes three
layers; cal-resilience consumes the **Structure** layer, which carries
state-owned structures.

| | |
|---|---|
| Records | ~26,000 state-owned structures |
| Agencies | 107 |
| Unique LOCA2-Hybrid cells | ~1,528 statewide |
| Coordinates | DGS-curated, assumed confidence 1.0; checked against a California box (see Coordinate checks) |
| API | Public ArcGIS REST (anonymous read, paginated, no rate limits at agency scale) |
| Refresh | Daily-to-weekly DGS edits; 7-day default cache TTL |

SPI is the framework's primary portfolio source as of v0.1.1 per
proposal 0005 v2 because it gives every California state agency a
ready-made portfolio without needing a custom loader. The empirical
SPI investigation
(an internal empirical investigation)
showed that 105 of 107 SPI agencies fit a Studio Lab session limit,
making per-agency analyses the natural unit of work and SPI the
natural backing store.

### Why state agency, not statewide

SPI's 26,152 structures is a side-effect of joining DGS's Structure
inventory to the Agency assignment table. Consumers don't commission
"SPI portfolio analysis" — they commission **agency portfolio
analysis** (CDCR climate risk, DSH sustainability roadmap, UC
campus-wide exposure, etc.). Each agency has its own LEED v5 climate-
resilience reporting cadence, sustainability roadmap, and decision-
makers; cal-resilience operates at agency scale by default.

The full statewide rebuild is a v0.2 EC2-scale operation:
- ~26,152 facilities at ~1 second per facility = ~7 hours upper bound
- Real performance is much better thanks to cell deduplication;
  empirical investigation projects ~38 hours
- Either way it exceeds the Studio Lab 8-hour daily limit;
  EC2 in us-west-2 (m6i.4xlarge) is the appropriate path

### Three structural patterns

The 107 SPI agencies split into three patterns based on
facility-to-cell fan-out ratio. The pattern determines cell-
deduplication speedup:

**Pattern 1 — Campus-clustered (100-250× speedup).** Single-cell or
few-cell institutions with many facilities packed onto a campus. CPSU
Pomona (254 facilities, 1 cell), CDCR San Quentin (178/1), CSU
Fresno (119/1), DSH Patton (173/1).

**Pattern 2 — Geographically spread (1-2× speedup).** Statewide
network agencies with facilities distributed across many cells.
Judicial Council (118 facilities, 92 cells), CHP (183/101), Caltrans
(3,617/482).

**Pattern 3 — Mixed.** Large parent agencies with both clustered and
dispersed components. Parks & Recreation (6,149/221), UC system
(4,389/71), CAL FIRE (1,973/339).

Pattern 1 agencies are the framework's best-case workload; Pattern 2
agencies pay the full per-facility cost. Studio Lab tractability per
agency is reported by `cal-resilience list-agencies --tractability`.

### Coordinate checks (dev#353)

"Confidence 1.0" means DGS supplied the coordinate. It is an assumption
about DGS's curation, not a measured match quality (dev#188), and DGS does
publish wrong coordinates. The recurring error is a **dropped longitude
sign**: a California longitude published as positive, which puts the
structure in Asia. Statewide run 008 found one (`SPI-637-59678`,
Siskiyou). The 2026-09-24 DGS edit corrected it and introduced three more
(Placer, Sonoma, Humboldt). With the sign restored, each of the four
falls inside the county named on its SPI record.

Two checks now stand between a published coordinate and the hazards:

1. **SPI loader: correct the known pattern, and say so.** A coordinate
   outside California that lands inside it once the longitude is negated
   is corrected. Its `geocoding_source` becomes
   `dgs_spi_lon_sign_corrected` rather than `dgs_spi`, and the loader logs
   the corrected `bldg_id`s. No other error is guessed at. A hand-verified
   entry in `data/raw/manual_coordinates.yaml` still takes precedence.
2. **Pipeline: skip anything outside California, for every portfolio
   source.** A facility outside the box is not scored. It is listed under
   skipped facilities as `coordinate outside California`, separate from
   `missing coordinates`. This covers user files and geocoder output too;
   run 007b's geocoder placed a facility in Nebraska.

The geocoder applies the same box earlier (#95). Nominatim and Mapbox
search only inside it, and the cascade falls through to the next provider
when one returns a point outside it. `geocode_portfolio` never caches or
uses such a point (an old cached one is ignored and geocoded again), so
the facility is reported as a geocoding failure, ready for a manual
coordinate, instead of reaching the pipeline and being skipped there.

The test is a padded bounding box (32.4–42.1 N, 124.6–114.0 W): a
gross-error check for errors of hundreds of kilometres or more, not a
state-boundary test. Its edges take in slivers of Nevada, Oregon,
Arizona and Baja California. A wrong coordinate that still lands in
California (a misplaced but plausible point) passes, as before.
Catching that would take address-level verification, which is not done
in this release.

## User-defined locations file — bring your own portfolio

Users who are not analyzing a state agency can point cal-resilience at
their own list of sites without pre-building a geocoded Parquet in the
internal `Facility` schema. A file path passed to `--portfolio` is
dispatched by extension to the locations loader
(`cal_resilience.portfolio.locations_loader`):

| Extension | Format |
|---|---|
| `.csv` | header row + one site per row |
| `.xlsx` / `.xls` | first worksheet, header row + one site per row |
| `.geojson` / `.json` | GeoJSON `FeatureCollection` of Points |

**Columns / properties** are matched case-insensitively with tolerant
aliases:

| Field | Accepted names | Required |
|---|---|---|
| latitude | `lat`, `latitude`, `y` | see geography |
| longitude | `lon`, `lng`, `long`, `longitude`, `x` | see geography |
| id | `id`, `bldg_id`, `site_id`, `facility_id` | no |
| name | `name`, `bldg_name`, `facility_name`, `site_name` | no |
| address | `address`, `street`, `addr` | see geography |
| city / county | `city`, `county` | no |
| property type | `property_type`, `type`, `use` | no |
| year built | `construction_year`, `year_built`, `yr_built`, `year` | no |

For GeoJSON, coordinates come from each feature's Point geometry
(`[lon, lat]`); everything else comes from its `properties`. Only
Points are supported in v0.1.x — a Polygon logs a warning and falls
back to any coordinates in its properties (full polygon-aware
assessment is proposal 0003 Capability B, v0.4).

**Geography (coords-or-geocode).** Each row needs *either* coordinates
*or* an address:

- coordinates present → used verbatim, `geocoding_source="user_file"`,
  `geocoding_precision="exact"`, `geocoding_confidence=1.0`
  (`geocoding_confidence_basis="assumed"` — see below);
- no coordinates but an address, and geocoding enabled → geocoded
  through the same Nominatim / Mapbox / cascade path the built-in
  loaders use;
- neither → the row is skipped with an INFO count.

`--no-geocode` disables the address fallback (coords-only, fully
offline); rows without coordinates are then excluded from assessment.

**Which geocoding field to filter on.** Three columns describe a
coordinate, and only one of them is comparable across providers:

| column | meaning |
|---|---|
| `geocoding_precision` | `exact` / `interpolated` / `approximate` / `unknown` — how precisely the coordinate locates the facility. **This is the field to threshold on.** |
| `geocoding_confidence` | the provider's raw score, on *its own* scale. Not comparable across providers and not a quality metric. |
| `geocoding_confidence_basis` | which metric `geocoding_confidence` holds: `mapbox_relevance`, `nominatim_importance`, or `assumed`. |

The distinction is not pedantic. Mapbox `relevance` scores how well a
result matched the query — a match-quality measure. Nominatim
`importance` scores how *notable* the place is, derived from Wikipedia
pagerank. An ordinary office building scores near zero on Nominatim
while being geocoded perfectly, and a landmark can outscore an exact
suburban address. On one 420-facility cascade run the Nominatim median
was 0.00001 against a Mapbox median of 1.00, with every coordinate
correct and inside California. Filtering that file on
`geocoding_confidence > 0.5` would have dropped half the portfolio and
kept every Mapbox row, while looking like a data-quality finding.

`geocoding_precision` is derived per provider — from Nominatim's
`addresstype` / `place_rank` and Mapbox's `place_type` gated by
`relevance` — so the same building resolves to `exact` either way. The
raw score is retained alongside it for provenance.

For screening, `exact` versus the rest is the distinction that matters.
At LOCA2's ~3 km resolution even `interpolated` is immaterial;
`approximate` is not, and a geocoding run logs a warning naming how many
rows landed there.
An unrecognized `property_type` value is dropped to `None` rather than
mislabeled, so a typo never silently miscategorizes a site.

## Framework-prefixed bldg_ids

Facilities from a built-in source carry a framework prefix on their
`bldg_id` in v0.1.1+:

- **SPI facilities**: `SPI-{Real_Property_Number}-{Structure_Number}`
  (e.g. `SPI-31-2280`)
- **User-file facilities**: `USER-{id}` when the file supplies an id
  column, otherwise `USER-{row-number}` (1-based). Positional ids are
  stable only if the file's row order is stable — supply an `id`
  column for durable identifiers.

The prefix self-identifies the source, so ids from different sources
cannot collide by construction.

## The agency-aggregation layer

California state agencies are listed in SPI at the **institution**
level, not the parent-agency level. The DGS data publishes:

- **CDCR appears as 25+ rows**, one per institution (CSP San Quentin,
  Folsom, Avenal, Corcoran, Pelican Bay, etc.)
- **DSH appears as 5 rows**, one per hospital (Napa, Patton,
  Metropolitan, Atascadero, Coalinga)
- **CSU appears as ~23 rows**, one per campus
- **UC appears as ~10 rows**, one per campus
- **Caltrans** is one row but spans 482 cells statewide; users may
  want district-level scoping (D1-D12) in v0.2.x

Users naturally think in parent-agency terms — "CDCR", "DSH", "the
UC system" — but SPI exposes per-institution. cal-resilience's
`--agency` flag bridges this gap through
`config/agency_groups.yaml`, a banner-to-institution mapping.

### Resolution strategies

Each banner declares one of two strategies:

**`literal`** — the banner's `institutions` list is authoritative.
The resolver returns those strings verbatim. Used for banners whose
member set is stable: UC (one row), Caltrans (one row), and CSU (23
campuses with stable names).

**`prefix`** — the resolver returns every SPI Agency string from a
live snapshot that `startswith(match)`. The `institutions` list is
kept as a documented fallback for offline / cache-cold scenarios.
Used for banners whose member institutions evolve (CDCR adds and
renames prisons; DSH renames hospitals). The cal-resilience SPI
adapter caches the live agency list for 7 days, so prefix discovery
is cheap.

### Why exact-match for banners, substring for literals

`cal-resilience assess --agency CDCR` resolves to 25+ SPI strings
via the prefix strategy and matches the Agency field **exactly**
(via `.isin()`, case-insensitive). This is deliberate: a substring
match for "CDCR" would accidentally pull in any Agency string
containing the substring "CDCR" anywhere — confusing for
banner-mode usage.

When the input doesn't match a known banner (e.g.
`--agency "PARKS"`), the resolver falls through to the v0.1
substring-filter behavior, matching every Agency containing "PARKS"
case-insensitively. This preserves the convenience of the original
substring filter for one-off queries against a single institution
whose exact name a user doesn't remember.

## CLI surface

```mermaid
flowchart TD
    START["cal-resilience assess"] --> Q{"--portfolio"}
    Q -->|"spi + --agency"| SPI["DGS State Property Inventory<br/>pre-geocoded, confidence 1.0"]
    Q -->|"a filesystem path"| FILE["user locations file<br/>csv / xlsx / parquet / geojson"]
    Q -->|"omitted"| DEF["config default"]

    SPI --> AG["agency resolution<br/>banner: exact match<br/>literal: substring"]
    AG --> P

    FILE --> C{"row has<br/>coordinates?"}
    C -->|yes| USED["used verbatim<br/>precision = exact, basis = assumed"]
    C -->|"no, but an address<br/>and geocoding enabled"| GEO["Nominatim / Mapbox / cascade"]
    C -->|neither| SKIP["skipped, counted"]
    GEO --> USED
    USED --> P["Portfolio"]
    DEF --> P

    P --> ASSESS["assessment"]

    style SKIP fill:#5f1f1f,color:#fff
    style P fill:#1f4e5f,color:#fff
```

`--no-geocode` removes the address fallback entirely: coords-only and fully
offline, with address-only rows excluded rather than resolved.

**No agency has a special path.** Every agency's portfolio is reached the same
way: as an ordinary SPI agency (`--agency "<AGENCY NAME>"`) or as a generic user
file (`--portfolio <path>`).

```bash
# Most common case: agency-level analysis (defaults --portfolio to spi)
cal-resilience assess --agency CDCR --output ./cdcr_assessment.xlsx
cal-resilience assess --agency "STATE HOSPITALS - NAPA" --output ./napa.xlsx

# A literal SPI Agency string works the same way (substring match):
cal-resilience assess --agency "PARKS & RECREATION, DEPT OF" --output ./parks.xlsx

# Explicit portfolio form
cal-resilience assess --portfolio spi --agency CSU --output ./csu.xlsx

# Filesystem-path workflow (any geocoded portfolio Parquet)
cal-resilience assess --portfolio /path/to/portfolio.parquet --output ./out.xlsx

# User-defined locations file (CSV / GeoJSON / Excel)
cal-resilience assess --portfolio ./my_sites.csv --output ./out.xlsx
cal-resilience assess --portfolio ./sites.geojson --no-geocode --output ./out.xlsx

# Full statewide rebuild (EC2-scale; explicit opt-in)
# Pattern: --portfolio spi without --agency triggers an error to
# protect the user from accidentally running 26K facilities.
# The full-state run is a v0.2 EC2 workflow that bypasses this guard.

# Inspect available agencies
cal-resilience list-agencies                 # all 107 SPI Agency strings
cal-resilience list-agencies --groups        # banner inventory + members
cal-resilience list-agencies --tractability  # per-agency Studio Lab estimate
```

### Default source and scope (config)

The SPI-as-default decision is a real config value in
`config/portfolio.yaml`, read by every entry point through
`resolve_portfolio` / `resolve_default_scope`:

```yaml
default_portfolio: spi     # source used when --agency is given but --portfolio is not
default_agency: null       # scope used when NEITHER flag is given
```

- `--portfolio` given → used verbatim.
- only `--agency` given → source = `default_portfolio` (SPI).
- neither given → if `default_agency` is set (e.g. `"DSH"`), bare
  `cal-resilience assess` runs it; if it is `null` (the shipped
  default), the "no scope" guard prints the agency menu and exits with
  code 1 rather than silently launching a 26K-facility run.

This keeps the v0.2 cloud-architecture philosophy operational — the
scaling decision is always explicit — while letting a deployment that
*wants* a standing default set one without editing code.

## Studio Lab tractability per agency

The empirical projection (per `docs/cloud_architecture.md` and the
SPI investigation):

| Agency | Facilities | Cells | Studio Lab estimate | Verdict |
|---|---|---|---|---|
| DSH (aggregated 5 hospitals) | ~700 | ~7 | ~10 minutes | ✅ |
| CDCR (aggregated 25+ institutions) | ~1,650 | ~25 | ~40 minutes | ✅ |
| Judicial Council | 118 | 92 | ~2.3 hours | ✅ |
| UC system | 4,389 | 71 | ~1.8 hours | ✅ |
| CSU system | ~1,500 | ~77 | ~1.9 hours | ✅ |
| Parks & Rec | 6,149 | 221 | ~5.5 hours | ⚠️ split sessions |
| CAL FIRE | 1,973 | 339 | ~8.5 hours | ❌ EC2 |
| Caltrans | 3,617 | 482 | ~12 hours | ❌ EC2 |
| Full SPI rebuild | 26,152 | 1,528 | ~38 hours | ❌ EC2 |

105 of 107 agencies fit Studio Lab's 4-hour continuous CPU session.
106 of 107 fit the 8-hour daily limit. Only Caltrans (and the full
statewide rebuild) genuinely requires EC2.

`cal-resilience list-agencies --tractability` produces an upper-bound
estimate from the cached SPI snapshot using a simple
`facilities × 1s / 3600` formula. Real performance is materially
better for clustered agencies thanks to cell deduplication;
the table above is the more accurate reference for any agency listed
in it.

## Cross-references

- [`docs/proposals/0005-spi-repositioning.md`](../proposals/0005-spi-repositioning.md)
  — the proposal driving this work
- [`docs/cloud_architecture.md`](../cloud_architecture.md) — Studio
  Lab + EC2 dual-path architecture this portfolio framing serves
- [`docs/methods/cal_adapt_data_acquisition.md`](cal_adapt_data_acquisition.md)
  — single-nearest-cell sampling at LOCA2-Hybrid native resolution
  (identical treatment for every portfolio source)
- [`config/agency_groups.yaml`](../../config/agency_groups.yaml) —
  banner inventory
- [`config/portfolio.yaml`](../../config/portfolio.yaml) — default
  source / scope knob
- [`cal_resilience/portfolio/resolve.py`](../../cal_resilience/portfolio/resolve.py)
  — shared spec → Portfolio resolver + config-default logic
- [`cal_resilience/portfolio/spi_loader.py`](../../cal_resilience/portfolio/spi_loader.py)
  — SPI loader implementation
- [`cal_resilience/portfolio/locations_loader.py`](../../cal_resilience/portfolio/locations_loader.py)
  — user CSV / GeoJSON / Excel loader
- [`cal_resilience/portfolio/agency_groups.py`](../../cal_resilience/portfolio/agency_groups.py)
  — banner resolver
