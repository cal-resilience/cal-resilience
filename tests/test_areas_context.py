"""Vulnerability context per tract (``areas/context.py``; proposal 0012 PR 9)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cal_resilience.areas import context
from cal_resilience.areas.writers import (
    CONTEXT_FILE,
    CONTEXT_SOURCES_FILE,
    README_FILE,
    Stamp,
    assert_one_hazard_per_column,
    readme_text,
    write_context,
)
from cal_resilience.gridded.engine import HAZARDS

ROOT = Path(__file__).resolve().parents[1]
TRACTS = ["06001400100", "06001400200", "06067000100"]


def _lens(**kw) -> context.Lens:
    spec = dict(
        lens_id="x",
        title="X",
        publisher="P",
        release="2026",
        tract_vintage=2020,
        source="s",
        id="tract",
        id_form="integer",
        licence="none stated",
        columns={"score": "x_score"},
    )
    spec.update(kw)
    return context.Lens(**spec)


def test_tract_ids_in_every_form() -> None:
    assert context.tract_ids(pd.Series(["6001400100"]), "integer").tolist() == ["06001400100"]
    assert context.tract_ids(pd.Series(["6001400900.000000"]), "float").tolist() == ["06001400900"]
    assert context.tract_ids(pd.Series(["06067000100"]), "geoid").tolist() == ["06067000100"]


def test_values_travel_unchanged_and_missing_codes_blank(tmp_path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("tract,score,kind\n6001400100,7.44202244437926,a\n6067000100,-999,\n")
    lens = _lens(columns={"score": "x_score", "kind": "x_kind"}, missing=("-999",))
    f = context.read_lens(lens, p)
    assert f.index.tolist() == ["06001400100", "06067000100"]
    assert f.x_score.iloc[0] == 7.44202244437926
    assert np.isnan(f.x_score.iloc[1])
    assert f.x_kind.tolist()[0] == "a" and pd.isna(f.x_kind.iloc[1])


def test_unlisted_tracts_are_blank_not_zero(tmp_path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("tract,score\n6001400100,12.5\n")
    lens = _lens()
    t = context.context_table(TRACTS, [lens], {"x": context.read_lens(lens, p)})
    assert t.tract_geoid.tolist() == TRACTS
    assert t.x_listed.tolist() == [True, False, False]
    assert t.x_score.iloc[0] == 12.5 and t.x_score.iloc[1:].isna().all()


def test_a_designation_list_flags_only_its_tracts(tmp_path) -> None:
    p = tmp_path / "dac.csv"
    p.write_text("tract,dac_type\n6067000100.000,CES 5.0 Top 25%\n")
    lens = _lens(lens_id="d", id_form="float", flag="d_dac", columns={"dac_type": "d_dac_type"})
    t = context.context_table(TRACTS, [lens], {"d": context.read_lens(lens, p)})
    assert t.d_dac.tolist() == [False, False, True]
    assert t.d_dac_type.iloc[2] == "CES 5.0 Top 25%"


def test_an_id_that_is_not_a_2020_tract_fails(tmp_path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("tract,score\n6001999999,1\n")
    lens = _lens()
    with pytest.raises(ValueError, match="not 2020 tracts"):
        context.context_table(TRACTS, [lens], {"x": context.read_lens(lens, p)})


def test_duplicate_ids_fail(tmp_path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("tract,score\n6001400100,1\n6001400100,2\n")
    with pytest.raises(ValueError, match="duplicate"):
        context.read_lens(_lens(), p)


def test_a_2010_lens_is_refused(tmp_path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        "lenses:\n  old:\n    title: t\n    publisher: p\n    release: 2015\n"
        "    tract_vintage: 2010\n    source: s\n    id: id\n    id_form: geoid\n"
        "    licence: l\n    columns: {a: old_a}\n"
    )
    with pytest.raises(ValueError, match="crosswalk"):
        context.load_lenses(cfg)


def test_shipped_config_names_known_sources() -> None:
    import yaml

    reg = yaml.safe_load((ROOT / "config/sources.yaml").read_text())["sources"]
    lenses = context.load_lenses(ROOT / context.CONFIG_PATH)
    assert {lens.lens_id for lens in lenses} == {"ces5", "sb535_2026", "svi2022"}
    for lens in lenses:
        (f,) = reg[lens.source]["download"]["files"]
        assert len(f["sha256"]) == 64
        assert all(c.startswith(lens.lens_id.split("_")[0]) for c in lens.output_columns)


def test_written_files(tmp_path) -> None:
    p = tmp_path / "x.csv"
    p.write_text("tract,score\n6001400100,12.5\n")
    lens = _lens()
    t = context.context_table(TRACTS, [lens], {"x": context.read_lens(lens, p)})
    stamp = Stamp(run_id="r1", framework_commit="abc")
    paths = write_context(tmp_path / "o", t, context.provenance([lens], {"x": "f" * 64}), stamp)
    assert set(paths) == {CONTEXT_FILE, CONTEXT_SOURCES_FILE}
    df = pd.read_csv(paths[CONTEXT_FILE], dtype={"tract_geoid": str, "county_fips": str})
    assert df.columns[:2].tolist() == ["tract_geoid", "county_fips"]
    assert_one_hazard_per_column(df.columns, HAZARDS)
    src = pd.read_csv(paths[CONTEXT_SOURCES_FILE])
    assert src.sha256.iloc[0] == "f" * 64
    text = readme_text(stamp, ["a", "b", "c"], [CONTEXT_FILE, README_FILE], ["drought"])
    assert "## Vulnerability context" in text and "unchanged" in text


@pytest.mark.parametrize("lens_id", ["ces5", "sb535_2026", "svi2022"])
def test_real_lenses_match_2020_tracts_fully(lens_id) -> None:
    """Every ID each publisher lists is a 2020 tract (the 100% match gate)."""
    from cal_resilience.areas.census import TRACTS_PATH

    lens = next(x for x in context.load_lenses(ROOT / context.CONFIG_PATH) if x.lens_id == lens_id)
    path = ROOT / context.source_path(lens, ROOT / context.SOURCES_YAML)
    tracts_path = ROOT / TRACTS_PATH
    if not path.exists() or not tracts_path.exists():
        pytest.skip(f"{path.name} or the tract layer not fetched")
    tracts = pd.read_parquet(tracts_path, columns=["GEOID"]).GEOID
    f = context.read_lens(lens, path)
    assert context.check_ids(lens, f.index, tracts) == []
