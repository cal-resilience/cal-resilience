# Cloud architecture

| | |
|---|---|
| Status | Cloud architecture canonical reference (v3, post-investigation 2026-05-08) |
| Date | 2026-05-08 |
| Affects | `docs/ROADMAP.md`, future v0.2/v0.3/v0.4+ scoping |
| Prerequisites | v0.1.0 release stable |
| Author | cal-resilience contributors |
| Cross-references | proposal 0003 v2 (Future Weather Library v0.1.x; Capability A polygon-aware site screening v0.4); proposal 0004 (Phase C publication); proposal 0005 (SPI repositioning); proposal 0007 (water supply v0.3) |

## Summary

The active D-prefetch including drought data is wall-clock estimated at **~18 days** with 8 parallel S3 workers on a fast residential fiber connection (Ethernet) for a 423-facility reference portfolio. Extrapolated to SPI's 26K facilities, the local-fiber prefetch becomes infeasible at any portfolio scale beyond a few hundred facilities.

The empirical investigation materially clarifies the v0.2 architecture trajectory. Three findings reshape what was previously framed as "urgent EC2 work":

1. **SPI is 107 agencies, 26,152 facilities, 1,528 unique LOCA2-Hybrid cells statewide.** The natural analytical unit is the agency portfolio, not the state portfolio. SPI is a data source.
2. **SageMaker Studio Lab is empirically viable for 105/107 agencies.** 4-hour continuous CPU sessions, 8-hour daily total, 16 GB RAM, 2 vCPU, 15 GB persistent storage, free, no AWS account. Only Caltrans (482 cells, ~12 h projected) genuinely needs EC2.
3. **AWS Explorer Functions is the S3 web index page**, not serverless infrastructure. Cal-Adapt JupyterHub is gated to energy-sector partners and unavailable to cal-resilience. There is no Cal-Adapt-provided compute layer cal-resilience can leverage; cal-resilience must self-host any compute, but Studio Lab is the lightweight self-host path that requires no AWS account.

> **Measured since (2026-09, [run 008](prototype_runs/008_statewide.md)).** The 18-day
> and ~12 h Caltrans figures here predate the store-major prefetch transpose (dev#189).
> Caltrans measured **4.9 h** cold on EC2 with 8 workers; Studio Lab has not been
> measured. What this means for Path 2 is an open question, recorded under M4 in
> [`ROADMAP.md`](ROADMAP.md).

This addendum scopes a **dual-path v0.2 cloud architecture**:

- **Path 1 — SageMaker Studio Lab (primary, ~99% of use cases).** Single-agency portfolio assessment; Phase C reproducibility; contributor onboarding; tutorials. Free, no AWS account, 4-8h sessions.
- **Path 2 — EC2 us-west-2 (occasional infrastructure).** Full-state rebuild after methodology consolidations; Caltrans (the one agency exceeding Studio Lab limits); cross-agency analytics. ~$5-15 per rebuild on m6i.4xlarge.

This is a substantively softer framing than v2's "EC2 is urgent" — Studio Lab handles the everyday case at zero cost, and EC2 is reserved for batch infrastructure operations.

## Where cal-resilience sits today

### Operational profile

Cal-resilience v0.1.0 runs as a Python package on a single machine. Cache requirements scale with portfolio:

| Portfolio | Cache size | Prefetch wall-clock (current) |
|---|---|---|
| Reference portfolio 423 (current) | ~7-15 GB | 18 days @ 8 workers fiber |
| Single SPI agency (median, ~50-100 cells) | ~0.5-1 GB | ~30-60 hours @ 8 workers fiber |
| SPI 26K (full state) | ~100-200 GB | infeasible at residential fiber |
| LA County 56 (Phase C pilot) | ~1-2 GB | ~2-3 days |

The 18-day 423-facility timeline is the canary: it's already operationally annoying for a single rebuild, and any methodology change requiring fresh prefetch becomes prohibitive. Anything larger is impossible at residential fiber.

### Why local doesn't scale

Three real reasons:

1. **Wall-clock unsustainability.** SPI agency-scale analyses (proposal 0005) take 30-60+ hours each at residential fiber. Statewide rebuild is impossible.
2. **Phase C reproducibility friction.** External methodology reviewers (Yale, Arup, USF per proposal 0004) cannot reasonably reproduce cal-resilience methodology if "set up the environment, run the prefetch" is a multi-day operation.
3. **Methodology iteration is paced by prefetch.** Each consolidation cycle (e.g., the recent wipe-and-rebuild) waits on the cache to fill. At 18 days, methodology changes propagate at S3 speed, not at decision speed.

## What the investigation settled

### AWS Explorer Functions = S3 web index page (not serverless)

Cal-Adapt's data access page describes "AWS Explorer Functions" as the static HTML browser at `cadcat.s3.amazonaws.com/index.html`. The phrase refers to mouse-driven file inspection, not Lambda or any serverless compute. There is no Cal-Adapt-provided serverless infrastructure cal-resilience can build on top of. Documented access paths are: AWS Explorer (web browser), AWS CLI bulk, climakitae Python (intake-esm + GUI), direct xarray on S3 (cal-resilience's Architecture D), and a JupyterHub.

### Cal-Adapt JupyterHub is gated

Per Cal-Adapt's documentation: "*The Analytics Engine JupyterHub is currently exclusively provided to energy-sector partners in California, in alignment with funding from the California Energy Commission.*" Cal-resilience cannot use this hosted path. The "ask Cal-Adapt for hosted notebook access" angle is settled — not on offer.

### SageMaker Studio Lab specs (empirically confirmed)

| Property | Value |
|---|---|
| AWS account | Not required |
| Pricing | Free for personal use |
| RAM | 16 GB |
| CPU | 2 vCPU |
| Persistent storage | 15 GB (extensions and packages persist) |
| Session — CPU | **4 hours continuous, 8 hours per 24-hour period** |
| Session — GPU | 4 hours at a time |
| Region | undocumented; not user-selectable; cross-region to cadcat |
| Environment | JupyterLab 4 (since 2025-08-08) |

The 8-hour daily limit is the binding constraint, not the 4-hour continuous limit. For agencies needing 4-8 hours, the workflow can split across two sessions in the same day with `--resume` to skip already-cached cells.

### SPI agency segmentation

Empirical query of `services8.arcgis.com/.../SPIPublicMapViewer/FeatureServer/1` (Structure layer) returned 26,152 facilities across 107 agencies, all with valid coordinates. Three structural patterns emerged:

- **Campus-clustered (high fan-out).** CPSU Pomona (254 facilities, 1 cell, 254× collapse); CDCR San Quentin (178 on 1 cell); CSU Fresno (119 on 1 cell). Cell deduplication delivers 100×–250× speedups.
- **Geographic spread (low fan-out).** Judicial Council (118 facilities, 92 cells, 1.3× — courthouses statewide); CHP (183 on 101 cells, 1.8×).
- **Mixed.** Parks (6,149 on 221 cells, 27.8×), UC (4,389 on 71 cells, 61.8×), Caltrans (3,617 on 482 cells, 7.5×).

CDCR appears in SPI as 25+ separate per-institution rows (one per institution: CSP San Quentin, Folsom, Avenal, etc.) rather than as one parent CDCR aggregate. DSH appears as 5 separate hospital rows. CSU and UC similarly split per-campus. This means cal-resilience's `--agency` flag needs an aggregation layer (`config/agency_groups.yaml`) that lets users say `--agency CDCR` and have it resolve to all 25+ institutions.

### Studio Lab viability per agency

Of 107 SPI agencies:

- **105 agencies fit the 4-hour continuous Studio Lab session** (single-shot run)
- **106 agencies fit the 8-hour daily Studio Lab limit** (split across 2 same-day sessions if needed)
- **1 agency (Caltrans, 482 cells, ~12 hours)** exceeds 8 hours daily — this is the only agency that genuinely requires EC2

A few agencies sit near the boundary:

- Forestry/CAL FIRE (339 cells, ~8.5 h projected) is borderline for 8-hour daily limit
- Parks & Rec (221 cells, ~5.5 h projected) needs to split across two same-day sessions for 4h continuous
- UC system aggregated (71 cells, ~1.8 h projected) is comfortable

Caltrans could be split by district (D1-D12), each fitting in Studio Lab — flagged as a v0.2.x ergonomic refinement.

## v0.2 — Dual-path cloud architecture

### Path 1 — SageMaker Studio Lab (primary, ~99% of use cases)

**Used for:**

- **Single-agency portfolio assessment.** Most LEED v5 climate-resilience commissions are agency-scale. v0.2 ships an `--agency "STATE HOSPITALS - NAPA"` (or any of the 107 agency strings, or aggregated names like `CDCR`) and runs prefetch + assessment + LEED workbook in a single Studio Lab session.
- **Phase C reviewer reproducibility.** External methodology reviewers (per proposal 0004 Track 1) clone cal-resilience into Studio Lab, click "Run all" on the walkthrough notebook, and reproduce the LA County 56 pilot in <30 minutes. Zero AWS account, zero credit-card wall.
- **Contributor onboarding.** Undergrads, grad students, and external contributors iterate on Block 9 methodology research without provisioning anything.
- **Tutorials and documentation walkthroughs.**

**Constraints:**

- 16 GB RAM, 2 vCPU, 15 GB persistent storage
- 4-hour continuous CPU, 8-hour daily total
- Cross-region S3 (Studio Lab region → cadcat us-west-2)
- For agencies needing 4-8 h: split across same-day sessions; `--resume` makes this trivial

**Implementation notes for v0.2:**

- Add `notebooks/studio_lab_agency_walkthrough.ipynb` demonstrating the full agency workflow
- Add `notebooks/studio_lab_benchmark.ipynb` for benchmarking and validating new Studio Lab sessions (already drafted)
- Document the `--agency` flag prominently in README
- Cache hits matter even more in Studio Lab than locally — the 15 GB persistent storage holds the agency cache across sessions, so re-runs are near-instant
- `config/agency_groups.yaml` aggregates per-institution SPI rows under parent banners (CDCR → 25+ institutions; DSH → 5 hospitals; CSU → 23 campuses; UC → 10 campuses; Caltrans → 12 districts; Parks → regions if available)

### Path 2 — EC2 us-west-2 (occasional, full-state and Caltrans)

**Used for:**

- **Full-state rebuild.** Methodology consolidation passes, run-007b-style end-to-end runs, infrastructure work (e.g., the next post-D-style architectural intervention). ~$8-25 per rebuild on m6i.4xlarge (~10-30 h × $0.768/h on-demand) plus EBS storage.
- **Caltrans** — the one top-30 agency that exceeds 8-h Studio Lab daily limit. Could be split across two Studio Lab days via the regional approach (D1-D12 each fits Studio Lab), but EC2 is more ergonomic for one-shot.
- **Cross-agency analytics** — proposal 0006 capability 4 (statewide leaderboards, cross-agency vulnerability comparisons).
- **Maintainer batch operations** — cell wipes, methodology consolidations.

**Constraints:**

- AWS account + payment required
- m6i.4xlarge (16 vCPU, 64 GB RAM) recommended — matches cal-resilience's CPU-bound prefetch workload
- In-region S3 (no cross-region penalty)
- Provision → run → terminate; no persistent compute footprint

### Path selection rule of thumb

```
agency cell count × 10s × 9 specs / 3600  →  hours

≤ 3.5 h  →  Studio Lab single session (comfortable)
3.5-4 h  →  Studio Lab single session (tight)
4-8 h    →  Studio Lab split across 2 same-day sessions
> 8 h    →  EC2 us-west-2 (or split-by-region for Caltrans)
```

Of the 107 SPI agencies, only Caltrans (~12 h) falls into the EC2-required bucket.

## Empirical estimates (pre-Studio Lab benchmark)

These projections are conservative pending the empirical Studio Lab benchmark. The benchmark notebook (`notebooks/studio_lab_benchmark.ipynb` once landed) will produce hard numbers; this addendum will be revised if the benchmark substantively shifts the estimates.

| Agency | Facilities | Cells | Studio Lab estimate | Verdict (4h / 8h) |
|---|---|---|---|---|
| DSH (aggregated 5 hospitals) | ~700 | ~7 | ~10 minutes | ✅ / ✅ |
| CDCR (aggregated 25 institutions) | ~1,650 | ~25 | ~40 minutes | ✅ / ✅ |
| Judicial Council | 118 | 92 | ~2.3 hours | ✅ / ✅ |
| UC system | 4,389 | 71 | ~1.8 hours | ✅ / ✅ |
| CSU system | ~1,500 | ~77 | ~1.9 hours | ✅ / ✅ |
| Parks & Rec | 6,149 | 221 | ~5.5 hours | ⚠️ tight / ✅ |
| Forestry (CAL FIRE) | 1,973 | 339 | ~8.5 hours | ❌ / ⚠️ borderline |
| Caltrans | 3,617 | 482 | ~12 hours | ❌ / ❌ EC2 needed |
| Full SPI rebuild | 26,152 | 1,528 | ~38 hours | ❌ / ❌ EC2 needed |

The 10s-per-(cell × spec) assumption underlying these projections will be empirically validated by the Studio Lab benchmark. Likely outcomes:

- **Faster (5-8s/cell).** More agencies move to "comfortable" tier. Forestry and Parks shift to comfortable in 4h continuous.
- **Matches (~10s/cell).** Table above stands.
- **Slower (15-20s/cell).** More agencies need split-sessions or EC2. The "EC2 needed" list could grow to include UC, Forestry, Parks, Caltrans (and possibly Judicial Council at the high end).

The investigation memo flagged 10s/cell as conservative, and Studio Lab's cross-region penalty was modeled into that estimate. The true rate is likely ≤10s/cell.

## Recommended priority agencies for v0.1.x validation

Three agencies are natural candidates for first cal-resilience validation against SPI before scaling to all 107:

1. **DSH (Department of State Hospitals)** — 5 hospitals, ~150 structures, ~7 unique cells. Studio Lab: ~10 minutes. Phase C crosswalk: documented in proposal 0004. Smallest agency = sanity check.
2. **CDCR (California Department of Corrections and Rehabilitation)** — 25+ separate institution rows in SPI; aggregated ~1,650 facilities across ~25 cells. Studio Lab: ~40 minutes. Phase C crosswalk: documented in proposal 0004. Tests the campus-clustered pattern (massive cell-collapse).
3. **Judicial Council of California** — 118 facilities, 92 cells (1.3× fan-out, no clustering benefit). Studio Lab: ~2.3 h. Reachable through SPI like any other agency. Tests the geographically-spread pattern (courthouses statewide).

These three exercise the three structural patterns the framework will encounter across all 107 agencies (clustered, spread, mixed). Validating against them before scaling is methodologically sound.

## Cost analysis

### Studio Lab path (primary)

**Marginal cost: $0** for any single-agency analysis.

Cross-region S3 reads from Studio Lab to cadcat are on Cal-Adapt's tab under the AWS Open Data Sponsorship Program. Sustained heavy usage at agency-scale across many concurrent users could approach Cal-Adapt's sponsorship cap; this is flagged as an open question worth raising in any future Cal-Adapt outreach.

### EC2 path (occasional)

| Workload | EC2 wall-clock | On-demand cost |
|---|---|---|
| Full SPI rebuild | ~10-30 h | $8-23 |
| Caltrans (single agency) | ~3-6 h | $2-5 |
| LA County 56 (Phase C pilot) | <1 h | <$1 |

Plus EBS gp3 storage at ~$0.50/day for 200 GB.

For a maintainer running occasional methodology-consolidation rebuilds (e.g., 1-2× per quarter), annual EC2 spend is ~$50-100. Trivial vs the operational cost of local prefetch.

### Implicit opportunity cost (current local fiber)

Current 18-day 423-facility prefetch wall-clock × ~8 hours/day attention × ~$50/hr opportunity cost ≈ $7,200 implicit per rebuild. Even at full on-demand EC2 pricing, cloud is 3-4 orders of magnitude cheaper than the current implicit cost.

### Free tier viability (verified not viable)

AWS free tier offers 750 hours/month of t2.micro (1 vCPU, 1 GB RAM) for 12 months. Cal-resilience's working set is 5-10 GB; t2.micro's 1 GB RAM cannot hold it. Free tier is not viable for cal-resilience prefetch. Studio Lab (separate AWS program, 16 GB RAM, free) is the equivalent zero-cost path, but session-limited.

## v0.2.x — Docker image (sequenced after v0.2 dual-path)

### What v0.2.x ships

A published Docker image at GHCR/Docker Hub with all dependencies pinned. Same image used by:

- Local contributors who don't want Python environment setup
- v0.2 EC2 prefetch (the EC2 launches the same image)
- External methodology reviewers wanting reproducibility outside Studio Lab
- Future v0.4+ service architecture

User invocation:

```bash
docker pull ghcr.io/cal-resilience/cal-resilience:v0.2.x
docker run -v ./cache:/cache -v ./output:/output \
    ghcr.io/cal-resilience/cal-resilience:v0.2.x \
    cal-resilience assess --portfolio spi --agency "STATE HOSPITALS" \
                          --output /output
```

### Why v0.2.x not v0.2

Docker image is contributor-convenience work, not scaling work. v0.2's dual-path (Studio Lab + EC2) is what unblocks SPI scaling. v0.2.x Docker image inherits from the v0.2 prefetch architecture and ships once that's stable.

### Effort estimate

| Subtask | Effort |
|---|---|
| Dockerfile authoring (multi-stage build) | 1-2 days |
| Dependency pinning and version reconciliation | 2-3 days |
| GitHub Actions workflow for image build + publish | 1 day |
| Documentation (README updates, methods doc) | 1 day |
| Testing across container runtime versions | 1 day |

**Combined: 6-8 days of focused work** for v0.2.x.

## v0.3 — Water supply attribution per proposal 0007

### Cloud architecture is a prerequisite

Proposal 0007's water supply attribution requires downloading ~70 GB of Noah-MP basin data per realization. At residential bandwidth (~50 MB/sec sustained), that's ~25 minutes per realization × 14 GCMs × 4 scenarios = ~24 hours of pure download time. In Studio Lab cross-region, the same download is unworkable due to session limits.

In an EC2 us-west-2 context, the download is ~5-10 minutes per realization × 56 realizations = ~5-10 hours total.

**v0.3 implementation should run on the v0.2 EC2 path.** Studio Lab is too session-constrained for the Noah-MP basin work.

### What v0.3 inherits from v0.2

- EC2 provisioning scripts
- Cell-deduplication architecture
- Cache management (compressed S3 archive for retrieval)
- Docker image (v0.2.x)
- Cost analysis framework

v0.3 work focuses on water supply methodology and indicators (per proposal 0007), not infrastructure.

## v0.4+ — Service architecture (only with institutional sponsorship)

### What v0.4+ would ship

Hosted service for users without local Python or AWS access. Web UI for portfolio upload + assessment, backend service running cal-resilience, user authentication, storage, optional API access.

This is fundamentally different from v0.1.x-v0.3 because cal-resilience contributors operate shared infrastructure. The operational burden is substantial.

### What v0.4+ requires

**Institutional sponsorship.** Service architecture cannot be maintained as a volunteer open-source project:

- Engineering operations: 0.5-1 FTE for ongoing maintenance, security updates, on-call response
- Customer support: 0.25-0.5 FTE for user issues
- Infrastructure budget: $5K-50K/month depending on user count
- Legal review: terms of service, privacy policy, data handling agreements
- Compliance: SOC2 or equivalent if institutional users require

These cannot be met by an academic project without explicit sponsorship. A university, state agency, or other institutional sponsor backing an operational team would make this feasible. Without sponsorship, v0.4+ should not happen — operational debt would crater the rest of cal-resilience.

### Why Studio Lab partially obviates v0.4+

The Studio Lab path provides much of what v0.4+ would deliver, at zero ongoing operational burden:

- Users without local Python: open Studio Lab, no install, run cal-resilience
- Users without AWS: Studio Lab requires no AWS account
- Reproducibility: anyone can clone the repo and run in the same Studio Lab environment
- Methodology accessibility: external reviewers reproduce Phase C results in <30 minutes

What Studio Lab does NOT provide and v0.4+ would:

- Always-available compute (Studio Lab has session limits)
- Full-state runs in a single session
- Per-tenant data isolation for institutional portfolios
- Integration with institutional SSO
- Compliance certifications

These are real but not urgent. v0.4+ becomes a question only if specific institutional users with these requirements emerge.

### Decision criteria

Move to v0.4+ only when ALL of these are true:

- v0.3 cloud infrastructure stable, used by ≥5 institutional users
- Studio Lab path has been tried and found insufficient by ≥3 institutional users with concrete reasons
- Specific institutional sponsor committed to ≥1-year operational funding
- Operational team identified (0.5-1 FTE engineering + 0.25-0.5 FTE support)
- Legal review of service terms complete
- Compliance requirements documented (SOC2, data residency, etc.)
- Sustainability plan for if sponsor support ends

If any are unmet, v0.4+ stays in scoping. This is a hard constraint, not a soft preference. Studio Lab's existence makes v0.4+ less urgent than previously framed — the everyday-reviewer case is already covered.

## What's intentionally NOT in this trajectory

1. **No commercial offering.** Cal-resilience is open-source academic infrastructure. If a commercial offering makes sense, separate project with separate org structure.
2. **No managed methodology updates.** v0.4+ service runs the same code as the published Docker image. No "service version" of methodology.
3. **No multi-tenant cross-portfolio analytics on user data.** Pooling user portfolios for cross-analytics requires explicit consent or public data only.
4. **No pre-warmed shared cache before institutional sponsorship.** A "pre-warmed cache via EBS snapshot" feature would help users but adds maintenance burden. Defer to v0.4+.
5. **No multi-cloud at v0.2.** AWS only at v0.2; Azure/GCP defer to v0.4+ if ever.

## Sequencing relative to proposals

| Release | Proposals | Cloud architecture |
|---|---|---|
| v0.1.0 | (foundation) | Local Python (current) |
| v0.1.1-x | 0005 SPI repositioning + Capability B EPW | Local Python (works at reference-portfolio / agency scale only) |
| **v0.2** | (cloud-native foundation) | **Studio Lab primary + EC2 us-west-2 occasional + cell-dedup** |
| v0.2.x | (Docker convenience) | Docker image at GHCR |
| v0.3 | 0007 water supply | Inherits v0.2 EC2 path |
| v0.4+ | (Phase D generalization) | Service architecture (only with institutional sponsorship; partially obviated by Studio Lab) |

## Open questions and follow-ups

1. **Empirical Studio Lab benchmark.** The `studio_lab_benchmark.ipynb` notebook will validate or shift the 10s/cell estimate when Studio Lab access is granted. Likely outcome: estimate is conservative, real numbers are slightly faster.

2. **Studio Lab account onboarding latency.** Manual approval gate at AWS. Worth measuring time-to-access for the first cal-resilience contributor — affects Phase C reviewer onboarding planning.

3. **Cal-Adapt sponsorship cap.** Cross-region S3 reads from Studio Lab are on Cal-Adapt's tab under AWS Open Data Sponsorship. Sustained heavy usage could approach the cap. Worth a brief outreach to Eagle Rock Analytics (`analytics@cal-adapt.org`) sharing cal-resilience's existence and the agency-segmentation finding (most agencies fit in <1 hour Studio Lab cost) — they may have access pattern recommendations or want to track cal-resilience as a downstream consumer. Low-cost, high-upside.

4. **Caltrans regional split** — D1-D12 each fits Studio Lab. v0.2.x could ship `--agency Caltrans --region D7` ergonomic refinement that lets even the largest agency stay in Studio Lab.

5. **Agency name normalization.** The `config/agency_groups.yaml` mapping is real v0.2 work. Initial scope: CDCR (~25 institutions), DSH (5 hospitals), CSU (23 campuses), UC (10 campuses), Caltrans (12 districts), possibly Parks (regions). Lower-priority agencies can stay flat.

## Cross-references

- `docs/proposals/0003-future-weather-library-and-site-screening.md` — proposal 0003 v2; Future Weather Library (v0.1.x Capability B, runs on Studio Lab path) and polygon-aware site screening (v0.4 Capability A, runs on either path depending on portfolio scale)
- `docs/proposals/0004-phase-c-publication-plan.md` — external review framework requiring reproducibility
- `docs/proposals/0005-spi-repositioning.md` — v0.1.x portfolio that requires v0.2 cloud for SPI scale
- `docs/proposals/0007-water-supply-attribution.md` — v0.3 work requiring v0.2 cloud infrastructure
- `docs/ROADMAP.md` — overall release sequence
- An internal empirical investigation informed this addendum
- `notebooks/studio_lab_benchmark.ipynb` — empirical validation notebook for v0.2 Studio Lab path

## Summary of decisions

| Decision area | Commitment |
|---|---|
| v0.1.x cloud architecture | None (local Python; works at reference-portfolio / agency scale only) |
| v0.2 cloud architecture | **Dual-path: Studio Lab (primary) + EC2 us-west-2 (occasional)** |
| v0.2.x cloud architecture | Docker image at GHCR (contributor convenience) |
| v0.3 cloud architecture | Inherits v0.2 EC2 path (proposal 0007 needs it) |
| v0.4+ cloud architecture | Service architecture (only with institutional sponsorship; partially obviated by Studio Lab) |
| Free-tier viability | Not viable (t2.micro too small); Studio Lab is the zero-cost path instead |
| Default cost model | Studio Lab (free) for ~99% of use cases; EC2 ($5-15/rebuild) for occasional infrastructure |
| Spot instances | Defer to v0.2.x (interruption handling complexity) |
| AWS Explorer Functions / JupyterHub paths | Resolved as unavailable; cal-resilience self-hosts via Studio Lab + EC2 |
| Cell deduplication | Essential for both Studio Lab and EC2 paths; v0.2 priority |
| Agency-as-primary-unit | Confirmed empirically; proposal 0005 revision reflects this |
| Multi-cloud | AWS only at v0.2; Azure/GCP defer to v0.4+ |
| Pre-warmed shared cache | Not at v0.3; v0.4+ with sponsorship |
| Commercial offering | Out of scope; not in this trajectory |
| Service architecture without sponsor | Explicit "no"; would crater the project. Studio Lab partially obviates. |
