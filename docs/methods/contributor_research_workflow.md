---
title: Contributor research workflow
date: 2026-04-29
audience: methodology contributors, USF Geospatial Lab, Yale postgrads, maintainers
---

# Contributor research workflow

How methodology research happens in `cal-resilience`: how an open
question becomes a tracked issue, how a contributor produces a
deliverable, and how that deliverable flows back into the framework's
configuration, hazard modules, or methods documentation.

This document is the methodology-research-specific extension of the
project's general contributor guidance. For setup, testing, and PR
conventions see `CONTRIBUTING.md` (the general dev workflow that
frames this methodology-specific guidance).

## Why methodology research is a first-class part of cal-resilience

The framework ships with a calibrated set of methodology defaults:
base 65 F for heating and cooling degree days, SSP3-7.0 as the
primary forcing scenario, the 17 / 50 / 83 percentile bracket across
the LOCA2-Hybrid 15-GCM ensemble, SPEI-12 with the Pearson Type III
distribution for drought, ASCE 7-22 design PGA for earthquakes, and
so on. Each is calibrated against published California state-agency
convention (CDCR 2023 and DSH 2024-25 Sustainability Roadmaps, OPC
2024 SLR guidance, CEC Title 24, NIDIS operational practice).
Sensible defaults, not finalities.

The methods documents in this directory each carry an explicit
"limitations" or "future enhancements" section because the maintainer
team knows where the open questions are. `drought_spei.md` notes
that no published California-specific goodness-of-fit study exists
for the SPEI distribution choice. `wind_variable_choice.md` flags
that daily-mean wind is not the same indicator as 3-second gust.
`wildfire_smoke_data.md` documents a v0.2 deferral. These are
exactly the kinds of question that benefit from focused,
citation-grounded research by an outside contributor working a few
dozen hours on a single question.

The structured issue template at
`.github/ISSUE_TEMPLATE/methodology_research.yml` makes the unit of
work explicit: one question, one set of deliverables, one
maintainer action that translates the finding into a framework
change.

## The lifecycle of a methodology issue

```mermaid
flowchart LR
    O["1. Open<br/>Methodology research template<br/>methods-review label"]
    T["2. Triage<br/>level-* / area-* / priority-*"]
    A["3. Assign<br/>self-serve from the queue"]
    W["4. Work<br/>discussion on the issue itself"]
    R["5. Review<br/>memo + notebook"]
    L["6. Land<br/>memo change + issue closed"]

    O --> T --> A --> W --> R --> L
    R -.->|"scope or evidence gaps"| W

    style O fill:#1f4e5f,color:#fff
    style L fill:#1f4e5f,color:#fff
```

The loop back from review is the normal case, not an exception: a first pass
usually surfaces a scope question the issue did not anticipate.

**A null result is a landed contribution.** Block 9 closed several questions by
establishing that no codified California threshold exists, and that finding
changed how the framework reports its numbers. "We looked and there is nothing
there" is a deliverable.

A methodology research issue moves through six stages from open to
landed framework change:

1. **Open.** A maintainer (or, less commonly, a contributor) opens
   an issue using the `Methodology research` template. The template
   forces the issue author to fill in structured sections:
   Background, Research question, Specific deliverables, What the
   maintainer does with the output, Priority, Suitable contributor
   level, Estimated effort, Key references, and Publication
   candidate. Issues land with the `methods-review` label
   automatically.
2. **Triage and label.** The maintainer adds the `level-*`,
   `area-*`, and `priority-*` labels. Levels in use are
   `level-ugrad`, `level-grad`, `level-postgrad`; areas include
   `area-drought`, `area-climate-data`, `area-leed`. Two issues
   so far carry the `publication-candidate` label.
3. **Assignment.** A contributor self-assigns from the open queue
   (filtered by `level` and `area` to find a fit) or the maintainer
   assigns directly when an institutional collaboration is in
   flight. Typical first contact for a USF undergraduate is a
   `level-ugrad` issue; a Yale postgrad is more likely to engage
   with a `level-grad` or `publication-candidate` issue.
4. **Work.** The contributor produces the deliverables specified
   in the issue's `Specific deliverables` section. The
   `Background` section's named methods docs and literature
   references are the starting reading list. Communication during
   the work phase happens on the issue itself: questions, draft
   findings, scope clarifications all surface as comments.
5. **PR landing.** Deliverables land via a pull request that
   references the issue (`Closes #N`). The PR is reviewed against
   two anchors: the issue's `Specific deliverables` (did the
   contributor produce what was asked?) and the issue's `What the
   maintainer does with the output` (does the contributor's
   recommendation map onto one of the branches the maintainer
   pre-committed to?).
6. **Framework change.** Threshold updates, hazard-module changes,
   or new methods documents flow as separate follow-up PRs
   informed by the deliverable. The contributor's PR is methodology
   research; the maintainer's follow-up is framework code. Keeping
   them separate keeps the calibrated config
   (`config/thresholds.yaml`, `config/hazards.yaml`,
   `config/scenarios.yaml`) under explicit maintainer review.

## What contributors deliver

Three deliverable flavors cover the typical research questions in
the queue.

### Analysis memo

A focused write-up at `docs/contributor_research/<topic>.md`,
roughly 1000 to 2000 words, documenting the research question, the
sources surveyed, the specific findings, and a clear recommendation
that maps onto the issue's pre-committed maintainer action.

The cal-resilience methods documents themselves are the style
anchor. Read `docs/methods/degree_days.md` (~1450 words) for how a
methodology choice is justified against ASHRAE convention,
California state-agency practice, and Title 24, then bounded with
explicit limitations. Read `docs/methods/wildfire_smoke_data.md`
(~1050 words) for how a "no, defer to v0.2" finding is documented
with a survey of candidate sources and an explicit gap statement.

Memos cite primary sources where they exist. A summary review
paper is useful as a navigation aid but should not replace direct
citation of the underlying studies when the contributor's
recommendation depends on them.

### Reproducible analysis (Jupyter notebook)

A notebook at `notebooks/contributor_research/<topic>.ipynb` when
the question requires running code against Cal-Adapt or another
public dataset. The pattern is the reconnaissance notebook: a
focused investigation laid out as numbered sections matching the
memo structure (background, what was checked, what was found, the
recommendation). Examples:
`notebooks/14_tmy_capability_reconnaissance.ipynb`,
`notebooks/15_tier_2_walkthrough.ipynb`, and
`notebooks/18_caladapt_s3_direct_access_reconnaissance.ipynb`.

Notebooks should run end-to-end on a fresh checkout with
the `cal-resilience` environment activated. Cell outputs are committed; the
reviewer reads the notebook on GitHub without re-running it.

### Publication candidate

Some questions are large enough that the deliverable is a
peer-reviewed paper. The two issues currently tagged
`publication-candidate` are dev#2 (California CMIP5 RCP vs CMIP6 SSP
weather file comparison) and dev#5 (cal-resilience as a LEED v5
implementation case study). These are co-authored efforts: the
contributor (typically a Yale postgrad) and the maintainer share
authorship; the cal-resilience repository is the methods-and-code
reference cited from the paper.

Publication-candidate work proceeds in stages. The first
contributor deliverable is an outline plus a literature-review
section meeting publishable-quality standards (roughly 2000 to
4000 words on its own). That outline is reviewed before the full
paper is drafted, so scope and framing are agreed before the bulk
of the writing happens. The full paper is the second deliverable.

## Sourcing the literature

Practical guidance on tools that work well for cal-resilience's
question types.

* **Elicit** (`elicit.com`) for the first pass. Phrase the issue's
  Research question as the Elicit prompt. Elicit returns a
  question-grounded set of papers with extracted snippets
  addressing the question directly. Useful for fast triage of
  whether a literature exists and what it broadly says. Not a
  substitute for reading the papers.
* **Google Scholar** for citation chasing once the seed papers are
  identified. Forward citations (papers that cite a key reference)
  often surface the most recent California-specific applications.
* **California state-agency publications.** For many cal-resilience
  methodology choices the *defining* publications are the CDCR
  2023 and DSH 2024-25 Sustainability Roadmaps, CEC Title 24
  documentation, OPC 2024 SLR guidance, and CAL FIRE Fire Hazard
  Severity Zone documentation. These are not academic papers but
  they are the source of truth for what California state-agency
  practice is. Cite them explicitly when relevant; framework
  alignment with state-agency convention is one of the main
  reasons cal-resilience makes the choices it does.
* **The issue template's Background section as a starter pack.**
  The issue's `Background` field already names the relevant
  `docs/methods/*.md` documents and the literature gap. Reading
  those linked methods docs first, then their cited references,
  gets a contributor to the active edge of the question fastest.

## Prerequisites and skill mapping

The `level` dropdown on the issue template signals what background
fits each issue.

* **`level-ugrad`** issues are typically literature-review heavy
  with a low programming bar. The deliverable is a memo that
  summarises a focused literature, identifies what's been
  established, and flags what's still open. The currently open
  example is issue dev#6 (optional SPI alongside SPEI in v0.2).
  Suitable for USF Geospatial Lab undergraduate collaborators.
* **`level-grad`** issues combine analysis with cal-resilience
  code. The contributor reads a methods doc, runs a reproducible
  analysis (often a notebook against Cal-Adapt), and produces a
  recommendation grounded in both literature and code-based
  evidence. Issues dev#1, dev#3, and dev#4 are at this level.
* **`publication-candidate`** issues are graduate or postgraduate
  with maintainer co-authorship. Issues dev#2 and dev#5 are the current
  examples. Yale postgraduate collaborators are the primary
  audience; a strong USF graduate student is also a fit.

A contributor unsure about level fit should ask on the issue
itself before self-assigning. The maintainer would rather
re-route an issue than have a contributor stall on an
ill-matched question.

## What "done" looks like

Concrete acceptance criteria for a methodology research
deliverable:

* **Memo exists at the path the issue specified.** The issue's
  `Specific deliverables` section names the path; the memo lands
  there.
* **Memo cites primary sources.** A summary review paper is
  acceptable as an entry point, but the recommendation rests on
  direct citations of the underlying studies (or, for state-agency
  practice, the agency publication itself).
* **Memo's recommendation maps onto a maintainer-action branch.**
  The issue's `What the maintainer does with the output` section
  enumerates the branches the maintainer pre-committed to (e.g.,
  "if finding A, change v0.2 default; if finding B, strengthen
  current choice with citation"). The memo's recommendation says
  which branch applies and why.
* **If the deliverable includes code:** `pytest -m "not slow"`
  passes, `ruff check .` is clean, `black --check .` is clean.
  Notebooks are runnable end-to-end and outputs are committed.
* **For `publication-candidate` issues:** at minimum, an outline
  plus a literature-review section meeting publishable-quality
  standards before the full paper is drafted.

## Coordination with CONTRIBUTING.md

See `CONTRIBUTING.md` for the general dev workflow that frames
this methodology-specific guidance: conda environment setup,
running the test suite, commit-and-PR conventions, and the
project-wide branching model. The two documents cross-link.

## References and further reading

* `.github/ISSUE_TEMPLATE/methodology_research.yml` — the
  structured issue form that defines the unit of methodology
  research work.
* `docs/methods/README.md` — the methods doc index, organised by
  reader profile. Start here to understand what methodology
  questions the framework has already answered and how those
  answers are documented.
* `docs/methods/degree_days.md` and
  `docs/methods/wildfire_smoke_data.md` — style anchors for the
  analysis memo deliverable flavor.
* `docs/methodology.md` — the higher-level methodology overview
  that frames how the methods documents fit together.
* `docs/literature_review.md` — the cross-decision evidence base.
  Block 9 (water-supply drought) is complete and is the worked
  example for what a Block should contain, including how to report
  a null result as a finding.
* Open issues tagged `methods-review` —
  <https://github.com/cal-resilience/cal-resilience/labels/methods-review>.
  The current queue is six issues; check the label page for the
  live list.
* Issue dev#2 (CMIP5 RCP vs CMIP6 SSP weather file comparison) and
  issue dev#5 (cal-resilience as a LEED v5 implementation case
  study) — the two `publication-candidate` issues, primary
  targets for the Yale postgraduate track.
