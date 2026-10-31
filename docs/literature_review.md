# Literature review

cal-resilience's consolidated academic evidence base: the literature behind each
methodology choice, and the specific gaps that open `methods-review` issues are
meant to close.

The review is organised into **Blocks** — thematic evidence clusters, each tied
to one or more methodology decisions. A Block collects the primary sources, the
competing recommendations, and the gap a research issue is meant to close. Use
the section format `§ Block.Subsection` so a Block can be cited precisely from
an issue template or a memo.

## How the evidence is organised

Two things are true at once, and it is worth being explicit about both.

**Per-decision citations live in the methods memos, not here.** Each memo under
[`docs/methods/`](methods/) states what the framework does, why, the
alternatives considered, and the literature supporting that specific choice, in
its own *References* section — currently **105 references across 13 memos**.
That is deliberate: a citation is most useful next to the decision it justifies,
and a reader chasing "why base 65 °F?" should not have to consult a separate
document.

**This page is for evidence that spans decisions** — a survey answering a
question no single memo owns, or establishing that no answer exists. There is
one such Block complete today, and it is substantial.

## Block 9 — Water-supply drought attribution — COMPLETE

[`contributor_research/water_supply_drought_methodology_block_9.md`](contributor_research/water_supply_drought_methodology_block_9.md)

Eight questions (Q9.1–Q9.8) on source-attributed water-supply drought, each with
a verdict, a confidence level, and a bibliography. It is the model for what a
Block should look like.

Its most consequential findings are **null results**, which are worth stating
plainly because they change how the framework's numbers should be read:

| question | finding |
|---|---|
| Q9.1 multi-source attribution | **No published methodology** exists for collapsing multi-source supply into one facility score (80 sources, 1987–2026). The field solves the adjacent problem with simulation-optimization. Two partial analogs both weight by share, so the framework's B2 rule is a defensible construction — not a replicated method. |
| Q9.2 KGE acceptability | **No California agency KGE standard exists.** The only published western-US Noah-MP/VIC edges are Su et al. (2024), and the framework's bands derive from those. |
| Q9.5 threshold calibration | **No codified California agency threshold** for SWE or runoff drought (34 sources, 1990–2025). The closest analog, USDM D0–D4, has never been mapped to California percentiles. The framework's cutoffs are therefore project conventions, literature-informed — not agency-derived triggers. |
| Q9.7 CDCR/DSH roadmap crosswalk | 500 papers screened, 5 included, **none** referencing CDCR, DSH, their sustainability roadmaps, or the Noah-MP product. The crosswalk is a document-review task against the roadmaps themselves, not a literature question. |

A reader who takes one thing from this Block should take this: **several
water-supply thresholds have no external authority behind them, and the
framework says so rather than implying otherwise.** See
[`methods/water_supply_drought_calibration.md`](methods/water_supply_drought_calibration.md)
for how each null result was absorbed.

## Planned Blocks

Each tracks an open `methods-review` issue. None is started; the issue is the
unit of work, and
[`methods/contributor_research_workflow.md`](methods/contributor_research_workflow.md)
describes how to take one on.

- **Drought / SPEI** — distribution choice (Pearson Type III vs log-logistic vs
  GEV) and the absence of a California-specific goodness-of-fit study
  (issues dev#1, dev#3). Current citations:
  [`methods/drought_spei.md`](methods/drought_spei.md).
- **Climate data** — CMIP5 RCP vs CMIP6 SSP weather-file comparison and
  Cal-Adapt WRF bias documentation (issues dev#2, dev#4). Current citations:
  [`methods/cal_adapt_data_acquisition.md`](methods/cal_adapt_data_acquisition.md),
  [`methods/weather_library_methodology.md`](methods/weather_library_methodology.md),
  [`methods/tmy_methodology.md`](methods/tmy_methodology.md).
- **LEED v5 implementation** — cal-resilience as an implementation case study
  (issue dev#5, publication candidate). Current citations:
  [`methods/tier2_leed_columns.md`](methods/tier2_leed_columns.md).
- **Exclusion validation** — hurricane, hail/tornado and winter-storm screening
  for California (issues dev#7–dev#9). These ask whether a hazard can be *excluded*,
  which is an evidence question with no memo to host it — a good fit for a Block.

## Where to look for a given decision

| topic | memo |
|---|---|
| Ensemble percentiles, GCM weighting | [`methods/ensemble_handling.md`](methods/ensemble_handling.md) |
| Degree days, base temperature | [`methods/degree_days.md`](methods/degree_days.md) |
| SPEI distribution, drought index | [`methods/drought_spei.md`](methods/drought_spei.md) |
| Water-supply attribution, B2 | [`methods/water_supply_drought.md`](methods/water_supply_drought.md) |
| Water-supply thresholds, KGE bands | [`methods/water_supply_drought_calibration.md`](methods/water_supply_drought_calibration.md) |
| Wildfire compound triggering | [`methods/wildfire_methodology.md`](methods/wildfire_methodology.md) |
| Earthquake indicator, site class | [`methods/earthquake_indicator_choice.md`](methods/earthquake_indicator_choice.md) |
| Wind variable choice | [`methods/wind_variable_choice.md`](methods/wind_variable_choice.md) |
| Weather library, TMY, bias | [`methods/tmy_methodology.md`](methods/tmy_methodology.md), [`methods/weather_library_methodology.md`](methods/weather_library_methodology.md) |

[`methods/README.md`](methods/README.md) is the full index, organised by reader
profile.

## Contributing a Block

Adding or extending a Block is itself a methodology-research contribution.
Follow [`methods/contributor_research_workflow.md`](methods/contributor_research_workflow.md):
claim the relevant `methods-review` issue, assemble the sources, and submit the
Block in the same PR as the memo change it supports.

Block 9 is the worked example — including its structure of one verdict per
question with an explicit confidence level, and its willingness to report a null
result as a finding rather than a failure.
