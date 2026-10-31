# Adding a new hazard

Adding a hazard to cal-resilience is deliberately close to "write one
class and register it" — but "register it" spans a handful of concrete
touch points. This HOWTO walks all of them end to end so a new hazard
lands wired into the pipeline, the config, and the test suite.

The reference implementations to copy from:

- **Pattern A** (continuous, ensemble-driven): `cal_resilience/hazards/extreme_heat.py`
- **Pattern B** (deterministic categorical): `cal_resilience/hazards/wildfire.py`
- **Pattern C** (deterministic spatial binary): `cal_resilience/hazards/landslides.py`

See `ARCHITECTURE.md` §3 and `docs/methods/README.md` for what the
three patterns mean.

> **Run everything through the environment.** Every command below
> assumes an activated `cal-resilience` env or a `conda run -n
> cal-resilience` prefix — see `SETUP.md` Step 3 for why (the
> `PROJ_DATA`/CRS footgun).

## 1. Write the hazard class

Create `cal_resilience/hazards/<hazard_id>.py`. Subclass
`HazardAssessor`, set the two class attributes, implement `assess`, and
decorate the class with `@register("<hazard_id>")`:

```python
from cal_resilience.hazards.base import HazardAssessor, HazardResult
from cal_resilience.hazards.registry import register


@register("my_hazard")
class MyHazardAssessor(HazardAssessor):
    hazard_id = "my_hazard"
    required_sources = ["cal_adapt"]   # data-source registry ids this hazard needs

    def assess(self, facility, horizons, detail=None) -> HazardResult:
        # horizons[0] is the baseline; horizons[-1] the service-life horizon.
        # Use self.classify(indicator_name, value) to turn a raw indicator
        # value into a low/medium/high/NA ScoreLevel via config/thresholds.yaml.
        ...
```

Key contract points (all in `cal_resilience/hazards/base.py`):

- `assess(facility, horizons, detail=None)` is the one abstract method.
  It returns a `HazardResult` carrying one or more `IndicatorResult`s.
- `self.classify(indicator_name, value)` reads
  `config/thresholds.yaml` for `self.hazard_id` and returns the
  `ScoreLevel`. If no threshold is configured it returns `"NA"`.
- `self.config` gives you thresholds, indicator definitions, source
  metadata, and the ensemble-handling config.
- `detail` is the Tier 2 building record; v0.1 always passes `None`.

## 2. Register the module for import (the easily-missed step)

The `@register` decorator only runs when the module is imported. The
pipeline imports hazards through
`load_builtin_hazards()` in
[`cal_resilience/hazards/__init__.py`](../cal_resilience/hazards/__init__.py) —
**add your module to that `modules` list** or the hazard is silently
never registered:

```python
modules = [
    "cal_resilience.hazards.extreme_heat",
    ...
    "cal_resilience.hazards.my_hazard",   # <- add this
]
```

## 3. Add the config entries

Three YAML files under `config/` describe each hazard. Copy an existing
hazard's block and adjust. `high_wind` is a compact Pattern A example.

**`config/hazards.yaml`** — the hazard definition and its indicators:

```yaml
  my_hazard:
    id: my_hazard
    leed_name: My Hazard Areas        # label shown in the LEED workbook
    ca_material: true                 # material for California portfolios?
    climate_driven: true              # projected across horizons vs static?
    primary_source: cal_adapt
    arup_sub: <arup subcategory>
    indicators:
      - name: my_indicator
        variable: <cal_adapt variable>
        aggregation: annual_max_daily
        units: <units>
```

**`config/thresholds.yaml`** — the low/medium/high classification per
indicator (this is what `self.classify` reads):

```yaml
  my_hazard:
    my_indicator:
      medium_lower_bound: 12
      high_lower_bound: 18
      direction: ascending    # ascending = higher is worse; descending = lower is worse
      units: <units>
```

**`config/sensitivity_defaults.yaml`** — per-property-type sensitivity
for the new hazard. Add a `my_hazard:` key under each `by_property_type`
block, or rely on the block's `default` (and the top-level `default:
medium`) fallback for any type you don't list explicitly.

## 3b. Two invariants your hazard must honour

Both were learned the expensive way. Each was found only when a specific
facility misbehaved on a real run, and each had been silently wrong for every
run before that.

### An absence of data must never aggregate to a value

If a cell has no data, every statistic derived from it must be `NaN` — never `0`,
never a category.

This is easy to get wrong because the languages help you get it wrong. pandas and
xarray **skip NaN by default**:

```python
series.resample("MS").sum()                 # all-NaN month -> 0.0
series.resample("MS").sum(min_count=1)      # all-NaN month -> NaN   ✓
```

A threshold comparison is the subtle case, and `min_count` cannot save you:

```python
(da < threshold).groupby("time.year").sum()             # NaN compares False -> 0 days
mask = (da < threshold).where(da.notnull())             # restore the missing-ness
mask.groupby("time.year").sum("time", min_count=1)      # -> NaN   ✓
```

Five sites in this codebase had this defect. It produced 0 frost days for an
empty cell, 0 compound fire-weather days (indistinguishable from a benign site),
and monthly precipitation totals of `0.0` that made SPEI's distribution fit fail
on 776 occasions.

**The distinction to preserve is "no rain" versus "no data".** A genuinely
rainless month is `0.0` and must stay `0.0`; over-correcting is a different way
of being wrong. Test both.

CI enforces the detectable half — `scripts/audit_silent_handlers.py` fails on a
reduction that can collapse an absence. Mark a deliberate one
`# nan-ok: <why>`. It cannot catch everything: a classifier that maps `NaN` to a
category, or a function returning `[]` to mean "ready", have no syntactic
signature.

### Compute the fact; do not assert it

Provenance must **report** what happened, not restate what was intended.

```python
"spei_distribution": "Pearson Type III"                  # an assertion
"spei_fit_ok": not any(failed_months)                    # a fact   ✓
```

The first was true when written and false whenever the fit degenerated — which
is exactly the case a reader most needs flagged. The same shape produced a
crosswalk column reporting `declared` for substitutions no human had declared,
and a source reporting itself offline-ready with no cache on disk.

If a docstring, provenance string or default states a property, ask what would
happen if that property stopped holding. If the answer is "nothing, it would
still say this", derive it instead.

## 4. Add the regression test

Every hazard has a `tests/test_hazard_<hazard>.py` that **mocks its
data source** so the fast suite runs offline, plus one
`@pytest.mark.slow` integration test that exercises the real fetch
path. Copy `tests/test_hazard_high_wind.py` as the template:

- Reuse the `_fresh_registries` autouse fixture pattern (it saves and
  restores the hazard/data-source registries between tests).
- Mock the source (e.g. patch `CalAdaptSource`) to return a controlled
  array, then assert your indicator classifies to the expected
  `ScoreLevel` — include at least one fixture that lands in each band
  (a "calm" case below `medium_lower_bound`, a case above
  `high_lower_bound`).
- Add the `@pytest.mark.slow` live test that hits the real source so
  the fetch path stays covered without slowing the default suite.

## 5. Verify

```bash
# The config loader should now count your hazard:
conda run -n cal-resilience python -c "from cal_resilience import load_config; c=load_config(); print(len(c.hazards.hazards), 'hazards')"

# The registry should list it after load_builtin_hazards():
conda run -n cal-resilience python -c "from cal_resilience.hazards import load_builtin_hazards, registry; load_builtin_hazards(); print('my_hazard' in registry.all())"

# Fast suite green (includes your new test, skips slow live tests):
conda run -n cal-resilience pytest -m "not slow"
```

If the config count went up, the registry contains `my_hazard`, and the
fast suite is green, the hazard is fully wired. Open an `[Implement]`
issue first (per `CONTRIBUTING.md`) so two contributors don't race the
same hazard.
