"""No test asserts only negatives against an optional resource without a control.

This is the failure #298 had to fix. `test_a_distant_nearest_match_is_dropped`
built a `SwrcbSablSource` on the default layer path, asserted the result `is
None`, and passed -- in CI, where that layer does not exist and *every* lookup
returns None. It tested nothing for as long as it existed, and it looked exactly
like a test that worked.

The shape has three parts, and all three are needed before it is a problem:

1. every assertion in the test is a negative (`is None`, `not x`, `== 0`, ...),
   so the test passes when the system under test does nothing at all;
2. it touches an **optional** resource -- a cache, a layer, a raster -- which
   is absent in CI, so "does nothing at all" is the normal state there;
3. nothing else establishes that the resource loaded.

Part 3 is what most of this repo already gets right, usually without anyone
naming it. `test_a_distant_nearest_match_is_capped` sits beside
`test_the_cap_can_be_disabled`, whose docstring says outright that it "proves
the cap rather than a missing layer is what drops the distant point". A sibling
that asserts a positive through the same call is a control: if the layer were
missing, the sibling would fail first and the negative would never be trusted on
its own.

So the rule enforced here is not "do not assert negatives" -- that would be
absurd, and ~186 tests legitimately do. It is: **an all-negative test that
depends on an optional resource must have a control.** Any of these satisfies it:

* a synthetic fixture (`tmp_path`, `monkeypatch`) -- the resource is built by
  the test, so it cannot be absent;
* a skip guard -- the test does not run when the resource is missing;
* a sibling test in the same file asserting a positive through one of the same
  calls.

The scan is deliberately narrow. It flags a test only when all three parts hold
and no control is present, which across this suite is a handful of candidates
rather than a wall of noise. A broader heuristic was tried first and produced
138 hits, nearly all legitimate -- an audit nobody can act on is worse than no
audit.
"""

from __future__ import annotations

import ast
import pathlib
import re

TESTS = pathlib.Path(__file__).parent

#: An assertion that holds when nothing happened.
NEGATIVE = re.compile(
    r"(\bis None\b|\bis False\b|\.empty\b|==\s*\[\]|==\s*0\b|==\s*\{\}|"
    r"len\([^)]*\)\s*==\s*0|^\s*assert not\s)",
    re.M,
)
#: `is not None` contains "not" and is the opposite of a negative.
POSITIVE_TELL = re.compile(r"is not None|!=")
CONTROLLED = re.compile(r"skipif|pytest\.skip|mark\.slow")
#: Names that only resolve if an optional on-disk artefact is present.
OPTIONAL_RESOURCE = re.compile(
    r"geoparquet|\.tif\b|data/interim|data/raw|is_offline_ready|"
    r"_layer_path|cell_cache_path|catalog|raster"
)

#: Reviewed and accepted. Each entry needs a reason, not just a path.
ALLOWLIST: dict[str, str] = {}


def _calls(fn: ast.FunctionDef) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                out.add(f.id)
            elif isinstance(f, ast.Attribute):
                out.add(f.attr)
    return out


def _synthetic_fixtures(tree: ast.Module, lines: list[str]) -> set[str]:
    """Fixtures in this file that construct the resource themselves."""
    names = {"tmp_path", "monkeypatch"}
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef) or not fn.decorator_list:
            continue
        decorated = any("fixture" in ast.dump(d) for d in fn.decorator_list)
        body = "\n".join(lines[fn.lineno - 1 : fn.end_lineno])
        if decorated and "tmp_path" in body:
            names.add(fn.name)
    return names


def _offenders() -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    for path in sorted(TESTS.glob("test_*.py")):
        src = path.read_text()
        lines = src.splitlines()
        try:
            tree = ast.parse(src)
        except SyntaxError:  # pragma: no cover - a broken test file fails elsewhere
            continue

        synth = _synthetic_fixtures(tree, lines)
        header = src[: src.find("def test")] if "def test" in src else src
        file_controlled = bool(CONTROLLED.search(header))

        info: dict[str, tuple[ast.FunctionDef, bool, bool, set[str]]] = {}
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("test"):
                continue
            asserts = [n for n in ast.walk(fn) if isinstance(n, ast.Assert)]
            texts = ["\n".join(lines[a.lineno - 1 : (a.end_lineno or a.lineno)]) for a in asserts]
            all_neg = bool(asserts) and all(
                NEGATIVE.search(t) and not POSITIVE_TELL.search(t) for t in texts
            )
            any_pos = any(not NEGATIVE.search(t) or POSITIVE_TELL.search(t) for t in texts)
            info[fn.name] = (fn, all_neg, any_pos, _calls(fn))

        for name, (fn, all_neg, _, calls) in info.items():
            if not all_neg:
                continue
            body = "\n".join(lines[fn.lineno - 1 : fn.end_lineno])
            params = {a.arg for a in fn.args.args}
            if params & synth or "tmp_path" in body or "monkeypatch" in body:
                continue
            if file_controlled or CONTROLLED.search(body):
                continue
            if not (OPTIONAL_RESOURCE.search(body) or OPTIONAL_RESOURCE.search(src[:2500])):
                continue
            # A sibling asserting a positive through the same call is the control.
            if any(
                other != name and pos and (calls & other_calls)
                for other, (_, _, pos, other_calls) in info.items()
            ):
                continue
            key = f"{path.name}::{name}"
            if key in ALLOWLIST:
                continue
            found.append((path.name, fn.lineno, name))
    return found


def test_no_uncontrolled_all_negative_tests_against_optional_resources() -> None:
    offenders = _offenders()
    assert not offenders, (
        "These tests assert only negatives, depend on an optional resource, and "
        "have no control — so they pass in CI whether or not the code works:\n"
        + "\n".join(f"  {f}:{ln}  {n}" for f, ln, n in offenders)
        + "\n\nGive each one a control: a tmp_path fixture, a skip guard, or a "
        "sibling test asserting a positive through the same call. If it is "
        "genuinely fine, add it to ALLOWLIST with a reason."
    )


def test_the_scan_can_actually_detect_the_shape() -> None:
    """The audit's own control. A scan that silently matches nothing would pass
    this file forever — which is the exact failure it exists to catch."""
    sample = """
def test_looks_fine() -> None:
    src = SomeSource()          # data/interim layer, absent in CI
    assert src.find(1.0, 2.0) is None
"""
    tree = ast.parse(sample)
    lines = sample.splitlines()
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))
    asserts = [n for n in ast.walk(fn) if isinstance(n, ast.Assert)]
    texts = ["\n".join(lines[a.lineno - 1 : (a.end_lineno or a.lineno)]) for a in asserts]
    assert asserts, "the sample has no assertion to classify"
    assert all(NEGATIVE.search(t) and not POSITIVE_TELL.search(t) for t in texts)
    assert OPTIONAL_RESOURCE.search(sample)
    # And the inverse: a positive assertion must NOT read as a negative.
    pos = "assert src.find(1.0, 2.0) is not None"
    assert POSITIVE_TELL.search(pos)
