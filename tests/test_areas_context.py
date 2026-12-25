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
    HPI_FILE,
    HPI_NOTICE_FILE,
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
    assert context.tract_ids(pd.Series(["1400000US06001400100"]), "ucgid").tolist() == [
        "06001400100"
    ]


def test_a_national_file_keeps_only_california_tract_rows(tmp_path) -> None:
    p = tmp_path / "acs.dat"
    p.write_text(
        "GEO_ID|E1\n0100000US|334922499\n0400000US06|39000000\n"
        "1400000US06001400100|3132\n1400000US36001000100|2000\n"
    )
    lens = _lens(
        id="GEO_ID", id_form="ucgid", sep="|", keep_prefix="1400000US06", columns={"E1": "x_n"}
    )
    f = context.read_lens(lens, p)
    assert f.index.tolist() == ["06001400100"]
    assert f.x_n.tolist() == [3132]


def test_shares_carry_the_census_proportion_moe() -> None:
    f = pd.DataFrame(
        {
            "t": [1000.0, 0.0, 100.0],
            "t_m": [100.0, 14.0, 10.0],
            "a": [200.0, 0.0, 100.0],
            "a_m": [50.0, 14.0, 5.0],
        }
    )
    out = context.add_estimate_columns(
        f, "t", {"t": "t_m", "a": "a_m"}, reliability={"high_max": 0.12, "medium_max": 0.40}
    )
    # p = 0.2; sqrt(50^2 - 0.2^2 * 100^2) / 1000
    assert out.a_share[0] == 0.2
    assert out.a_share_moe[0] == pytest.approx(np.sqrt(50**2 - 0.04 * 100**2) / 1000)
    # p = 1; 5^2 - 1 * 10^2 < 0, so the ratio form: sqrt(5^2 + 10^2) / 100
    assert out.a_share_moe[2] == pytest.approx(np.sqrt(5**2 + 10**2) / 100)
    assert np.isnan(out.a_share[1]) and np.isnan(out.a_share_moe[1])  # no total, no share
    # CV = (MOE / 1.645) / estimate: a 50/1.645/200 = 0.152, t 100/1.645/1000 = 0.061
    assert out.a_cv[0] == pytest.approx(50 / 1.645 / 200)
    assert out.a_reliability[0] == "medium" and out.t_reliability[0] == "high"
    # a zero estimate has no CV, and is classed as such rather than left blank
    assert np.isnan(out.a_cv[1]) and out.a_reliability[1] == "zero_estimate"
    assert out.columns[:4].tolist() == ["t", "t_m", "a", "a_m"]  # counts unchanged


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
    assert {lens.lens_id for lens in lenses} == {
        "ces5",
        "sb535_2026",
        "svi2022",
        "acs5_2024",
        "hpi3",
    }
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
    # CDC's terms for SVI: credit the source and say the use implies no endorsement.
    flat = " ".join(text.split())
    assert "CDC/ATSDR Social Vulnerability Index 2022 Database California" in flat
    assert "does not imply endorsement by CDC, ATSDR, HHS" in flat
    assert "imply endorsement by CalEPA, OEHHA or the State of California" in flat


def test_svi_licence_names_cdc_terms() -> None:
    svi = next(x for x in context.load_lenses(ROOT / context.CONFIG_PATH) if x.lens_id == "svi2022")
    assert "public domain" in svi.licence and "endorsement" in svi.licence


@pytest.mark.parametrize("lens_id", ["ces5", "sb535_2026"])
def test_state_lens_licence_names_calepa_terms(lens_id) -> None:
    lens = next(x for x in context.load_lenses(ROOT / context.CONFIG_PATH) if x.lens_id == lens_id)
    assert "public domain" in lens.licence and "CalEPA conditions of use" in lens.licence
    assert "endorsement" in lens.licence


@pytest.mark.parametrize("lens_id", ["ces5", "sb535_2026", "svi2022", "acs5_2024", "hpi3"])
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


def test_reliability_classes_follow_the_cv_bounds() -> None:
    moe = [1.645 * cv * 100 for cv in (0.11, 0.13, 0.39, 0.41)]
    f = pd.DataFrame(
        {
            "t": [100.0] * 5,
            "t_m": [*moe, 10.0],
            "a": [*[100.0] * 4, np.nan],
            "a_m": [*moe, np.nan],
        }
    )
    out = context.add_estimate_columns(
        f, "t", {"t": "t_m", "a": "a_m"}, reliability={"high_max": 0.12, "medium_max": 0.40}
    )
    assert out.a_reliability[:4].tolist() == ["high", "medium", "medium", "low"]
    assert pd.isna(out.a_reliability[4]) and np.isnan(out.a_cv[4])  # blank estimate, blank class


def test_numbers_are_parsed_exactly(tmp_path) -> None:
    """pandas' to_numeric can misread the last digit; the values must be the publisher's."""
    vals = ["-0.00845593404338204", "0.00739476678043231", "0.33785624400000003"]
    p = tmp_path / "x.csv"
    p.write_text("tract,score\n" + "".join(f"600140010{i},{v}\n" for i, v in enumerate(vals)))
    f = context.read_lens(_lens(), p)
    assert f.x_score.tolist() == [float(v) for v in vals]


def test_a_spreadsheet_lens_reads_its_sheet(tmp_path) -> None:
    with pd.ExcelWriter(tmp_path / "x.xlsx", engine="openpyxl") as xw:
        pd.DataFrame({"note": ["about"]}).to_excel(xw, sheet_name="README", index=False)
        pd.DataFrame(
            {"GEO_ID": ["06001400100", "06001400200"], "hpi": [1.36397504636065, None]}
        ).to_excel(xw, sheet_name="Data", index=False)
    lens = _lens(id="GEO_ID", id_form="geoid", sheet="Data", columns={"hpi": "x_score"})
    f = context.read_lens(lens, tmp_path / "x.xlsx")
    assert f.loc["06001400100", "x_score"] == 1.36397504636065
    assert np.isnan(f.loc["06001400200", "x_score"])
    with pytest.raises(ValueError, match="sheet"):
        context.read_lens(_lens(id="GEO_ID", id_form="geoid"), tmp_path / "x.xlsx")


def test_a_lens_in_its_own_file_needs_a_notice(tmp_path) -> None:
    cfg = tmp_path / "c.yaml"
    cfg.write_text(
        "lenses:\n  x:\n    title: X\n    publisher: P\n    release: '1'\n"
        "    tract_vintage: 2020\n    source: s\n    id: tract\n    id_form: integer\n"
        "    licence: theirs\n    output_file: x_own.csv\n    columns: {score: x_score}\n"
    )
    with pytest.raises(ValueError, match="notice"):
        context.load_lenses(cfg)


def test_a_lens_under_its_own_terms_is_written_apart(tmp_path) -> None:
    """HPI 3.0 goes to its own file with its notice, never into tract_context.csv."""
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text("tract,score\n6001400100,12.5\n")
    b.write_text("tract,score\n6001400100,0.75\n")
    shared = _lens()
    own = _lens(
        lens_id="hpi3",
        columns={"score": "hpi3_score"},
        output_file=HPI_FILE,
        notice="Their citation.\nTheir terms.\n",
    )
    frames = {"x": context.read_lens(shared, a), "hpi3": context.read_lens(own, b)}
    t = context.context_table(TRACTS, [shared, own], frames)
    stamp = Stamp(run_id="r1", framework_commit="abc")
    sources = context.provenance([shared, own], {"x": "f" * 64, "hpi3": "e" * 64})
    paths = write_context(tmp_path / "o", t, sources, stamp, [shared, own])
    assert set(paths) == {CONTEXT_FILE, CONTEXT_SOURCES_FILE, HPI_FILE, HPI_NOTICE_FILE}
    main = pd.read_csv(paths[CONTEXT_FILE], dtype=str)
    assert not [c for c in main.columns if c.startswith("hpi3")]
    hpi = pd.read_csv(paths[HPI_FILE], dtype={"tract_geoid": str})
    assert hpi.columns.tolist() == [
        "tract_geoid",
        "county_fips",
        "hpi3_listed",
        "hpi3_score",
        "run_id",
        "framework_commit",
    ]
    assert hpi.set_index("tract_geoid").loc["06001400100", "hpi3_score"] == 0.75
    assert paths[HPI_NOTICE_FILE].read_text() == "Their citation.\nTheir terms.\n"
    src = pd.read_csv(paths[CONTEXT_SOURCES_FILE]).set_index("lens")
    assert src.loc["hpi3", "file"] == HPI_FILE and src.loc["x", "file"] == CONTEXT_FILE
    text = readme_text(stamp, ["a", "b", "c"], [CONTEXT_FILE, HPI_FILE, README_FILE], ["drought"])
    assert "not covered by the licence of the rest of this dataset" in text
    assert HPI_NOTICE_FILE in text


def test_shipped_hpi_lens_carries_the_publisher_notice() -> None:
    (hpi,) = [x for x in context.load_lenses(ROOT / context.CONFIG_PATH) if x.lens_id == "hpi3"]
    assert hpi.output_file == HPI_FILE
    for phrase in (
        "Bodenreider C",
        "Accessed December 8, 2026",
        "noncommercial purposes only",
        "does not imply endorsement",
        "publisher's own crosswalk",
        "not covered by the licence",
    ):
        assert phrase in " ".join(hpi.notice.split()), phrase
    assert context.DEFAULT_FILE == CONTEXT_FILE
