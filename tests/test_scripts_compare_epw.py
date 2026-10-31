"""Unit tests for scripts/compare_epw.py --batch elevation covariate (metric #8).

Imports the script as a module and stubs ``epw_metrics`` so no real EPW
parsing (pvlib) or files are needed.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import pathlib
import sys

import pytest

SCRIPT_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "compare_epw.py"


@pytest.fixture(scope="module")
def compare_mod():
    spec = importlib.util.spec_from_file_location("compare_epw", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    # Register before exec so @dataclass field resolution can find the module.
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except ImportError:  # pvlib is an optional extra; skip if unavailable
        pytest.skip("compare_epw dependencies (pvlib) not installed")
    return mod


def _metrics(mod, *, mean: float, elev: float | None):
    return mod.EpwMetrics(
        label="x",
        annual_mean_c=mean,
        monthly_mean_c=[0.0] * 12,
        hdd65_f=100.0,
        cdd65_f=200.0,
        p01_c=0.0,
        p50_c=0.0,
        p99_c=0.0,
        diurnal_range_c=5.0,
        elevation_m=elev,
    )


def _setup(tmp_path, manifest: dict[str, str]):
    root = tmp_path / "lib"
    (root / "baseline").mkdir(parents=True)
    tmyx = tmp_path / "tmyx"
    tmyx.mkdir()
    for slug, ref_name in manifest.items():
        (root / "baseline" / f"{slug}_baseline.epw").write_text("stub")
        (tmyx / ref_name).write_text("stub")
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    return root, tmyx, mpath


def test_batch_emits_elevation_delta_covariate(compare_mod, tmp_path, monkeypatch) -> None:
    root, tmyx, mpath = _setup(tmp_path, {"cz16_bishop": "BISHOP.epw"})

    def fake_metrics(path, label=None):
        # baseline EPW carries the station elevation 1250; TMYx obs 1263.
        if "baseline" in str(path):
            return _metrics(compare_mod, mean=16.07, elev=1250.0)
        return _metrics(compare_mod, mean=11.10, elev=1263.0)

    monkeypatch.setattr(compare_mod, "epw_metrics", fake_metrics)
    csv_out = tmp_path / "out.csv"
    compare_mod.batch_reference(root, mpath, tmyx, csv_out)

    rows = list(csv.DictReader(csv_out.open()))
    assert len(rows) == 1
    row = rows[0]
    # metric #8 columns present and correct
    assert row["wrf_elev_m"] == "1250.0"
    assert row["tmyx_elev_m"] == "1263.0"
    assert row["d_elev_m"] == "-13.0"
    # temperature delta still there
    assert row["d_mean_c"] == "4.97"


def test_batch_handles_missing_elevation_gracefully(compare_mod, tmp_path, monkeypatch) -> None:
    root, tmyx, mpath = _setup(tmp_path, {"cz12_sacramento": "SAC.epw"})

    def fake_metrics(path, label=None):
        # No header altitude available (elev None) -> d_elev must be blank/None.
        return _metrics(compare_mod, mean=17.0, elev=None)

    monkeypatch.setattr(compare_mod, "epw_metrics", fake_metrics)
    csv_out = tmp_path / "out.csv"
    compare_mod.batch_reference(root, mpath, tmyx, csv_out)

    row = next(iter(csv.DictReader(csv_out.open())))
    assert row["d_elev_m"] == ""  # None serialises to empty CSV cell


def test_batch_skips_sites_without_reference(compare_mod, tmp_path, monkeypatch, capsys) -> None:
    # Manifest references a TMYx file that does not exist -> skipped, not crashed.
    root = tmp_path / "lib"
    (root / "baseline").mkdir(parents=True)
    tmyx = tmp_path / "tmyx"
    tmyx.mkdir()
    (root / "baseline" / "cz16_hetch_hetchy_baseline.epw").write_text("stub")
    (root / "baseline" / "cz16_bishop_baseline.epw").write_text("stub")
    (tmyx / "BISHOP.epw").write_text("stub")
    mpath = tmp_path / "m.json"
    mpath.write_text(json.dumps({"cz16_hetch_hetchy": "MISSING.epw", "cz16_bishop": "BISHOP.epw"}))

    monkeypatch.setattr(
        compare_mod,
        "epw_metrics",
        lambda p, label=None: _metrics(compare_mod, mean=15.0, elev=1000.0),
    )
    csv_out = tmp_path / "out.csv"
    compare_mod.batch_reference(root, mpath, tmyx, csv_out)

    rows = list(csv.DictReader(csv_out.open()))
    assert [r["slug"] for r in rows] == ["cz16_bishop"]  # hetch_hetchy skipped
    assert "skip cz16_hetch_hetchy" in capsys.readouterr().out
