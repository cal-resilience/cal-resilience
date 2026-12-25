# Water-supply drought methodology (v0.3)

This memo documents the water-supply drought hazard: what it
scores, the facility-to-source attribution chain, the
expected-impact ("B2") multi-source combination rule and the
alternatives considered, the provisional thresholds, and the
open follow-up work. It is the load-bearing reference for anyone
evaluating cal-resilience's second, source-attributed drought
indicator.

**To run the hazard** (prerequisites, the `--hazard water_supply_drought`
command, and how to read the Water Supply sheet / CSV / GeoJSON), see the
[water-supply drought runbook](../runbook/water_supply_drought.md). This memo is
the *why*; the runbook is the *how*.

Companion documents:
[`water_supply_drought_calibration.md`](water_supply_drought_calibration.md)
(the Block 9 verdicts on the thresholds, KGE bands, and B2 rule below —
read alongside this memo), [`drought_spei.md`](drought_spei.md) (the
retained, unchanged climatic-drought indicator),
[`cal_adapt_data_acquisition.md`](cal_adapt_data_acquisition.md), and
proposal
[`0007-water-supply-attribution.md`](../proposals/0007-water-supply-attribution.md).

## The gap this fills

Cal-resilience's v0.1 drought indicator (SPEI-12) captures the
atmospheric moisture balance **at the facility coordinate**. For
most California facilities that is not where their water comes
from. San Francisco's supply is Hetch Hetchy on the Tuolumne;
Los Angeles's is the Owens Valley aqueduct (plus Colorado River
and State Water Project imports); Sacramento's is the American
River. A coastal facility can sit in a stable marine climate —
flat SPEI-12 across every horizon — while the Sierra snowpack
that actually supplies it collapses.

The prototype-8 analysis made this concrete: Sacramento's
SPEI-12 stays at 0.0 across all horizons under SSP3-7.0 even as
the Sacramento/American basin dries. SPEI-12 structurally cannot
see the supply-side signal. This hazard adds it, as a **parallel
indicator**. SPEI-12 is retained unchanged; the two address
different physical mechanisms and are reported as separate rows,
never blended.

## The attribution chain

```mermaid
flowchart TD
    F["Facility<br/>(lat, lon)"] --> P["PWSID<br/>SWRCB SABL service-area polygon"]
    P -->|"outside every mapped area"| SS["DWR i07<br/>small-system fallback"]
    P --> M["Curated UWMP source mix<br/>config/water_supply_sources.yaml"]
    SS --> M

    M --> SURF["kind: surface<br/>modelled: true"]
    M --> GW["kind: groundwater<br/>modelled: false"]
    M --> IMP["kind: import<br/>SWP / CVP / Colorado"]

    SURF --> NOAH["Noah-MP basin runoff<br/>by GageID"]
    NOAH --> B2["B2 expected impact<br/>sum(share x deficit)<br/>over modelled basins"]
    B2 --> HEAD["HEADLINE SCORE"]

    GW --> SGMA["DWR SGMA band<br/>by B118 basin number"]
    SGMA --> CORR["Corroboration, escalate-only:<br/>observed GW decline + InSAR"]
    CORR --> GWB["groundwater_* block<br/>PARALLEL, never folded into B2"]
    GWB -.->|"only when there is no<br/>modelled surface basin"| HEAD

    IMP --> UN["unassessed_fraction<br/>reported, not scored"]

    style B2 fill:#1f4e5f,color:#fff
    style GWB fill:#5f4b1f,color:#fff
    style UN fill:#5f1f1f,color:#fff
```

The two branches never mix. Q9.6 keeps the groundwater band strictly parallel to
the B2 surface sum, and imports are surfaced as an explicit unassessed fraction
rather than silently dropped — which is what makes the headline a **lower bound**
on total-supply risk rather than an estimate of it.

Per facility:

1. **Facility → PWSID.** Point-in-polygon against the SWRCB
   State Drinking Water System Area Boundaries Layer (SABL).
   `SwrcbSablSource.find_water_system(lat, lon)` returns the
   public water system (PWSID) whose service area contains the
   site, with its boundary-verification status. A nearest-polygon
   fallback (flagged `matched_by="nearest"`) handles points just
   outside a boundary; a genuine miss returns `None` and the
   facility is reported "not assessed" (new construction,
   unincorporated area, or a small system below SABL coverage).

2. **PWSID → source basin(s).** A curated, UWMP-calibrated
   lookup in [`config/water_supply_sources.yaml`](../../config/water_supply_sources.yaml).
   There is no statewide structured PWSID→basin dataset, so this
   mapping is assembled by hand from each utility's Urban Water
   Management Plan; every entry cites its `uwmp_reference`. Each
   source carries an allocation `share` and a `modelled` flag.

3. **Basin → runoff projection.** `NoahMpBasinsSource` reads the
   Cal-Adapt CEC 3 km Noah-MP/VIC basin-aggregated hydrology
   (142 California water-supply gauges, daily, 1953-2099, per-basin
   Kling-Gupta Efficiency vs observed natural flow). See
   [`cal_adapt_data_acquisition.md`](cal_adapt_data_acquisition.md)
   for the direct-S3 access pattern this extends.

## The indicator (v0.3): annual runoff deficit

For each modelled source basin and each GCM member, the deficit
is the fractional drop in mean runoff (`RNFRATE`, mm/day) at the
horizon relative to the 1961-1990 baseline:

    deficit_b = (baseline_mean - horizon_mean) / baseline_mean

Positive means drier; a wetter future gives a negative deficit
(surplus). The 1961-1990 baseline matches the SPEI-12
calibration window for cross-indicator consistency.

The runoff deficit is the **headline**: it alone sets the hazard
score. A soil-moisture deficit remains planned — see Follow-up
work. The April-1 SWE percentile has now landed as the first
**diagnostic secondary**, described next.

## Diagnostic secondary: April-1 SWE percentile

April-1 snowpack is the conventional California water-supply
measure — DWR snow surveys, the USGS Cooperative Snow Surveys,
and the CDCR and DSH sustainability roadmaps all cite April-1
percentiles. It answers a question the runoff deficit cannot:
whether the *timing* store that carries the state through the dry
season is still there. A basin can hold its annual runoff total
while losing the snowpack that makes that water available in
summer, and the two indicators separate exactly on that point.

For each snow-fed modelled basin and each GCM member, the
April-1 value of `SNEQV` (snow water equivalent, mm) is extracted
per year and the horizon median is ranked against **that same
member's** 1953-2014 history:

    percentile_b = share of historical April-1 values below the
                   horizon median, x 100

Ranking each member against its own history — rather than a
pooled distribution — stops a GCM that simply runs snowier than
its peers from reading as a wet future. This mirrors the per-member
logic the runoff deficit already uses.

**Cross-basin combination differs from B2, deliberately.** The B2
rule share-weights a *sum* because a deficit times a share is an
additive expected shortfall. A percentile is not additive, so the
combination here is a share-weighted **mean**, renormalized over
the snow-fed basins only:

    percentile_total = sum(share_b x percentile_b) / sum(share_b)
                       over snow-fed modelled basins

Renormalizing matters: without it, a utility with a large
snow-free share would be dragged toward a low percentile and read
as severely dry when the truth is that it simply is not
snowpack-dependent. Read the result as *"the percentile this
utility's snow-fed supply typically sits at"* — never as a
combined probability, and never as a fraction of supply at risk.
That averaging is the weak point of the indicator and is labelled
as such in the output provenance.

### The snow-fed gate

70 of the 142 Noah-MP basins have a median April-1 SWE of
approximately 0 mm. A percentile there is degenerate: the
historical distribution is almost all zeros, every rank collapses
onto ties, and the number moves on rounding noise rather than on
climate. A basin therefore qualifies as snow-fed only when its
median historical April-1 SWE is at least **25 mm**; below that it
is excluded and named in `excluded_not_snow_fed`. A utility with
no snow-fed modelled basin emits no SWE indicator at all, which
states the situation more honestly than an NA scored against a
threshold table.

25 mm sits in a natural gap in the basin distribution — roughly 0
mm: 70 basins; 1-10 mm: 5; 10-50 mm: 10; 50-200 mm: 18; above 200
mm: 39 — so the cut does not slice through a dense cluster. Like
every other cutoff here it is a screening convention, not an
agency-derived trigger.

### Why it does not set the score

The SWE percentile is reported alongside the B2 headline and is
never folded into it. Promoting a second indicator to scoring
would change what the hazard's low/medium/high means, which is a
methodology decision in its own right rather than a side effect of
adding a diagnostic. Tracked as a diagnostic secondary in the v0.4
umbrella.

### Worked example — City of Sacramento

Sacramento draws 1.0 from the American River at Folsom (`FOL`),
the canonical motivating case for this whole track. Under
SSP3-7.0, ensemble-median April-1 SWE percentile:

| horizon | percentile | band |
|---|---|---|
| baseline 1961-1990 | 54.1 | medium |
| mid-century 2031-2060 | 16.4 | high |
| end-century 2070-2099 | 6.6 | high |

Twelve of the thirteen available GCM members place the
end-century value below the 30th percentile, the driest at 0.0 and
the wettest at 21.3. The runoff deficit for the same facility
stays in the `low` band across all three horizons — which is the
point. The snowpack signal is visible precisely where the
annual-volume signal is not.

## Multi-source attribution: the "B2" decision

A utility draws from several source basins. Some are Noah-MP
modellable (Owens reaches, Tuolumne, American); some are
**imported and unmodellable** — the Colorado River and the State
Water Project, which Noah-MP does not simulate (they require
DWR's CalSim reservoir-operations modelling, out of
cal-resilience scope). The question is how to collapse that mix
into one score.

### What the number means

The indicator answers **"how much of a facility's water supply
is at drought risk?"** as an **expected-impact estimate in units
of total supply**. The combination rule is:

    expected_deficit_total = Σ over MODELLED basins ( share_b × deficit_b )

using **raw** allocation shares — **not** renormalized within the
modelled fraction. Imported/unmodellable supply is **not folded
in as zero**; it is surfaced as an explicit `unassessed_fraction`
and excluded from the sum.

Two consequences follow directly and are intentional:

- The score is a **fraction of total supply** and a **lower
  bound** on true total risk. A diversified utility's score is
  bounded above by its modelled fraction: even a total collapse
  of LADWP's modelled Owens reaches (40% of supply) caps the
  score at 0.40, because the other 60% is unassessed rather than
  assumed dry.
- **Allocation shares are load-bearing weights on total supply**,
  not tie-breakers. The headline number scales directly with
  them, so share quality matters more than under a screening
  design. This is the deliberate cost of the expected-impact
  framing (tracked in R3/R5 below).

### Alternatives considered

The choice was made against four alternatives, recorded here so
it is auditable:

- **A — single-primary + caveat** (proposal 0007's original
  default). Score only the largest modelled basin; everything
  else is caveat text. Rejected: arbitrary for genuinely
  diversified utilities (reporting Owens as "the" LADWP risk when
  it is 40% of supply).
- **B1 — share-weighted mean, renormalized within the modelled
  fraction.** A *conditional* expected deficit "of what we can
  model." Rejected as the headline: it silently rescales a
  40%-coverage estimate to look like a whole-utility number and
  is easily misread. (It remains a legitimate secondary view; see
  R5.)
- **C — worst-of across basins.** Conservative screening posture,
  tail-safe, no allocation fractions needed. Rejected because it
  answers a different question ("is any source exposed?") than
  the expected-impact question chosen here.
- **D — per-basin transparency rows.** Not a headline rule but a
  display layer, and it is **kept**: each modelled basin's own
  deficit is carried in provenance
  (`per_basin_median_deficit`) so a diversified utility's tail
  (e.g. one Owens reach at high deficit) stays visible behind the
  medium headline.

**Chosen: B2 (raw share-weighted sum over modelled basins) +
D (per-basin transparency).** The rationale — expected-impact in
units of total supply, honest about coverage, no laundering of
partial data — is the load-bearing methodology commitment of this
track. Revisiting B2 vs the alternatives (and validating the
allocation-share provenance) is issue R5 (dev#95).

### Worked example — LADWP

`config/water_supply_sources.yaml` (pilot): Owens reaches
`MtnBishop` (0.20) + `MtnBigPine` (0.20) modelled; `Colorado`
(0.30) + `SWP` (0.30) imports, unmodelled. If both Owens reaches
lose 50% of runoff:

    expected_deficit_total = 0.20×0.5 + 0.20×0.5 = 0.20

→ **medium** (10-25% of total supply). `modelled_fraction` 0.40,
`unassessed_fraction` 0.60 naming Colorado + SWP. Import-heavy
Southern-California utilities therefore read *lower* than their
true risk, because their largest slice is unassessed — accepted,
because it flags "we cannot model 60% of this utility" loudly
rather than emitting a confident number off 40% of supply. The
Colorado River is arguably more drought-stressed than the modelled
Owens tributaries, which makes the loud caveat the right
incentive.

## Thresholds (provisional)

Classification of `expected_deficit_total` (fraction of total
supply), in [`config/thresholds.yaml`](../../config/thresholds.yaml)
under `water_supply_drought.annual_runoff_deficit`:

| Band   | Total-supply deficit |
|--------|----------------------|
| low    | < 10%                |
| medium | 10-25%               |
| high   | ≥ 25%                |

These are **screening conventions**, not agency-derived cutoffs:
Block 9 (Q9.5) found that no California agency has codified any
SWE or runoff-deficit drought threshold, so there is no external
standard to calibrate against — the values are retained with a
re-stated basis rather than replaced. Impact-calibration against
the CDCR/DSH roadmaps (Q9.7) is a deferred document-review task.
See [`water_supply_drought_calibration.md`](water_supply_drought_calibration.md)
(issue R4, dev#94). They are a configuration, not a hardcode. Note the band
semantics interact with the B2 lower-bound property: a utility
whose modelled fraction is below 25% can never reach "high" on
this indicator, by construction — that is correct for a
total-supply expected-impact reading and must be read alongside
`modelled_fraction`.

## Model skill (KGE)

Noah-MP/VIC outputs are bias-calibrated per basin against
observed natural flow; the Kling-Gupta Efficiency is published
per basin (as GageID-keyed global attributes — see R2). No
additional bias-correction layer is added. Each result carries a
share-weighted-worst KGE band alongside the score. The four band
edges are **configuration, not hardcode** — they live in
`config/thresholds.yaml` under `water_supply_drought.kge_bands`,
each edge annotated with its citation (R10 dev#125):

| Band | Edge | Basis |
|---|---|---|
| **good** | KGE ≥ 0.5 | project convention; just above the post-calibration median (0.54, Su et al. 2024) |
| **marginal** | 0.3 ≤ KGE < 0.5 | 0.3 is Su et al. (2024)'s donor-basin regionalization-exclusion line |
| **weak** | −0.41 ≤ KGE < 0.3 | below that line but still beats mean-flow prediction |
| **poor** | KGE < −0.41 | fails the mean-flow benchmark (Su et al. 2024) — worse than predicting the long-term mean |
| **non-calibrated** | KGE = NaN | retained and flagged, never suppressed (Q9.3) |

The band is **a display annotation, never a filter**: Block 9
(Q9.2) found no CA agency KGE cutoff exists — the only published
western-US Noah-MP/VIC edges are Su et al. (2024, HESS 28:3079) —
so no band excludes a basin from the B2 sum. A rigid ≥ 0.5 gate
would drop roughly half of all Noah-MP basins and systematically
disadvantage arid and heavily managed basins (most of the
southern-interior supply). **Non-calibrated basins are retained
with a flag, never suppressed** (Q9.3, `non_calibrated_policy:
retain_with_flag`); Molin et al. (2023) quantify the cost at
~+38% predictive uncertainty / −17% NSE versus a calibrated basin
— still preferable to exclusion. The output is self-describing:
`kge_band_basis` records the convention that produced the band and
`attribution_caveats` carries that degradation figure whenever a
non-calibrated basin is in the mix. The worst modelled basin
drives the reported band (conservative), with the per-basin KGEs
and the worst-basin id carried in provenance (Q9.8 option b — a
qualitative band on the score, numeric KGE in metadata). Roughly
120/142 basins are calibrated (median KGE 0.52). The LOCA2-Hybrid Sierra precipitation high-bias inflates
runoff at some reservoir-inflow gauges (SHA, ORO ~40% over
observed); Block 9 (Q9.4) characterises this as within the
uncalibrated Noah-MP Sierra envelope (24-61%) and largely
calibration-remediable — **not** a LOCA2-specific artifact — so it
is carried as a `sierra_high_bias_gauges` provenance flag, not a
numeric correction. See
[`water_supply_drought_calibration.md`](water_supply_drought_calibration.md)
(Q9.2/Q9.4/Q9.8) and the dual-forcing sensitivity in R6 (dev#96).

## What the output surfaces

Every water-supply result carries, as first-class provenance
(not buried caveat text): `pwsid`, `utility_name`,
`modelled_fraction`, `unassessed_fraction` + the named
unassessed imports, `modelled_basins` (basin + share),
`per_basin_median_deficit` (option D), `kge_band` +
`kge_per_basin` + `kge_worst_basin`, `sabl_verified`,
`sabl_matched_by`, `uwmp_reference`, and `source_mix_caveat`.
When the utility draws groundwater, a parallel
`groundwater_fraction`, `groundwater_band` (worst-of across the
utility's groundwater sources), and per-source `groundwater_sources`
(B118 basin number + name + SGMA priority + band) are surfaced too —
a separate signal, never combined with the B2 headline (Q9.6).
Water-supply provenance never feeds LEED columns 5-7, which stay
detail-driven (per the repository's Tier 2 discipline).

### Why a facility is not assessed

A facility the framework cannot score carries a stable `na_reason`
code, a plain-language `na_reason_label`, and a coarse `na_group`
(`cal_resilience/water_supply/na_reasons.py`). Before this, a single
undifferentiated "not assessed" covered 58% of the statewide map. A
reader could not tell a boundary of the method from unfinished work,
so a half-blank map read as missing work (dev#347).

| group | code | meaning | share of state facilities* |
|---|---|---|---|
| mapping in progress | `wholesale_unresolved` | bought from another utility; seller not traced yet | 11.5% |
| | `no_b118_basin` | groundwater basin could not be identified | 8.9% |
| | `nonpotable_or_other` | supply mostly non-potable / unclassified | 1.9% |
| | `pending_review` | held for an expert call (register) | 0.6% |
| | `not_yet_curated` | sources not mapped yet | 0.1% |
| not covered by the model | `surface_no_gage` | local river/reservoir with no Noah-MP gage | 14.6% |
| | `imports_only` | SWP / CVP / Colorado imports | 4.8% |
| | `groundwater_minority` | groundwater is a minority; the rest unmodelled | — |
| | `groundwater_outside_basins` | wells outside every Bulletin 118 basin (mountain or fractured rock) | — |
| | `source_type_not_modelled` | spring or desalination supply | — |
| no reliable match | `no_service_area_match` | no service area within 500 m | 14.3% |
| | `suspect_match` | only a recycled-water or zero-population boundary covers the site | 0.0% |
| | `transient_noncommunity` | non-state seasonal/visitor system | 0.4% |
| | `no_source_data` | utility reported no source data | 0.3% |

\*Statewide SPI portfolio (26,207 facilities) through the live resolution
path, 2026-10-04, after the SABL potable-boundary fix (dev#277). 42.7% are
assessable.

For a utility with no curated source mix the code is resolved in this
order: the human **register** (`config/water_supply_not_assessable.yaml`)
→ suspect boundary → non-state transient system → the generated **reject
ledger** (`config/water_supply_unmapped_reasons.yaml`, built by
`scripts/build_unmapped_reasons.py` from the UWMP and eAR source sweeps)
→ `not_yet_curated`. The ledger records *current* state; re-run it after
each curation batch.

`no_b118_basin` and `groundwater_outside_basins` differ in kind. The first
is unfinished work: the utility pumps groundwater and the basin has not been
identified. The second is a measured boundary of the method: the SABL service
area overlaps no Bulletin 118 / SGMA basin at all, so the SGMA branch has no
band to give. It is recorded in the register, one entry per utility with the
overlay result, and only for systems whose wells are the supply; a system that
may be fed by springs or surface water stays `no_b118_basin` until checked.

**Overlapping service areas (dev#277).** When several SABL polygons
contain a facility, the matcher prefers a potable one: a recycled-water
distribution boundary or a system serving 0-1 people cannot be a
building's drinking supply. Previously overlaps resolved by file order;
308 facilities sat on such a boundary, every one inside a potable system
underneath, and 307 now score (Tuolumne Utilities District - Columbia,
San Bernardino City). The nearest-polygon fallback considers potable
boundaries only. A site covered *only* by a non-potable boundary keeps
that match and is reported `suspect_match`.

**Transient non-community systems (dev#279 decision 4, amended).** A
state-run transient system (park, rest area, CDFW station) is the
facility's own supply and is curated and scored normally. That covers
394 of the 414 transient-system facilities scored at the time of the
decision. Only *non-state* transient systems serving a state facility
are excluded.

### Drought at the facility vs drought at the water source

The local `drought` hazard (SPEI-12 at the building's LOCA2 cell) and
this hazard answer different questions about different places. A
utility's source watersheds or aquifer can be hundreds of kilometres
from the building. Their time basis also differs: surface B2 is an
end-of-century **projection**, while the groundwater SGMA band (~72% of
scored supply facilities) describes **current** conditions. The GeoJSON
therefore carries self-describing flat keys:
- `drought_at_facility` / `drought_at_facility_basis`
- `drought_at_water_source` / `drought_at_water_source_basis`
- `drought_at_water_source_horizon` (`end_century_projection` |
  `current_conditions`)
- `water_utility`, `water_sources`

A map should show them as two separate layers and label the supply
layer's horizon per point. No field combines or ranks the two. "High"
does not mean the same thing in the two columns (cross-hazard
consistency), and one is often a current band set against a 2070s
projection.

## Scope and limitations (v0.3)

- **Single indicator** (annual runoff deficit); SWE-percentile
  and soil-moisture indicators are deferred.
- **Imported water is unassessed**, not modelled — a structural
  limit of California-only hydrology. Reported as the
  `unassessed_fraction`.
- **Groundwater-dependent supply is a parallel signal, not a
  projection.** ~30% of California facilities depend partly on
  groundwater; SGMA basins (DWR Bulletin 118), not surface
  watersheds, are the relevant unit. A source flagged
  `kind: groundwater` in the mapping is assessed by the DWR SGMA
  basin-prioritization band (`dwr_sgma`) and surfaced as a separate
  `groundwater_*` block — a **static current-sustainability signal
  reported alongside, and deliberately never folded into, the B2
  runoff-deficit headline**, because aquifer storage is
  structurally distinct from surface runoff (see the calibration
  memo, Q9.6). There is no future groundwater-level projection —
  pumping decouples aquifer levels from climate. **A utility whose
  supply is *entirely* groundwater + imports (no modelled surface
  basin) is scored on the groundwater band as its headline
  ("groundwater-primary"):** the hazard's current/service-life score
  *is* the SGMA band, the B2 surface columns read `NA`, and a
  `water_supply_signal: groundwater_primary` marker distinguishes the
  row. This is the source-appropriate answer for the ~half of
  California's UWMP utilities that are groundwater-dominant (2026-07
  statewide sweep) — used *instead of* the surface headline, never
  blended with it. It requires the mapping's groundwater source to
  carry a real DWR Bulletin 118 basin number; resolving those from
  each utility's SABL service-area centroid is the draft-enrichment
  step that precedes promoting a batch of groundwater utilities. The
  groundwater-primary headline applies only when groundwater is the
  **largest single supply component** (a plurality guard); a utility
  dominated by unmodelled surface / wholesale / imports degrades
  rather than showing a groundwater band that would overstate
  coverage. **Adjudicated basins** (Water Code 10720.8) carry a "Very
  Low" SGMA priority only because they are SGMA-exempt — adjudication
  follows historical overdraft — so their band is floored at `medium`
  (`config/adjudicated_basins.yaml`), never `high` since they are
  actively court-managed.
- **Future-recharge proxy (the future signal for groundwater).** The SGMA
  band is *current* sustainability. Because no future groundwater-level
  projection exists, the **future** dimension is surfaced as a separate
  `future_recharge_band`: the ensemble-median change in **LOCA2
  precipitation** at the utility's SABL service-area centroid, service-life
  horizon vs the 1961-1990 baseline (a drier future → higher band). The change
  is computed **per GCM member** — each future run against its own historical
  baseline, aligned on the members common to both runs (the historical and
  scenario ensembles carry different member counts) — and the median is taken
  across members, so the signal is not diluted by ratioing two non-corresponding
  ensemble medians. It is the
  future analog of the surface runoff deficit, reported **alongside — never
  blended with — the current SGMA band**, and degrades to `NA` when
  cal_adapt/LOCA2 is unreachable (so groundwater-primary still scores on the
  SGMA band offline). It is a **precipitation-based screening proxy**: recharge
  also depends on warming-driven evapotranspiration, so a **P−PET (aridity)
  refinement** is the documented next increment. Provisional band cutoffs
  (≥10% drier = high, 3-10% = medium) are screening conventions.
- **Groundwater corroboration (observed decline + subsidence).** **Switched off since
  2026-12-03; see the note below.** The SGMA
  priority band is a *management designation*; two independent **Pattern-C
  observed-evidence** layers corroborate it against measured reality (R8 dev#105).
  (1) **Observed groundwater-level decline** — the multi-year slope of measured
  groundwater elevation (CNRA periodic groundwater-level measurements), wells
  spatially assigned to their B118 basin and aggregated to a per-basin trend.
  (2) **Land subsidence** — the InSAR vertical-displacement rate (DWR TRE
  ALTAMIRA), the physical fingerprint of overdraft. When **either** signal
  crosses a screening threshold, it **escalates** the SGMA band by one step
  (`high` is the ceiling). Corroboration is **one-directional — it only ever
  raises the band, never lowers it**: a benign SGMA designation with steep
  measured decline or active subsidence understates risk, whereas the reverse (a
  `high` basin whose monitoring wells are momentarily stable) does not make the
  basin safe. The two are combined by **OR** (escalate if *either* is high) so
  the corroboration stays tail-safe, matching the worst-of posture used across
  the groundwater block. Both are surfaced as separate `gw_level_trend_*` and
  `subsidence_*` provenance fields, with `gw_corroboration_escalated` and the
  pre-corroboration band recorded, and both degrade to `NA` offline (the SGMA
  band still scores). The escalation thresholds (sustained decline ≥ 2 ft/yr;
  subsidence ≥ ~0.1 ft/yr) are **provisional screening conventions** pending
  calibration — consistent with the no-codified-CA-threshold finding for the
  surface indicator (Block 9). The 21 **critically-overdrafted** basins are
  already `high` under SGMA priority, so this layer chiefly re-rates the
  Medium/Low basins where observed stress has outrun the 2019 designation.

  > **Note (2026-12-03): the corroboration step has never run in a statewide
  > run.** Its caches were not provisioned on the run host, so through
  > statewide-run-018 every groundwater band was the raw SGMA band (all 8,137
  > groundwater rows of run 018 carry `gw_corroboration_escalated: false` and
  > null trends), while each record's method text said the band was
  > corroborated. The step is now behind a switch,
  > `water_supply_drought.groundwater_corroboration` in
  > `config/thresholds.yaml`, **off** by default, and every record carries
  > `gw_corroboration`: `off`, `ran` or `caches_absent`. Two questions stand
  > before it is switched on: (1) the decline statistic is the slope of a
  > pooled cross-well annual median, which mixes wells that enter and leave
  > the record (cached slopes span −30.8 to +57.5 ft/yr; 50 of 224 basins
  > cross the 2 ft/yr threshold); (2) escalation can lift an adjudicated basin
  > to `high`, which the floor above says it never reaches.
- **Provisional thresholds and allocation shares** (R4/R3).
- **`ca_material: true` as of the v0.3 release.** The offline
  caches and Block-9 thresholds have landed, so the hazard is a
  default LEED workbook row. A default run that lacks the offline
  caches cleanly *skips* water-supply (recorded in
  `skipped_hazards`) rather than making live calls; it stays
  reachable via `--hazard water_supply_drought` regardless.

## Curation decisions for the remaining utilities (December 2026)

Four decisions for water-source mapping part 2. The curation itself (config entries) follows in that work; each entry will cite the decision here. Each decision states when it should be revisited.

### 1. Sonoma Water (Russian River): Dry Creek inflow as a Lake Sonoma proxy

**Who:** seven utilities that buy Sonoma Water's Russian River supply: Valley of the Moon WD, North Marin WD, Santa Rosa, Sonoma, Petaluma, Rohnert Park and Windsor WD. They are now `wholesale_unresolved`.

**Decision:** the Russian River share of each buyer's supply is scored on USGS 11464500, Dry Creek near Cloverdale. That is the inflow to Lake Sonoma above Warm Springs Dam and is in the Noah-MP set (calibrated, KGE 0.66, `good` band). Every entry says in `source_mix_caveat` that the basin is a proxy and that Lake Mendocino is not modelled.

**Amended when applied (2026-12-25):** the decision first left a Lake Mendocino share in `unassessed_fraction`. No source splits Sonoma Water's supply between the two reservoirs: its UWMP 2020 (Table 6-8 Wholesale) reports one Russian River surface total, 43,959 AF, plus 774 AF of its own wells. Rather than estimate a split, the whole Russian River share uses the proxy. Lake Sonoma sits on Dry Creek above Sonoma Water's intakes on the lower river; Lake Mendocino's releases mainly carry the upper river. The proxy therefore stands for the Russian River supply, and Lake Mendocino is named as the part it does not see. Local groundwater (Sonoma Valley 2-002.02, Santa Rosa Plain 1-055.01, Petaluma Valley 2-001) goes to the SGMA branch; recycled and local surface water stay unassessed.

**Why:** the indicator measures the climate signal in runoff, and the inflow carries it. Reservoir operations, carry-over storage and the Eel River imports into Lake Mendocino are not modelled, as for every other basin here. The KGE is lower than the main Sierra gages' (0.76–0.81) but well inside `good`.

**Alternatives considered:** a documented gap (`surface_no_gage`), which leaves the seven unscored; or the same proxy marked as temporary. The proxy is not temporary in itself, but the triggers below apply.

**Revisit when:**
- a gage on the Russian River itself, Lake Sonoma or Lake Mendocino joins the Noah-MP basin set: replace the proxy with it;
- the Eel River diversions into Lake Mendocino end or shrink. The Potter Valley Project that makes them is being decommissioned, and a replacement diversion has been proposed. Lake Mendocino would then depend more on local runoff, which changes how the shares split;
- a new data release drops Dry Creek's KGE below 0.3, or the B2 validation (R5) finds its deficit does not follow Sonoma Water's shortage years: return to a documented gap;
- a new UWMP changes the Russian River share of any of the seven;
- Sonoma Water publishes deliveries by reservoir: split the share and leave Lake Mendocino's part unassessed.

### 2. Placer County Water Agency: Folsom share only

**Who:** PCWA Foothill (about 93k residents), Auburn/Bowman, Colfax, Alta and Monte Vista. Most of their water is PG&E Drum-Spaulding canal water from the South Yuba and Bear rivers. Foothill also takes Middle Fork American water, about 38% of PCWA's supply. The UWMP gives one agency-wide split, so that split is applied to Foothill.

**Decision:** Foothill's Middle Fork American share is scored on FOL. The PG&E share, about 60%, goes to `unassessed_fraction`, named as Drum-Spaulding water. Auburn/Bowman, Colfax, Alta and Monte Vista, which depend on PG&E water alone, become `surface_no_gage`. As with every partly modelled utility, the raw shares make Foothill's score a lower bound on its supply risk.

**Why:** FOL is a direct match for the American River water. YRS (Yuba River near Smartsville) is downstream of the North, Middle and South forks together; it is the same snowpack region but not the catchment Drum-Spaulding draws from. Using it would be the loosest proxy in the mapping.

**Alternatives considered:** YRS as a proxy for the PG&E share (weaker basis); leaving all four as gaps (Foothill's American River share is real and modelled, so that loses information).

**Revisit when:**
- a South Yuba or Bear River gage joins the Noah-MP set: use it for the PG&E share;
- a check against observed Lake Spaulding / Drum-Spaulding inflow (CDEC) shows YRS deficits track them closely, year by year: YRS can then stand in, with the caveat;
- PCWA's UWMP changes the PG&E share, or its PG&E supply agreements change.

### 3. Held systems: springs and desalination are a separate reason

**Who:** five systems held in part 1. Mt. Shasta and Dunsmuir are supplied by springs. Santa Catalina's supply is desalination plus wells. Running Springs and Mammoth CWD may be partly surface water.

**Decision:** a new not-modelled reason, `source_type_not_modelled` ("spring or desalination supply; neither is in the model"), for Mt. Shasta, Dunsmuir and Santa Catalina. Running Springs and Mammoth CWD were checked against their eAR and UWMP: wells are the main supply of both (65% and 91%) and neither service area overlaps a Bulletin 118 basin, so both are `groundwater_outside_basins`. Running Springs' purchased share is State Water Project water.

**Why:** `groundwater_outside_basins` means wells in rock where SGMA has no band. Springs and desalination are different sources, and putting them under that reason would misreport what supplies them.

**Alternatives considered:** apply `groundwater_outside_basins` to all five (quick, but wrong for three); keep all five held (honest, but leaves an open `pending_review` with no path).

**Revisit when:**
- a spring-flow or recharge indicator that covers fractured-rock aquifers is added (the future-recharge proxy above is a candidate): springs could then be scored on it;
- an eAR or UWMP shows a system's source mix has changed.

### 4. Compound fire-weather bands keep the building-location baseline

Recorded here with the others; the authoritative text is in [`wildfire_methodology.md`](wildfire_methodology.md) ("Baseline for the bands: building locations, not all land").

## Follow-up work

The v0.3 tracking issue is **dev#98**. Open items:

- **R1 (dev#91, resolved)** — canonical GageID list + Owens
  subbasin naming (the calibrated Owens set is the `Mtn*`
  reaches; there is no `OwensRiver`).
- **R2 (dev#92, resolved)** — KGE/Calibrated read path (GageID-keyed
  JSON global attrs) + empty in-file units (carried in the
  adapter's `VARIABLE_UNITS` from the CEC output-description PDF).
- **R3 (dev#93)** — UWMP → basin + allocation-share mapping: the
  substantive data-assembly task. Largely delivered statewide: the
  231-utility groundwater-primary batch (SGMA B118) and the surface
  crosswalk (proposal 0009, dev#135 — 51 utilities score on surface B2,
  from 3). Remaining unmapped supply is documented as structural
  gaps (unnamed wholesale, PG&E multi-source, coverage-gap rivers),
  surfaced as `unassessed`. See proposal 0009's coverage accounting.
- **R4 (dev#94)** — threshold calibration (Block 9 Q9.5) replacing
  the provisional cutoffs.
- **R5 (dev#95)** — validate B2 vs A/B1/C empirically; source,
  date, and version the per-utility allocation fractions; decide
  whether to also surface the B1 conditional number.
- **R6 (dev#96)** — basin-axis identity across all GCMs +
  LOCA2-vs-WRF dual-forcing sensitivity (Q9.4).
- **R7 (dev#97)** — imported supply (Colorado/SWP) surfacing +
  sub-SABL small-system fallback (DWR i07); the currently-blocked
  live SABL endpoint (Incapsula) to be resolved when building the
  offline SABL cache.

- **R8 (dev#105)** — groundwater branch. The DWR SGMA adapter and
  its wiring into the hazard as a **parallel `groundwater_*`
  block** (resolved by B118 basin number, never folded into B2)
  have landed. Remaining: a groundwater-primary output row for
  utilities with no modelled surface basin, and the corroborating
  Pattern-C layers (observed GW-level decline, InSAR subsidence).

  The Noah-MP `SOIL_M` recharge overlay (dev#163) is **deferred, not
  dropped.** It cannot be computed: groundwater sources are keyed by
  DWR Bulletin 118 basin number and `SOIL_M` by Noah-MP GageID, no
  crosswalk exists, and none can be derived — `Summarized_Basins.nc`
  carries only `GageID` and `Time`, with no coordinates, area or
  geometry of any kind. Reading `SOIL_M` at a utility's own modelled
  surface basins instead would cover 19 of 250 groundwater utilities
  (7.6%); the other 231 have no modelled surface basin at all, and
  those are exactly the groundwater-primary ones whose entire headline
  is the groundwater band. A crosswalk needs Noah-MP basin polygons
  from the upstream product. See
  [`../contributor_research/soil_moisture_recharge_overlay_recon.md`](../contributor_research/soil_moisture_recharge_overlay_recon.md)
  — which also records that `SOIL_M_Integrated`, not
  `SOIL_M_Top_Layer`, is the right variable once the join exists,
  because recharge is water passing below the root zone.

v0.4+ directions: April-1 SWE percentile + soil-moisture
indicators; weighted multi-source share-uncertainty propagation;
groundwater-primary output row + Pattern-C GW overlays (R8);
CalSim-based import modelling.

## References

- Proposal 0007 — Water supply drought (v0.3),
  `docs/proposals/0007-water-supply-attribution.md`.
- California Energy Commission 5th Climate Change Assessment —
  Noah-MP/VIC hybrid hydrology (basin-aggregated), CEC 3 km.
- SWRCB Division of Drinking Water — State Drinking Water System
  Area Boundaries Layer (SABL).
- Gupta, H. V., et al. (2009). Decomposition of the mean squared
  error and NSE performance criteria (Kling-Gupta Efficiency).
  *Journal of Hydrology*.
- Individual utility Urban Water Management Plans (2020/2025),
  cited per entry in `config/water_supply_sources.yaml`.
