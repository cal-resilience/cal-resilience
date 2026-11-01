"""Unit tests for scripts/prefetch_cal_adapt.py SPI dispatch.

Covers the new ``--portfolio spi --agency NAME`` mode added so
prefetch can drive directly off the DGS State Property Inventory
without requiring a pre-materialised parquet sidecar.

The legacy ``--scope`` path is exercised indirectly through the dispatch
fallthrough: when ``portfolio`` is None or a filesystem path, the
selector goes through the historical workbook-workflow code path.

The module is loaded via ``importlib`` because ``scripts/`` is not on
the package path -- mirrors ``tests/test_prefetch_supervisor.py``.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture(scope="module")
def prefetch():
    repo_root = Path(__file__).resolve().parent.parent
    path = repo_root / "scripts" / "prefetch_cal_adapt.py"
    spec = importlib.util.spec_from_file_location("prefetch_cal_adapt", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FacilityStub:
    """Minimal Facility-shaped object: has_coordinates + the four
    fields _portfolio_to_rows reads."""

    def __init__(
        self,
        *,
        bldg_id: str,
        bldg_name: str,
        county: str,
        latitude: float,
        longitude: float,
        region: str | None = None,
    ) -> None:
        self.bldg_id = bldg_id
        self.bldg_name = bldg_name
        self.county = county
        self.latitude = latitude
        self.longitude = longitude
        self.region = region
        self.has_coordinates = True


class _UngeocodedStub:
    """A facility without coordinates -- _portfolio_to_rows must skip
    it so the worker pool never sees None coords."""

    has_coordinates = False
    bldg_id = "skip-me"
    bldg_name = "no coords"
    county = "Sacramento"
    latitude = None
    longitude = None
    region = None


def test_portfolio_to_rows_includes_geocoded_only(prefetch) -> None:
    """Ungeocoded facilities are filtered out so the prefetch worker
    pool never has to defend against None coords."""
    portfolio = [
        _FacilityStub(
            bldg_id="A-1",
            bldg_name="Site A",
            county="Sacramento",
            latitude=38.5,
            longitude=-121.5,
        ),
        _UngeocodedStub(),
        _FacilityStub(
            bldg_id="B-1",
            bldg_name="Site B",
            county="Riverside",
            latitude=33.95,
            longitude=-117.4,
        ),
    ]
    rows = prefetch._portfolio_to_rows(portfolio)
    assert [r["bldg_id"] for r in rows] == ["A-1", "B-1"]
    assert rows[0]["region"] is None  # SPI shape; getattr default


def test_portfolio_to_rows_preserves_region(prefetch) -> None:
    """Workbook-loaded facilities carry region through so the
    --scope region path keeps working unchanged."""
    portfolio = [
        _FacilityStub(
            bldg_id="J-1",
            bldg_name="Court",
            county="LA",
            latitude=34.05,
            longitude=-118.25,
            region="Region 4",
        ),
    ]
    rows = prefetch._portfolio_to_rows(portfolio)
    assert rows[0]["region"] == "Region 4"


def test_select_candidates_spi_mode_requires_agency(prefetch) -> None:
    with pytest.raises(ValueError, match="--portfolio spi requires --agency"):
        prefetch._select_candidates(scope="all", region=None, portfolio="spi", agency=None)


def test_select_candidates_spi_mode_dispatches_to_loader(prefetch, monkeypatch) -> None:
    """SPI mode bypasses --scope and goes straight to the SPI loader."""

    def _fake_load_spi(agency: str) -> list[dict[str, Any]]:
        assert agency == "DSH"
        return [
            {
                "bldg_id": "SPI-12345-1",
                "bldg_name": "Atascadero State Hospital",
                "county": "San Luis Obispo",
                "region": None,
                "latitude": 35.49,
                "longitude": -120.66,
            }
        ]

    monkeypatch.setattr(prefetch, "_load_spi_candidates", _fake_load_spi)

    rows = prefetch._select_candidates(
        # scope and region are explicitly ignored in SPI mode -- if
        # the dispatcher honoured them here, the loader fake would
        # never get called and this would fail.
        scope="prototype",
        region="Region 99",
        portfolio="spi",
        agency="DSH",
    )
    assert len(rows) == 1
    assert rows[0]["bldg_id"] == "SPI-12345-1"


def test_select_candidates_explicit_parquet_path_must_exist(prefetch, tmp_path) -> None:
    """An explicit --portfolio PATH that doesn't exist must raise
    FileNotFoundError with a hint about 'spi'."""
    with pytest.raises(FileNotFoundError, match="pass 'spi'"):
        prefetch._select_candidates(
            scope="all",
            region=None,
            portfolio=str(tmp_path / "does-not-exist.parquet"),
            agency=None,
        )


def test_select_candidates_unknown_scope_rejected(prefetch) -> None:
    with pytest.raises(ValueError, match="unknown scope"):
        prefetch._select_candidates(scope="garbage", region=None, portfolio=None, agency=None)


# --------------------------------------------------------------------------- #
# Stall detection (#158)
# --------------------------------------------------------------------------- #
class TestStallDetection:
    """A wedged worker cannot be cancelled, so the only recovery is to notice
    that nothing is completing and exit loudly. A prefetch was observed holding
    three cores at 100% for 5h44m without writing a single cache file, and
    nothing in the run reported it."""

    def test_yields_futures_normally_when_work_progresses(self, prefetch) -> None:  # type: ignore[no-untyped-def]
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=2) as ex:
            futures = {ex.submit(lambda i=i: i): {"bldg_id": f"F{i}"} for i in range(4)}
            got = list(prefetch._as_completed_or_stall(futures, 30, ex))
        assert sorted(f.result() for f in got) == [0, 1, 2, 3]

    def test_raises_when_the_cache_stops_growing(self, prefetch, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import threading
        from concurrent.futures import ThreadPoolExecutor

        release = threading.Event()
        killed: list[bool] = []
        # The real _kill_pool reaches into the executor's private _processes;
        # a thread pool has none, and the point here is that it is invoked.
        monkeypatch.setattr(prefetch, "_kill_pool", lambda ex: killed.append(True))

        with ThreadPoolExecutor(max_workers=1) as ex:
            futures = {ex.submit(release.wait): {"bldg_id": "WEDGED"}}
            try:
                with pytest.raises(prefetch.PrefetchStalled) as excinfo:
                    # Cache frozen at 7 files: nothing completes AND nothing lands.
                    list(prefetch._as_completed_or_stall(futures, 2, ex, progress=lambda: 7))
            finally:
                release.set()  # let the worker exit so the pool can shut down

        assert killed == [True], "a stalled run must tear the pool down"
        assert "--resume" in str(excinfo.value), "the error must say how to recover"

    def test_slow_but_progressing_run_is_not_a_stall(self, prefetch) -> None:  # type: ignore[no-untyped-def]
        """The bug this replaced: a unit of work is one LOCA2 cell = 21 specs,
        and one extended-range spec measured 15 minutes in-region. Waiting for a
        *unit* to finish meant any timeout short enough to catch a real wedge
        aborted a perfectly healthy run -- which it did, twice, on EC2.

        Here the unit outlives several stall windows while the cache keeps
        growing. That must complete, not raise."""
        from concurrent.futures import ThreadPoolExecutor

        polls = {"n": 0}

        def growing_cache() -> int:
            polls["n"] += 1
            return polls["n"]  # a new cache file every poll

        def slow_unit() -> str:
            time.sleep(3)  # ~3 stall windows at stall_timeout=1
            return "done"

        with ThreadPoolExecutor(max_workers=1) as ex:
            futures = {ex.submit(slow_unit): {"bldg_id": "SLOW"}}
            got = list(prefetch._as_completed_or_stall(futures, 1, ex, progress=growing_cache))

        assert [f.result() for f in got] == ["done"]
        assert polls["n"] > 1, "the progress probe should have been polled repeatedly"

    def test_zero_timeout_disables_the_check(self, prefetch) -> None:  # type: ignore[no-untyped-def]
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as ex:
            futures = {ex.submit(lambda: 7): {"bldg_id": "F"}}
            got = list(prefetch._as_completed_or_stall(futures, 0, ex))
        assert [f.result() for f in got] == [7]


class TestKillPool:
    """The stall detector is only as good as its teardown. The first version of
    `_kill_pool` raised AttributeError on a real executor, so the kill never
    happened and the enclosing `with ProcessPoolExecutor(...)` fell through to
    shutdown(wait=True) — blocking on the very workers the detector had just
    given up on. A 30-minute abort became a 3-hour hang on a live EC2 run.

    The existing stall test monkeypatched `_kill_pool` out, which is precisely
    why it did not catch this. These call the real thing."""

    def test_survives_processes_already_cleared(self, prefetch) -> None:  # type: ignore[no-untyped-def]
        """shutdown() sets _processes to None, so a getattr default never fires —
        the attribute exists and holds None."""

        calls: list[dict] = []

        class _Cleared:
            _processes = None

            def shutdown(self, **kw):
                calls.append(kw)

        prefetch._kill_pool(_Cleared())  # must not raise
        assert calls, "shutdown must still be attempted"

    def test_kills_real_worker_processes(self, prefetch) -> None:  # type: ignore[no-untyped-def]
        """Against a real pool: children must be dead afterwards, and the call
        must not raise."""
        from concurrent.futures import ProcessPoolExecutor

        ex = ProcessPoolExecutor(max_workers=2)
        list(ex.map(int, ["1", "2"]))  # force the workers to actually spawn
        children = list(ex._processes.values())
        assert children, "expected live worker processes"

        prefetch._kill_pool(ex)

        # Poll rather than join-once-then-assert. The child is reaped by the
        # executor's own management thread, and that lands on different timing
        # under Linux `fork` than macOS `spawn` -- a single join(timeout) raced
        # it and CI saw is_alive() True on a process whose repr already read
        # `exitcode=-SIGKILL`. The kill is what is under test, not the
        # bookkeeping latency.
        import time as _time

        deadline = _time.monotonic() + 30
        for proc in children:
            while proc.is_alive() and _time.monotonic() < deadline:
                _time.sleep(0.1)
            assert not proc.is_alive(), f"worker {proc.pid} survived _kill_pool"

    def test_missing_processes_attribute_is_tolerated(self, prefetch) -> None:  # type: ignore[no-untyped-def]
        class _Bare:
            def shutdown(self, **kw):
                pass

        prefetch._kill_pool(_Bare())  # must not raise


class TestTimeoutInvariant:
    """The per-fetch watchdog and the stall detector must not fight.

    A single in-flight fetch legitimately writes no cache file until it returns,
    so a stall window shorter than one fetch budget fires on a healthy run. That
    is exactly what happened on EC2 with a 900 s fetch budget and a 1800 s stall
    window: three points each advanced at EXACTLY 900 s intervals -- the
    watchdog, not the fetch -- and the stall detector then aborted a run that
    was doing what it was told."""

    def test_default_stall_window_exceeds_the_fetch_budget(self, prefetch) -> None:  # type: ignore[no-untyped-def]
        from cal_resilience.data_sources.cal_adapt import DEFAULT_FETCH_TIMEOUT_S

        assert prefetch.DEFAULT_STALL_TIMEOUT_S > DEFAULT_FETCH_TIMEOUT_S, (
            "the default stall window must exceed one fetch budget, or the "
            "cache-growth detector fires on a healthy slow fetch"
        )


# --------------------------------------------------------------------------- #
# Store-major dispatch (#189)
# --------------------------------------------------------------------------- #
class TestSpecMajorDispatch:
    """Spec-major inverts the loop so each Zarr store is opened once instead of
    once per cell. What must NOT change is the status file: resume reads it, and
    a cell is only complete when every spec is on disk for it."""

    @staticmethod
    def _groups(n_cells: int) -> dict[tuple[int, int], list[dict[str, Any]]]:
        return {
            (i, -i): [
                {
                    "bldg_id": f"B{i}-{k}",
                    "bldg_name": f"fac {i}-{k}",
                    "latitude": 38.0 + i * 0.05,
                    "longitude": -121.0 - i * 0.05,
                }
                for k in range(2)  # two facilities per cell: siblings must be marked too
            ]
            for i in range(n_cells)
        }

    def _run(
        self,
        prefetch,
        monkeypatch,
        tmp_path,
        *,
        specs,
        n_cells,
        cell_batch,
        fail=None,
        parallelism=None,
        memory_budget_bytes=None,
    ):
        """Drive _run_spec_major with an in-process fake pool."""
        seen: list[tuple[str, int]] = []

        class _Fut:
            def __init__(self, value=None, exc=None):
                self._v, self._e = value, exc

            def result(self):
                if self._e is not None:
                    raise self._e
                return self._v

        class _Pool:
            def __init__(self, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def submit(self, fn, label, variable, scenario, start, end, points):
                key = prefetch._spec_status_key(label, variable, scenario, start, end)
                seen.append((key, len(points)))
                if fail and fail(key):
                    return _Fut(exc=RuntimeError("boom"))
                return _Fut({"spec": key, "ok": True, "n_cells": len(points), "elapsed_s": 0.1})

        monkeypatch.setattr(prefetch, "ProcessPoolExecutor", _Pool)
        monkeypatch.setattr(prefetch, "_as_completed_or_stall", lambda m, t, e: list(m))

        status: dict[str, dict[str, Any]] = {}
        groups = self._groups(n_cells)
        ok, failed = prefetch._run_spec_major(
            specs=specs,
            cell_groups=groups,
            status=status,
            status_path=tmp_path / "status.json",
            pool_kwargs={"max_workers": parallelism} if parallelism else {},
            stall_timeout=0,
            cell_batch=cell_batch,
            memory_budget_bytes=memory_budget_bytes,
        )
        return ok, failed, status, groups, seen

    def test_one_unit_per_spec_per_batch_not_per_cell(
        self, prefetch, monkeypatch, tmp_path
    ) -> None:
        specs = [(f"h{i}", "tasmax", "ssp3-7.0", 2030 + i, 2031 + i) for i in range(3)]
        ok, failed, _, _, seen = self._run(
            prefetch, monkeypatch, tmp_path, specs=specs, n_cells=250, cell_batch=200
        )
        # 3 specs x ceil(250/200) batches = 6 units, against 250 cells.
        assert (ok, failed) == (6, 0)
        assert len(seen) == 6
        assert sorted(n for _, n in seen) == [50, 50, 50, 200, 200, 200]

    def test_status_marks_a_cell_complete_only_after_every_spec(
        self, prefetch, monkeypatch, tmp_path
    ) -> None:
        """The resume contract. If a partial run wrote a full 'fetched' list,
        --resume would skip cells whose cache is incomplete."""
        specs = [(f"h{i}", "tasmax", "ssp3-7.0", 2030 + i, 2031 + i) for i in range(3)]
        keys = {prefetch._spec_status_key(*s) for s in specs}
        drop = prefetch._spec_status_key(*specs[1])

        ok, failed, status, groups, _ = self._run(
            prefetch,
            monkeypatch,
            tmp_path,
            specs=specs,
            n_cells=4,
            cell_batch=200,
            fail=lambda k: k == drop,
        )
        assert (ok, failed) == (2, 1)
        for group in groups.values():
            for fac in group:
                entry = status[fac["bldg_id"]]
                assert set(entry["fetched"]) == keys - {drop}
                assert not prefetch._already_complete(entry, specs)

    def test_every_facility_in_a_cell_is_marked_not_just_the_representative(
        self, prefetch, monkeypatch, tmp_path
    ) -> None:
        specs = [("h0", "tasmax", "ssp3-7.0", 2030, 2031)]
        ok, failed, status, groups, seen = self._run(
            prefetch, monkeypatch, tmp_path, specs=specs, n_cells=3, cell_batch=200
        )
        assert (ok, failed) == (1, 0)
        # One point submitted per CELL, but both facilities in each cell marked.
        assert seen == [(prefetch._spec_status_key(*specs[0]), 3)]
        assert len(status) == 6
        for group in groups.values():
            for fac in group:
                assert prefetch._already_complete(status[fac["bldg_id"]], specs)

    def test_a_failed_unit_does_not_sink_the_others(self, prefetch, monkeypatch, tmp_path) -> None:
        specs = [(f"h{i}", "tasmax", "ssp3-7.0", 2030 + i, 2031 + i) for i in range(4)]
        ok, failed, status, _, _ = self._run(
            prefetch,
            monkeypatch,
            tmp_path,
            specs=specs,
            n_cells=2,
            cell_batch=200,
            fail=lambda k: "h0" in k,
        )
        assert (ok, failed) == (3, 1)
        assert status, "the surviving units must still be recorded"

    def test_status_file_is_written(self, prefetch, monkeypatch, tmp_path) -> None:
        specs = [("h0", "tasmax", "ssp3-7.0", 2030, 2031)]
        self._run(prefetch, monkeypatch, tmp_path, specs=specs, n_cells=2, cell_batch=200)
        assert (tmp_path / "status.json").exists()

    # ---- memory sizing (#17) ------------------------------------------------ #
    def test_a_long_spec_gets_a_smaller_batch_than_a_short_one(
        self, prefetch, monkeypatch, tmp_path
    ) -> None:
        short = ("s", "pr", "ssp3-7.0", 2030, 2031)
        long_ = ("l", "pr", "ssp3-7.0", 2015, 2099)
        budget = 50 * prefetch._spec_cell_bytes(long_) * 4  # 50 cells of the long spec per worker
        ok, failed, _, _, seen = self._run(
            prefetch,
            monkeypatch,
            tmp_path,
            specs=[short, long_],
            n_cells=120,
            cell_batch=200,
            parallelism=4,
            memory_budget_bytes=budget,
        )
        by_spec: dict[str, list[int]] = {}
        for key, n in seen:
            by_spec.setdefault(key, []).append(n)
        assert by_spec[prefetch._spec_status_key(*short)] == [120]
        assert by_spec[prefetch._spec_status_key(*long_)] == [50, 50, 20]
        assert (ok, failed) == (4, 0)

    def test_the_64_gb_box_keeps_200_at_parallelism_4_and_cuts_it_at_10(self, prefetch) -> None:
        """The observed outcomes on a 64 GB instance: P=10 on the long SPEI
        specs was OOM-killed, P=4 completed. At the default 75% budget the
        model leaves P=4 alone and shrinks P=10."""
        budget = 64e9 * prefetch.DEFAULT_MEMORY_FRACTION
        hist = ("drought_hist_1961_2014", "pr", "historical", 1961, 2014)
        fut = ("drought_future_2015_2099", "pr", "ssp3-7.0", 2015, 2099)
        assert prefetch._spec_batch_sizes([hist, fut], 200, 4, budget) == {hist: 200, fut: 200}
        at_10 = prefetch._spec_batch_sizes([hist, fut], 200, 10, budget)
        assert at_10[hist] < 200 and at_10[fut] < at_10[hist]

    def test_refuses_to_start_when_one_cell_per_worker_does_not_fit(self, prefetch) -> None:
        spec = ("drought_future_2015_2099", "pr", "ssp3-7.0", 2015, 2099)
        with pytest.raises(ValueError, match="drought_future_2015_2099"):
            prefetch._spec_batch_sizes([spec], 200, 8, prefetch._spec_cell_bytes(spec))

    def test_no_budget_leaves_the_batch_alone(self, prefetch) -> None:
        spec = ("l", "pr", "ssp3-7.0", 2015, 2099)
        assert prefetch._spec_batch_sizes([spec], 200, 10, None) == {spec: 200}


# --------------------------------------------------------------------------- #
# Cache-path authority and the cold-run override
# --------------------------------------------------------------------------- #
class TestCachePathAgreesWithTheSource:
    """`--resume` asks "is this cell already on disk?" and the assessment asks
    "where do I read it from". If those two answers ever disagree, resume finds
    nothing for a fully-cached cell and re-fetches the whole portfolio --
    presenting as nothing worse than a slow run. The script used to keep its own
    copy of the layout with a "mirror the layout" comment; now it delegates.
    """

    @pytest.mark.parametrize(
        "variable,scenario,start,end,cell",
        [
            ("tasmax", "SSP 3-7.0", 2030, 2060, (1234, -3888)),
            ("pr", "historical", 1950, 2014, (-1, -2)),
            ("wspeed", "ssp5-8.5", 2070, 2099, (0, 0)),
            ("tasmin", "SSP 2-4.5", 2015, 2044, (1089, -3784)),
        ],
    )
    def test_it_is_the_source_that_decides(
        self, prefetch, variable: str, scenario: str, start: int, end: int, cell
    ) -> None:
        from cal_resilience.data_sources.cal_adapt import CalAdaptSource

        source = CalAdaptSource(cache_dir=prefetch.CACHE_DIR)
        assert prefetch._cache_path_for_spec(
            variable, scenario, start, end, cell[0], cell[1]
        ) == source.cell_cache_path(
            variable,
            scenario,
            start,
            end,
            cell[0],
            cell[1],
            timescale="daily",
            downscaling_method="Statistical",
        )


class TestColdCacheOverride:
    """COLD=1 measures a cold cache by redirecting writes, never by deleting.

    The warm cache is ~114 GB statewide and CDCR's slice alone cost 28h55m to
    build, so a measurement that destroys it to get a number is not one anyone
    can afford to repeat.
    """

    def test_the_script_and_the_source_share_one_cache_root(self, prefetch) -> None:
        """Both, or neither. If only the writes moved, the stall detector would
        watch an unchanging directory and abort a healthy run -- a bug that
        shipped twice (#179) -- and --resume would check the wrong tree."""
        from cal_resilience.data_sources.cal_adapt import DEFAULT_CACHE_DIR

        assert Path(DEFAULT_CACHE_DIR) == prefetch.CACHE_DIR

    def test_the_env_var_moves_both(self, tmp_path) -> None:
        """Run in a subprocess: DEFAULT_CACHE_DIR is read at import time, and
        reloading the module in-process re-runs @register and corrupts the
        source registry for every later test."""
        import json
        import subprocess
        import sys

        probe = tmp_path / "probe.py"
        probe.write_text(
            "import importlib.util, json, pathlib, sys\n"
            "from cal_resilience.data_sources.cal_adapt import DEFAULT_CACHE_DIR, CalAdaptSource\n"
            "spec = importlib.util.spec_from_file_location('pf', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "sys.modules['pf'] = m\n"
            "spec.loader.exec_module(m)\n"
            "print(json.dumps({\n"
            "  'source_default': str(DEFAULT_CACHE_DIR),\n"
            "  'source_path': str(CalAdaptSource().cell_cache_path("
            "'tasmax','SSP 3-7.0',2030,2060,1,2)),\n"
            "  'script_root': str(m.CACHE_DIR),\n"
            "  'script_path': str(m._cache_path_for_spec('tasmax','SSP 3-7.0',2030,2060,1,2)),\n"
            "}))\n"
        )
        cold = tmp_path / "cold"
        script = Path(__file__).resolve().parents[1] / "scripts" / "prefetch_cal_adapt.py"
        env = {**os.environ, "CAL_ADAPT_CACHE_DIR": str(cold)}
        out = subprocess.run(
            [sys.executable, str(probe), str(script)],
            capture_output=True,
            text=True,
            env=env,
            cwd=Path(__file__).resolve().parents[1],
        )
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout.strip().splitlines()[-1])

        assert got["source_default"] == str(cold)
        assert got["script_root"] == str(cold)
        # And the two agree on the exact file, not merely on the root.
        assert got["source_path"] == got["script_path"]
        assert got["source_path"].startswith(str(cold))

    def test_the_default_is_the_warm_cache(self) -> None:
        from cal_resilience.data_sources.cal_adapt import DEFAULT_CACHE_DIR

        if "CAL_ADAPT_CACHE_DIR" not in os.environ:
            assert Path(DEFAULT_CACHE_DIR) == Path("data/interim/cal_adapt_cache")


class TestResolveSubstitutesOnly:
    """Rebuilding the off-grid census without a cold prefetch.

    Before this flag the census could only be refreshed by a genuinely cold
    run: the prefetch returns at `if not pending` before phase 0 ever executes,
    so a warm cache -- exactly when someone needs to rebuild -- made it
    unreachable. Eight hours to refresh a derived artefact.
    """

    def _run(self, prefetch, monkeypatch, tmp_path, *, complete: bool):
        """Drive main() in the new mode, with every fetch path booby-trapped."""
        candidates = [
            {
                "bldg_id": f"B{i}",
                "bldg_name": f"f{i}",
                "latitude": 38.0 + (i % 3) * 0.05,
                "longitude": -121.0,
            }
            for i in range(9)
        ]
        seen: dict = {}

        def _fake_resolve(cell_groups, out_path):
            seen["cells"] = len(cell_groups)
            seen["facilities"] = sum(len(g) for g in cell_groups.values())
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text("facilities: {}\n")
            return {}

        def _boom(*a, **k):
            raise AssertionError("this mode must not fetch anything")

        monkeypatch.setattr(prefetch, "_select_candidates", lambda **k: candidates)
        monkeypatch.setattr(prefetch, "_resolve_substitutes", _fake_resolve)
        monkeypatch.setattr(prefetch, "_run_spec_major", _boom)
        monkeypatch.setattr(prefetch, "ProcessPoolExecutor", _boom)
        # complete=True is the warm-cache case: nothing is pending.
        monkeypatch.setattr(prefetch, "_already_complete", lambda *a, **k: complete)

        out = tmp_path / "census.yaml"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "prefetch",
                "--scope",
                "all",
                "--hazards",
                "all",
                "--resolve-substitutes-only",
                "--substitutes-path",
                str(out),
                "--status-path",
                str(tmp_path / "s.json"),
            ],
        )
        prefetch.main()
        return seen, out

    def test_a_warm_cache_still_probes_every_candidate(
        self, prefetch, monkeypatch, tmp_path
    ) -> None:
        """The load-bearing property. With everything cached `pending` is empty,
        and grouping by it would probe nothing and write an empty census --
        worse than not running, because an empty file looks like a result."""
        seen, out = self._run(prefetch, monkeypatch, tmp_path, complete=True)
        assert seen["facilities"] == 9, "all candidates, not the empty pending set"
        assert seen["cells"] == 3, "9 facilities collapse onto 3 distinct cells"
        assert out.exists()

    def test_it_works_on_a_cold_cache_too(self, prefetch, monkeypatch, tmp_path) -> None:
        seen, _ = self._run(prefetch, monkeypatch, tmp_path, complete=False)
        assert seen["facilities"] == 9

    def test_it_fetches_nothing(self, prefetch, monkeypatch, tmp_path) -> None:
        """_run_spec_major and the pool are booby-trapped in _run; reaching
        either raises. Getting here means neither was touched."""
        seen, _ = self._run(prefetch, monkeypatch, tmp_path, complete=True)
        assert seen["cells"] == 3


class TestPrefetchCoversWhatHazardsActuallyFetch:
    """HAZARD_VARIABLES must cover every Cal-Adapt variable a hazard reads.

    A variable missing here is not prefetched, so the assessment fetches it
    LIVE, once per facility, inside the run. It does not fail and nothing warns
    -- the assessment is simply slow, and only at scale.

    wildfire and water_supply_drought were both absent from the map. A
    validation run made 420 live `hurs` fetches for wildfire's
    vapour-pressure deficit; statewide that is 26,207.

    This test reads the hazard modules rather than trusting the map, because
    the map is hand-maintained and the failure it causes is invisible.
    """

    #: Cal-Adapt variable ids the framework can fetch.
    #: Cal-Adapt variable ids the framework can fetch. `hurs` is deliberately
    #: absent: the catalog has zero rows for it (#227).
    KNOWN = frozenset({"tasmax", "tasmin", "pr", "wspeed", "hursmin", "hursmax", "rsds", "huss"})

    def _referenced(self, module: str) -> set[str]:
        import re

        src = (
            Path(__file__).resolve().parents[1] / "cal_resilience" / "hazards" / f"{module}.py"
        ).read_text()
        pattern = r'["\'](' + "|".join(sorted(self.KNOWN)) + r')["\']'
        return set(re.findall(pattern, src))

    @pytest.mark.parametrize(
        "module,hazard_id",
        [
            ("extreme_heat", "extreme_heat"),
            ("extreme_cold", "extreme_cold"),
            ("high_wind", "high_wind"),
            ("drought", "drought"),
            ("wildfire", "wildfire"),
            ("water_supply", "water_supply_drought"),
        ],
    )
    def test_every_referenced_variable_is_declared(
        self, prefetch, module: str, hazard_id: str
    ) -> None:
        declared = set(prefetch.HAZARD_VARIABLES.get(hazard_id, ()))
        used = self._referenced(module)
        missing = used - declared
        assert not missing, (
            f"{hazard_id} reads {sorted(missing)} but the prefetch does not "
            f"declare them — they would be fetched LIVE, once per facility"
        )

    def test_wildfire_declares_hursmin_not_hurs(self, prefetch) -> None:
        """The catalog has ZERO rows for `hurs`; LOCA2 daily publishes hursmax
        and hursmin. Declaring hurs prefetches specs that cannot resolve, and
        the hazard asking for it never ran its compound path at all (#227)."""
        wf = prefetch.HAZARD_VARIABLES["wildfire"]
        assert "hursmin" in wf
        assert "hurs" not in wf

    def test_the_map_has_no_unknown_variables(self, prefetch) -> None:
        """A typo here prefetches nothing useful and is otherwise silent."""
        for hazard_id, variables in prefetch.HAZARD_VARIABLES.items():
            unknown = set(variables) - self.KNOWN
            assert not unknown, f"{hazard_id} declares unknown variable(s) {sorted(unknown)}"
