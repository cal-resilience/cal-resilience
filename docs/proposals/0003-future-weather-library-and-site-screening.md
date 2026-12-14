# Proposal 0003 — California Future Weather Library and Site Screening (v2)

| | |
|---|---|
| Status | Capability B delivered: the California Future Weather Library is published (`weather-library-v0.1.1`, `-v0.1.2`); Q1, Q2, Q4, Q5 closed, Q3 open. Capability A (polygon-aware site screening) planned for v0.4; the point-based `screen-sites` prototype ships. (Revision v2; replaces v1 portfolio-aware EPW orchestration framing.) |
| Date | 2026-05-08 |
| Affects | v0.1.x Capability B headline deliverable; v0.4 Capability A polygon-aware site screening |
| Prerequisites | v0.1.0 release; methodology consolidation landed; portfolio infrastructure stable |
| Author | cal-resilience contributors |
| Cross-references | proposal 0004 (Phase C publication); proposal 0005 v2 (SPI repositioning); proposal 0006 (SPI extensions); proposal 0007 (water supply v0.3); cloud_architecture.md (dual-path v0.2 trajectory) |

## Summary

Proposal 0003 v2 substantively reorients the framework's weather-file work from "portfolio-aware EPW orchestration" (v1) to "**California Future Weather Library**" — a published reference library of EnergyPlus Weather Files (EPWs) covering all 64 cities listed in California's 16 Title 24 Building Climate Zones. The library is the v0.1.x headline deliverable.

Two corollary changes follow from the reorientation:

1. **Module rename**: `cal_resilience.weather_files` → `cal_resilience.weather_library`. The new module name reflects what users actually consume (a library of published EPWs), not what the code does internally (writes EPW files). The rename is bounded engineering work since cal-resilience is pre-1.0 and the existing module has limited external dependencies. Landed 2026-05-22 as step 1 of the v0.1.x EPW track.

2. **Capability A timing shift**: polygon-aware site screening moves from v0.2 → **v0.4**. The site selection prototype (v0.1.5 in the patch sequence) handles the practical site-screening case for v0.1.x and v0.2 users; v0.4 is the right time for substantive polygon methodology work because cloud architecture (v0.2) and water supply attribution (v0.3) need to land first to provide the infrastructure foundation Capability A depends on.

The library framing is methodologically substantive: building-energy modelers (the primary EPW consumer audience) work with TMY3-style published references organized by climate zone, not per-facility custom outputs. cal-resilience publishing a "California Future Weather Library on Title 24 climate zones" maps directly onto how that user community already thinks. v1's per-facility orchestration framing was internally coherent but didn't match user mental models.

## Why a published library is the right v0.1.x deliverable

Three properties make the library framing methodologically appropriate:

1. **Aligns with established conventions.** TMY3 (NREL), ASHRAE 169 climate zones, Title 24 reference cities, CBECC compliance reference weather — all distribute reference EPWs by climate zone, not per-facility. cal-resilience's library inherits the convention and is immediately usable in those workflows without translation.

2. **Externalizes the methodology.** A published library is reviewable in a way per-facility orchestration is not. External methodology reviewers (proposal 0004) can examine the published EPWs, compare to WeatherShift outputs, validate against published Title 24 HDD/CDD values, and engage with cal-resilience's methodology on its merits.

3. **Decouples deliverable from infrastructure.** The library can be downloaded and used without running cal-resilience. A user who wants Future Weather Files for Sacramento mid-century doesn't need Python, AWS, or any cal-resilience installation — they just download the EPW. This makes the framework's headline output accessible to the broadest audience.

## Library scope

### Cities — all 64 published reference cities

The California Energy Commission's Building Climate Zones guide publishes 16 climate zones, each with a reference city plus 3 secondary cities (HDD/CDD values tabulated for all four). Total: **64 cities**.

| Zone | Reference city | Secondary cities |
|---|---|---|
| 1 — Northern Coast | Eureka | Scotia, Klamath, Fort Bragg |
| 2 — Hilly Coastal Range | Napa | Ukiah, Willits, San Rafael |
| 3 — Bay Area | Oakland / San Francisco | Half Moon Bay, Redwood City |
| 4 — Central Coast Range | San Jose | Gilroy, Sunnyvale, Paso Robles |
| 5 — Central Coast | Santa Maria | San Luis Obispo, Lompoc, Pismo Beach |
| 6 — South Coast | LAX | Santa Barbara, Long Beach, Torrance |
| 7 — Southernmost Coast | San Diego | Oceanside, Chula Vista, La Mesa |
| 8 — South Coast Inland | Long Beach | Anaheim, Tustin, El Toro |
| 9 — LA Inland Valley | LA Civic Center | Pasadena, Burbank, Pomona |
| 10 — SoCal Interior Valleys | Riverside | Redlands, El Cajon, San Bernardino |
| 11 — North Sacramento Valley | Red Bluff | Auburn, Grass Valley, Marysville |
| 12 — Sacramento/SJ Valley | Stockton | Merced, Concord, Lafayette |
| 13 — South Sacramento Valley | Fresno | Bakersfield, Visalia, Porterville |
| 14 — High Desert | Barstow | Trona, Palmdale, Twentynine Palms |
| 15 — Low Desert | Brawley | Blythe, El Centro, Needles |
| 16 — Mountain | Bishop | Sierra City, Mount Shasta, Hetch Hetchy |

Zone 3 lists both Oakland and San Francisco as reference cities in the published guide (4 cities total: Oakland, SF, Half Moon Bay, Redwood City). Other zones have one primary reference plus 3 secondary.

The 64-city count is the canonical published scope. v0.1.x ships all 64; v0.2+ extensions could add cities outside the published list (Phoenix, Seattle for cross-state reference) but those are out of scope for v0.1.x.

### Horizons — 3 standard

Three time horizons matching cal-resilience's convention:

| Horizon | Time range | Use |
|---|---|---|
| Historical baseline | 1961-1990 (or 1991-2020 if data permits) | Reference for "current" climate |
| Mid-century | 2031-2060 | LEED v5 climate-resilience near-future planning |
| End-century | 2070-2099 | LEED v5 climate-resilience far-future planning |

The 1961-1990 baseline matches Title 24 conventions. A 1991-2020 baseline could be added in v0.2+ if reviewers request it, but the v0.1.x deliverable uses one baseline to keep the deliverable focused.

### Scenarios — SSP3-7.0 primary with documented methodology bridges

Cal-Adapt's WRF dynamical-downscaling at 3 km native resolution is currently published only for SSP3-7.0. This is the data quality anchor: SSP3-7.0 EPWs are produced from native dynamical downscaling. Other scenarios use LOCA2-Hybrid statistical downscaling with diurnal disaggregation per climakitae's TMY methodology.

**v0.1.x primary deliverable: SSP3-7.0** across all 64 cities × 3 horizons = **192 EPWs**.

**v0.1.x methodology bridges**: SSP2-4.5 and SSP5-8.5 demonstrations for 4-6 representative cities × mid-century horizon = **~8-24 additional EPWs**.

**Total v0.1.x EPW count: ~200-220.**

The bridge methodology is documented explicitly in `docs/methods/weather_library_methodology.md` so external reviewers understand:
- SSP3-7.0 EPWs use WRF dynamical downscaling (Cal-Adapt's authoritative method)
- SSP2-4.5 and SSP5-8.5 EPWs use LOCA2-Hybrid statistical + climakitae TMY (cal-resilience's bridge methodology)
- The two methodologies have different bias-correction status (PresRat applied to LOCA2-Hybrid; WRF is uncorrected per Cal-Adapt About-the-Data)

The pipeline accepts any scenario parameter without modification; v0.2+ work could expand the primary deliverable to all 4 SSPs if Cal-Adapt publishes WRF runs for additional scenarios, or if reviewers accept the bridge methodology for non-SSP3-7.0 primary EPWs.

## Module structure

`cal_resilience/weather_library/` (renamed from `weather_files/`):

```
cal_resilience/weather_library/
├── __init__.py
├── _cities.py                    # 64-city registry, lat/lon, zone assignments
├── _horizons.py                  # 3-horizon definitions
├── _scenarios.py                 # SSP registry + bridge methodology
├── _epw_writer.py                # EnergyPlus Weather File format writer
├── _generate.py                  # Per-city library generation
├── _orchestrator.py              # Batched library generation
├── _validation.py                # EPW validation against parser libraries
├── _manifest.py                  # Library manifest (metadata, checksums)
└── tests/
    ├── test_cities.py
    ├── test_epw_writer.py
    ├── test_generate.py
    ├── test_orchestrator.py
    ├── test_validation.py
    ├── test_manifest.py
    └── fixtures/
```

The implementation prompt (out-of-tree) details the module work; this proposal scopes the methodology decisions.

## CLI surface

```bash
# Generate the full v0.1.x library deliverable
cal-resilience weather-library generate \
  --cities all \
  --scenarios ssp370 \
  --horizons baseline,mid-century,end-century \
  --output ./weather_library/

# Generate for a specific climate zone
cal-resilience weather-library generate \
  --zone 9 \
  --scenarios ssp370 \
  --horizons baseline,mid-century,end-century \
  --output ./weather_library/zone_9/

# Methodology bridge demonstration
cal-resilience weather-library generate \
  --cities Eureka,Sacramento,Fresno,LosAngelesCivic,Bishop,SanDiego \
  --scenarios ssp245,ssp585 \
  --horizons mid-century \
  --output ./weather_library/bridge/

# Per-location lookup (the v0.4 Capability A precursor)
cal-resilience weather-library generate-for-location \
  --lat 37.7793 --lon -122.42 \
  --scenario ssp370 --horizon mid-century \
  --output ./custom_location.epw
```

The `generate-for-location` capability is a v0.1.x convenience that complements (does not replace) the published library. v0.4 Capability A polygon-aware site screening builds on this for footprint-aware analysis.

## Validation

Each EPW is validated against three criteria:

1. **Format conformance**: parsed by `eppy`/`epw` library without errors
2. **HDD/CDD consistency**: computed from the EPW's hourly dry-bulb temperature; compared to published HDD/CDD values for the city in the California Climate Zones guide. Tolerance: ±15% (the published values are historical observations; cal-resilience EPWs are TMY projections, so deviation is expected for non-baseline horizons).
3. **Provenance consistency**: EPW headers match the source TMY methodology (scenario, horizon, model aggregation)

Validation reports surface in `data/output/weather_library_validation.json` and are committed alongside the library.

## Methodology documentation

`docs/methods/weather_library_methodology.md` (~3,000-4,000 words) covers:

- City selection (the published 64; relationship to ASHRAE 169 and Title 24)
- Source data (Cal-Adapt WRF for SSP3-7.0; LOCA2-Hybrid for bridges)
- TMY methodology (NREL TMY3-equivalent via climakitae)
- Multi-model aggregation (median across 4 WRF models default)
- Bias-adjustment status (PresRat for LOCA2-Hybrid; WRF uncorrected)
- Validation methodology
- Scenario bridge methodology
- Crosswalk to building-energy code conventions (CBECC, Title 24, ASHRAE 169, ASHRAE 90.1)

`docs/methods/weather_library_city_selection.md` (~1,500 words) documents the 64-city selection rationale, the ASHRAE-zone crosswalk, and the v0.2+ expansion path.

## Site screening — Capability A timing shift

Proposal 0003 v1 framed Capability A polygon-aware site screening as a v0.2 deliverable. v2 moves it to **v0.4**.

### Why v0.4 not v0.2

Three reasons:

1. **Cloud architecture is the right v0.2 deliverable.** v0.2's headline is the dual-path Studio Lab + EC2 architecture per `docs/cloud_architecture.md`. Mixing substantive infrastructure work with substantive new capability work in one release dilutes both. v0.2 as "cloud-native foundation" is a coherent release identity.

2. **Polygon methodology depends on infrastructure foundations.** Capability A requires:
   - FHSZ polygon intersection at scale (cell-deduplicated cloud architecture from v0.2)
   - Flood zone overlap analysis (cell-deduplicated cloud)
   - Per-facility Tier 2 metadata (which proposal 0006 capability 3 develops in v0.2+)
   - Microsoft Building Footprints integration (proposal 0006 capability 5 in v0.2+)

   Trying to ship Capability A before its infrastructure prerequisites land creates technical debt.

3. **The site selection prototype handles the practical case.** v0.1.5 ships `cal-resilience screen-sites` as a point-based site selection prototype (CSV/Excel/CLI input, geocoding, ranked candidate output). This isn't polygon-aware Capability A but it handles the everyday "which candidate sites are best" question for v0.1.x through v0.3 users. By v0.4, the prototype has accumulated real user feedback that informs Capability A's polygon methodology.

### What v0.4 Capability A ships

Substantive polygon-aware site screening:

- Per-facility footprint analysis using Microsoft Building Footprints (or other polygon source)
- FHSZ polygon intersection (per-facility wildfire hazard at footprint scale, not cell scale)
- FEMA flood zone overlap analysis (per-facility flood exposure)
- Earthquake fault distance with full geometric analysis
- Slope and aspect analysis at footprint scale
- Tier 2 metadata integration (gross square footage, year built, occupancy class)

The methodology proposal for v0.4 Capability A is a future document (likely proposal 0008 or whatever number the v0.4 work takes); proposal 0003 v2 establishes the timing and rationale but does not scope the v0.4 methodology in detail.

### What stays in proposal 0003 v2

The site-screening framing in proposal 0003 v2 is forward-looking: it establishes that polygon-aware site screening is a planned v0.4 capability, that the site selection prototype (v0.1.5) is its precursor, and that the Future Weather Library (v0.1.x) provides the climate inputs the eventual Capability A will consume. This proposal does NOT detail the polygon methodology.

## Sequencing within v0.1.x

The Future Weather Library is the headline v0.1.x deliverable. It sequences naturally with the other v0.1.x patches:

| Patch | Description | Effort |
|---|---|---|
| v0.1.1 | SPI repositioning (proposal 0005 v2) | 6-9 days |
| v0.1.2 | **Future Weather Library — generation pipeline** | 1-2 weeks |
| v0.1.3 | Multi-cell parity validation | 2-3 days |
| v0.1.4 | Shape compatibility regression test | 0.5 day |
| v0.1.5 | Site selection prototype | 4-6 days |

v0.1.2 is the substantive Future Weather Library work. It can run partly autonomously (the ~24-48 hour batch generation runs while the maintainer does other work) and ships ~200-220 EPWs as the publishable deliverable.

## Sequencing across releases

| Release | Headline deliverable | Cross-references |
|---|---|---|
| v0.1.x | Future Weather Library + SPI repositioning + site selection prototype | Proposals 0003 v2, 0005 v2 |
| v0.2 | Cloud-native dual-path (Studio Lab + EC2) + Tier 2 schema + agency CLI ergonomics + wildfire smoke + SPI extensions capabilities 1-3 | `docs/cloud_architecture.md`, proposal 0006 |
| v0.3 | Water supply attribution | Proposal 0007; inherits v0.2 EC2 path |
| v0.4 | Capability A polygon-aware site screening + service architecture (only with sponsorship) | Proposal 0003 v2 (this proposal); proposal 0006 capabilities 4-5 |

Each release has a coherent methodological identity rather than mixing infrastructure and capability work.

## Differences from v1

For maintainers reviewing the change history:

1. **Framing shift**: v1 = "portfolio-aware EPW orchestration" (per-facility custom outputs); v2 = "California Future Weather Library" (published reference library on Title 24 climate zones)
2. **Module rename**: `weather_files` → `weather_library`. v1 didn't anticipate the rename
3. **Capability A timing**: v0.2 → v0.4. Substantive shift; cross-references in proposals 0005 v2, 0006, 0007 need updating to reflect the new timing
4. **Capability B timing**: stays in v0.1.x. v1 had it scattered across v0.1.2 and downstream patches; v2 makes it the v0.1.x headline
5. **Specs**: 64 cities (was unspecified or 16-zone-references in v1) × 3 horizons × SSP3-7.0 primary + bridges. v1 had per-facility framing without published specs
6. **External-facing posture**: v2 produces a downloadable library accessible to building-energy modelers without cal-resilience installation; v1 required cal-resilience to consume the output

## Why this rework matters for cal-resilience's external posture

Three concrete effects:

1. **Phase C external review is more tractable.** Reviewers (per proposal 0004) can examine the published library, run their own validation against Title 24 reference values, compare to WeatherShift outputs, and engage with methodology on its merits. v1's per-facility framing required reviewers to set up cal-resilience to inspect outputs.

2. **Building-energy modeler audience becomes addressable.** EnergyPlus users, OpenStudio users, CBECC compliance practitioners can download cal-resilience's library and use it directly. The library framing maps onto how the audience already consumes EPWs.

3. **Methodological accountability sharpens.** A published library with explicit methodology documentation ("here's what we did, here's why, here are the validation results, here's how this differs from WeatherShift") is methodologically more substantive than per-facility orchestration. The library is a methodological commitment, not just a code framework.

## Open questions

1. **WRF model selection**. ~~Cal-Adapt's WRF dynamical-downscaling uses 4 GCMs (subset of LOCA2-Hybrid 15-GCM ensemble). Which 4? Why those? The methodology document needs to surface this explicitly.~~ **Closed 2026-06-09** by `docs/methods/tmy_methodology.md` "Why these 4 GCMs". The 4 WRF models (EC-Earth3, MPI-ESM1-2-HR, TaiESM1, MIROC6) span ECS ~2.7–4.4 K, all inside the AR6 *likely* / *very likely* range; 3 of 4 are directly in Mahony et al. (2022)'s North American 8-model subset. Selection criteria (genealogical independence, North American historical skill, ECS plausibility) are documented with citations to Mahony 2022, Hausfather 2022, Zelinka 2020, and Cal-Adapt's About-the-Data.

2. **Bias correction documentation for WRF**. ~~WRF is not bias-corrected (per Cal-Adapt About-the-Data). The relative humidity over-prediction issue is documented but the methodology document should explicitly note what's bias-corrected vs not at the EPW output.~~ **Closed 2026-06-08** by `docs/methods/weather_library_methodology.md` "Bias-correction exposure". Per-variable bias-correction status table, three-point pipeline mapping, and per-EPW header / README exposure are documented; primary biases (marine-layer RH over-prediction, coastal wind under-prediction, complex-terrain wind over-prediction) are called out for v0.1.x consumers. *(2026-11-29, #4: a literature check reversed both wind directions and found no established direction for marine-layer humidity; the memo's "Specific known biases" section now carries the sourced statements.)*

3. **Validation tolerance**. ~~±15% HDD/CDD tolerance is a starting point; empirical validation against Title 24 reference values may suggest tightening or loosening. Worth a follow-up after the library generates.~~ **Closed 2026-06-12** by the methodology refinement in `docs/methods/tmy_methodology.md` §"HDD/CDD validation tolerance". Net decision: the ±15% bound stays as the *baseline-horizon* default. The validation procedure is split by horizon (baseline gets the ±15% bound against CEC published HDD/CDD; future horizons are reported without a CEC-comparison gate because cal-resilience EPWs are climate-projected TMYs and the published CEC values are historical observations, so divergence is methodologically expected). The empirical retune to a tighter bound (~±10%) was deferred to v0.2 — needs the full 65-city baseline EPW set to land, plus a Class 2 site-specific Title 24 cross-check at one CEC reference station to anchor whether the tolerance gate is methodology-noise or methodology-error.

4. **Library publication path**. ~~The library file count (~200-220) is small enough to commit directly to the repo. Larger v0.2+ expansions (per-WRF-model EPWs, all 4 SSPs as primary) might warrant a separate release artifact. Decision deferred to v0.2+.~~ **Closed 2026-06-12** in favor of **GitHub releases as the canonical distribution channel**, *not* repo-tracked binaries. Rationale: 207 EPWs × ~1.7 MB = ~350 MB, which is borderline for git but would balloon as v0.1.x patches regenerate the library, as v0.2 adds the optional per-model / percentile-bracket / overlay sidecars (5–9× the file count when all flags fire), and as v0.2+ widens scenario coverage. A release artifact keeps `git clone` lean, gives reviewers a stable URL per release tag, and matches the convention WeatherShift and TMYx already use. Implementation: tag each EPW library release (`weather-library-v0.1.0-2026-XX-XX`), upload the EPW tree + the two provenance CSVs as a `cal_resilience_weather_library_v0_1.zip` attached artifact, and update `docs/methods/tmy_methodology.md` "Output specification" with the canonical download URL. The repo continues to track the *generator* (`scripts/run_step8_epw_generation.py`) and the *registry* (`config/agency_groups.yaml`-style files for the 65 cities), but not the EPW binaries.

5. **Methodology bridge framing in EPW headers**. ~~Should bridge-scenario EPWs explicitly mark themselves as "bridge methodology" in the EPW COMMENTS 1 header? Argument for: external reviewers see the distinction immediately. Argument against: EPW consumers (EnergyPlus) ignore COMMENTS lines; the marking is documentation noise. Decision deferred to implementation.~~ **Closed 2026-06-08** by addendum dev#8 above (warming_level proxy implementation) plus `docs/methods/weather_library_methodology.md` "Bridge methodology defensibility". Bridge EPWs carry a `Methodology: warming_level=X.X C` token in COMMENTS 2; the methodology doc covers IPCC AR6 mapping, what bridge EPWs do and do not represent, and the explicit mid-century-only scoping decision.

## Implementation addendum — 2026-05-22

Six implementation decisions made during EPW track kickoff. These resolve
ambiguities in the v2 proposal that were left for implementation time;
listed here so the proposal serves as the durable record of the
v0.1.x deliverable shape.

1. **Per-city station identification → nearest TMY3 station to the
   city centroid.** Alternative considered: CEC Building Climate
   Zones Guide city-level coordinates, or Cal-Adapt LOCA2-Hybrid
   3 km cell snap from city centroid. TMY3 wins on three grounds:
   matches NREL convention used by external reviewers, gives every
   cal-resilience EPW a directly-comparable reference TMY3 file
   from NREL, and aligns with how Title 24 compliance simulations
   already source weather. Schema gains a ``tmy3_station_code`` (WBAN)
   field; the ~285-row California TMY3 site catalog ships as a YAML
   fixture under ``cal_resilience/weather_library/data/``.

2. **CZ 3 representation → ``dict[int, list[T24ClimateZone]]``.** Zone
   3 carries two reference cities (Oakland, San Francisco) per the
   CEC guide; other 15 zones carry one reference plus three
   secondaries. The registry shape changes from
   ``dict[int, T24ClimateZone]`` (one entry per zone, current) to
   ``dict[int, list[T24ClimateZone]]`` (list per zone). Each
   ``T24ClimateZone`` gains a ``tier: Literal["reference",
   "secondary"]`` field so downstream code can distinguish the
   four-tier classification. The existing 5-entry registry's
   lookups change from ``T24_ZONES[3]`` (single zone) to
   ``T24_ZONES[3][0]`` (first city in zone) — a one-line code
   update for each call-site.

3. **Module rename timing → early (single atomic commit, before
   the city expansion).** Renames
   ``cal_resilience.weather_files`` → ``cal_resilience.weather_library``
   per the v2 proposal at step 1 of the implementation sequence
   rather than waiting until release polish. Reasoning: the 64-city
   expansion will touch most files in the package anyway; doing the
   rename early avoids leaving ``weather_files`` strewn through
   commit messages and search results for the duration of the work.

4. **Cal-Adapt WRF coverage verification → upfront sweep before
   registry expansion.** A standalone pre-flight script tests one
   small fetch per proposal-listed city, writes
   ``data/notes/wrf_coverage_64_cities.json``. Catches edge-of-domain
   surprises (Klamath at the OR border, Needles at the AZ border,
   Mount Shasta orographic, Hetch Hetchy terrain blocking) before
   committing 64 registry entries. Alternative considered: verify at
   generation time; rejected because finding a city's WRF coverage
   gap at step 4 is much cheaper than at step 8 when 200+ EPWs are
   being generated.

5. **Bridge-scenario city slate → Slate C (6 cities).** SF (CZ 3,
   marine), Eureka (CZ 1, far-north coast), Sacramento (CZ 12,
   Central Valley), LA Civic Center (CZ 9, SoCal urban), Bishop
   (CZ 16, mountain), Brawley (CZ 15, low desert). Bridge horizons
   are mid-century only; both SSP2-4.5 and SSP5-8.5 → 12 bridge
   EPWs. Total v0.1.x deliverable: 192 primary (64 cities × 3
   horizons × SSP3-7.0) + 12 bridges = **204 EPWs**, comfortably
   inside the 200-220 envelope.

6. **Output naming convention → hybrid (Pattern 5).** Per-city
   directories with TMY3-aligned filenames:

       ``cz03_oakland/USA_CA_Oakland.Intl.AP.724930_cal-resilience_baseline_historical.epw``

   The per-city directory is the natural hand-off unit when a
   reviewer asks for "everything for this building's reference
   city." The NREL TMY3-aligned filename means each file is
   self-identifying when extracted into a user's EnergyPlus
   weather library, drop-in adjacent to the user's existing TMY3
   set. The WBAN code (``724930`` for OAK etc.) is already in scope
   from decision 1 — no new data dependency.

7. **Registry uses TMY3 station coordinates as the climate-fetch
   point; ``city_name`` is the human-search label only.** Concretely:
   ``T24ClimateZone.latitude / longitude`` are the snapped station's
   coordinates (consistent with the existing five v0.1 entries —
   OAK/BUR/SAC/FAT/BLU all use airport coords), and the
   ``city_name`` is what a user searches by ("Hetch Hetchy") rather
   than where the climate sample is taken. This matches the proposal
   filename convention from decision 6 (the EPW filename is keyed
   on the station identifier, not the city), and it matches how
   the CEC Building Climate Zones guide already anchors HDD/CDD
   tabulations to specific weather stations rather than to city
   centroids. Edge case worth flagging downstream: cities whose
   nearest TMY3 station is >30 km away (Hetch Hetchy snaps to
   Merced at 97.9 km — across the Sierra crest with very different
   climate). The EPW header should surface the snap distance so a
   reader sees when the "nearest reference" is far enough away to
   matter; tracking as a step-6 validator requirement.

These decisions close issues 1, 2, 3, 4, 5, 6, 7 in the planning
discussion. Open-questions section above remains for the items
deferred past implementation (WRF model identity, bias-correction
exposure in EPW headers, validation tolerance refinement, library
publication path beyond v0.1.x).

8. **Bridge TMY generation -> climakitae warming_level proxy.**
   `climakitae.explore.typical_meteorological_year.TMY` exposes a
   `warming_level` parameter (degrees Celsius from pre-industrial)
   that is scenario-agnostic but reuses the full WRF dynamical-
   downscaling output and the same TMY3 weighted-month algorithm
   used for the SSP3-7.0 primary path. Bridges are therefore
   produced with the *same generator pattern* as the primary
   library, just parameterised on warming level instead of explicit
   `(start_year, end_year, ssp3-7.0)`.

   Mid-century (2031-2060) warming-level mapping, per IPCC AR6 WGI
   Table 4.5 / SPM.6 multi-model mean of `tas` anomaly vs the
   1850-1900 reference period:

   * **SSP2-4.5 mid-century -> warming_level = 1.7 C**
   * **SSP5-8.5 mid-century -> warming_level = 2.1 C**

   Trade-offs:

   * (+) Smallest implementation footprint -- a new
     `BridgeTMYGenerator` wraps the same climakitae `TMY` class
     using `warming_level=` instead of `start_year/end_year`. No
     novel daily-to-hourly disaggregation code, no WRF-anchor
     dependency, no LOCA2-Hybrid direct-S3 path required for v0.1.x.
   * (+) Inherits climakitae's full 35-variable EPW coverage; no
     reduced-variable bridge to explain to external reviewers.
   * (-) The bridge EPWs represent "a typical year at X C warming"
     rather than "a typical 2031-2060 year under SSP-X". For
     mid-century the two framings overlap closely (the SSP scenarios
     have not diverged much by 2060), but the distinction must be
     visible in EPW COMMENTS 2.

   Closes open-question 5: bridge-methodology framing in EPW
   headers. Bridge EPWs add a `Methodology: warming_level=X.X C`
   token to COMMENTS 2 alongside the existing scenario id; the
   primary SSP3-7.0 EPWs keep their current COMMENTS 2 unchanged.

   v0.2+ work may upgrade bridges to a true SSP-anchored path
   (LOCA2-Hybrid daily + WRF SSP3-7.0 diurnal anomaly
   disaggregation) once the methodology document survives external
   review; this decision scopes v0.1.x to the warming_level proxy.

## Cross-references

- Proposal 0004 (Phase C publication): external review framework that engages with the published library
- Proposal 0005 v2 (SPI repositioning): portfolio infrastructure that generates per-facility analyses using library inputs
- Proposal 0006 (SPI extensions): v0.2+ capabilities including Tier 2 enrichment that supports v0.4 Capability A
- Proposal 0007 (water supply v0.3): parallel methodology workstream that also requires v0.2 cloud infrastructure
- `docs/cloud_architecture.md`: dual-path v0.2 trajectory; v0.4 Capability A inherits the EC2 path
- `docs/methods/weather_library_methodology.md` (to be written): comprehensive methodology documentation for the library
- `docs/methods/weather_library_city_selection.md` (to be written): 64-city selection rationale and ASHRAE crosswalk
- Implementation prompt (out-of-tree): scopes the executable v0.1.2 implementation steps
