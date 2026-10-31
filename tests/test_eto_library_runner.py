"""The ETo-library runner only passes flags the scripts actually accept.

This guards a failure that has already happened twice in this project, in both
directions. A runbook line was published using ``--scenario`` months before the
prefetch had such a flag (#297 added it), and ``build_eto_library.py`` printed a
"prefetch first" hint naming ``--hazards drought`` -- a real flag, but the wrong
one: it resolves to the six Penman-Monteith variables *plus* ``pr`` and sets
``include_drought``, which adds the extended continuous SPEI ranges (1961-2014,
2015-2060, 2015-2099). That is 42 specs per scenario where the library reads 18,
and it never reads ``pr`` at all.

Neither mistake is visible until someone pastes the command onto a billed
instance, so the check belongs here rather than in review.
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

RUNNER = Path("scripts/run_eto_library_ec2.sh")
PREFETCH = Path("scripts/prefetch_cal_adapt.py")
BUILDER = Path("scripts/build_eto_library.py")


def _argparse_flags(script: Path) -> set[str]:
    """Every long option the script registers, read from its AST.

    Parsed rather than grepped: ``--resume`` appears in prose in both files, and
    a substring search would confirm a flag that argparse never sees.
    """
    flags: set[str] = set()
    for node in ast.walk(ast.parse(script.read_text())):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "add_argument"):
            continue
        for arg in node.args:
            if isinstance(arg, ast.Constant) and str(arg.value).startswith("--"):
                flags.add(str(arg.value))
    return flags


class TestTheRunnerMatchesTheCli:
    def test_the_runner_exists_and_is_syntactically_valid(self) -> None:
        assert RUNNER.exists()
        bash = shutil.which("bash")
        assert bash, "bash is required to check the runner"
        subprocess.run([bash, "-n", str(RUNNER)], check=True)

    def test_every_prefetch_flag_the_runner_uses_is_real(self) -> None:
        real = _argparse_flags(PREFETCH)
        # Sanity: the extractor found something, so an empty `used` below
        # cannot pass by accident on a parse failure.
        assert {"--portfolio", "--scope", "--scenario", "--variables"} <= real

        used = set(re.findall(r"(--[a-z][a-z0-9-]+)", RUNNER.read_text()))
        # Flags the runner passes to OTHER commands (du, df, tar, sha256sum) or
        # to build_eto_library.py, which has its own argparse.
        not_prefetch = {
            "--out-dir",
            "--scenarios",
            "--daily",
            "--allow-fetch",
            "--stations",
            "--flat-only",
            "--doi",
            "--substitutes",
            "--no-substitutes",
            "--quiet",
            "--out",
            "--output",
            "--no-capture-output",
        }
        used -= not_prefetch
        assert used, "no flags extracted from the runner -- the regex is wrong"
        assert used <= real, f"runner passes flags prefetch does not accept: {sorted(used - real)}"

    def test_every_builder_flag_the_runner_uses_is_real(self) -> None:
        real = _argparse_flags(BUILDER)
        assert {"--out-dir", "--scenarios", "--daily"} <= real
        for flag in ("--out-dir", "--scenarios", "--daily"):
            assert flag in RUNNER.read_text()

    def test_the_runner_never_passes_the_positional_bldg_id_with_a_portfolio(self) -> None:
        """argparse errors on the combination, and the positional resolves
        coordinates through SPI rather than the station parquet."""
        assert "--bldg-id" not in RUNNER.read_text()

    def test_scope_accompanies_every_file_portfolio(self) -> None:
        """``--portfolio <path>`` without ``--scope`` is a parser error, not a
        default -- the runner would die after the first fetch block."""
        text = RUNNER.read_text()
        # Shell invocations only. The script also names the module path inside a
        # python heredoc (importlib, to print the fetch plan without fetching),
        # and that is not a command line.
        blocks = text.split("python scripts/prefetch_cal_adapt.py")[1:]
        assert blocks, "the runner never calls the prefetch"
        for b in blocks:
            invocation = b.split("\n\n")[0]
            assert "--portfolio" in invocation
            assert "--scope" in invocation, f"missing --scope in:\n{invocation}"


class TestTheVariableSetDoesNotDrift:
    def test_the_runner_defaults_to_the_builders_six_variables(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("bel", BUILDER)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)

        match = re.search(r"PM_VARIABLES:-([a-z,]+)\}", RUNNER.read_text())
        assert match, "the runner's PM_VARIABLES default was not found"
        assert tuple(match.group(1).split(",")) == mod.PM_VARIABLES

    def test_precipitation_is_not_among_them(self) -> None:
        """`pr` is a SPEI input. Penman-Monteith has no precipitation term, and
        fetching it here would roughly double the download for nothing."""
        assert "pr," not in RUNNER.read_text()


class TestTheBuilderHintIsPasteable:
    def test_it_recommends_variables_rather_than_the_drought_hazard(self) -> None:
        src = BUILDER.read_text()
        hint_start = src.index("No station has all 6")
        hint = src[hint_start : src.index("return 2", hint_start)]
        assert "--variables" in hint
        assert "--scenario " in hint
        assert "--scope all" in hint
        # The wrong flag may still be NAMED, to explain why it is wrong -- but
        # not on the line the reader copies.
        copied = [ln for ln in hint.splitlines() if "prefetch_cal_adapt.py" in ln]
        assert copied
        assert all("--hazards" not in ln for ln in copied)
