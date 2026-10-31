#!/usr/bin/env python
"""Find exception handlers that swallow failures without a trace (#182).

Five of six consecutive operational failures shared one shape: something failed
quietly and the symptom surfaced somewhere else, later, looking unrelated. The
most expensive was a prefetch where every fetch was hitting a 900 s timeout
while the log showed only cheerful "fetch started" lines -- so a timing analysis
read the gaps between fetch *starts* as fetch *durations* and reported "max 14.9
min per spec". 14.9 min is 894 s. Those were timeouts, and the number was used
to size a statewide projection.

The point is NOT that broad handlers are wrong. Degrading to NA when an optional
corroboration source is unavailable is correct, and the water-supply hazard has
many optional signals by design. The problem is that *correct degradation* and
*bug hiding* look identical from the outside. This script makes the population
countable so it can be triaged and kept triaged.

Three categories, from the issue:

1. **Expected degradation** -- an optional signal is missing and NA is right.
   Wants ``log.debug`` or an explicit provenance record, and the output must say
   the signal is absent.
2. **Unexpected failure** -- something that should have worked did not. Wants
   ``log.warning`` at minimum, naming what failed and how long it took.
3. **Invariant violation** -- a guard testing the wrong property, or a result
   computed and then ignored. Wants a loud failure at the point of occurrence.

A handler is reported when it catches broadly (``except:``, ``Exception``, or
``BaseException``) and its body neither logs, re-raises, nor raises something
else. Handlers carrying an explicit ``# silent-ok:`` marker comment are counted
separately as reviewed -- that is how a category-1 site records that someone
looked at it and decided silence is correct.

Usage::

    python scripts/audit_silent_handlers.py                  # summary
    python scripts/audit_silent_handlers.py --list           # every site
    python scripts/audit_silent_handlers.py --max 19         # CI ratchet
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import sys
from collections import Counter
from dataclasses import dataclass

DEFAULT_ROOTS = ("cal_resilience",)

#: Attribute chains that count as "this handler said something".
_LOG_CALLS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical"})

#: A handler may opt out by carrying this marker on the ``except`` line or on
#: any line of its body. Use it where silence is the reviewed, correct answer,
#: and say why on the same line.
SILENT_OK_MARKER = "silent-ok:"


@dataclass(frozen=True)
class Site:
    path: str
    line: int
    caught: str
    reviewed: bool
    reason: str

    def __str__(self) -> str:
        tag = "reviewed" if self.reviewed else "SILENT  "
        return f"{tag} {self.path}:{self.line} except {self.caught}: {self.reason}"


def _caught_name(handler: ast.ExceptHandler) -> str | None:
    """Return the caught type if it is a broad one, else None."""
    if handler.type is None:
        return "bare"
    node = handler.type
    if isinstance(node, ast.Name) and node.id in ("Exception", "BaseException"):
        return node.id
    # `except (Exception, KeyboardInterrupt):` still catches broadly.
    if isinstance(node, ast.Tuple):
        for elt in node.elts:
            if isinstance(elt, ast.Name) and elt.id in ("Exception", "BaseException"):
                return elt.id
    return None


def _speaks(body: list[ast.stmt]) -> bool:
    """Does this handler body log, re-raise, or raise?

    Only the handler's own statements count -- a log inside a nested function
    defined in the handler does not run when the exception is caught.
    """
    # NOT ast.walk: it descends into nested defs, and a log inside a function
    # merely *defined* in the handler never runs. Counting it would be a false
    # negative -- the one failure mode that matters for a ratchet, since it
    # reports clean while the population grows.
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            continue
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Attribute) and fn.attr in _LOG_CALLS:
                return True
            # warnings.warn(...)
            if isinstance(fn, ast.Name) and fn.id == "warn":
                return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def _classify_body(body: list[ast.stmt]) -> str:
    """A one-line hint at what the handler does instead of speaking."""
    if len(body) == 1:
        only = body[0]
        if isinstance(only, ast.Pass):
            return "pass"
        if isinstance(only, ast.Return):
            value = only.value
            if value is None or (isinstance(value, ast.Constant) and value.value is None):
                return "return None"
            return "returns a fallback value"
        if isinstance(only, ast.Continue):
            return "continue"
    return f"{len(body)} statement(s), no log and no raise"


def scan_file(path: pathlib.Path) -> list[Site]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError) as exc:
        print(f"skipped {path}: {exc}", file=sys.stderr)
        return []

    lines = source.splitlines()
    found: list[Site] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        caught = _caught_name(node)
        if caught is None or _speaks(node.body):
            continue

        end = max((getattr(s, "end_lineno", s.lineno) or s.lineno) for s in node.body)
        span = lines[node.lineno - 1 : end]
        reviewed = any(SILENT_OK_MARKER in line for line in span)
        found.append(
            Site(
                path=str(path),
                line=node.lineno,
                caught=caught,
                reviewed=reviewed,
                reason=_classify_body(node.body),
            )
        )
    return found


#: Reductions that collapse an all-missing array to a number instead of NaN.
#: `sum` is the dangerous one -- pandas and xarray both skip NaN by default and
#: return 0 for an all-NaN group unless `min_count` says otherwise. `mean`,
#: `median`, `max` and `min` already return NaN, so they are not flagged.
_COLLAPSING_REDUCERS = frozenset({"sum", "nansum"})

#: The comparison operators that destroy missing-ness before any reduction can
#: see it: NaN compares False, so the array is already boolean by then.
_COMPARISONS = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)

NAN_OK_MARKER = "nan-ok:"


@dataclass(frozen=True)
class Reduction:
    """A reduction that may turn "no data" into a number."""

    path: str
    line: int
    kind: str
    detail: str
    reviewed: bool

    def __str__(self) -> str:
        tag = "reviewed" if self.reviewed else "COLLAPSE"
        return f"{tag} {self.path}:{self.line} {self.kind}: {self.detail}"


def _has_min_count(call: ast.Call) -> bool:
    return any(k.arg == "min_count" for k in call.keywords)


def scan_reductions(path: pathlib.Path) -> list[Reduction]:
    """Find reductions that can collapse an all-missing array to a value.

    Two shapes, from five real instances (#199, #205, #206):

    1. ``.sum()`` with no ``min_count``. pandas and xarray skip NaN and return
       0.0 for an all-NaN group. ``daily_to_monthly`` did this, so a masked
       LOCA2 cell produced monthly totals of 0.0, P-PET became a constant, and
       Pearson III failed every calendar month -- 776 warnings traced to one
       cell with no data.

    2. A COMPARISON feeding a reduction. ``(da > threshold).sum()`` cannot be
       fixed with ``min_count`` at all: NaN compares False, so the missing-ness
       is already gone by the time the sum runs. ``annual_count_below`` did
       this and reported 0 frost days for an empty cell;
       ``annual_concurrent_exceedance_days`` reported 0 compound fire-weather
       days, indistinguishable from a benign site.

    Not everything flagged is wrong -- counting rows with ``notna().sum()`` is
    correct and deliberate. Mark those ``# nan-ok: <why>``, the same convention
    as ``silent-ok:``.
    """
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError):
        return []

    lines = source.splitlines()
    found: list[Reduction] = []

    def reviewed_at(lineno: int) -> bool:
        """Is this call covered by a `# nan-ok:` marker?

        Walks the whole contiguous comment block above the call rather than a
        fixed number of lines. A fixed window silently stopped covering a
        marker the moment its justification grew past two lines -- which is
        precisely when the justification is worth reading.
        """
        if NAN_OK_MARKER in lines[lineno - 1]:
            return True
        i = lineno - 2  # 0-indexed line above the call
        while i >= 0:
            stripped = lines[i].strip()
            if not stripped:
                i -= 1
                continue
            if not stripped.startswith("#"):
                # not a comment, and not a continuation of the call expression
                if stripped.endswith((",", "(", ".")) or stripped.startswith("."):
                    i -= 1
                    continue
                return False
            if NAN_OK_MARKER in stripped:
                return True
            i -= 1
        return False

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        name = node.func.attr
        if name not in _COLLAPSING_REDUCERS:
            continue
        if _has_min_count(node):
            continue

        # Is the thing being reduced a comparison? Then min_count cannot help.
        target = node.func.value
        inner = target
        while isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute):
            inner = inner.func.value  # unwrap .groupby(...) / .resample(...)
        is_cmp = isinstance(inner, ast.Compare) and any(
            isinstance(op, _COMPARISONS) for op in inner.ops
        )
        found.append(
            Reduction(
                path=str(path),
                line=node.lineno,
                kind="comparison-then-reduce" if is_cmp else f".{name}() without min_count",
                detail=(
                    "NaN compares False, so missing-ness is destroyed before the "
                    "reduction -- min_count cannot fix this one"
                    if is_cmp
                    else "an all-NaN group returns 0, not NaN"
                ),
                reviewed=reviewed_at(node.lineno),
            )
        )
    return found


def count_suppress(path: pathlib.Path) -> int:
    """Count ``contextlib.suppress`` / ``suppress`` context managers.

    Silent by construction, and not triaged the same way -- a suppress is
    already an explicit, narrow statement of intent, whereas a bare
    ``except Exception: pass`` reads as an oversight. Reported so the number
    stays visible rather than gated on.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError):
        return 0
    n = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.With | ast.AsyncWith):
            continue
        for item in node.items:
            fn = item.context_expr
            if isinstance(fn, ast.Call):
                target = fn.func
                if (isinstance(target, ast.Attribute) and target.attr == "suppress") or (
                    isinstance(target, ast.Name) and target.id == "suppress"
                ):
                    n += 1
    return n


def scan(roots: list[str]) -> list[Site]:
    sites: list[Site] = []
    for root in roots:
        base = pathlib.Path(root)
        paths = [base] if base.is_file() else sorted(base.rglob("*.py"))
        for path in paths:
            sites.extend(scan_file(path))
    return sorted(sites, key=lambda s: (s.path, s.line))


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "roots",
        nargs="*",
        default=list(DEFAULT_ROOTS),
        help=f"Files or directories to scan (default: {' '.join(DEFAULT_ROOTS)}).",
    )
    parser.add_argument("--list", action="store_true", help="Print every site, not just counts.")
    parser.add_argument(
        "--include-reviewed",
        action="store_true",
        help=f"Also list sites marked '# {SILENT_OK_MARKER} why'.",
    )
    parser.add_argument(
        "--max",
        type=int,
        default=None,
        metavar="N",
        help="Exit non-zero if more than N unreviewed sites remain. A ratchet: "
        "lower it as sites are triaged so the count cannot silently grow back.",
    )
    args = parser.parse_args()

    sites = scan(args.roots)
    reductions: list[Reduction] = []
    for root in args.roots:
        base = pathlib.Path(root)
        for f in [base] if base.is_file() else sorted(base.rglob("*.py")):
            reductions.extend(scan_reductions(f))
    unreviewed_reductions = [r for r in reductions if not r.reviewed]
    unreviewed = [s for s in sites if not s.reviewed]
    reviewed = [s for s in sites if s.reviewed]

    if args.list:
        for site in sites:
            if site.reviewed and not args.include_reviewed:
                continue
            print(site)
        print()

    per_file = Counter(s.path for s in unreviewed)
    for path, n in per_file.most_common():
        print(f"{n:3d}  {path}")

    n_suppress = 0
    for root in args.roots:
        base = pathlib.Path(root)
        for path in [base] if base.is_file() else sorted(base.rglob("*.py")):
            n_suppress += count_suppress(path)

    if args.list:
        for r in reductions:
            if r.reviewed and not args.include_reviewed:
                continue
            print(r)
        print()

    print(
        f"{len(unreviewed_reductions)} unreviewed NaN-collapsing reduction(s), "
        f"{len(reductions) - len(unreviewed_reductions)} marked '{NAN_OK_MARKER}'"
    )
    print(
        f"\n{len(unreviewed)} unreviewed silent handler(s), "
        f"{len(reviewed)} marked '{SILENT_OK_MARKER}', "
        f"{n_suppress} contextlib.suppress site(s) (informational)"
    )

    if args.max is not None and unreviewed_reductions:
        print(
            f"\nFAIL: {len(unreviewed_reductions)} reduction(s) can turn an absence "
            f"of data into a number. Either guard it (min_count=1, or restore NaN "
            f"before a threshold comparison) or mark it '# {NAN_OK_MARKER} <why>'.",
            file=sys.stderr,
        )
        for r in unreviewed_reductions:
            print(f"  {r}", file=sys.stderr)
        return 1
    if args.max is not None and len(unreviewed) > args.max:
        print(
            f"\nFAIL: {len(unreviewed)} unreviewed sites exceeds the --max of {args.max}. "
            f"Either handle the failure or mark it '# {SILENT_OK_MARKER} <why>'.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
