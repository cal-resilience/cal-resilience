# Block 9 — water-supply drought methodology: research synthesis and verdicts

> **Superseded / historical research record (2026-07-28).** This is the Block 9
> research *synthesis* — the evidence base behind the water-supply calibration
> decisions. The **operative** verdicts now live in
> [`docs/methods/water_supply_drought_calibration.md`](../methods/water_supply_drought_calibration.md),
> and the supplier-name crosswalk this memo recommends (Q9.7) shipped as
> [proposal 0009](../proposals/0009-surface-source-crosswalk.md) plus the
> SGMA-B118 / Noah-MP mapping (231 groundwater + 51 surface utilities). A few
> verdicts were refined in implementation: KGE bands shipped as **descriptive
> ≥0.5 / ≥0.0** bands (not the −0.41/0.3 re-anchoring proposed here), and the
> provisional thresholds shipped as **"screening conventions"** (not
> "literature-informed"). Read this for the *why* (the graded evidence); read the
> calibration memo for the operative *what*.

| | |
|---|---|
| Status | **Superseded** — evidence base for `water_supply_drought_calibration.md`; verdicts implemented via proposal 0009 (see banner) |
| Date | 2026-07-26 |
| Inputs | 8 Elicit systematic-review reports (Q9.1–Q9.8, run 2026-07-26); 2023 CDCR Sustainability Roadmap; 2024-25 DSH Sustainability Roadmap |
| Resolves | The `[BLOCK 9 Q9.x VERDICT PENDING]` markers in [proposal 0007](../proposals/0007-water-supply-attribution.md) |
| Feeds | [`docs/methods/water_supply_drought.md`](../methods/water_supply_drought.md), `config/thresholds.yaml`, `config/water_supply_sources.yaml`, `cal_resilience/hazards/water_supply.py` |
| Tracking | dev#98; research issues dev#93–dev#97, dev#105, dev#106, dev#125 |

---

## For the implementer

Everything needed to start building. The verdicts below the fold are the
justification; this section is the work order.

**Do not start until the verdicts are reviewed.** They are proposals until an
owner signs off — several change published methodology.

### Kickoff prompt

Self-contained; paste into a fresh implementation session.

```
Implement the Block 9 water-supply drought verdicts in the cal-resilience repo.

Read docs/contributor_research/water_supply_drought_methodology_block_9.md
first — it records eight methodology verdicts (Q9.1-Q9.8) and, for each, the
exact config/code/docs change to make. Its "For the implementer" section has
the ordered issue list; work them in that order, because the dependencies are
real (threshold calibration re-founds the numeric frame everything else
references, and the water_supply_sources.yaml schema change must land before
that file is scaled from 7 to 50-80 entries or every row gets rewritten).

Work ONE issue at a time. For each:
  1. git fetch, branch off latest origin/main (other automation is active on
     this repo — rebase rather than collide).
  2. Read the issue body with `gh issue view <N>` and the memo's verdict
     section for the Q9.x it implements. Follow the memo's "Fix" paragraph —
     it names the specific files, config keys, and provenance fields.
  3. Verdicts land as CONFIGURATION, not hardcoded values. Thresholds and band
     edges belong in config/thresholds.yaml with their citation in a comment;
     the memo is explicit about which magic numbers currently in
     cal_resilience/hazards/water_supply.py must move out.
  4. Add tests. Existing water-supply tests are in tests/test_hazard_water_supply.py,
     tests/test_water_supply_output.py, tests/test_data_source_noah_mp_basins.py.
  5. Run the suite and the pre-commit hooks before committing.
  6. Open a PR whose body says "Closes #<N>" when the issue's acceptance
     criteria are fully met, or "Refs #<N>" when the work only advances it.
     The memo's issue-closure table says which is which — do not claim a close
     the acceptance criteria do not support.

Commit messages, PR titles, PR bodies, and issue comments must be
attribution-free: no tool credit, no co-author trailers, no generated-with
lines. A commit-msg hook enforces this for commits but does not see PR bodies.

Do not merge anything. Open the PR and stop.
```

### Ordered issue build list

Order is dependency-driven, not effort-driven. Step numbers refer to the
implementation plan in [Synthesis](#ordered-implementation-plan).

| # | Issue | Implements | What lands | Outcome |
|---|---|---|---|---|
| 1 | **dev#94** (R4) | Q9.5, Q9.4 | Re-found `config/thresholds.yaml`: drop the "PROVISIONAL pending Block 9" label, add `april1_swe_percentile` (30th-pctl anchor), add `forcing_sensitivity.divergence_flag_threshold` | **Closes dev#94** |
| 2 | **dev#125** (R10) | Q9.2, Q9.3 | Move `_kge_band` out of `water_supply.py:409-417` into config as 4 bands (−0.41 / 0.3 / 0.5); add `non_calibrated_policy: retain_with_flag`; add `attribution_caveats` + `kge_band_basis` provenance | **Closes dev#125**. Sequence after dev#94 — same config block |
| 3 | **dev#93** (R3, schema half) | Q9.6 | Add `supply_type` to `water_supply_sources.yaml` + `SourceMapping` + loader enum validation; `supply_type_mix` provenance | Advances dev#93; **unblocks dev#112** |
| 4 | **dev#93** (R3, crosswalk half) | Q9.7 | Add the five DSH supplier PWSes; test that SABL → PWSID resolves each DSH hospital to its roadmap-named supplier, and DSH-A/CCI to a groundwater fraction | Advances dev#93 |
| 5 | **dev#97** (R7) | Q9.8 | Workbook row renders score + qualitative band + `unassessed_fraction`; numeric KGE to a model-skill note; full `kge_per_basin` to CSV/GeoJSON | Closes the surfacing half of dev#97 |
| 6 | **dev#96** (R6) | Q9.4 | Basin-axis identity across all GCMs; quantify LOCA2-vs-WRF divergence; set the flag threshold from measurement. **Parallel-safe — start any time; the only item needing the full ~70 GB cache** | **Closes dev#96** |
| 7 | **dev#95** (R5) | Q9.1 | `_share_sensitivity()` + `share_sensitivity_range` provenance. Needs real shares from dev#93 | **Closes dev#95** |
| 8 | **dev#112** (A5) | Q9.6 | Scale `water_supply_sources.yaml` to the full portfolio — **only after step 3** | — |

Not build steps: **dev#105** (R8) and **dev#106** (R9) should be re-labelled from
`priority-low` to `priority-medium` — Q9.6 establishes that groundwater and
imported fractions are structurally uncovered by both SPEI-12 and the runoff
deficit, and Q9.7 found two portfolio facilities already in
critically-overdrafted basins. Both remain v0.4.

### Pointers

| What | Path |
|---|---|
| This memo | `docs/contributor_research/water_supply_drought_methodology_block_9.md` |
| Threshold and band config (verdicts land here) | `config/thresholds.yaml` |
| PWSID → basin mapping and shares | `config/water_supply_sources.yaml` |
| Hazard implementation | `cal_resilience/hazards/water_supply.py` |
| The proposal these verdicts resolve | `docs/proposals/0007-water-supply-attribution.md` |
| Operative methods memo (update alongside every fix) | `docs/methods/water_supply_drought.md` |

The eight source reports are **working-side material and are not published in
this repository** — they are maintainer-held research artifacts (Elicit
systematic-review reports) that sit outside the publish gate. They are listed
here for provenance; request them from the maintainer to re-check a specific
verdict's evidence:

- Q9.1 — multi-source attribution
- Q9.2 — KGE threshold
- Q9.3 — non-calibrated basins
- Q9.4 — LOCA2 Sierra bias
- Q9.5 — threshold calibration
- Q9.6 — compound drought scoring
- Q9.7 — CDCR/DSH crosswalk
- Q9.8 — model skill metadata

Q9.7's verdict is **not** derived from its report, which is a null result. It
rests on two public California documents — the **2023 CDCR** and **2024-25 DSH
Sustainability Roadmaps** — which you can read directly to verify it.

---

Block 9 returned an unusually high proportion of **null results**. That is a
finding, not a failure — three questions asked whether a codified agency or
industry convention exists, and in each case it does not. Where a verdict rests on
absence of evidence, it is labelled as such.

| Question | Evidence base | Confidence |
|---|---|---|
| Q9.1 multi-source attribution | 80 sources; no direct method, strong indirect | Medium-high |
| Q9.2 KGE threshold | 6 sources (494 screened out); **null on the agency question** | Medium |
| Q9.3 non-calibrated basins | 80 sources; unanimous direction | High |
| Q9.4 LOCA2 Sierra bias | 80 sources; strong component evidence | High |
| Q9.5 threshold calibration | 34 sources; **null on the agency question** | High on the null; low-medium on our cutoffs |
| Q9.6 compound scoring | 80 sources; conditional but consistent | High |
| Q9.7 CDCR/DSH crosswalk | **Literature null**; verdict from primary documents only | High (falsification); medium (scope) |
| Q9.8 model-skill metadata | Survey + one controlled experiment | High |

---

## Q9.1 — Multi-source attribution

**Question.** How does published practice collapse multi-source attribution into a
facility-level drought score, and when is single-primary simplification acceptable?

**Findings.** Across 80 sources (1987–2026), **no published methodology exists**
for weighting a utility's source-basin drought conditions by allocation share into
one facility score; the field solves the adjacent problem through
simulation-optimization (CALFEWS, WaterPaths, CALVIN). Portfolio theory supplies
the central objection: Kidson et al. (2009) show Southern California reliability is
sensitive to portfolio composition and inter-source hydrological correlation, and
Wolff (2008) shows correlation structure fundamentally alters combined reliability
— so scoring sources independently and weighting by share "would ignore
diversification benefits or correlation penalties."

Two partial analogs exist, and both weight by share: Gonzales & Ajami (2015)
compute a sustainability index for the Hetch Hetchy Regional Water System from
agency scores **weighted by fraction of total regional demand**, and Zaniolo et al.
(2017) note the Spanish state drought index is a weighted mean of 12 partial
indices using **demand-class weights**. Lyle et al. (2025) build the closest
facility-level analog — a hazard index for 42,786 US drinking-water utilities — but
by equal-weighting seven normalized indicators, not by source attribution.

On simplification the report is directional: single-primary is defensible where one
source is an overwhelming majority (Tucson at >60% Colorado River, Park &
Bayraksan 2020; Becher et al. 2022's surface-water-only Jamaica assumption) and the
purpose is coarse screening. It is not defensible for diversified portfolios — the
counterexample is Phoenix at four sources spanning 7–40% of supply (Rushforth et
al. 2020). The cautionary case is Lv et al. (2026): basin-scale reliability stayed
stable (0.833–0.853) while node-level results showed strong spatial heterogeneity,
so aggregate metrics mask point-specific vulnerabilities.

**VERDICT — keep B2, reject proposal 0007's original single-primary default, add an
explicit correlation caveat. Confidence: medium-high.**

Share-weighting beats single-primary for any utility that is not overwhelmingly
single-sourced. Our pilot set straddles exactly the boundary the literature draws:
SFPUC at 0.97 Tuolumne would pass the "overwhelming majority" test, LADWP at 0.40
modelled Owens against 0.60 Colorado/SWP emphatically would not. One rule must
serve both, and B2 does. The shipped B1 conditional companion and the option-D
per-basin rows answer the aggregate-masking warning.

Confidence stops at medium-high because the specific B2 formula has no published
validation — a defensible construction, not a replicated method — and the report
names exactly what a linear weighted sum discards. Its recommendation for analysts
in our position is to use the Gonzales & Ajami template "but supplement this with
sensitivity analysis to bound the errors introduced by ignoring source correlations
and system operating rules." We do not have that supplement.

**Resolves.** Proposal 0007 line 98 (`secondary_basins` weighted vs caveat) and the
deferral at line 115 — multi-source weighting is no longer v0.4 work.

**Issues.** Advances **dev#95 (R5)**: open question 1 is answered (B2 headline, B1
labelled conditional). Question 2 (share provenance) is untouched by the literature
and stays with **dev#93 (R3)**; question 3 defers to v0.4.

**Fix.** `config/thresholds.yaml` → `water_supply_drought.share_sensitivity` with a
perturbation delta (proposed ±0.10 absolute per modelled share, renormalized
against the unassessed fraction). `water_supply.py` → `_share_sensitivity()` helper
plus provenance keys `share_sensitivity_range` and `attribution_caveats`, naming
inter-basin correlation and operating rules as un-modelled. Methods memo →
"Alternatives considered" gains the Gonzales & Ajami / Zaniolo precedent and the
Kidson/Wolff objection, so B2 reads as literature-sited rather than self-asserted.

---

## Q9.2 — KGE threshold for acceptable model skill

**Question.** Is KGE ≥ 0.5 the operational cutoff in DWR / CDFW / California
academic hydrology, and how should marginal versus negative-KGE basins be handled?

**Findings.** Thin — 500 screened, 6 included. The answer as posed is **no**. No
source identifies KGE ≥ 0.5, or any value, as a conventional operational cutoff,
and none attributes a KGE-based acceptance criterion to DWR, CDFW, or California
academic hydrology. Two usable numbers, both from Su et al. (2024), the directly
analogous western-US Noah-MP/VIC calibration study: **KGE > −0.41**, the benchmark
for improving on mean-flow prediction (a statistical floor, not an acceptance
criterion), and **KGE < 0.3**, a donor-basin regionalization exclusion since
transferring parameters from poor basins degrades predictions elsewhere.

Su et al. also report **post-calibration median KGE of 0.54 for Noah-MP** (0.70
VIC) against a pre-calibration median of 0.22. The Cal-Adapt product we consume
publishes a median of 0.52 across 142 basins — statistically indistinguishable from
the published western-US Noah-MP benchmark. Our data source is in family with the
literature, which belongs in the methods memo.

The corollary matters: a rigid ≥ 0.5 gate would exclude roughly half of all
Noah-MP basins, and achievable KGE is strongly modulated by precipitation, runoff
ratio, elevation and aridity (Su et al. 2024), reservoir management intensity
(Knowles & Cronkite-Ratcliff 2018), and snow dominance (Basijokaite & Kelleher
2021). A universal threshold systematically disadvantages arid, high-elevation and
heavily managed basins — most of California's southern and interior supply.

**VERDICT — retain a banded display, re-anchor the edges on published values, never
use the band as a scoring gate. Confidence: medium.**

The current implementation (`water_supply.py:409–417`) bands at ≥ 0.5 / ≥ 0.0 /
< 0. The 0.5 edge survives as a *display* convention, explicitly labelled a project
convention rather than an agency standard. The **0.0 edge has no published basis** —
the published mean-flow floor is −0.41.

| Band | Edge | Basis |
|---|---|---|
| good | ≥ 0.5 | project convention; just above the published Noah-MP post-calibration median (0.54) |
| marginal | 0.3 – 0.5 | 0.3 is Su et al. (2024)'s regionalization-exclusion line |
| weak | −0.41 – 0.3 | below that line but still beats mean-flow prediction |
| poor | < −0.41 | fails the mean-flow benchmark (Su et al. 2024) |
| non-calibrated | NaN | see Q9.3 |

Confidence is medium because −0.41 and 0.3 both come from a single study. It is the
right study, but it is one.

**Resolves.** Proposal 0007 line 109, jointly with Q9.3 and Q9.8.

**Issues.** Implemented by **dev#125 (R10)**, filed for this verdict jointly with
Q9.3; informs **dev#98**. Sequence dev#125 after dev#94 — both rewrite the same
`water_supply_drought` block in `config/thresholds.yaml`.

**Fix.** Move `_kge_band` out of `water_supply.py` into `config/thresholds.yaml`
under `water_supply_drought.kge_bands`, each edge carrying its citation — verdicts
land as config, not hardcode. Add provenance key `kge_band_basis`. Methods memo
§Model skill states explicitly that the band is a **display annotation, never a
filter**: no basin is excluded from scoring on KGE.

---

## Q9.3 — Non-calibrated descriptive-only basins

**Question.** Exclude the 22 of 142 non-calibrated basins, retain with
low-confidence flags, or interpolate from calibrated neighbours?

**Findings.** 80 sources, unanimous: **no study recommends exclusion as a primary
strategy.** Standard practice is donor-basin parameter transfer selected by
*hydrologic feature similarity* rather than spatial proximity — the approach Bass
et al. (2022) use to extend Noah-MP calibration across the western US and Troy et
al. (2008) use for VIC across 1,130 CONUS cells.

Molin et al. (2023) quantify the penalty: switching from observed to regionalized
streamflow signatures raises predictive uncertainty by roughly **38%** and worsens
deterministic NSE by **17%** — yet posterior uncertainty under regionalization
remains *lower* than uncalibrated prior uncertainty. Retention is statistically
preferable to exclusion, always.

The qualification is aridity. Patil & Stieglitz (2011) find NSE below 0.3 for most
drier western catchments regardless of regionalization quality; Levin & Farmer
(2020) find 95% intervals undercover observed flows by up to **17%** in arid
regions against near-nominal coverage in the Pacific Northwest; Yang et al. (2018)
find VIC performance stays poor in arid regions even after calibration, from model
structural and forcing deficiencies no regionalization overcomes. The 22 basins
should therefore not receive uniform treatment — flag strength should scale with
aridity. The report adds a second argument for retention: exclusion creates spatial
gaps that are themselves artifacts, particularly if the basins cluster.

**VERDICT — retain all 22 with an explicit low-confidence flag; never exclude; do
not build our own regionalization layer. Confidence: high.**

One nuance the report does not draw and we must: the donor-basin regionalization it
recommends is a **producer-side** activity — Bass et al. (2022) *is* the upstream
product's own method. Cal-resilience is downstream and consumes calibrated outputs.
A second regionalization layer here would contradict proposal 0007's "no additional
bias correction layer" commitment and double-count the producer's transfer. What we
owe users is the flag plus a **quantified** degradation statement, per the report's
own recommendation to communicate uncertainty quantitatively: the ~17–38% band from
Molin et al. (2023) is that number.

This settles proposal 0007 line 267's open choice ("suppressed or rendered with
strongest caveat"): **rendered, not suppressed.**

**Resolves.** Proposal 0007 lines 109 and 267.

**Issues.** Implemented by **dev#125 (R10)** — the `non_calibrated_policy` half —
jointly with Q9.2; informs **dev#98**. Aridity-scaled flags need a per-basin aridity attribute
the Noah-MP adapter does not expose — a new sub-task, most naturally under **dev#96
(R6)** alongside the basin-axis inspection work.

**Fix.** `config/thresholds.yaml` → `water_supply_drought.non_calibrated_policy:
retain_with_flag`, making the choice auditable configuration. `water_supply.py` →
`_kge_summary` already maps `None` to `non-calibrated` with the worst basin driving
the band; keep it, and carry the Molin degradation figure in the caveat text.
Methods memo §Model skill → retain-not-exclude rationale, the 17–38% figure, the
arid-basin caveat.

---

## Q9.4 — LOCA2-Hybrid Sierra runoff bias

**Question.** Is the ~40% runoff over-prediction at SHA and ORO a LOCA2-Hybrid
artifact, a calibration artifact, or genuine model bias — and what brackets it?

**Findings.** No published study evaluates LOCA2-Hybrid as forcing to Noah-MP at
SHA or ORO, so the bias cannot be attributed to a single characterized artifact.
But 40% sits squarely inside the documented envelope for **uncalibrated or
default-parameterized** Noah-MP in the Sierra. Holtzman et al. (2020) report a
**median runoff bias of 61%** across nine Sierra reservoirs *including Shasta and
Oroville* under default WRF/Noah-MP, reduced to **21%** by Sierra-specific
microphysics and subsurface-runoff modifications; Bass et al. (2022) report
western-US pre-calibration bias of **24.2%**, reduced to **4.4%** after calibration.

Mechanisms are documented: windward orographic precipitation over-prediction
(Rahimi et al. 2022 attribute a WRF 3 km Sierra wet bias to amplified integrated
vapour transport; Caldwell et al. 2009 locate it in processes internal to WRF), and
Noah-MP snow deficiencies — snow disappearing ~35 days early, SWE reduced 9–16%
(Abolafia-Rosenzweig et al. 2026).

The report supports the dual-forcing arm **but says it is not sufficient alone**,
for two specific reasons. Xu et al. (2023) find subgrid-scale physics drives **26%**
of discharge variance against only **6%** from forcing choice — a forcing-only
comparison probes the smaller term. And the arms may not bracket symmetrically:
WRF-based products over-predict windward Sierra precipitation while some statistical
products *under*-estimate mountain precipitation by **17–39%** (Wrzesien et al.
2019). The report's decomposition estimate is ~10–20% forcing over-prediction plus
~10–20% uncalibrated model response.

**VERDICT — run the dual-forcing arm as planned, but reclassify it as a
forcing-spread diagnostic, not an uncertainty bracket. Confidence: high.**

Proposal 0007 §LOCA2-vs-WRF currently frames the comparison as bracketing
uncertainty. The report falsifies that framing on both counts. The R6 deliverable
stands; its interpretation changes.

A second point belongs in the methods memo and is materially reassuring. Our
indicator is not a runoff *level* — it is a fractional **deficit**, the ratio of
horizon mean to baseline mean computed from the same forcing and parameter set
(`water_supply.py:304–329`). A multiplicative, time-stationary precipitation or
parameter bias therefore divides out: a 40% level bias does not propagate to a 40%
error in the deficit. What survives is **non-stationary** bias — snow-ablation
timing that itself shifts with warming, for instance — and that is precisely what
the dual-forcing arm should be scoped to probe. The argument is standard
delta-method reasoning and physically sound, but unverified for these basins; the
R6 run is its verification, and the memo should say so.

Physics-ensemble experiments and SNOTEL-informed precipitation bias correction —
the report's other two augmentations — are **producer-side** and permanently out of
cal-resilience scope. Record them as such, not as backlog.

**Resolves.** Proposal 0007 §LOCA2-vs-WRF dual-forcing sensitivity and the Q9.4
open question at line 283.

**Issues.** Advances **dev#96 (R6)** but cannot close it: both acceptance criteria are
empirical runs.

**Fix.** `config/thresholds.yaml` →
`water_supply_drought.forcing_sensitivity.divergence_flag_threshold` (proposal
0007's >25% mean annual runoff, retained provisionally pending the R6 measurement).
`water_supply.py` → provenance keys `forcing_arm`, `forcing_arms_compared`,
`forcing_sensitivity_flag`. Methods memo → new "Forcing bias and why the deficit is
robust to it" subsection with the Holtzman/Bass numbers, the Xu variance split, and
the ratio-cancellation argument plus its caveat. Proposal 0007 → reword "bracket"
to "characterize the forcing spread".

---

## Q9.5 — Threshold calibration

**Question.** What April-1 SWE percentile and runoff deficit cutoffs are
conventional in California agency drought-stage declarations?

**Findings.** A clean **null result**. Across 34 sources (1990–2025), no study
documents April-1 SWE percentile or annual runoff deficit cutoffs formally adopted
by DWR, CDFW, or the Department of Conservation. Roos (1996) is the only source
describing how California declares drought — a "relatively simple definition
incorporating reservoir storage and unimpaired runoff" — but the numeric criteria
are not in the published record. The report judges that they live in executive
proclamations and internal guidance, and that their absence "may reflect genuine
hydrologic complexity rather than a simple gap in documentation."

Research-proposed thresholds exist but do not converge:

| Cutoff | Variable | Source |
|---|---|---|
| below 15th percentile, April–July volume | streamflow | Modi et al. (2022) |
| below 20th percentile monthly / 30th percentile water-year | precipitation | Shukla et al. (2015a) |
| below 30th percentile | SWE | Hatchett & McEvoy (2020) |
| 17.2 million acre-feet/yr (20-yr return) | Sacramento annual streamflow | Kwak et al. (2016) |

No source presents a tiered framework comparable to LEED v5's hazard-scoring
template; the closest analog is the U.S. Drought Monitor D0–D4 scale, never formally
mapped to SWE or runoff cutoffs for California drought-stage purposes. The report
warns that fixed thresholds are complicated by antecedent soil moisture (Flint et
al. 2018) and root-zone storage deficits — Lapides et al. (2022) show accounting for
the latter cut overprediction of 2021 Sierra streamflow from roughly 100% to under
12%.

**VERDICT — keep the 10%/25% cutoffs but re-found and relabel them; anchor the SWE
secondary on the 30th percentile. Confidence: high on the null, low-medium on the
cutoffs.**

There is nothing to wait for. The `thresholds_status: "provisional (pre-Block-9)"`
string in `water_supply.py:183` and the "PROVISIONAL, pending Block 9 research"
comment in `config/thresholds.yaml:123` are now misleading — they imply a pending
external answer that does not exist. Replace with an honest label: **project
convention, literature-informed**. Two substantive changes follow:

1. **The SWE secondary gets a real anchor.** The drafted 30/70 split (dev#94) has a
   published basis for its high band only: Hatchett & McEvoy (2020)'s
   below-30th-percentile snow drought definition, which the report notes aligns with
   the USDM D-scale. The 70th-percentile "low" edge has no anchor and must be stated
   as convention.
2. **A reframing opportunity.** Every published California analog is a *percentile
   of a distribution* (15th percentile April–July streamflow), not a *percent below
   a baseline mean* — which is what `annual_runoff_deficit` computes. A
   percentile-framed runoff indicator is the single most defensible calibration
   change available. It is not v0.3 work (it alters the indicator, not the cutoffs)
   but belongs on the v0.4 list as a named alternative rather than a vague "revisit
   thresholds."

**Resolves.** Proposal 0007 lines 62 and 106 — resolves the *question* without
producing agency-derived numbers.

**Issues.** **dev#94 (R4)** closes once the config edit lands. Its acceptance criteria
— thresholds updated with literature citations, methods memo updated, provisional
flag removed — are all achievable now, because the citation is the null finding plus
the Hatchett & McEvoy anchor.

**Fix.** `config/thresholds.yaml` → rewrite the `water_supply_drought` comment
block: drop "PROVISIONAL pending Block 9", add `basis:
project_convention_literature_informed` and `block9_verdict: Q9.5`, cite
Modi/Shukla/Hatchett inline; add `water_supply_drought.april1_swe_percentile` with
`high` below the 30th percentile and the upper edge flagged as convention.
`water_supply.py:183` → `thresholds_status` becomes `"project convention,
literature-informed (Block 9 Q9.5)"`. Methods memo §Thresholds → replace "will be
replaced by the Block 9 literature review" with the null finding and the anchors.

---

## Q9.6 — Compound (climatic + supply) drought scoring

**Question.** Report SPEI-12 and the supply indicators separately, combine them, or
stratify by basin water-supply type?

**Findings.** 80 sources, no universal recommendation but a clear conditional
structure. Separate reporting is **explicitly defensible** where the lag structure
between climatic and supply signals is itself informative — merging destroys the
temporal information that makes each useful (Barker et al. 2015; Akhtar et al. 2020;
Ndehedehe et al. 2021). Compound indices win where validated against observed
impacts (Kulkarni et al. 2025's CDI against GDIS impact records; Bageshree et al.
2022's JDI against crop yields). The foundational insight is that climatic signals
dominate drought **onset** while supply signals dominate **persistence** — so a
parallel design already captures both without collapsing them.

Stratification evidence is sharper than aggregation evidence:

- **Snow-fed** — strongest support. SWE provides drought memory that neither SPEI
  nor soil moisture encodes without explicit snow accounting (Zhang et al. 2019;
  Yatheendradas et al. 2023); omitting it causes compound indices to
  *underestimate* severity.
- **Rain-fed** — optimal climatic timescale varies with catchment storage: short
  accumulation periods for low-storage systems, 9–24 months for aquifer-dominated
  ones (Barker et al. 2015). No fixed rule.
- **Groundwater-dependent and imported** — require an explicit groundwater-storage
  or reservoir term **not interchangeable** with surface runoff or soil moisture
  (Shah & Mishra 2020; Hoekema & Ryu 2016; Mehran et al. 2015).

**VERDICT — confirm the parallel-rows default; reject a compound score; add
basin-type stratification metadata. Confidence: high.**

The v0.3 design is vindicated as-is on aggregation. The actionable finding is the
third bullet: the literature says the groundwater and imported fractions are
**structurally uncovered** by both SPEI-12 and a surface runoff deficit. That is
direct backing for R8 (dev#105) and R9 (dev#106) being *necessary* rather than
nice-to-have, and reason to raise them off `priority-low`.

The concrete addition is a `supply_type` tag per source in
`water_supply_sources.yaml`. It costs little now and a great deal later: R3 (dev#93)
and A5 (dev#112) are about to scale that file from 7 pilot PWSes to 50–80, and adding a
schema field afterwards means rewriting every row. **This is the hardest ordering
constraint in the block.**

**Resolves.** Proposal 0007's "Compound drought scoring — separate indicators v0.3"
decision row, now with citations behind it.

**Issues.** Informs **dev#98**; re-prioritizes **dev#105** and **dev#106**; changes the
schema **dev#93** and **dev#112** are working against.

**Fix.** `config/water_supply_sources.yaml` → add `supply_type: snow_fed | rain_fed
| groundwater | imported` per source, documented in the header.
`_water_supply_sources.py` → carry `supply_type` through `SourceMapping`, validate
against the enum. `water_supply.py` → provenance key `supply_type_mix` (share by
type), so an import-heavy or groundwater-heavy utility is legible from the output
alone. Methods memo → new "Why not a compound score" section. Relabel dev#105 and dev#106
to `priority-medium`.

---

## Q9.7 — CDCR / DSH sustainability-roadmap crosswalk

**Question.** What April-1 SWE percentile thresholds, reference periods, and source
basins do the CDCR and DSH roadmaps use, and can cal-resilience match them?

**Findings — literature.** A complete null. 500 screened, 5 included, none
referencing CDCR, DSH, their roadmaps, cal-resilience, or the Noah-MP 142-gauge
product. The report concludes the answer "would require direct consultation of the
roadmap documents themselves."

**Findings — primary documents.** Treated as a document review against the two
roadmap PDFs on hand, the result is stronger than "unanswered": **the question's
premise is false.** Neither roadmap cites April-1 SWE percentiles, a reference
period, or a source-basin set.

- **2023 CDCR Sustainability Roadmap.** The only snowpack reference in the whole
  document is narrative, in the Chapter 4 water-efficiency preamble: California
  "experienced its lowest mountain snowpack at just 5% of the average in 2015." No
  percentile, no reference period, no basin. CDCR's Cal-Adapt use is confined to
  extreme heat days and warm nights, annual averages, degree days, wildfire, and
  sea-level rise — there is no water-supply drought indicator anywhere in the
  climate-risk chapter.
- **2024-25 DSH Sustainability Roadmap.** No snowpack or SWE content at all.

What the roadmaps *do* contain is a better crosswalk target — ground truth on the
attribution chain's weakest link:

- **DSH Table 5.19** names each hospital's water supplier: DSH-A → Atascadero Mutual
  Water Company; DSH-C → City of Coalinga; DSH-N → City of Napa Water Division;
  DSH-P → East Valley Water District. The contingency narrative names Golden State
  Water Company as DSH-M's supplier.
- **DSH Table 5.18** places DSH-A in the Atascadero Groundwater Subbasin, a
  designated critically-overdrafted basin; Table 5.8 records DSH-A as the only
  hospital sourcing water from on-site wells.
- **CDCR Table 4.7** reports roughly 20% of facility water consumption from CDCR's
  own wells and names the basins: Kern, San Bernardino, Rialto, Fall River, Valley,
  and the Riverside basins. **Table 4.8** places CCI in the critically-overdrafted
  Kern basin.

**VERDICT — Q9.7 is closed as posed; replace the SWE-percentile crosswalk with a
supplier-name and groundwater-basin crosswalk. Confidence: high on the
falsification, medium on the replacement's coverage.**

This is the one verdict in Block 9 resting on **zero literature support** — it is
entirely a reading of two primary documents and should be labelled that way wherever
cited. The falsification itself is robust: exhaustive term search across both full
texts for snow, SWE, April 1, snowpack, percentile, and drought.

The replacement is methodologically stronger than the original target. An SWE
crosswalk would have validated layer 3 of the attribution chain (basin → indicator),
which already has independent ground truth in the published KGE. A supplier-name
crosswalk validates **layers 1 and 2** (facility → PWSID → source), which have none.
Five named DSH suppliers and two named critically-overdrafted basins is a small
validation set — hence medium confidence — but it is real, externally published,
portfolio-specific ground truth, which is rare.

**Resolves.** Proposal 0007 §Validation item 4 and open question Q9.7.

**Issues.** Gives **dev#93 (R3)** a concrete acceptance test. Materially strengthens
**dev#105 (R8)**: critical overdraft is not hypothetical exposure — two named
facilities sit in critically-overdrafted basins today.

**Fix.** Add the five DSH supplier PWSes to `config/water_supply_sources.yaml` under
the R3 pilot set, each with `supply_type` per Q9.6. New test asserting the SABL →
PWSID chain resolves each DSH hospital coordinate to the roadmap-named supplier, and
that DSH-A and CCI resolve with a groundwater fraction. Reframe Track 2 in proposal
0004 and §Validation item 4 in proposal 0007 from "reproduce roadmap SWE thresholds"
to "reproduce roadmap supplier attribution and groundwater-basin designation".

---

## Q9.8 — Surfacing per-basin model skill

**Question.** Should the workbook row show (a) the score alone, (b) score + KGE
band, or (c) score + a KGE-derived confidence interval?

**Findings.** **No major public hazard-screening product publishes a per-region
hydrological model-skill metric alongside its scores in the primary interface.**
Aqueduct 3.0, the FEMA National Risk Index, and the FEMA Community Resilience Index
all present scores without co-located skill metadata, relegating methodology to
documentation. This is design philosophy, not oversight — Aqueduct states its
overall water risk "cannot be directly measured and therefore [is] not validated";
FEMA frames its indicators as "potential challenges to resilience" rather than
absolute measures.

Products that *do* co-locate skill serve engineering audiences making site-specific
decisions: NOAA's sea-level-rise tool maps RMSE-derived confidence intervals; the
USGS National Seismic Hazard Models publish fractile hazard curves. The closest
structural analog to what we want is the TCSI Blueprint for Resilience, which
attaches qualitative **Strength of Evidence** scores alongside condition scores in
the same display.

The decisive evidence is experimental. Padilla et al. (2021) ran two studies and
found participants productively integrate qualitative model-confidence expressions
(low/medium/high) alongside quantified uncertainty, making appropriately more
conservative judgements when confidence was low, and recommend presenting
"qualitative expressions of model confidence whenever possible alongside quantified
uncertainty."

**VERDICT — option (b): score + qualitative KGE band in the row; numerical KGE and
per-basin detail in provenance. Confidence: high.**

This is the best-evidenced verdict in the block: a survey (no convention exists) and
a controlled experiment (qualitative bands work) point the same way. Option (c) is
rejected — consistent with the NOAA tool but lacking comprehension evidence in
screening contexts, and it implies precision a screening product cannot support.
Option (a) is rejected — it follows the most-adopted tools but forgoes transparency
users demonstrably use.

One framing caution for Phase C: since no reviewed product does this, cal-resilience
must not claim to *follow* a convention. It should claim to adopt the TCSI/Padilla
pattern in a domain where none exists — a defensible and publishable claim, and a
stronger one.

**Resolves.** Proposal 0007 line 109, jointly with Q9.2 and Q9.3.

**Issues.** Informs **dev#98** and **dev#97 (R7)** — the `unassessed_fraction` prominence
question is the same surfacing problem with the same answer: qualitative band in the
row, numbers in provenance.

**Fix.** `leed_v5.py` / `excel_writer.py` → the Water Supply Drought row renders
score + band word + `unassessed_fraction`; numeric KGE and `kge_worst_basin` go to a
model-skill note, not the score cell. CSV and GeoJSON carry the full `kge_per_basin`
map (already in provenance — confirm it survives serialization). Methods memo §What
the output surfaces → add the rationale and citations.

---

## Synthesis

### Ordered implementation plan

Dependencies drive the order more than effort does. Steps 1–3 are pure config and
docs; step 4 is the schema change everything downstream waits on.

| # | Work | Verdicts | Depends on | Est. |
|---|---|---|---|---|
| 1 | Re-found thresholds config: relabel provisional → literature-informed, add SWE band, add forcing-divergence threshold | Q9.5, Q9.4 | — | 1–2 d |
| 2 | Extract `_kge_band` from code to config; adopt the 4-band edges | Q9.2 | 1 | 1 d |
| 3 | Non-calibrated policy + new provenance keys (`attribution_caveats`, `forcing_*`, degradation figure) | Q9.3, Q9.4, Q9.1 | 2 | 1–2 d |
| 4 | **`supply_type` schema extension** in `water_supply_sources.yaml` + loader + `SourceMapping` | Q9.6 | — | 2 d |
| 5 | Q9.7 crosswalk: DSH supplier PWSes into the pilot set + validation test | Q9.7 | 4 | 2–3 d |
| 6 | Output surfacing: row shows score + band + unassessed fraction | Q9.8, Q9.2 | 2 | 2–3 d |
| 7 | R6 dual-forcing run: axis identity + divergence quantification | Q9.4 | full cache | 4–6 d |
| 8 | Share-sensitivity diagnostic | Q9.1 | 4, real shares from dev#93 | 2–3 d |

Two ordering rules matter more than the rest. **Q9.5 before Q9.6 before any compound
work** — threshold calibration establishes the numeric frame every other indicator
references, so step 1 precedes step 4 precedes multi-indicator work. And **step 4
before dev#93 / dev#112 scale the YAML** — adding `supply_type` after
`water_supply_sources.yaml` grows from 7 to 50–80 entries means rewriting every row.
Step 7 is independent of 1–6 and should run in parallel; it is the only item needing
the full ~70 GB Noah-MP cache.

### Issues to close now vs. after implementation

| Issue | Verdict(s) | Close now? | What is needed |
|---|---|---|---|
| **dev#94** R4 threshold calibration | Q9.5 | **After step 1** | Research question answered (agency standards do not exist). Acceptance needs the YAML edit + memo update + provisional flag removed — all step 1. |
| **dev#125** R10 KGE bands → config | Q9.2, Q9.3 | **After step 2** | Filed for these verdicts; nothing to research. Acceptance is the config move plus band-edge tests. Sequence after dev#94 — same config block. |
| **dev#95** R5 B2 validation | Q9.1 | **Partially — retitle** | Question 1 answered now (B2 headline + B1 conditional confirmed). Questions 2 (share provenance) and 3 (uncertainty in brackets) remain; full close after step 8. |
| **dev#96** R6 basin axis + dual forcing | Q9.4 | **No** | Verdict reframes the deliverable but both acceptance criteria are empirical runs (step 7). |
| **dev#97** R7 imports + sub-SABL | Q9.6, Q9.8 | **No** | Q9.6 gives the reason imports need their own term; Q9.8 the surfacing rule. Both implementation (steps 4, 6). |
| **dev#93** R3 UWMP mapping | Q9.6, Q9.7 | **No** | Verdicts change its schema (step 4) and give it an acceptance test (step 5). Step 4 first. |
| **dev#112** A5 scale the YAML | Q9.6 | **No — blocked** | Blocked by step 4; scaling before the schema change forces a rewrite. |
| **dev#105** R8 groundwater | Q9.6, Q9.7 | **No — re-prioritize** | Q9.6 establishes groundwater needs an explicit storage term; Q9.7 finds two portfolio facilities already in critically-overdrafted basins. Raise from `priority-low`. |
| **dev#106** R9 imports context | Q9.6 | **No — re-prioritize** | Same reasoning. |
| **dev#98** tracking | all | **No** | Stays open through v0.3. Add a "Block 9 verdicts landed" checkbox. |

Net: **one issue (dev#94) closes on a config edit; one (dev#95) closes partially now.**
Everything else needs code.

### Deferred to v0.4 and beyond

- **SGMA / groundwater branch** (dev#105) and **imported-water context** (dev#106) — now
  literature-backed as necessary rather than optional (Q9.6).
- **Share uncertainty into ensemble brackets** — R5 open question 3 (Q9.1).
- **Percentile-framed runoff indicator** as an alternative to percent-below-mean —
  the most defensible calibration change available, but it changes the indicator,
  not the cutoffs (Q9.5).
- **Aridity-scaled non-calibrated flags** — needs a per-basin aridity attribute the
  adapter does not expose (Q9.3).
- **Building water-use modelling** — never in scope. The Block 9 prompt's
  "intentionally not in Block 9" list excludes it, yet `docs/ROADMAP.md` (lines 232
  and 334) describes Block 9 as covering "building water use modeling" and "surface
  vs groundwater drought dynamics with SGMA." Neither was asked. **The ROADMAP text
  needs correcting** to match what Block 9 actually covered.

### Permanently out of scope

Recorded so they are not re-litigated as backlog: **Noah-MP physics-ensemble
experiments** and **SNOTEL-informed precipitation bias correction** (Q9.4), both
producer-side activities on the Cal-Adapt/Noah-MP product; **a second
regionalization layer** for the 22 non-calibrated basins (Q9.3), which would
double-count the producer's donor-basin transfer; and **CalSim reservoir-operations
modelling**, unchanged from proposal 0007 deferral dev#4.

---

## Bibliography by question

Only sources cited above; each Elicit report carries its full reference list.

**Q9.1.** Kidson, Haddad & Zheng (2009), *Improving Water Supply Reliability through
Portfolio Management: Southern California*. Wolff (2008), *Calculating
constant-reliability water supply unit costs*, Water Policy. Rushforth,
Messerschmidt & Ruddell (2020), *A Systems Approach to Municipal Water Portfolio
Security*, Water 12(6):1663. Gonzales & Ajami (2015), *Urban water sustainability:
an integrative framework for regional water management*, HESSD. Zaniolo et al.
(2017), *Automatic design of basin-specific drought indexes*, HESS. Lyle, VanBriesen
& Samaras (2025), *Climate change hazard index reveals combined risks to United
States drinking water utilities*, Environmental Research: Climate. Lv et al. (2026),
*Watershed Water Supply Security Reliability Assessment*, Water 18(10):1121. Park &
Bayraksan (2020), *A multistage distributionally robust optimization approach to
water allocation*, EJOR. Becher et al. (2022), *A Multi-Hazard Risk Framework to
Stress-Test Water Supply Systems*, Earth's Future.

**Q9.2.** Su, Lettenmaier, Pan & Bass (2024), *Improving runoff simulation in the
Western United States with Noah-MP and variable infiltration capacity*, HESS 28:3079.
Mizukami et al. (2019), *On the choice of calibration metrics for "high-flow"
estimation*, HESS 23:2601. Basijokaite & Kelleher (2021), *Time-Varying Sensitivity
Analysis*, WRR. Knowles & Cronkite-Ratcliff (2018), *Modeling managed flows in the
Sacramento/San Joaquin watershed*, USGS OFR2018-1101.

**Q9.3.** Bass et al. (2022), *Achieving Realistic Runoff in the western US with a
Land Surface Model Forced by Dynamically Downscaled Meteorology*, J. Hydrometeorology.
Troy et al. (2008), *Efficient calibration method for continental-scale land surface
models*. Molin et al. (2023), *Signature-based calibration for PUB uncertainty*.
Patil & Stieglitz (2011), *Controls on hydrologic similarity*, WRR. Levin & Farmer
(2020), *Uncertainty intervals for daily streamflow at ungauged basins*. Yang et al.
(2018), *Distributed parameter calibration using streamflow characteristics maps*.
Vogel (2005), *Regional calibration of watershed models*.

**Q9.4.** Holtzman et al. (2020), *Tailoring WRF and Noah-MP to Improve Process
Representation of Sierra Nevada Runoff*, JAMES. Bass et al. (2022), as above. Rahimi
et al. (2022), *Evaluation of a Reanalysis-Driven Configuration of WRF4 Over the
Western United States*, JGR-Atmospheres. Caldwell et al. (2009), *Evaluation of a WRF
dynamical downscaling simulation over California*, Climatic Change.
Abolafia-Rosenzweig et al. (2026), *Revisiting Snow Water Equivalent Bias in the
Noah-MP Land Surface Model in the Western U.S.*, WRR. Xu, Siirila-Woodburn, Rhoades &
Feldman (2023), *Sensitivities of subgrid-scale physics schemes*, HESS 27:1771.
Wrzesien, Durand & Pavelsky (2019), *A Reassessment of North American River Basin
Cool-Season Precipitation*, WRR. Sun & Margulis (2026), *Assessing the impact of
meteorological forcing and its uncertainty*, The Cryosphere. Gan et al. (2024), *The
Role of Forcing and Parameterization in Improving Snow Simulation*, WRR.

**Q9.5.** Roos (1996), *Drought in California: When Does It Begin and When Does it
End?* Modi, Small, Kasprzyk & Livneh (2022), *Investigating the role of snow water
equivalent on streamflow predictability during drought*, J. Hydrometeorology. Shukla,
Steinemann, Iacobellis & Cayan (2015), *Annual Drought in California*, JAMC. Hatchett
& McEvoy (2020), *Revealing day-to-day evolution of snowpack and snow drought
conditions with phase diagrams*. Kwak et al. (2016), *Bivariate Drought Analysis
Using Streamflow Reconstruction with Tree Ring Indices in the Sacramento Basin*,
Water 8(4):122. Flint et al. (2018), *Characterizing drought in California*,
Ecological Processes. Lapides, Hahm, Rempe & Dralle (2022), *Missing snowmelt runoff
following drought explained by root-zone storage deficits*.

**Q9.6.** Barker et al. (2015), Akhtar et al. (2020), Ndehedehe et al. (2021) —
propagation-lag arguments for parallel reporting. Kulkarni et al. (2025) — CDI
against GDIS impact records. Bageshree et al. (2022) — JDI against crop yields.
Bhuyan-Erhardt et al. (2019) — MSDI detection performance. Zhang et al. (2019),
Yatheendradas et al. (2023) — snow drought memory. Shah & Mishra (2020), Hoekema &
Ryu (2016), Mehran et al. (2015) — groundwater and reservoir storage terms. Yi Liu et
al. (2019) — PCA versus copula integration. Srivastava et al. (2025) — entropy
weighting.

**Q9.7.** *Literature: null.* Verdict grounded in California Department of
Corrections and Rehabilitation, *2023 Sustainability Roadmap* (Chapters 1 and 4;
Tables 4.1–4.8) and California Department of State Hospitals, *2024-25 Sustainability
Roadmap* (Chapter 5; Tables 5.8, 5.18, 5.19). Contextual snowpack literature returned
by the search: Huning & Aghakouchak (2020), *Scientific Data*; Berg & Hall (2017),
*GRL*; Howat & Tulaczyk (2005), *Annals of Glaciology*; Sun et al. (2019), *GRL*.

**Q9.8.** Padilla et al. (2021) — experimental study of qualitative model confidence
alongside quantified uncertainty. Kuzma et al. (2023), *Aqueduct 4.0*, WRI (and
Aqueduct 3.0 as reviewed). FEMA National Risk Index. FEMA Community Resilience Index
/ CRIA. NOAA sea-level-rise inundation tool. USGS National Seismic Hazard Models.
TCSI Blueprint for Resilience.

---

## Cross-references

- [`docs/proposals/0007-water-supply-attribution.md`](../proposals/0007-water-supply-attribution.md) — the proposal these verdicts resolve
- [`docs/methods/water_supply_drought.md`](../methods/water_supply_drought.md) — the operative methods memo each fix updates
- [`docs/methods/drought_spei.md`](../methods/drought_spei.md) — the parallel climatic-drought indicator confirmed unchanged by Q9.6
- [`docs/methods/contributor_research_workflow.md`](../methods/contributor_research_workflow.md) — the workflow this memo instantiates
- [`docs/proposals/0004-phase-c-publication-plan.md`](../proposals/0004-phase-c-publication-plan.md) — Track 2, reframed by Q9.7
