"""The publication suppression list (proposal 0011, gate step 2)."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook, load_workbook

from cal_resilience.publication import suppressions as sup

SPI = pd.DataFrame(
    {
        "Real_Property_Number": [1, 1, 2, 3],
        "Structure_Number": [2, 23, 5, 7],
        "Agency": ["AGENCY A", "AGENCY A", "Agency B ", "AGENCY C"],
        "Structure_Type": ["DORMITORY", "OFFICE", "DORMITORY", "OFFICE"],
    }
)
# SPI-1-2 and SPI-1-23 share a prefix: withholding one must not touch the other.
IDS = ["SPI-1-2", "SPI-1-23", "SPI-2-5", "SPI-3-7"]


def _rules(tmp_path: Path, text: str) -> list[sup.Rule]:
    p = tmp_path / "rules.yaml"
    p.write_text(text)
    return sup.load_rules(p)


# ---- rules ------------------------------------------------------------------ #
def test_missing_file_and_empty_list_mean_no_rules(tmp_path):
    assert sup.load_rules(tmp_path / "absent.yaml") == []
    assert _rules(tmp_path, "rules: []\n") == []


def test_shipped_config_is_empty_and_valid():
    root = Path(__file__).resolve().parents[1]
    assert sup.load_rules(root / "config" / "publication_suppressions.yaml") == []


@pytest.mark.parametrize(
    "text",
    [
        "rules:\n  - match: {owner: X}\n    reason: r\n",  # unknown key
        "rules:\n  - match: {}\n    reason: r\n",  # empty match
        "rules:\n  - match: {agency: X}\n",  # no reason
    ],
)
def test_malformed_rules_are_errors(tmp_path, text):
    with pytest.raises(ValueError):
        _rules(tmp_path, text)


def test_resolve_by_agency_is_case_and_space_insensitive(tmp_path):
    rules = _rules(tmp_path, "rules:\n  - match: {agency: agency b}\n    reason: named\n")
    assert sup.resolve(rules, SPI) == {"SPI-2-5": "named"}


def test_resolve_requires_every_key_to_match(tmp_path):
    rules = _rules(
        tmp_path,
        "rules:\n  - match: {agency: AGENCY A, structure_type: DORMITORY}\n    reason: r\n",
    )
    assert set(sup.resolve(rules, SPI)) == {"SPI-1-2"}


def test_resolve_by_structure_type_and_bldg_id(tmp_path):
    rules = _rules(
        tmp_path,
        "rules:\n  - match: {structure_type: dormitory}\n    reason: a\n"
        "  - match: {bldg_id: SPI-3-7}\n    reason: b\n",
    )
    assert sup.resolve(rules, SPI) == {"SPI-1-2": "a", "SPI-2-5": "a", "SPI-3-7": "b"}


def test_resolve_by_agency_group_takes_every_institution(tmp_path):
    spi = pd.DataFrame(
        {
            "Real_Property_Number": [1, 2, 3],
            "Structure_Number": [1, 1, 1],
            "Agency": ["STATE HOSPITALS - NAPA", "STATE HOSPITALS - PATTON", "OTHER"],
            "Structure_Type": ["X", "X", "X"],
        }
    )
    rules = _rules(tmp_path, "rules:\n  - match: {agency_group: dsh}\n    reason: r\n")
    assert set(sup.resolve(rules, spi)) == {"SPI-1-1", "SPI-2-1"}


def test_an_unknown_agency_group_is_an_error(tmp_path):
    rules = _rules(tmp_path, "rules:\n  - match: {agency_group: NOPE}\n    reason: r\n")
    with pytest.raises(ValueError, match="unknown agency_group"):
        sup.resolve(rules, SPI)


def test_a_rule_matching_nothing_is_an_error(tmp_path):
    rules = _rules(tmp_path, "rules:\n  - match: {agency: AGENCY Z}\n    reason: r\n")
    with pytest.raises(ValueError, match="matches no SPI structure"):
        sup.resolve(rules, SPI)


# ---- release files ---------------------------------------------------------- #
def _write_assets(d: Path) -> None:
    d.mkdir()
    rows = "".join(f'{b},"name, of {b}",x\n' for b in IDS)
    # A quoted field spanning two physical lines, as source_metadata can.
    rows += 'SPI-3-7,"multi\nline",y\n'
    (d / "summary.csv").write_text("bldg_id,bldg_name,v\n" + rows)
    with gzip.open(d / "indicators.csv.gz", "wt", newline="") as fh:
        fh.write("bldg_id,v\n" + "".join(f"{b},1.5\n" for b in IDS))
    with gzip.open(d / "run.log.gz", "wt") as fh:
        fh.write("start\n" + "".join(f"facility={b} done\n" for b in IDS) + "end\n")
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [-120.5, 37.25]},
            "properties": {"bldg_id": b},
        }
        for b in IDS
    ]
    with (d / "flat.geojson").open("w") as fh:
        json.dump({"type": "FeatureCollection", "features": features}, fh, separators=(",", ":"))
    (d / "README_start_here.md").write_text("Read me.\n")
    wb = Workbook()
    ws = wb.active
    ws.title = sup.SUMMARY_SHEET
    ws["A1"], ws["A2"], ws["A3"] = (
        "Portfolio Climate Risk Summary",
        "Facilities assessed: 4",
        "note",
    )
    ws["A5"] = "Hazard"
    for name in sup.PER_BUILDING_SHEETS:
        s = wb.create_sheet(name)
        s["A1"] = name
        s.append([])
        s.append([])
        s.append(["bldg_id", "value"])
        for b in IDS:
            s.append([b, f"v-{b}"])
            s.append([b, f"w-{b}"])
    wb.save(d / "workbook.xlsx")


def _content(p: Path) -> bytes:
    return gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()


def test_no_rules_leaves_every_file_unchanged(tmp_path):
    _write_assets(tmp_path / "in")
    report = sup.apply(tmp_path / "in", tmp_path / "out", {})
    for src in (tmp_path / "in").iterdir():
        assert _content(tmp_path / "out" / src.name) == _content(src), src.name
    assert all(f["removed"] == 0 for f in report["files"].values())


def test_withheld_buildings_leave_every_file(tmp_path):
    _write_assets(tmp_path / "in")
    report = sup.apply(tmp_path / "in", tmp_path / "out", {"SPI-1-2": "r", "SPI-3-7": "r"})
    out = tmp_path / "out"

    summary = (out / "summary.csv").read_text()
    assert "SPI-1-2," not in summary and "SPI-3-7" not in summary
    assert "SPI-1-23," in summary and "SPI-2-5," in summary
    assert report["files"]["summary.csv"]["removed"] == 3  # the multi-line record too

    assert (
        gzip.decompress((out / "indicators.csv.gz").read_bytes()).decode()
        == "bldg_id,v\nSPI-1-23,1.5\nSPI-2-5,1.5\n"
    )
    log = gzip.decompress((out / "run.log.gz").read_bytes()).decode()
    assert log == "start\nfacility=SPI-1-23 done\nfacility=SPI-2-5 done\nend\n"

    gj = json.loads((out / "flat.geojson").read_text())
    assert [f["properties"]["bldg_id"] for f in gj["features"]] == ["SPI-1-23", "SPI-2-5"]

    wb = load_workbook(out / "workbook.xlsx")
    for name in sup.PER_BUILDING_SHEETS:
        assert [r[0] for r in wb[name].iter_rows(min_row=5, values_only=True)] == [
            "SPI-1-23"
        ] * 2 + ["SPI-2-5"] * 2
    assert "2 buildings are omitted" in wb[sup.SUMMARY_SHEET]["A4"].value
    assert report["files"]["workbook.xlsx"]["removed"] == 2


def test_outputs_carry_checksums_and_no_withheld_ids(tmp_path):
    _write_assets(tmp_path / "in")
    sup.apply(tmp_path / "in", tmp_path / "out", {"SPI-2-5": "r"})
    sums = dict(
        line.split("  ")[::-1]
        for line in (tmp_path / "out" / "SHA256SUMS").read_text().splitlines()
    )
    for name, digest in sums.items():
        assert sup.sha256(tmp_path / "out" / name) == digest
        assert sup.leaks(tmp_path / "out" / name, {"SPI-2-5"}) == 0


def test_a_withheld_id_left_in_a_copied_file_fails(tmp_path):
    _write_assets(tmp_path / "in")
    (tmp_path / "in" / "README_start_here.md").write_text("See SPI-2-5.\n")
    with pytest.raises(RuntimeError, match="still name a withheld building"):
        sup.apply(tmp_path / "in", tmp_path / "out", {"SPI-2-5": "r"})


def test_out_must_differ_from_assets(tmp_path):
    _write_assets(tmp_path / "in")
    with pytest.raises(ValueError):
        sup.apply(tmp_path / "in", tmp_path / "in", {})
