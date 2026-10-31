"""Tests for ``scripts/verify_cache_merge.py``.

This script exists to be trusted: an operator reads ``INTEGRITY: OK`` and then
commits a 13-hour prefetch on the strength of it. So the failure that matters is
not a crash -- it is reporting clean over a cache that is not, because a
truncated file is counted as present by the prefetch, read by the assessment,
and surfaces as wrong numbers rather than an error.

Every test here is oriented around that: does it actually catch the thing it
claims to catch, and does a routine coverage gap stay distinguishable from
corruption.

Loaded via importlib because ``scripts/`` is not an importable package.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def verify():
    path = Path(__file__).resolve().parents[1] / "scripts" / "verify_cache_merge.py"
    spec = importlib.util.spec_from_file_location("verify_cache_merge", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


class TestTruncationThreshold:
    """The check that catches a partial rsync."""

    def test_the_floor_is_small_enough_to_be_unambiguous(self, verify) -> None:
        """A real cache entry holds decades of daily data for ~50 simulations.
        The threshold only has to separate 'truncated' from 'real', and being
        loose is deliberate -- policing exact sizes would fail on legitimate
        variation between variables."""
        assert 0 < verify.MIN_PLAUSIBLE_BYTES <= 65536

    @pytest.mark.parametrize("size", [0, 1, 100, 4095])
    def test_short_files_are_below_it(self, verify, size: int) -> None:
        assert size < verify.MIN_PLAUSIBLE_BYTES

    def test_a_plausible_file_is_above_it(self, verify) -> None:
        assert verify.MIN_PLAUSIBLE_BYTES < 250_000


class TestItAgreesWithTheRealCachePath:
    def test_it_uses_the_source_not_a_local_copy(self, verify) -> None:
        """If this script spelled the cache layout itself, it could verify a
        path the prefetch never writes and report everything missing -- or
        worse, report clean while checking the wrong tree."""
        src = (
            Path(__file__).resolve().parents[1] / "scripts" / "verify_cache_merge.py"
        ).read_text()
        assert "cell_cache_path" in src
        # No hand-rolled layout.
        assert "cell_{" not in src

    def test_the_spec_set_comes_from_the_prefetch(self, verify) -> None:
        """Same reasoning for the variable list: a local copy would drift and
        the verifier would check a stale spec set without saying so."""
        src = (
            Path(__file__).resolve().parents[1] / "scripts" / "verify_cache_merge.py"
        ).read_text()
        assert "HAZARD_VARIABLES = _mod.HAZARD_VARIABLES" in src

    def test_the_layout_it_checks_matches_what_the_source_writes(self, tmp_path) -> None:
        """The load-bearing agreement, asserted against the real function rather
        than a string match."""
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        src = CalAdaptSource(cache_dir=tmp_path)
        p = src.cell_cache_path("tasmax", "historical", 1961, 1990, 1214, -3920)
        assert p.is_relative_to(tmp_path)
        assert p.name == "1961_1990.nc"
        assert "tasmax" in p.parts


class TestVerdictsAreSeparate:
    """Coverage is routine; corruption is a defect. Merging them would let the
    serious case hide behind the ordinary one."""

    def test_only_corruption_sets_the_exit_code(self, verify) -> None:
        src = (
            Path(__file__).resolve().parents[1] / "scripts" / "verify_cache_merge.py"
        ).read_text()
        assert "return 0 if not short and not bad else 1" in src

    def test_missing_files_alone_are_not_a_failure(self, verify) -> None:
        """A portfolio whose cells were never prefetched legitimately misses
        everything. Exiting non-zero there would train the operator to ignore
        the exit code."""
        src = (
            Path(__file__).resolve().parents[1] / "scripts" / "verify_cache_merge.py"
        ).read_text()
        assert "missing" not in src.split("return 0 if not short")[1][:40]


class TestReadabilityCheck:
    """The only check that catches right-size-but-corrupt."""

    def test_a_corrupt_netcdf_of_plausible_size_fails_to_open(self, tmp_path, verify) -> None:
        """The scenario the size check cannot see: enough bytes to look real,
        but not a valid NetCDF."""
        xr = pytest.importorskip("xarray")
        bad = tmp_path / "1961_1990.nc"
        bad.write_bytes(b"\x89HDF\r\n\x1a\n" + b"\x00" * 500_000)
        assert bad.stat().st_size > verify.MIN_PLAUSIBLE_BYTES
        # The verifier catches any exception here, deliberately: the point is
        # that the file does not open, not which library raised.
        with pytest.raises((OSError, ValueError)):
            xr.open_dataset(bad).close()

    def test_a_real_netcdf_opens_and_reports_dimensions(self, tmp_path) -> None:
        """The negative control: the check must not flag a valid file."""
        xr = pytest.importorskip("xarray")
        import numpy as np

        good = tmp_path / "1961_1990.nc"
        xr.Dataset(
            {"tasmax": (("time", "simulation"), np.zeros((10, 3), dtype="float32"))}
        ).to_netcdf(good)
        with xr.open_dataset(good) as ds:
            assert ds.sizes
            assert good.stat().st_size > 0


class TestItRefusesToReportOnNothing:
    """The false-clean that shipped, and why the tests above were not enough.

    ``--agency Caltrans`` resolved to ZERO facilities, so the verifier walked an
    empty cell set and printed "INTEGRITY: OK / COVERAGE: complete" -- a vacuous
    truth reading as success, on the exact invocation the script was written
    for. Nothing above caught it because every test asserted on the checking
    logic and none on how the work-list is built.
    """

    def _src(self) -> str:
        return (
            Path(__file__).resolve().parents[1] / "scripts" / "verify_cache_merge.py"
        ).read_text()

    def test_it_resolves_the_agency_the_way_the_runners_do(self) -> None:
        """load_dgs_spi_portfolio(agency=...) is a SUBSTRING filter;
        resolve_portfolio is banner-aware and is what the runners call. Calling
        the loader directly is what made 'Caltrans' resolve to nothing."""
        src = self._src()
        assert "from cal_resilience.portfolio.resolve import resolve_portfolio" in src
        # The CALL, not the mention: the comment above the import names the
        # loader precisely to say why it is not used, and a substring test on
        # the bare name fails on its own documentation.
        assert "load_dgs_spi_portfolio(" not in src

    def test_an_empty_portfolio_is_refused(self) -> None:
        src = self._src()
        assert "if not pts:" in src
        assert "Refusing to report on an empty set" in src

    def test_a_missing_portfolio_file_is_refused(self) -> None:
        """The statewide parquet is built by the runner at step 6, so it is
        legitimately absent before the first statewide run. A bare pandas
        FileNotFoundError four frames down cannot tell a typo from that."""
        src = self._src()
        assert "does not exist" in src
        assert "step 6" in src

    def test_bad_invocations_exit_distinctly_from_corruption(self) -> None:
        """2 for "you asked the wrong question", 1 for "the cache is bad".
        Collapsing them would make a scripted caller treat a typo as a
        corrupt cache, or worse, the reverse."""
        src = self._src()
        assert src.count("return 2") >= 3
        assert "return 0 if not short and not bad else 1" in src


class TestTheRealResolverAgreesWithTheRunner:
    def test_a_banner_agency_resolves_to_facilities(self) -> None:
        """The regression itself, against the real resolver rather than the
        source text. Skips where the SPI cache is absent."""
        import pytest as _pytest

        from cal_resilience.portfolio.resolve import resolve_portfolio

        try:
            pf = resolve_portfolio("spi", agency="Caltrans")
        except Exception as exc:  # pragma: no cover - environment-dependent
            _pytest.skip(f"SPI structures unavailable: {exc}")
        assert len(pf.facilities) > 0, (
            "'Caltrans' must resolve to facilities through resolve_portfolio; "
            "if this fails the verifier will silently check nothing"
        )


class TestTheSpecSetIsDerivedNotAssumed:
    """The second false reading, and the same root cause as the first.

    A hand-written cross product assumed variables x 3 horizons = 15 specs per
    cell and spelled the scenario "ssp370". The prefetch builds 24 -- the extra
    9 are drought's extended SPEI calibration ranges -- and spells it
    "ssp3-7.0". Both made real cached files look absent, so a Caltrans cache
    that had been fully prefetched reported 32.7% coverage.
    """

    def _src(self) -> str:
        return (
            Path(__file__).resolve().parents[1] / "scripts" / "verify_cache_merge.py"
        ).read_text()

    def test_specs_come_from_the_prefetch(self) -> None:
        src = self._src()
        assert "_build_fetch_specs = _mod._build_fetch_specs" in src
        assert "_cache_path_for_spec = _mod._cache_path_for_spec" in src

    def test_no_hardcoded_horizon_tuples(self) -> None:
        """The specific shape that was wrong.

        Asserted on CODE, not on any mention: the comment above the spec
        derivation names both mistakes deliberately, and a bare substring test
        fails on its own documentation -- which is how the previous version of
        this test broke.
        """
        src = self._src()
        # No hand-built horizon list, and no scenario literal in a tuple.
        assert "horizons = [" not in src
        assert '"ssp370",' not in src
        assert '("historical", 1961, 1990)' not in src

    def test_the_prefetch_really_builds_more_than_the_naive_cross_product(self) -> None:
        """Guards the assumption itself: if drought's extended ranges ever
        stopped being extra specs, the naive count would silently become
        correct and this test would tell us the world changed."""
        import importlib.util

        path = Path(__file__).resolve().parents[1] / "scripts" / "prefetch_cal_adapt.py"
        spec = importlib.util.spec_from_file_location("_pf", path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        variables = tuple(sorted({v for vs in mod.HAZARD_VARIABLES.values() for v in vs}))
        specs = mod._build_fetch_specs(variables, include_drought=True)
        assert len(specs) > len(variables) * 3, (
            "drought's extended calibration ranges must be extra specs; "
            "a naive variables x 3 count is what under-reported coverage"
        )
        assert any(s[2] == "ssp3-7.0" for s in specs), "scenario token is 'ssp3-7.0'"
