# Proposal 0005 — SPI repositioning (v2)

| | |
|---|---|
| Status | **Implemented 2026-06-09** (commits P0005-1 through P0005-6) |
| Date | 2026-05-08 (drafted) / 2026-06-09 (implemented) |
| Affects | v0.1.1 portfolio infrastructure; methodology framing for v0.2+ |
| Prerequisites | v0.1.0 release; SPI ArcGIS REST endpoint stable |
| Author | cal-resilience contributors |
| Cross-references | proposal 0003 v2 (Future Weather Library v0.1.x; Capability A polygon-aware site screening v0.4); proposal 0004 (Phase C publication); proposal 0006 (SPI extensions, draft); proposal 0007 (water supply v0.3); [`docs/methods/portfolio_sources.md`](../methods/portfolio_sources.md) (operative methods doc) |

## Summary

Cal-resilience establishes the California Department of General Services State Property Inventory (SPI) as its primary, default California portfolio source. The choice is methodologically substantive but framed differently than v1 of this proposal anticipated:

1. **SPI is a data source, not an analytical unit.** SPI's 26,152 facilities is a side-effect of joining DGS's structure inventory to its agency assignment table. Consumers don't commission "SPI portfolio analysis" — they commission agency portfolio analysis.
2. **The natural analytical unit is the state agency.** Each of California's 107 state agencies has its own sustainability roadmap, LEED v5 climate-resilience reporting cadence, and decision-makers. Cal-resilience operates at agency scale by default.
3. **`--agency` is the primary scoping mechanism**, not a subset convenience. v0.2's dual-path cloud architecture (Studio Lab primary, EC2 occasional, per `docs/cloud_architecture.md`) is sized around per-agency analyses, not statewide analyses.
4. **Three structural patterns** emerge from SPI: campus-clustered (massive cell-deduplication wins), geographically spread (modest dedup), and mixed. Cal-resilience's tractability across the 107 agencies depends on which pattern each agency exhibits.
5. **Arbitrary portfolios remain supported** via user-supplied files. Any portfolio can be passed with `--portfolio <path>` pointing to a `.csv`/`.geojson`/`.xlsx`/`.parquet` list; judicial-branch facilities, like those of any state agency, are reachable through SPI's `--agency "JUDICIAL COUNCIL OF CALIFORNIA"` scoping rather than through a separate loader.

The v0.1.1 implementation introduces SPI as the default portfolio with `--agency` as the primary scoping CLI flag, plus a `config/agency_groups.yaml` aggregation layer that resolves user-friendly agency names (CDCR, DSH, CSU, UC, Caltrans) to the per-institution rows SPI actually contains.

## Why SPI is the right v0.1.x portfolio source

The State Property Inventory is the canonical California state-owned and -leased property dataset, curated by DGS. Three properties make it methodologically appropriate as cal-resilience's primary:

1. **Coverage.** 26,152 structures across all California state agencies. SPI covers university campuses, prisons, hospitals, parks, highway facilities, fish and wildlife stations, etc. — the full breadth of state-owned property, not a single branch.
2. **Curation quality.** DGS maintains coordinate accuracy with `geocoding_confidence=1.0` for all 26,152 features in the Structure layer. Empirical query during the investigation confirmed 100% of features returned valid lat/lon within California bounds.
3. **Public accessibility.** SPI exposes layers via public ArcGIS REST endpoints with anonymous read access. No authentication, no rate limits at agency-scale query rates, paginates cleanly via offset-based requests.

## What the empirical investigation settled

The empirical investigation (2026-05-08) materially clarifies how cal-resilience should operate against SPI:

### Agency count and distribution

| | |
|---|---|
| Total features (Structure layer) | 26,152 |
| Total agencies | **107** |
| Total unique LOCA2-Hybrid cells | **1,528** |
| Largest agency | Parks & Recreation, 6,149 facilities |
| Median agency size | 51-200 facilities (modal bucket: 59 of 107 agencies) |
| Agencies with > 1,000 facilities | 5 (Parks, UC, Caltrans, Forestry, DAA) |
| Agencies with 200-1,000 facilities | 4 |
| Agencies with 50-200 facilities | 59 |
| Agencies with < 50 facilities | 39 |

### Three structural patterns

The 107 agencies split into three patterns based on facility-to-cell fan-out ratio:

**Pattern 1: Campus-clustered (high fan-out).** Single-cell or few-cell institutions with many facilities packed onto a campus. Cell deduplication delivers 100×–250× speedup.

| Agency | Facilities | Cells | Fan-out |
|---|---|---|---|
| CPSU Pomona | 254 | 1 | 254× |
| CDCR San Quentin | 178 | 1 | 178× |
| CDCR Correctional Training Facility | 176 | 1 | 176× |
| CSU Fresno | 119 | 1 | 119× |
| DSH Patton | 173 | 1 | 173× |

**Pattern 2: Geographically spread (low fan-out).** Statewide network agencies with facilities distributed across many cells. Cell deduplication delivers modest speedup.

| Agency | Facilities | Cells | Fan-out |
|---|---|---|---|
| Judicial Council | 118 | 92 | 1.3× |
| CHP | 183 | 101 | 1.8× |
| Caltrans | 3,617 | 482 | 7.5× |

**Pattern 3: Mixed.** Large parent agencies with both clustered and dispersed components.

| Agency | Facilities | Cells | Fan-out |
|---|---|---|---|
| Parks & Rec | 6,149 | 221 | 27.8× |
| UC system | 4,389 | 71 | 61.8× |
| DAA (district fairs) | 1,299 | 49 | 26.5× |
| Forestry/CAL FIRE | 1,973 | 339 | 5.8× |

### Studio Lab tractability per agency

Of 107 SPI agencies, **105 fit Studio Lab's 4-hour continuous CPU session**, **106 fit the 8-hour daily limit**, and **only Caltrans (482 cells, ~12 hours projected) genuinely requires EC2**. This is a substantively better picture than initial cloud-architecture framing anticipated.

The full per-agency tractability table is in the cloud architecture addendum (`docs/cloud_architecture.md`); proposal 0005's implementation must surface the verdict per agency in CLI output.

## SPI's Agency field structure

SPI's Agency field is at the institution level, not the parent-agency level. Examples:

- **CDCR appears as 25+ rows**, one per institution (CSP San Quentin, Folsom, Avenal, Corcoran, Pelican Bay, etc.)
- **DSH appears as 5 rows**, one per hospital (Napa, Patton, Metropolitan, Atascadero, Coalinga)
- **CSU appears as ~23 rows**, one per campus (Pomona, Fresno, San Diego, Long Beach, etc.)
- **UC appears as ~10 rows**, one per campus (Berkeley, Davis, Irvine, Los Angeles, etc.)
- **Caltrans** is one row but spans 482 cells statewide; users may want district-level scoping (D1-D12)

Users naturally think in parent-agency terms ("CDCR", "DSH", "the UC system") but SPI exposes per-institution. Cal-resilience's `--agency` scoping must bridge this gap.

## Proposed v0.1.1 implementation

### CLI surface

```bash
# Scope by individual SPI agency string (per-institution)
cal-resilience assess --agency "CDCR - CSP, SAN QUENTIN" --output ./san_quentin/

# Scope by parent-agency aggregate (resolves to all matching SPI rows)
cal-resilience assess --agency "CDCR" --output ./cdcr/
# Equivalent to: --agency "CDCR - CSP, SAN QUENTIN,CDCR - FOLSOM STATE PRISON,..."

# Scope by county (geographic, cuts across agencies)
cal-resilience assess --county "Los Angeles" --output ./la_county/

# Scope by parent-agency + county (intersection)
cal-resilience assess --agency "CSU" --county "Los Angeles" --output ./csu_la/

# Full-state rebuild (typically EC2 only)
cal-resilience assess --portfolio spi --output ./full_state/

# Any portfolio from a user-supplied file (.csv/.geojson/.xlsx/.parquet)
cal-resilience assess --portfolio /path/to/my_sites.csv --output ./mine/

# Judicial-branch facilities, like any agency, via SPI
cal-resilience assess --agency "JUDICIAL COUNCIL OF CALIFORNIA" --output ./judicial/
```

### `config/agency_groups.yaml`

The aggregation layer that resolves parent-agency names to SPI institution rows. Initial scope:

```yaml
# Parent-agency aggregates resolved to SPI institution rows
# Format: parent_name: [list of SPI Agency field values]

CDCR:
  - "CDCR - CSP, SAN QUENTIN"
  - "CDCR - CORRECTIONAL TRAINING FACILITY"
  - "CDCR - AVENAL STATE PRISON"
  - "CDCR - CA INSTITUTION FOR MEN"
  - "CDCR - CA SUBSTANCE ABUSE TREATMENT FAC"
  - "CDCR - CA CORRECTIONAL INSTITUTION"
  - "CDCR - CA CORRECTIONAL CENTER"
  - "CDCR - FOLSOM STATE PRISON"
  - "CDCR - CSP, CORCORAN"
  - "CDCR - CA REHABILITATION CENTER"
  - "CDCR - NORTHERN YOUTH REGION"
  # ... 25+ total institutions
  # (full list discovered at runtime from SPI Agency field, not hardcoded)

DSH:
  - "STATE HOSPITALS - NAPA"
  - "STATE HOSPITALS - PATTON"
  - "STATE HOSPITALS - METROPOLITAN"
  - "STATE HOSPITALS - ATASCADERO"
  - "STATE HOSPITALS - COALINGA"

CSU:
  # 23 CSU campuses, e.g.:
  - "CPSU, POMONA"
  - "CSU, FRESNO"
  - "CSU, SAN DIEGO"
  - "CSU, LONG BEACH"
  # ...

UC:
  # 10 UC campuses (UC appears as one row in SPI as "UNIVERSITY OF CALIFORNIA"
  # but cal-resilience may want per-campus filtering via secondary location field)
  - "UNIVERSITY OF CALIFORNIA"

Caltrans:
  - "TRANSPORTATION, DEPT OF"

Parks:
  - "PARKS & RECREATION, DEPT OF"

Forestry:
  - "FORESTRY AND FIRE PROTECTION"
```

The aggregation is **optional**: users can always use the literal SPI Agency string. The aggregation is convenience for the common case (CDCR, DSH, CSU, UC).

For UC and Caltrans where parent-agency = single SPI row, district/campus filtering happens via secondary attributes (campus_name, district_id) added in v0.2+ per proposal 0006.

### Auto-discovery of CDCR, DSH institutions

Rather than hardcode the 25+ CDCR rows in `agency_groups.yaml`, the loader can auto-discover at runtime:

```python
def resolve_agency(name: str, portfolio_loader) -> list[str]:
    """Resolve a parent-agency name to a list of SPI Agency strings."""
    if name in AGENCY_GROUPS:
        return AGENCY_GROUPS[name]

    # Auto-discovery: any SPI agency starting with the parent name's prefix
    if name == "CDCR":
        return [a for a in portfolio_loader.list_agencies()
                if a.startswith("CDCR -") or a.startswith("CORRECTIONS")]
    if name == "DSH":
        return [a for a in portfolio_loader.list_agencies()
                if a.startswith("STATE HOSPITALS -")]

    # Fallback: treat as literal SPI string
    return [name]
```

This means new CDCR institutions added to SPI in the future are picked up automatically without `agency_groups.yaml` updates.

### Framework-prefixed bldg_ids

Every SPI facility's bldg_id is framework-prefixed:

- **SPI facilities**: `SPI-{Real_Property_Number}-{Structure_Number}`
- **User-supplied portfolios**: prefixed by a source label derived from the supplied file

Cross-portfolio confusion is impossible because every bldg_id self-identifies its source.

### Default portfolio

> **Update (v0.1.x follow-up):** the default was originally shipped as a
> hardcoded branch in `cal_resilience.cli`. It is now a real config value
> in `config/portfolio.yaml` (`default_portfolio`, `default_agency`), read
> by every entry point through `cal_resilience.portfolio.resolve`. The
> illustrative `cal_resilience.yaml` block below became the narrower
> `portfolio.yaml`; the SPI key template lives in the loader. See
> `docs/methods/portfolio_sources.md` for the operative description.

`config/cal_resilience.yaml`:

```yaml
default_portfolio: spi
spi:
  primary_key_template: "SPI-{Real_Property_Number}-{Structure_Number}"
  agency_groups_path: "config/agency_groups.yaml"
  arcgis_endpoint: "https://services8.arcgis.com/.../SPIPublicMapViewer/FeatureServer/1"
# Any other portfolio is passed at run time as a user-supplied file via
# `--portfolio <path>` (.csv/.geojson/.xlsx/.parquet); no config entry needed.
```

### Default scope

When `--agency` is not specified, cal-resilience does NOT default to "all of SPI" (which is too large for most workflows). Instead:

```bash
# No --agency provided: prompt the user with a helpful list
cal-resilience assess

# Output:
# No --agency specified. SPI contains 107 agencies; running all of them is
# typically a v0.2 EC2-scale operation.
#
# Try one of:
#   --agency "DSH"                            (5 hospitals, ~10 minutes)
#   --agency "CDCR"                           (25+ institutions, ~40 minutes)
#   --agency "JUDICIAL COUNCIL OF CALIFORNIA" (118 facilities, ~2.3 hours)
#   --agency "CSU"                            (~23 campuses, ~2 hours)
#   --agency "UC"       (~71 cells, ~2 hours)
#   --portfolio spi     (full statewide; typically EC2 only)
#
# To list all 107 agencies: cal-resilience list-agencies
# To see Studio Lab tractability per agency: cal-resilience list-agencies --tractability
```

The `--portfolio spi` flag explicitly opts into the statewide run, making the scaling decision explicit rather than accidental.

## Three priority validation agencies

The investigation identified three agencies as natural validation candidates for v0.1.1 SPI repositioning. Together they exercise the three structural patterns:

### 1. DSH (Department of State Hospitals) — sanity check

- 5 hospital institutions
- Aggregated: ~700 facilities, ~7 unique cells
- Studio Lab estimate: ~10 minutes
- Tests: minimal scale, parent-agency aggregation, `agency_groups.yaml` resolution
- Phase C crosswalk: documented in proposal 0004 (DSH sustainability roadmap referenced)

### 2. CDCR (California Department of Corrections and Rehabilitation) — clustered pattern

- 25+ separate institution rows in SPI
- Aggregated: ~1,650 facilities, ~25 unique cells
- Studio Lab estimate: ~40 minutes
- Tests: parent-agency auto-discovery (the "CDCR -" prefix pattern), massive cell-collapse (~80×), heterogeneous facility types (prisons, training facilities, youth centers)
- Phase C crosswalk: documented in proposal 0004

### 3. Judicial Council of California — spread pattern

- 118 facilities, 92 cells (1.3× fan-out)
- Studio Lab estimate: ~2.3 hours
- Tests: geographically-spread pattern (no clustering benefit), SPI-prefixed bldg_id generation for a low-fan-out agency
- Reachable through SPI's `--agency` scoping like any other agency; exercises the spread pattern at the top of the fan-out distribution

The v0.1.1 implementation prompt scopes execution against these three agencies before considering scaling to all 107.

## Bringing other portfolios

SPI is the default portfolio. Any other portfolio can be supplied as a user file via `--portfolio <path>` pointing to a `.csv`/`.geojson`/`.xlsx`/`.parquet` list with the required coordinate columns. Judicial-branch facilities, like those of any state agency, are reachable through SPI's `--agency "JUDICIAL COUNCIL OF CALIFORNIA"` scoping — no separate loader is required. This covers the workflows earlier drafts handled with a bespoke loader:

- **Reproducibility of earlier results.** Prototype 8 hazard analysis and run 007 results live in the repo as institutional record.
- **External methodology review.** Per proposal 0004 Track 3, the LA County pilot runs against the LA County subset (the judicial-branch facilities in that county are reachable via SPI's `--agency` scoping).
- **Comparison capabilities.** Future v0.2+ work (proposal 0006 capability 2) compares one portfolio against another (e.g. an agency subset vs a user-supplied list).

## Methodology cross-references

This proposal scopes the methodology decisions for SPI repositioning. Implementation lives in:

- **`spi_repositioning_prompt.md`** — executable v0.1.1 implementation steps (modulo the revisions noted in `spi_repositioning_prompt_revision_notes.md`)
- **`docs/methods/portfolio_sources.md`** — landed methods documentation (created during v0.1.1 implementation)
- **`docs/methods/cal_adapt_data_acquisition.md`** — spatial methodology (single-nearest-cell at LOCA2-Hybrid native grid resolution; same for SPI and any user-supplied portfolio)
- **`docs/cloud_architecture.md`** — dual-path cloud architecture that v0.2 implements; proposal 0005 v0.1.1 work runs locally and is sized around per-agency operations that fit Studio Lab in v0.2

## v0.2+ extensions

See proposal 0006 (SPI portfolio extensions, draft) for planned work building on v0.1.1's foundation:

- **Capability 1**: Agency name aliases (beyond the parent-agency aggregation in this proposal)
- **Capability 2**: Cross-portfolio comparison (one portfolio vs another — e.g. an agency subset vs a user-supplied list)
- **Capability 3**: SPI metadata to Tier 2 enrichment (gross square footage, year built, etc.)
- **Capability 4**: Statewide portfolio analytics (cross-agency vulnerability comparisons, requires EC2 path)
- **Capability 5**: Microsoft Building Footprints integration (polygon-aware site screening, informs Capability A v0.4 per proposal 0003 v2)

Each is independent and lands separately in v0.2+.

The v0.2 cloud architecture (`docs/cloud_architecture.md`) is what makes capabilities 4 and 5 tractable at scale.

## Effort estimate (revised from v1)

| Subtask | Effort |
|---|---|
| `_spi.py` ArcGIS adapter (paginated fetch, coordinate validation) | 1-2 days |
| `_select.py` portfolio selection layer (`--portfolio`, `--agency`, `--county`) | 1 day |
| `config/agency_groups.yaml` + auto-discovery resolver | 0.5 day |
| `default_portfolio: spi` config + user-supplied portfolio files | 0.25 day |
| Framework-prefixed bldg_ids (SPI- and user-portfolio source prefixes) | 0.5 day |
| `cal-resilience list-agencies` + `--tractability` flag | 0.5 day |
| Tests (5 test modules, fast + slow) | 1-2 days |
| `docs/methods/portfolio_sources.md` (~2,000 words) | 1 day |
| Validation runs against DSH (smallest), CDCR (clustered), Judicial Council (spread) | 0.5 day each |
| README/ROADMAP/ARCHITECTURE updates | 0.5 day |

**Combined: 6-9 days** for v0.1.1 SPI repositioning.

## Differences from v1 of this proposal

For maintainers reviewing the change history:

1. **Framing shift**: SPI is a data source, not the analytical unit. The v1 framing of "SPI as canonical California state portfolio" was partly right but missed that consumers commission agency analyses, not state analyses.
2. **`--agency` priority**: promoted from subset convenience to primary scoping mechanism.
3. **`config/agency_groups.yaml` added**: required to bridge parent-agency naming (CDCR, DSH) to per-institution SPI rows. v1 didn't anticipate this.
4. **Three priority validation agencies named**: DSH, CDCR, Judicial Council. v1 had no validation strategy.
5. **Three structural patterns documented**: clustered, spread, mixed. v1 didn't characterize the agency landscape.
6. **Default behavior changed**: v1 implicitly assumed `--portfolio spi` would scale to 26K. v2 makes the default scope agency-level with explicit opt-in for statewide.
7. **Cross-references added** to v0.2 cloud architecture (`docs/cloud_architecture.md`) and the empirical investigation memo.

## Open questions

1. **What's the canonical UC campus filtering mechanism?** SPI lists UC as one row. Per-campus filtering in v0.1.1 may need a secondary attribute (e.g., `campus_name` from a separate join) or may defer to v0.2 proposal 0006 capability 1.

2. **What about agencies smaller than 50 facilities?** 39 of 107 agencies are <50 facilities. Most fit Studio Lab trivially. Worth a sanity-check validation against one or two of these (e.g., a small DAA fairgrounds or a niche state office) to confirm the framework operates correctly at very small scale.

3. **How does Caltrans regional split work in v0.1.1 vs v0.2.x?** v0.1.1 ships `--agency Caltrans` (full agency, ~12 hours, EC2-only). v0.2.x adds `--agency Caltrans --region D7` to bring Caltrans back into Studio Lab via per-district analyses. The methodology is identical; the v0.2.x work is ergonomic.

4. **Cal-Adapt outreach.** Worth a brief email to Eagle Rock Analytics (`analytics@cal-adapt.org`) sharing cal-resilience's existence and the agency-segmentation finding. Most California state agencies fit comfortably in Cal-Adapt's documented data-access patterns at sub-1-hour cost. They may have access pattern recommendations or want to track cal-resilience as a downstream consumer. Low-cost, high-upside.
