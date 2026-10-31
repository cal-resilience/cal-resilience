"""Tests for ``scripts/audit_silent_handlers.py`` (#182).

The script is a ratchet in CI, so a false negative is expensive in a specific
way: it would report a clean codebase while the population it exists to bound
grows back. These pin the classification rules rather than the current count.

Loaded via ``importlib`` because ``scripts/`` is not an importable package.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def audit():
    path = Path(__file__).resolve().parents[1] / "scripts" / "audit_silent_handlers.py"
    spec = importlib.util.spec_from_file_location("audit_silent_handlers", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Registered before exec because @dataclass resolves annotations through
    # sys.modules[cls.__module__]; without this the module's Site class fails
    # to build.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


def _scan(audit, tmp_path: Path, source: str):
    f = tmp_path / "m.py"
    f.write_text(source)
    return audit.scan_file(f)


class TestWhatCountsAsSilent:
    @pytest.mark.parametrize(
        "handler",
        [
            "except Exception:\n        pass",
            "except BaseException:\n        pass",
            "except:\n        pass",
            "except (Exception, KeyboardInterrupt):\n        pass",
            "except Exception:\n        return None",
            "except Exception:\n        x = 1\n        y = 2",
        ],
    )
    def test_broad_and_wordless_is_flagged(self, audit, tmp_path: Path, handler: str) -> None:
        sites = _scan(audit, tmp_path, f"def f():\n    try:\n        g()\n    {handler}\n")
        assert len(sites) == 1
        assert not sites[0].reviewed

    @pytest.mark.parametrize(
        "handler",
        [
            "except Exception:\n        log.warning('x')",
            "except Exception:\n        log.debug('x')",
            "except Exception as e:\n        raise RuntimeError from e",
            "except Exception:\n        raise",
            "except Exception:\n        logger.exception('x')",
            "except Exception:\n        warnings.warn('x')",
        ],
    )
    def test_a_handler_that_speaks_is_not_flagged(
        self, audit, tmp_path: Path, handler: str
    ) -> None:
        assert _scan(audit, tmp_path, f"def f():\n    try:\n        g()\n    {handler}\n") == []

    @pytest.mark.parametrize(
        "handler",
        [
            "except ValueError:\n        pass",
            "except (KeyError, IndexError):\n        pass",
            "except OSError:\n        return None",
        ],
    )
    def test_narrow_catches_are_out_of_scope(self, audit, tmp_path: Path, handler: str) -> None:
        """A named exception is already a statement of what was expected. The
        audit is about handlers that cannot distinguish a bug from a miss."""
        assert _scan(audit, tmp_path, f"def f():\n    try:\n        g()\n    {handler}\n") == []

    def test_a_log_inside_a_nested_def_does_not_count(self, audit, tmp_path: Path) -> None:
        """It does not run when the exception is caught. Counting it would be a
        false negative, which is the failure mode that matters here."""
        src = (
            "def f():\n"
            "    try:\n"
            "        g()\n"
            "    except Exception:\n"
            "        def later():\n"
            "            log.warning('not now')\n"
            "        return None\n"
        )
        assert len(_scan(audit, tmp_path, src)) == 1


class TestReviewedMarker:
    def test_marker_on_the_except_line_marks_it_reviewed(self, audit, tmp_path: Path) -> None:
        src = (
            "def f():\n"
            "    try:\n"
            "        g()\n"
            "    except Exception:  # silent-ok: optional signal\n"
            "        pass\n"
        )
        sites = _scan(audit, tmp_path, src)
        assert len(sites) == 1 and sites[0].reviewed

    def test_marker_in_the_body_also_counts(self, audit, tmp_path: Path) -> None:
        src = (
            "def f():\n"
            "    try:\n"
            "        g()\n"
            "    except Exception:\n"
            "        # silent-ok: the caller already reports this as NA\n"
            "        pass\n"
        )
        sites = _scan(audit, tmp_path, src)
        assert len(sites) == 1 and sites[0].reviewed

    def test_a_marker_outside_the_handler_does_not_leak_in(self, audit, tmp_path: Path) -> None:
        """Otherwise one marker anywhere in a file could vouch for the rest."""
        src = (
            "# silent-ok: this comment is about something else entirely\n"
            "def f():\n"
            "    try:\n"
            "        g()\n"
            "    except Exception:\n"
            "        pass\n"
        )
        sites = _scan(audit, tmp_path, src)
        assert len(sites) == 1 and not sites[0].reviewed


class TestSuppressCount:
    def test_counts_both_spellings(self, audit, tmp_path: Path) -> None:
        f = tmp_path / "m.py"
        f.write_text(
            "import contextlib\n"
            "from contextlib import suppress\n"
            "def f():\n"
            "    with contextlib.suppress(OSError):\n"
            "        g()\n"
            "    with suppress(KeyError):\n"
            "        h()\n"
            "    with open('x') as fh:\n"
            "        fh.read()\n"
        )
        assert audit.count_suppress(f) == 2


class TestRatchet:
    def test_the_repo_has_no_unreviewed_silent_handlers(self, audit) -> None:
        """The #182 close condition. All 19 sites found by the original audit
        are triaged: category-2 sites log a warning, category-1 sites log at
        debug or carry an explicit '# silent-ok: <why>'.

        If this fails, a new handler was added that neither reports its failure
        nor states why silence is correct. Both are cheap; neither is optional.
        """
        root = Path(__file__).resolve().parents[1] / "cal_resilience"
        unreviewed = [s for s in audit.scan([str(root)]) if not s.reviewed]
        assert unreviewed == [], "\n".join(str(s) for s in unreviewed)


class TestNaNCollapsingReductions:
    """The detectable half of the #199 class: a reduction that turns an absence
    of data into a number.

    Five real instances, four of them found by accident one at a time, each
    because a specific facility misbehaved. The deliberate sweep that found the
    last two took twenty minutes; the four accidental discoveries cost several
    EC2 round-trips between them. This is that sweep, mechanised.
    """

    @pytest.mark.parametrize(
        "src,kind",
        [
            (
                'def f(da):\n    return da.groupby("time.year").sum("time")\n',
                ".sum() without min_count",
            ),
            ('def f(da):\n    return da.resample(time="ME").sum()\n', ".sum() without min_count"),
            (
                'def f(da, t):\n    return (da > t).groupby("time.year").sum("time")\n',
                "comparison-then-reduce",
            ),
            ("def f(da, t):\n    return (da < t).sum()\n", "comparison-then-reduce"),
        ],
    )
    def test_it_flags_both_shapes(self, audit, tmp_path, src: str, kind: str) -> None:
        f = tmp_path / "m.py"
        f.write_text(src)
        found = audit.scan_reductions(f)
        assert len(found) == 1
        assert found[0].kind == kind

    def test_min_count_clears_it(self, audit, tmp_path) -> None:
        f = tmp_path / "m.py"
        f.write_text('def f(da):\n    return da.groupby("time.year").sum("time", min_count=1)\n')
        assert audit.scan_reductions(f) == []

    @pytest.mark.parametrize("reducer", ["mean", "median", "max", "min"])
    def test_reducers_that_already_return_nan_are_not_flagged(
        self, audit, tmp_path, reducer: str
    ) -> None:
        """Only `sum` collapses. Flagging the others would bury the real ones."""
        f = tmp_path / "m.py"
        f.write_text(f'def f(da):\n    return da.groupby("time.year").{reducer}("time")\n')
        assert audit.scan_reductions(f) == []

    def test_a_marker_on_the_call_line_reviews_it(self, audit, tmp_path) -> None:
        f = tmp_path / "m.py"
        f.write_text("def f(da):\n    return da.sum()  # nan-ok: counting rows\n")
        assert audit.scan_reductions(f)[0].reviewed is True

    def test_a_multi_line_justification_still_reviews_it(self, audit, tmp_path) -> None:
        """A fixed lookback window stopped covering a marker the moment its
        justification grew past two lines -- precisely when it is worth
        reading."""
        f = tmp_path / "m.py"
        f.write_text(
            "def f(da):\n"
            "    # nan-ok: this one is fine because of a long argument that\n"
            "    # runs to several lines, as the interesting ones tend to,\n"
            "    # and must still count as reviewed\n"
            "    return da.sum()\n"
        )
        assert audit.scan_reductions(f)[0].reviewed is True

    def test_the_repo_has_no_unreviewed_reductions(self, audit) -> None:
        """The close condition. A new reduction must either guard the absence
        or say why it need not."""
        root = Path(__file__).resolve().parents[1] / "cal_resilience"
        un = [
            r
            for f in sorted(root.rglob("*.py"))
            for r in audit.scan_reductions(f)
            if not r.reviewed
        ]
        assert un == [], "\n".join(str(r) for r in un)
