# Contributing to Cal Resilience

Thanks for helping improve the Cal Resilience framework. Cal
Resilience is open-source climate and natural-hazard resilience
screening for California building portfolios. The default portfolio
source is the California DGS State Property Inventory (SPI), and the
architecture is portfolio-agnostic — a user can screen any portfolio
via `--portfolio <path>` (CSV / GeoJSON / XLSX / Parquet). Pull
requests that broaden coverage, refine methodology, or add hazards
are welcome.

This guide is aimed at student collaborators from the University
of San Francisco Geospatial Lab (undergraduate) and Yale
(postgraduate), plus anyone else who wants to pick up a hazard
stub or a methodology research issue. Two companion docs cover
specifics in more depth:

* [`SETUP.md`](SETUP.md) — full development environment setup
  (conda, pre-commit, external data, geocoding, prefetch).
* [`docs/methods/contributor_research_workflow.md`](docs/methods/contributor_research_workflow.md)
  — the issue-driven methodology research workflow used by the
  USF + Yale collaboration.

By participating, you agree to abide by the
[Code of Conduct](CODE_OF_CONDUCT.md) (Contributor Covenant 2.1).

## Getting started

```bash
# 1. Fork on GitHub and clone your fork
git clone https://github.com/<you>/cal-resilience.git
cd cal-resilience

# 2. Create the conda environment (Python 3.12 or 3.13)
conda env create -f environment.yml
conda activate cal-resilience
pip install -e ".[dev]"

# 3. Install pre-commit hooks (one-time per clone)
pre-commit install
pre-commit install --hook-type commit-msg

# 4. Verify the suite passes (use the environment interpreter — see note below)
pytest -m "not slow"
```

**Run everything inside the environment.** Use an activated shell or
prefix commands with `conda run -n cal-resilience`. If the base conda
env's `PROJ_DATA` leaks into your shell, geo/CRS operations fail with a
phantom `CRSError: Invalid projection: EPSG:4326 ... no database
context specified`. Sanity check (must print `WGS 84`):
`conda run -n cal-resilience python -c "from pyproj import CRS; print(CRS.from_epsg(4326).name)"`.
See `SETUP.md` Step 3 for the full explanation.

`SETUP.md` covers the longer paths (placing reference data,
running the geocoder, the Cal-Adapt prefetch).

## Where to contribute

* **Hazard implementations.** LEED v5 hazards not yet implemented
  carry stubs in `cal_resilience/hazards/`. The
  [`extreme_heat.py`](cal_resilience/hazards/extreme_heat.py)
  module is the reference for Pattern A;
  [`wildfire.py`](cal_resilience/hazards/wildfire.py) and
  [`landslides.py`](cal_resilience/hazards/landslides.py) are
  references for Pattern B / C. See
  [`docs/adding_a_hazard.md`](docs/adding_a_hazard.md) for the
  end-to-end walkthrough (class + registration + config + test).
  Open a `[Implement]` issue first so two contributors don't race.
* **Methodology research.** Six bounded research issues are live
  with the `methods-review` label. Each issue's template
  documents the exact deliverable, the maintainer's downstream
  action, and a level (`level-ugrad` / `level-grad`) so each side
  of the USF + Yale collaboration can pick fitting work. See
  [`docs/methods/contributor_research_workflow.md`](docs/methods/contributor_research_workflow.md)
  for the full lifecycle.
* **Bug reports + feature requests.** GitHub Issues for either.
  For methodology questions about an existing module, open under
  `methods-review`; for bugs, open as plain Issues. For broader
  design discussion, GitHub Discussions.
* **Documentation.** The methods doc family in `docs/methods/`
  is intentionally substantial; each one explains *why* the
  framework chose a methodology, not just what it does. PRs that
  refine wording, fix references, or add citations against
  primary sources are valued.

## Development workflow

1. Branch from `main` with a short descriptive prefix:

   ```bash
   git checkout -b feat/h-flooding-coastal-vve     # new feature
   git checkout -b fix/calfire-fhsz-vintage-bug    # bug fix
   git checkout -b docs/extreme-heat-eht-rationale # docs only
   ```

2. Make focused commits — one logical change each. The repo
   uses [Conventional Commits](https://www.conventionalcommits.org/):

   * `feat:` new functionality
   * `fix:` bug fix
   * `docs:` documentation only
   * `test:` test-only changes
   * `refactor:` non-behavior-changing cleanup
   * `chore:` build / tooling changes

3. Run the full local check before pushing:

   ```bash
   pytest -m "not slow"
   ruff check cal_resilience tests
   black --check cal_resilience tests
   ```

   The pre-commit hooks run the same checks at commit time so the
   loop is fast — what passes locally passes CI. They also scan staged
   changes for secrets with gitleaks (rules in `.gitleaks.toml`). If it flags
   a false positive, add a narrow pattern to the allowlist there rather than
   skipping the hook.

4. Open a pull request against `main`. Smaller PRs land faster:
   one hazard, one bug, or one methodology improvement per PR.

## Coding conventions

* **Formatter**: Black, line length 100 (configured in
  `pyproject.toml`).
* **Linter**: Ruff with rule sets `E,F,W,I,UP,B,SIM,RUF`.
* **Types**: gradual; every public function takes type hints.
* **Imports**: organised by ruff (isort).
  `from __future__ import annotations` at the top of every module.
* **Logging**: `log = logging.getLogger(__name__)`, never `print`.
* **Docstrings**: NumPy-style on every public class and function.
* **No new runtime dependencies** without a written justification
  in the PR description and maintainer sign-off. The dependency
  list in `pyproject.toml` was chosen to keep the stack
  Colab-deployable.
* **No raw API calls from inside the framework**. Every external
  data source goes through a `DataSource` adapter in
  `cal_resilience/data_sources/`. Hazard modules never call
  `climakitae`, FEMA, USGS, or CAL FIRE directly.
* **Configuration-driven thresholds**. All low / medium / high
  scoring breakpoints live in `config/thresholds.yaml`. Don't
  hard-code magic numbers in hazard modules.

## Testing

* **Unit tests**: every module gets a corresponding
  `tests/test_*.py`. Mock external services with the shared
  `fake_cal_adapt` fixture in `tests/conftest.py`. Don't hit
  live Cal-Adapt unless the test is marked `@pytest.mark.slow`.
* **Integration tests** (`@pytest.mark.slow`): one end-to-end
  test per major data source against live data. Excluded from
  the default suite; run manually with `pytest -m slow`.
* **Regression fixtures**: when a hazard's scoring logic is
  finalised, dump output for a fixed mini-portfolio into
  `tests/fixtures/` and assert byte-equality on future runs.

## Commit message hygiene

The repo runs a local `commit-msg` hook (`scripts/check_commit_msg.sh`,
wired in via `.pre-commit-config.yaml`) that rejects messages
referencing automated coding assistants. The aim is to keep the
commit history reading as human-authored work; any maintainer or
contributor can disable the hook in their local clone with
`git config core.hooksPath /dev/null` if they prefer, but
upstream commits land through this filter.

## PR review expectations

* Reviewers check scientific correctness against published
  California guidance (CDCR + DSH sustainability roadmaps,
  CAL FIRE FHSZ, OPC SLR guidance, USGS NSHM). Cite the source
  in the PR body when changing thresholds or methodology.
* Reviews land within 3-5 days during the academic semester.
* For changes to calibrated configuration
  (`config/thresholds.yaml`, `config/hazards.yaml`,
  `config/scenarios.yaml`), include the rationale and the source
  in the PR description. These files are reviewed line-by-line.

## Methodology research vs. implementation work

The two flows have different shapes:

* **Implementation work** (hazard module, data source, CLI
  command, test, refactor): follows the standard PR workflow
  above. Lands as code under `cal_resilience/`.
* **Methodology research** (literature review, comparison
  analysis, calibration study): follows the workflow in
  [`docs/methods/contributor_research_workflow.md`](docs/methods/contributor_research_workflow.md).
  Lands as a memo under `docs/contributor_research/` or a
  notebook under `notebooks/contributor_research/`, then feeds
  into a separate implementation PR if the research recommends
  a framework change.

If you're not sure which track an issue fits, open it as a plain
GitHub Issue and the maintainer will route or relabel it.

## Questions

* GitHub Issues for bugs and feature requests
* GitHub Discussions for design questions
* Per-issue threads for in-flight work

## License

By contributing, you agree your contributions will be licensed
under the BSD 3-Clause License (see [`LICENSE`](LICENSE)).
