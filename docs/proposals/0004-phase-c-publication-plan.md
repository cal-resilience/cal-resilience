# Proposal 0004 — Phase C publication plan

| | |
|---|---|
| Status | Draft for roadmap inclusion |
| Author | (to be assigned — likely the maintainer with the Yale methods reviewer as methods lead) |
| Target window | Months 2–4 from Phase B close |
| Affects | `docs/methods/`, `docs/pilot_la_county/`, `papers/preprint_v0/`, the Phase D handoff checklist |
| Estimated effort | 10–14 contributor-weeks, splittable across four parallel tracks |
| Depends on | Phase B closure; proposal 0003 v2 (Future Weather Library v0.1.x; Capability A polygon-aware site screening v0.4) substantively scoped |

## Summary

Phase C is the project's first external accountability gate. Up to this point everything has been internal: code review, threshold defaults, README quality. In Phase C the work goes to a climate scientist for methods sign-off, gets compared against published California state numbers, runs end-to-end on a real region, and gets written up as a public preprint. If anything in Phase A or Phase B was wrong in a way the team hasn't caught yet, this is where it surfaces.

`ARCHITECTURE.md §6.C` describes Phase C in one paragraph plus a deliverables list. That's enough to orient a new reader but not enough to actually run the phase. This proposal breaks it into four tracks that can run mostly in parallel: a methods review by the Yale collaborator, a crosswalk validation against the CDCR 2023 and DSH 2024-25 roadmaps, an LA County pilot study, and a preprint draft. It also defines what "done" looks like for each track and what has to be true for Phase D to begin.

The proposal also reflects the scope expansion since `ARCHITECTURE.md` was written. With proposal 0003 v2 in scope, the LA County pilot now has two outputs the original plan didn't anticipate: a site-screening exercise (using the v0.1.5 site selection prototype) for any leasing candidates in the LA County pipeline, and EPW files (drawn from the California Future Weather Library produced under v0.1.x Capability B) for representative facilities that pair with the climate risk assessment to support energy modeling. Both strengthen the publication and both need a small amount of explicit Phase C scoping. Note that the polygon-aware substantive Capability A site screening is v0.4 work per proposal 0003 v2 — the v0.3 LA County pilot uses the v0.1.5 prototype, not the full v0.4 Capability A.

## Track 1 — Methods review

### What needs to be reviewed

Six items, in the order they should be tackled:

1. **GCM ensemble strategy** — currently flagged as `ARCHITECTURE.md §7.1` open design decision. The choice is between reporting the multi-model median, the 83rd percentile (per OPC 2024 guidance for SLR), or the twin-output median-and-p83 convention discussed in earlier design notes. This decision affects every hazard's headline number and every figure in the preprint, so it has to be settled first.
2. **Threshold calibration** — the LEED v5 low/medium/high thresholds for each of the ten implemented hazards. The current defaults are a mix of LEED v5 reference values, ASCE 7 hazard tier breakpoints, and CDCR/DSH practitioner conventions. They need to be reviewed for internal consistency (does "high" mean roughly the same level of decision-relevance across hazards?) and for California appropriateness.
3. **4th-vs-5th Assessment handling** — when the source data the team relies on is 5th Assessment (Cal-Adapt LOCA2-Hybrid, WRF) but the published comparison numbers from CDCR and DSH are 4th Assessment (LOCA1 4.5km), how are differences reported? The crosswalk track depends on a clear answer here.
4. **Site-screening confidence convention** — proposal 0003 v2 defaults Risk Class 1 for screening outputs (both the v0.1.5 site selection prototype and the v0.4 Capability A polygon-aware path). The methods review should confirm this aligns with the Arup taxonomy as the team intends to apply it, and flag any cases where Class 0 ("basic hazard screening") would be more honest.
5. **EPW model aggregation** — proposal 0003 v2 Capability B (California Future Weather Library) defaults to multi-model median across the four bias-adjusted WRF models for the EPW output, with all four files available on a flag. The methods review should confirm this is appropriate for a building-energy audience and not, for example, surface a stronger argument for shipping individual model files as primary.
6. **Tipping-point treatment** — the JP Morgan tipping-points framework is referenced in `ARCHITECTURE.md §2` but not yet operationalized. The review should land on either "include a qualitative tipping-points appendix in the preprint" or "out of scope for v0.1, add to Phase D."

### Acceptance criteria

A one-page methods memo per item, written by the reviewer, with one of three verdicts: **approved as-is**, **approved with these specific changes**, or **needs further work — these are the open questions**. Memos go in `docs/methods/`. No item moves to Phase D in an "open" state unless the team has decided explicitly to defer it.

### Reviewer assignment and effort

The Yale methods reviewer is the natural lead for items 1, 2, 3, and 6. Items 4 and 5 are practitioner-facing and can be reviewed by any of the contributors with building-energy or hazard-screening experience. Total effort: about 3 contributor-weeks, mostly the methods reviewer's time, asynchronous. Realistically a 4–6 week wall clock.

## Track 2 — Crosswalk validation

### What it is

Run cal-resilience on the same coordinates that CDCR and DSH used in their published roadmaps and compare the numbers. CDCR 2023 covers 35 institutions; DSH 2024-25 covers 5 state hospitals. Both report a consistent set of metrics that map cleanly onto cal-resilience outputs:

| CDCR/DSH metric | cal-resilience equivalent | Pass/fail threshold |
|---|---|---|
| Annual mean max temp, baseline & 2031–2060 & 2070–2099 | `ExtremeHeatAssessor` mean tasmax | ±0.5°C |
| Extreme heat days (>95°F equivalent) | `ExtremeHeatAssessor.eht_days` | ±10% of count or ±2 days, whichever larger |
| Annual HDD and CDD | `cal_resilience.hazards._climate_utils.annual_hdd` / `annual_cdd` (degree-day computation lives in the hazard layer, not the weather-library; consumed by `hazards/extreme_heat.py`, `hazards/extreme_cold.py`, and `tier2/energy_indicators.py`) | ±5% |
| Annual mean precipitation | `PrecipitationAssessor` annual sum | ±5% |
| Sea-level rise exposure (binary indicator) | `SLRAssessor.is_exposed_2070` | exact match |
| FHSZ classification (None/Moderate/High/Very High) | `WildfireAssessor.fhsz_class` | exact match |
| Acres burned in 30-yr lookback | `WildfireAssessor.historical_acres` | ±15% |

### Why the thresholds aren't tighter

CDCR and DSH used 4th Assessment LOCA1 4.5km data; cal-resilience uses 5th Assessment LOCA2-Hybrid 3km data. Genuine methodological differences are expected. The crosswalk is not asking "do we get the same number" — it's asking "do we get a number consistent with the same physical reality." The thresholds above are calibrated to allow expected 4th-to-5th Assessment shifts while flagging anything that suggests a coding bug.

### Failure handling

A failed cell (outside the threshold) is not a project blocker on its own. It triggers a documented investigation: which hazard, which facility, which metric, what's the gap, what's the most likely explanation. Three signals are blocking:

- More than 10% of cells fail across the matrix
- Any single hazard fails on more than 30% of facilities
- The pattern of failures has a discoverable systematic cause (e.g. a unit conversion bug)

Anything else is documented in the `docs/methods/crosswalk.md` memo and reported in the preprint as a known divergence with explanation.

### Effort

About 2 contributor-weeks. Best assigned to a contributor comfortable with both the Cal-Adapt fetch layer and pandas. The Yale methods reviewer should sign off on the failure-handling document before the LA County pilot draws conclusions from any of the affected hazards.

## Track 3 — LA County pilot

### Scope

LA County has 56 judicial-branch facilities (reachable through SPI's "JUDICIAL COUNCIL OF CALIFORNIA" agency, like any other agency) — the largest concentration in any single county — and among the highest heat exposure of any California county. The pilot runs the full assessment plus the new capabilities from proposal 0003 v2 against this subset and produces publication-ready outputs. (Specifically: the California Future Weather Library Capability B for EPW outputs, and the v0.1.5 site selection prototype for any leasing-candidate site-screening exercises. Polygon-aware Capability A is v0.4 work and post-pilot.)

Specifically:

- **Facility-level assessment** — all 56 facilities × all ten hazards × three horizons (baseline, 2031–2060, 2070–2099) under SSP3-7.0 as the default scenario. SSP5-8.5 as a stress test in supplementary material.
- **Site-screening exercise** — if there are any active leasing candidates in LA County (the sponsoring agency's real estate team should be asked), run them through the v0.1.5 site selection prototype (the v0.4 Capability A polygon-aware site screening per proposal 0003 v2 is post-pilot work; the prototype handles the practical case for the v0.3 LA County pilot scoping) and include as a worked example. If there are none, screen three hypothetical candidates chosen for geographic and elevation spread (one coastal, one inland flat, one foothill) to demonstrate the capability.
- **EPW outputs** — generate Future TMY EPW files for three representative facilities: one coastal (Long Beach Courthouse area), one inland flat (Pomona Courthouse area), one foothill (Pasadena Courthouse area). These pair with the climate risk assessment to support a section on energy modeling under future climate.
- **Aggregate views** — county-level summary of high-risk facilities by hazard, a heat exposure map, a wildfire exposure map, and a flood exposure map.

### Deliverables

- A reproducible run script at `scripts/pilot_la_county/run.py` that takes about 4 hours to run end-to-end on a developer laptop (most of which is the EPW generation, which Cal-Adapt notes is ~40 minutes per location)
- A `pilot_la_county/results/` directory committed to the repo containing the LEED v5 workbooks, degree-day workbooks, EPW files, and figure-ready CSV summaries
- A `docs/pilot_la_county/methods.md` describing the scenario choices, horizon choices, and any LA-specific overrides
- A `docs/pilot_la_county/findings.md` with the substantive results — which facilities are highest risk, what hazards drive the risk, where the analysis is most vs least confident

### Effort

About 4 contributor-weeks. Best run by the maintainer plus one contributor who can take ownership of the figures and write-up. Should not start until the methods review has signed off on items 1, 2, and 3. Can run in parallel with the crosswalk validation; results from the crosswalk feed directly into the `findings.md` confidence statements.

## Track 4 — Preprint

### Venue

The preprint should land on EarthArXiv, with a target journal submission immediately after. Three venue candidates, in order of fit:

1. **Climate Risk Management** (Elsevier). Open access option, scope explicitly includes climate risk frameworks for built environments, and they have published methods papers comparable to this one. Median time to first decision: ~12 weeks.
2. **Building Research & Information** (Taylor & Francis). Stronger building-energy and policy audience, weaker climate-science audience. Worth considering if the energy-modeling component (the EPW work) ends up as a substantial part of the paper.
3. **Earth's Future** (AGU). Highest-prestige option, requires a strong novel-methods angle, less natural fit for an open-source-tool-with-pilot-study paper. Mention as a stretch venue, not a default.

`arXiv` itself is not the right venue for this paper because the relevant categories (`stat.AP`, `cs.SE`) don't have the climate-and-built-environment audience. EarthArXiv is the standard for this community.

### Authorship

This is a sponsor decision. Suggested convention based on contribution patterns in similar open-source-plus-pilot papers:

- First author: project maintainer (the person doing the most code and writing)
- Second author: the Yale methods reviewer — for the GCM ensemble, threshold calibration, and crosswalk methodology contributions
- Middle authors: contributors with substantive code and analysis contributions, ordered by contribution
- Last author: sponsor or senior advisor

A `CONTRIBUTORS.md` already exists in the repo and should be referenced as the canonical contribution log. The CRediT taxonomy (Conceptualization, Data curation, Software, etc.) should be filled in for each author in the preprint metadata.

### Structure and target length

A roughly 6,000–8,000 word paper, organized as:

- Abstract (250 words)
- Introduction — problem, gap in existing California state-agency climate risk reporting, what the paper contributes (~800 words)
- Framework — the four scientific frameworks (LEED v5, Arup taxonomy, Cal-Adapt 5th Assessment, CDCR/DSH reporting convention) and how they combine (~1,200 words; reuses content from `ARCHITECTURE.md §2`)
- Methods — implementation, scoring, ensemble handling, EPW generation (~1,500 words)
- Crosswalk validation — Track 2 results presented as a methods validation (~800 words plus a results table)
- LA County pilot — Track 3 results presented as a worked application (~1,500 words plus 4–6 figures)
- Limitations — known limitations, open design decisions, what's not in scope (~500 words; reuses content from `ARCHITECTURE.md §5`)
- Conclusion and Phase D outlook (~300 words)
- Code and data availability statement (~100 words)

### Effort and timing

Drafting takes about 4 contributor-weeks of concentrated effort, mostly the maintainer's time with the Yale methods reviewer on the methods sections. Realistically 6–8 weeks wall clock with normal academic interruptions. Should not start until the LA County pilot results are in `findings.md`; nothing kills a paper draft faster than substantial pivots in the pilot mid-draft.

## Phase C → Phase D handoff checklist

Phase D ("generalization": DGS, CDCR refresh, R port, web dashboard, XMY integration) cannot start until all of the following are true:

1. All six methods-review memos in `docs/methods/` have an explicit verdict — no items in "open" state
2. The crosswalk validation matrix is committed and the Yale methods reviewer has signed off on the failure-handling memo
3. The LA County pilot has a complete `findings.md` and all the results files are in the repo
4. The preprint is at EarthArXiv with a DOI assigned (does not need to be published in a journal yet)
5. Proposal 0003 capabilities are merged and exercised in the pilot (this validates that the new sub-packages aren't tied to any single agency or portfolio and will generalize cleanly)
6. Open design decisions in `ARCHITECTURE.md §7` (the original five plus the five from proposal 0003 v2) all have a recorded resolution — either implemented or explicitly deferred to Phase D with a tracking issue. Note that proposal 0003 v2's Capability A polygon-aware site screening is v0.4 work and is therefore deferred *as planned* rather than as an open question

If item 4 slips past the four-month target, that's acceptable. Items 1, 2, 3, and 6 are the gating ones for Phase D content work.

## Open questions for sponsor input

Three questions that should be answered before Track 4 starts:

1. **Authorship convention** — is the suggested ordering acceptable, and who occupies the senior-author slot? This affects the early conversations with the journal more than it affects the writing itself.
2. **Disclosure of facility-level results** — the LA County pilot will identify specific state facilities by name and rank them by climate risk. Is the sponsoring agency comfortable with this in a public preprint? If not, the pilot uses anonymized facility codes and the de-anonymization key stays internal. This is a non-trivial decision; recommend resolving in writing before any draft circulates.
3. **Funding acknowledgment** — current default is to acknowledge the contributors' affiliated institutions and note "no external funding." If any contributor receives partial funding from a grant or fellowship that should be acknowledged, that needs to be surfaced now, not at submission.

## References

- `ARCHITECTURE.md §6.C` — the original Phase C outline this proposal expands on
- `ARCHITECTURE.md §7` — the open design decisions, several of which become Track 1 methods-review items
- Proposal 0003 — site screening and weather files; touches Tracks 1, 3, and 4
- CDCR Sustainability Roadmap 2023 — the canonical comparison source for prison facilities, in `data/reference/`
- DSH Sustainability Roadmap 2024-25 — the canonical comparison source for state hospitals, in `data/reference/`
- Arup (2024). *A Universal Taxonomy for Natural Hazard and Climate Risk and Resilience Assessments.* Source for the Risk Class 1 vs Class 2 framing throughout the methods review
- California Ocean Protection Council (2024). *State of California Sea-Level Rise Guidance: 2024 Science and Policy Update.* Source for the 83rd-percentile convention discussed in methods-review item 1
- EarthArXiv submission guidelines — https://eartharxiv.org
- Climate Risk Management author guidelines — https://www.sciencedirect.com/journal/climate-risk-management
