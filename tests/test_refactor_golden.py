"""The facility path is unchanged by the array-native refactor (proposal 0012, PRs 2a, 2b).

``tests/fixtures/refactor_golden/extreme_heat.json`` (PR 2a) and the extreme
cold, high wind, drought and compound fire-weather files (PR 2b) were generated
by ``scripts/make_refactor_golden.py`` from the commit before each refactor. Every
field of every result must match it exactly: floats compared as dtype-tagged
``repr``, categories, agreement, labels and notes. A difference is a behaviour
change and fails here; regenerating the golden file to make it pass defeats the
gate (proposal 0012, decision D8).

The heat file was regenerated once on purpose, for a decided behaviour change:
cooling degree days moved from the daily maximum to the daily mean
(``docs/methods/degree_days.md``, "Correction"). The script's docstring says
what the regenerated file may differ in. All four hazard files gained the
``horizon_scores`` key on 2026-12-04 and are otherwise unchanged (the script's
docstring again).

On the numeric stack that generated the files (``environment.json``) the
comparison is strict. On another one -- CI installs the newest libraries on
x86 -- floats may differ by a few float32 ULPs; categories, agreement, labels
and strings may not. The refactor itself is checked strictly before and after
on one machine.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "make_refactor_golden.py"


@pytest.fixture(scope="module")
def golden_mod():
    spec = importlib.util.spec_from_file_location("make_refactor_golden", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def computed(golden_mod):
    return golden_mod.compute()


def test_every_case_is_byte_identical_to_the_pre_refactor_golden(golden_mod, computed) -> None:
    golden = json.loads(golden_mod.GOLDEN_PATH.read_text())
    problems = golden_mod.diff(golden, computed, ulps=golden_mod.comparison_ulps())
    assert not problems, "\n".join(problems[:20])


@pytest.fixture(scope="module")
def computed_hazards(golden_mod):
    return golden_mod.compute_hazards()


@pytest.mark.parametrize("hazard", ["extreme_cold", "high_wind", "drought", "wildfire_compound"])
def test_every_other_pattern_a_hazard_is_byte_identical_to_its_golden(
    golden_mod, computed_hazards, hazard
) -> None:
    golden = json.loads(golden_mod.HAZARD_GOLDEN_PATHS[hazard].read_text())
    problems = golden_mod.diff(golden, computed_hazards[hazard], ulps=golden_mod.comparison_ulps())
    assert not problems, "\n".join(problems[:20])


def test_the_2b_golden_covers_the_edge_cases(golden_mod) -> None:
    for path in golden_mod.HAZARD_GOLDEN_PATHS.values():
        golden = json.loads(path.read_text())
        assert set(golden) == set(golden_mod.CASES_2B)
    assert {"all_nan", "nan_runs_and_days", "pr_spike_at_window_start"} <= set(golden_mod.CASES_2B)


def test_the_golden_covers_the_edge_cases(golden_mod) -> None:
    golden = json.loads(golden_mod.GOLDEN_PATH.read_text())
    assert set(golden) == set(golden_mod.CASES)
    assert {"all_nan", "nan_runs_and_days", "year_boundary_spells"} <= set(golden)


def test_the_canonical_form_tells_float32_from_float64(golden_mod) -> None:
    import numpy as np

    assert golden_mod.canon(np.float32(0.1)) != golden_mod.canon(np.float64(np.float32(0.1)))
    assert golden_mod.canon(float("nan")) == "float:nan"


def test_the_foreign_stack_tolerance_is_floats_only(golden_mod) -> None:
    """A rounding unit passes on a foreign stack; a category never does, and
    nothing passes on the generating stack."""
    import numpy as np

    x = np.float32(1.8022179)
    a, b = golden_mod.canon(float(x)), golden_mod.canon(float(np.nextafter(x, np.float32(2))))
    assert golden_mod.diff(a, b, ulps=4) == []
    assert golden_mod.diff(a, b) != []  # strict
    assert golden_mod.diff("high", "medium", ulps=4) != []
    assert golden_mod.diff(golden_mod.canon(np.float32(1.0)), golden_mod.canon(1.0), ulps=4) != []


def test_the_generating_stack_is_recorded(golden_mod) -> None:
    recorded = json.loads(golden_mod.ENVIRONMENT_PATH.read_text())
    assert set(recorded) == {"numpy", "xarray", "bottleneck", "machine"}
