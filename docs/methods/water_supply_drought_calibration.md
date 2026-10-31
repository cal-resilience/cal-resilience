# Water-supply drought calibration (Block 9)

This memo records the Block 9 literature verdicts that were meant to
replace the provisional thresholds, KGE bands, and multi-source
combination rule shipped with the v0.3 water-supply drought skeleton.
It is the calibration companion to
[`water_supply_drought.md`](water_supply_drought.md), which documents
the hazard's design — read that first. Where the two appear to
disagree, the design memo describes what the code does and this memo
records why the Block 9 evidence either confirmed it or amended it.

The headline finding is unusual and worth stating up front: **most of
the questions Block 9 was asked returned null results.** No California
agency has codified the drought thresholds we hoped to adopt; no
published KGE cutoff defines "acceptable" model skill; no published
methodology validates any multi-source-to-single-score rule. That is
not a failure of the search — it is a real feature of the field, and
it changes several of our provisional choices from "pending
validation" to **defensible screening conventions with no external
standard to calibrate against.** We say so explicitly rather than
implying an authority that does not exist. The net effect is mostly
confirming, with a re-stated basis and a few surgical amendments;
almost no threshold values move.

Block 9 ran as eight Elicit passes (Q9.1–Q9.8); each is cited below by
question number. The raw exports live in the maintainer working set.

## Q9.5 / R4 — Runoff-deficit and SWE thresholds

**Verdict: no codified California agency thresholds exist.** Across 34
sources spanning 1990–2025, Q9.5 found *no* April-1 SWE percentile
cutoff or annual runoff-deficit cutoff formally adopted by DWR, CDFW,
or the Department of Conservation for drought-stage declarations, and
*no* tiered low/medium/high framework comparable to LEED v5's. The
closest analog is the U.S. Drought Monitor's D0–D4 categorical system,
which has itself never been formally mapped to SWE or runoff
percentile cutoffs for California. The gap is institutional, not
scientific: California drought declarations have historically come
through gubernatorial proclamation "informed by but not
mechanistically derived from fixed quantitative thresholds."

The research literature offers *proposed* thresholds, but they are
heterogeneous and none is an agency standard: snow drought below the
30th percentile of SWE (Hatchett & McEvoy 2020); hydrological drought
at April–July streamflow below the 15th percentile (Modi et al. 2022);
monthly drought below the 20th and annual below the 30th precipitation
percentile (Shukla et al. 2015); a Sacramento "critical" annual
streamflow of 17.2 MAF/yr at a 20-year return (Kwak et al. 2016).

**What we adopt.** The runoff-deficit bands (medium ≥ 10%, high ≥ 25%
of total supply) are **retained unchanged**, but their *basis* is
re-stated: they are internal screening conventions, not agency-derived
cutoffs, because no agency cutoff exists to adopt. This is a downgrade
in claimed authority, not a change in value. For the planned April-1
SWE secondary indicator we adopt the **30th-percentile snow-drought
cutoff** (Hatchett & McEvoy 2020) — the single most consistently cited
SWE benchmark in the corpus, aligned with the USDM D-scale — rather
than inventing the three-way split the literature does not support.

**Residual (does not cleanly resolve).** Q9.5 is emphatic that fixed
percentile thresholds are insufficient without antecedent conditions:
Lapides et al. (2022) show that accounting for root-zone storage
deficits reduced overprediction of 2021 Sierra streamflow from roughly
100% to under 12%. Our horizon-mean runoff deficit does not carry
antecedent state, so the bands remain a screening posture, not a
calibrated operational trigger. The right next step — calibrating
cutoffs against *impact records* rather than deriving them theoretically
— needs the CDCR/DSH roadmap documents, which Q9.7 confirms are not in
the literature (below).

## Q9.2 + Q9.8 / R5 — KGE bands and how to surface them

**Q9.2 verdict: KGE ≥ 0.5 is not an established operational cutoff.**
None of six reviewed sources attributes any KGE-based acceptance
criterion to DWR, CDFW, or California academic hydrology. The only
operationally-applied KGE thresholds in the literature are **KGE >
−0.41** (the value above which a model beats predicting the long-term
mean flow) and **KGE < 0.3** as a *regionalization-exclusion* threshold
(Su et al. 2024) — a pragmatic modelling choice, not a general
statement about acceptable skill. Post-calibration median KGE is 0.70
for VIC and 0.54 for Noah-MP across 263 Western-US basins; a rigid
≥ 0.5 cutoff would exclude roughly half of all Noah-MP basins, many in
arid or high-elevation settings where low KGE reflects inherent
modelling difficulty rather than model failure.

**What we adopt.** The four-band scheme (`good` KGE ≥ 0.5, `marginal`
0 ≤ KGE < 0.5, `poor` KGE < 0, `non-calibrated` KGE = NaN) is
**retained, but re-framed as descriptive, not accept/reject.** The one
substantive correction: **marginal basins are not unusable.** The
literature's meaningful skill boundary is the *sign* of KGE —
negative-KGE basins fail the minimal better-than-mean benchmark and are
qualitatively different from marginal basins, which may still contain
actionable hydrologic signal. The code already preserves this: no path
excludes marginal, poor, or non-calibrated basins from the B2 sum, and
the conservative worst-basin-drives-the-band rule surfaces the weakest
skill without gating the score. This memo corrects the *language* that
read as if "good" were an acceptability gate; the code needs no
behavioral change.

**Q9.8 verdict: surface the score with a qualitative band, numeric KGE
in metadata (option b).** No major public hazard-screening product
(Aqueduct 3.0, FEMA NRI, FEMA CRI) publishes a per-region model-skill
metric alongside its scores at all. The only direct experimental
evidence — Padilla et al. (2021) — found users make appropriately more
conservative decisions when given a *qualitative* confidence expression
alongside the score, and supports option (b) over option (a)
score-alone and option (c) score-plus-confidence-interval (which implies
unwarranted precision for a screening product). **This exactly
describes the current design** (`kge_band` in the workbook row,
`kge_per_basin` + `kge_worst_basin` in provenance) — confirmed, and in
fact slightly ahead of the comparable products, none of which surface
skill in the primary interface.

## Q9.1 / R5 — The B2 multi-source combination rule

**Verdict: no published methodology validates B2 — or any
weighted-share or single-primary rule — for collapsing multi-source
attribution into a single facility score.** Across 80 sources, the
dominant paradigm is simulation-optimization (portfolio theory), which
treats sources as an integrated system and captures nonlinear
interactions, institutional constraints, and inter-source correlation
that a weighted average discards. Portfolio theory shows system
reliability depends on the *correlation structure* between sources, so
scoring sources independently and weighting by allocation share ignores
diversification benefits and correlation penalties.

Q9.1 does not overturn B2; it confirms there is no gold standard against
which to validate it, and it prices both simplifications. Single-primary
(our rejected option A) "introduces context-dependent errors most
tolerable when one source overwhelmingly dominates supply and the
analysis serves screening" — least defensible for diversified
portfolios.

**What we adopt.** B2 (raw share-weighted sum over modelled basins) is
**retained as the screening-tier choice**, with an added, honest
limitation: it treats basins as independent and does not model
inter-source correlation or diversification, which the portfolio-theory
literature identifies as the property that actually governs
multi-source reliability. This is acceptable at screening tier and
consistent with the "expected-impact in units of total supply, lower
bound on true risk" framing, but it is a documented simplification, not
a validated method. Keeping the B1 conditional number in provenance
remains the right hedge; full simulation-optimization is out of scope.

**Residual.** R5's request to "validate B2 vs A/B1/C empirically" cannot
be closed from the literature — there is nothing to validate against. It
converts from a literature question into an internal sensitivity-analysis
task.

## Q9.4 / R6 — LOCA2-Hybrid Sierra runoff high bias

**Verdict: the ~40% runoff overestimation at Shasta (SHA) and Oroville
(ORO) is not a LOCA2-Hybrid-specific artifact; it sits inside the
well-documented envelope of uncalibrated Noah-MP bias in the Sierra
Nevada (24–61%), and is largely remediable by basin-specific
calibration.** Default WRF/Noah-MP configurations produce a median
runoff bias of 61% across nine Sierra reservoirs including SHA and ORO
(Holtzman et al. 2020); pre-calibration bias across the broader Western
US averages 24.2% (Su et al. 2024). The bias is a superposition of
windward-slope precipitation over-prediction and structural Noah-MP
deficiencies (snow ablating ~35 days early, suboptimal subsurface
runoff). **Calibration reduces bias to 4–21%**, so a substantial part
of the ~40% signal is remediable rather than intrinsic to the forcing.

**On the dual-forcing sensitivity arm.** The proposed WRF-forced 4-GCM
SSP3-7.0 arm alongside LOCA2-Hybrid is supported but insufficient alone:
Noah-MP subgrid physics drives ~26% of discharge variance versus only
~6% from the meteorological forcing choice (Xu et al. 2023), so a
Noah-MP *physics* ensemble matters more than the forcing arm; and the
arms may not bracket the truth symmetrically (WRF over-predicts windward
Sierra precipitation while some statistical products under-predict
mountain precipitation by 17–39%), so SNOTEL-informed precipitation bias
correction is recommended as a complementary constraint.

**What we adopt.** Because the CEC Noah-MP/VIC product *is*
per-basin-calibrated, the published per-basin KGE already exposes where
residual bias is worst. We add a **Sierra reservoir-inflow high-bias
provenance flag** for the documented gauges (SHA, ORO) — an annotation,
not a numeric correction — and record the dual-forcing arm as a v0.4
sensitivity study explicitly scoped to include a physics ensemble and
SNOTEL bias correction, not forcing choice alone. `DEFAULT_FORCING`
stays LOCA2.

## Q9.3 / R3 — The 22 non-calibrated basins

**Verdict: retain all 22; do not exclude.** Of the 142 Noah-MP gauges,
22 were simulated but not calibrated (no observed-flow record). Q9.3
finds the literature "uniformly rejects exclusion as the worst option"
and treats regionalization-with-uncertainty-communication as standard
practice: **retain** via donor-basin parameter transfer (Bass et al.
2022 — the study directly relevant to the Noah-MP California product —
cut bias from 24.2% to 4.4%); **select donors by hydrologic-feature
similarity, not spatial proximity**; and **attach low-confidence flags
scaled to aridity** (in arid regimes no strategy reaches NSE > 0.3, so
an explicit low-confidence flag is the most honest representation).
Temporal aggregation reduces the penalty — our indicator is an *annual*
mean, on the favourable side.

**What we adopt.** The retain-with-`non-calibrated`-band behaviour is
confirmed. Two enhancements are recorded as follow-ups (they need a
per-basin aridity index the Summarized_Basins file does not carry):
(a) scale the non-calibrated flag's strength by basin aridity rather
than treating all 22 identically, and (b) carry in provenance whether a
basin's parameters are regionalized (donor-transferred) versus default.

## Q9.6 / R8 — Compound scoring and groundwater

**Verdict: keep the parallel (separate) design; do not build a single
compound climatic+supply score.** Q9.6 finds the v0.3 choice — SPEI-12
retained as a parallel climatic indicator alongside the supply
indicators, never blended — operationally defensible. Separate
indicators preserve diagnostic lag information that compound aggregation
destroys: **drought onset is dominated by the climatic signal (SPI/SPEI)
while persistence is dominated by the supply signal (runoff)** — among
the most consistently reported findings in the corpus — and no single
compound formula transfers reliably across regions or seasons without
recalibration.

Q9.6 does warrant **basin-type stratification**: snow-fed basins need
explicit SWE (neither SPEI nor runoff encodes snowpack memory — this
validates the planned April-1 SWE indicator as necessary, not optional);
rain-fed basins are adequate with a storage-appropriate climatic
timescale; and **groundwater-dependent and imported-water systems need
an explicit storage term** that neither SPEI-12 nor runoff captures.

**What we adopt.** The never-blend rule is confirmed. Crucially, the
deferred v0.4 branches — **SGMA groundwater** (R8) and **CalSim import
modelling** — are re-characterised from "nice-to-have extensions" to
**genuine structural coverage gaps**: for groundwater-dependent and
imported-supply facilities the current indicators are structurally blind
to the buffer that actually governs their drought exposure. This
sharpens, rather than changes, the existing deferral. A
convergence-of-evidence "worst-of-N" trigger is noted as a possible
middle path should a single decision trigger ever be required.

## Q9.7 — CDCR/DSH roadmap crosswalk (null; document-review task)

Q9.7 is a deliberate null: of 500 papers screened, five were included
and none references CDCR, DSH, their sustainability roadmaps, the
cal-resilience platform, or the Noah-MP 142-gauge product. The specific
SWE thresholds, reference periods, and basin-sets those roadmaps use
require direct consultation of the roadmap documents — a document-review
task, and the missing input for the impact-calibrated thresholds Q9.5
could not supply. The literature does flag crosswalk hazards worth
carrying into that review: reference-period length materially affects
risk (a ~30-year reanalysis underestimates the 100-year SWE return level
by ~25 years relative to an ~80-year record; Huning & Aghakouchak 2020),
and SWE trends are strongly elevation-dependent (losses below ~2300 m,
gains above). End-of-century projections are stark: ~36% (±12%) of
historical April-1 SWE volume remains under business-as-usual, ~70%
(±12%) under mitigation.

## Issue status after Block 9

- **R3 (dev#93)** — advanced. Non-calibrated-basin handling resolved (retain
  + aridity-scaled flags + feature-similarity regionalization); the UWMP
  allocation-share assembly remains the open data task.
- **R4 (dev#94)** — resolved-as-null. No agency thresholds exist to adopt;
  provisional cutoffs retained as screening conventions with re-stated
  basis; SWE cutoff anchored at the 30th percentile. Empirical
  impact-calibration deferred to the Q9.7 roadmap document review.
- **R5 (dev#95)** — partially resolved. KGE bands and option-(b) surfacing
  confirmed; B2 confirmed as a defensible screening rule with a
  documented independence limitation. "Validate B2 empirically" cannot
  close against the literature and converts to an internal
  sensitivity-analysis task.
- **R6 (dev#96)** — resolved. SHA/ORO ~40% bias characterised as
  within-envelope and calibration-remediable; dual-forcing arm re-scoped
  to add a Noah-MP physics ensemble and SNOTEL bias correction.
- **R8 (dev#105)** — advanced. Parallel design confirmed; groundwater and
  imported-supply gaps re-characterised as structural, not optional.

## References

- Block 9 Elicit reports Q9.1–Q9.8 (raw exports, maintainer working set).
- Holtzman, N., et al. (2020). Tailoring WRF and Noah-MP to improve
  process representation of Sierra Nevada runoff. *JAMES.*
- Su, L., et al. (2024). Improving runoff simulation in the Western
  United States with Noah-MP and VIC. *HESS* 28, 3079.
- Xu, Z., et al. (2023). Sensitivities of subgrid-scale physics schemes,
  meteorological forcing, and topographic radiation. *HESS* 27, 1771.
- Bass, B., et al. (2022). Achieving realistic runoff in the western US
  with a land surface model forced by dynamically downscaled meteorology.
  *J. Hydrometeorology.*
- Hatchett, B., & McEvoy, D. J. (2020). Realizing day-to-day evolution of
  snow drought conditions with phase diagrams.
- Modi, P., et al. (2022). The role of snow water equivalent on
  streamflow predictability during drought. *J. Hydrometeorology.*
- Shukla, S., et al. (2015). Annual drought in California. *JAMC.*
- Lapides, D., et al. (2022). Missing snowmelt runoff following drought
  explained by root-zone storage deficits.
- Padilla, L. M. K., et al. (2021). Uncertain about uncertainty.
  *Frontiers in Psychology.*
- Huning, L., & Aghakouchak, A. (2020). Approaching 80 years of snow
  water equivalent information. *Scientific Data.*
