"""The publication suppression list (proposal 0011, gate step 2).

Before per-building results are published, the SPI publisher has a notice
period to name agencies or structure types that should not be shown building
by building. Whatever is named goes in ``config/publication_suppressions.yaml``
and this module applies it to every per-building release file, so a withheld
building is withheld everywhere: the CSVs, the GeoJSON, the workbook and the
run log.

**What withholding means.** A withheld building is removed from every
per-building output. It is still counted in county and statewide totals,
which never identify a building. The workbook's Portfolio Summary keeps its
counts and says how many buildings the per-building sheets omit.

**Rules.** Each rule matches SPI structures on one or more fields, all of
which must match (case-insensitive, surrounding whitespace ignored)::

    rules:
      - match: {agency: "EXAMPLE AGENCY"}
        reason: "named by the publisher"
      - match: {agency: "EXAMPLE AGENCY", structure_type: "DORMITORY"}
        reason: "named by the publisher"
      - match: {bldg_id: "SPI-123-4567"}
        reason: "named by the publisher"
      - match: {agency_group: "DSH"}
        reason: "named by the publisher"

``agency_group`` is a banner from ``config/agency_groups.yaml`` (SPI lists
some agencies once per institution: five state hospitals, 25+ prisons).

A rule that matches no structure is an error, not a no-op: a misspelt agency
would otherwise publish exactly what it was meant to withhold.

**Files.** Filtering never re-serialises what it keeps. CSV records and log
lines are copied byte for byte, and the GeoJSON is written the way the
pipeline writes it, so with an empty list every output's content is identical
to its input.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

#: Rule keys and the SPI Structure-layer column each one matches.
MATCH_FIELDS: dict[str, str] = {
    "agency": "Agency",
    "structure_type": "Structure_Type",
    "real_property_number": "Real_Property_Number",
    "bldg_id": "bldg_id",
    "agency_group": "Agency",
}

#: Workbook sheets with one or more rows per building, keyed by ``bldg_id`` in column A.
PER_BUILDING_SHEETS = ("Ensemble Brackets", "Water Supply")
SUMMARY_SHEET = "Portfolio Summary"


@dataclass(frozen=True)
class Rule:
    match: dict[str, str]
    reason: str


def load_rules(path: Path) -> list[Rule]:
    """Read the suppression list. A missing file or an empty list means no rules."""
    path = Path(path)
    if not path.exists():
        return []
    doc = yaml.safe_load(path.read_text()) or {}
    rules = []
    for i, raw in enumerate(doc.get("rules") or []):
        match = raw.get("match") or {}
        unknown = set(match) - set(MATCH_FIELDS)
        if not match or unknown:
            raise ValueError(
                f"rule {i}: match needs one or more of {sorted(MATCH_FIELDS)}; got {sorted(match)}"
            )
        reason = str(raw.get("reason") or "").strip()
        if not reason:
            raise ValueError(f"rule {i}: a reason is required")
        rules.append(Rule({k: str(v) for k, v in match.items()}, reason))
    return rules


def spi_bldg_ids(structures: pd.DataFrame) -> pd.Series:
    """``bldg_id`` as the SPI loader builds it: ``SPI-{Real_Property_Number}-{Structure_Number}``."""
    rp = pd.to_numeric(structures["Real_Property_Number"]).astype("int64")
    sn = pd.to_numeric(structures["Structure_Number"]).astype("int64")
    return "SPI-" + rp.astype(str) + "-" + sn.astype(str)


def _norm(values: pd.Series) -> pd.Series:
    return values.astype(str).str.strip().str.casefold()


def resolve(rules: Iterable[Rule], structures: pd.DataFrame) -> dict[str, str]:
    """Map each withheld ``bldg_id`` to the reason of the first rule that matched it."""
    table = structures.copy()
    table["bldg_id"] = spi_bldg_ids(table)
    table["Real_Property_Number"] = pd.to_numeric(table["Real_Property_Number"]).astype("int64")
    withheld: dict[str, str] = {}
    for i, rule in enumerate(rules):
        hit = pd.Series(True, index=table.index)
        for key, value in rule.match.items():
            column = _norm(table[MATCH_FIELDS[key]])
            if key == "agency_group":
                members = _group_members(value, table["Agency"])
                hit &= column.isin({m.strip().casefold() for m in members})
            else:
                hit &= column == value.strip().casefold()
        if not hit.any():
            raise ValueError(f"rule {i} ({rule.match}) matches no SPI structure")
        for bid in table.loc[hit, "bldg_id"]:
            withheld.setdefault(bid, rule.reason)
    return withheld


def _group_members(name: str, agencies: pd.Series) -> list[str]:
    from cal_resilience.portfolio.agency_groups import load_agency_groups, resolve_agency

    groups = load_agency_groups()
    if name.strip().casefold() not in {k.casefold() for k in groups}:
        raise ValueError(f"unknown agency_group {name!r}; banners are {sorted(groups)}")
    live = sorted(agencies.dropna().astype(str).str.strip().unique())
    return resolve_agency(name.strip(), groups, available_agencies=live)


# ---- filters ---------------------------------------------------------------- #
def _id_pattern(ids: Iterable[str]) -> re.Pattern[str]:
    """A building id as a whole token: SPI-1-2 must not match SPI-1-23."""
    alternatives = "|".join(sorted((re.escape(i) for i in ids), key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])")


def _records(lines: Iterable[str]) -> Iterator[str]:
    """CSV records as raw text; a quoted field may span physical lines."""
    pending = ""
    for line in lines:
        pending += line
        if pending.count('"') % 2 == 0:
            yield pending
            pending = ""
    if pending:
        yield pending


def _open_text(path: Path, mode: str):
    if path.suffix == ".gz":
        # mtime=0 keeps a rewritten file's bytes a function of its content.
        if "w" in mode:
            return io.TextIOWrapper(
                gzip.GzipFile(path, mode="wb", mtime=0), encoding="utf-8", newline=""
            )
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return path.open(mode, encoding="utf-8", newline="")


def filter_csv(src: Path, dst: Path, withheld: set[str]) -> int:
    """Drop records whose ``bldg_id`` (the first column) is withheld. Returns rows removed."""
    removed = 0
    with _open_text(src, "r") as fin, _open_text(dst, "w") as fout:
        records = _records(fin)
        header = next(records)
        if header.split(",", 1)[0].strip().strip('"') != "bldg_id":
            raise ValueError(f"{src.name}: first column is not bldg_id")
        fout.write(header)
        for record in records:
            if record.split(",", 1)[0].strip('"') in withheld:
                removed += 1
            else:
                fout.write(record)
    return removed


def filter_lines(src: Path, dst: Path, withheld: set[str]) -> int:
    """Drop log lines that name a withheld building. Returns lines removed."""
    pattern = _id_pattern(withheld) if withheld else None
    removed = 0
    with _open_text(src, "r") as fin, _open_text(dst, "w") as fout:
        for line in fin:
            if pattern is not None and pattern.search(line):
                removed += 1
            else:
                fout.write(line)
    return removed


def filter_geojson(src: Path, dst: Path, withheld: set[str]) -> int:
    """Drop features whose ``bldg_id`` is withheld. Written as the pipeline writes it."""
    payload = json.loads(src.read_text(encoding="utf-8"))
    features = payload["features"]
    kept = [f for f in features if f["properties"]["bldg_id"] not in withheld]
    payload["features"] = kept
    with dst.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, separators=(",", ":"))
    return len(features) - len(kept)


def _header_row(ws) -> int | None:
    for row in ws.iter_rows(min_row=1, max_row=10, max_col=1):
        if row[0].value == "bldg_id":
            return row[0].row
    return None


def _drop_rows(ws, withheld: set[str]) -> set[str]:
    """Remove withheld rows below the header, moving later rows up with their styles.

    Returns the withheld ids the sheet held.
    """
    header = _header_row(ws)
    if header is None:
        raise ValueError(f"sheet {ws.title!r}: no bldg_id header in column A")
    width = ws.max_column
    write = header + 1
    removed = 0
    found: set[str] = set()
    for r in range(header + 1, ws.max_row + 1):
        bid = ws.cell(row=r, column=1).value
        if bid in withheld:
            removed += 1
            found.add(bid)
            continue
        if write != r:
            for c in range(1, width + 1):
                src, dst = ws.cell(row=r, column=c), ws.cell(row=write, column=c)
                dst.value = src.value
                dst._style = src._style
        write += 1
    if removed:
        ws.delete_rows(write, removed)
    return found


def filter_workbook(src: Path, dst: Path, withheld: set[str]) -> int:
    """Drop withheld rows from the per-building sheets; note the omission on the summary.

    Returns the number of buildings omitted.
    """
    from openpyxl import load_workbook
    from openpyxl.styles import Font

    if not withheld:
        shutil.copyfile(src, dst)
        return 0
    wb = load_workbook(src)
    found: set[str] = set()
    for name in PER_BUILDING_SHEETS:
        if name in wb.sheetnames:
            found |= _drop_rows(wb[name], withheld)
    if found and SUMMARY_SHEET in wb.sheetnames:
        ws = wb[SUMMARY_SHEET]
        note_row = 4 if ws["A3"].value else 3
        if ws.cell(row=note_row, column=1).value:
            raise ValueError(f"{SUMMARY_SHEET}: row {note_row} is not free for the omission note")
        cell = ws.cell(row=note_row, column=1)
        cell.value = (
            f"{len(found):,} buildings are omitted from the per-building sheets and files at "
            f"the data publisher's request. They are included in the counts below."
        )
        cell.font = Font(italic=True)
    wb.save(dst)
    return len(found)


# ---- release directory ------------------------------------------------------ #
def _kind(path: Path) -> str:
    name = path.name
    if name.endswith((".csv", ".csv.gz")):
        return "csv"
    if name.endswith((".log", ".log.gz")):
        return "log"
    if name.endswith(".geojson"):
        return "geojson"
    if name.endswith(".xlsx"):
        return "workbook"
    return "copy"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _text_of(path: Path) -> Iterator[str]:
    if path.name.endswith(".xlsx"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True)
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                yield " ".join("" if v is None else str(v) for v in row)
        return
    with _open_text(path, "r") as fh:
        yield from fh


def leaks(path: Path, withheld: set[str]) -> int:
    """How many lines (or workbook rows) of ``path`` still name a withheld building."""
    if not withheld:
        return 0
    pattern = _id_pattern(withheld)
    return sum(1 for text in _text_of(path) if pattern.search(text))


def apply(assets: Path, out: Path, withheld: dict[str, str]) -> dict[str, Any]:
    """Write a filtered copy of every file in ``assets`` to ``out``, verify it, checksum it.

    Returns a report of counts only; the withheld ids themselves are never
    written to ``out``.
    """
    assets, out = Path(assets), Path(out)
    if out.resolve() == assets.resolve():
        raise ValueError("out must differ from assets")
    out.mkdir(parents=True, exist_ok=True)
    ids = set(withheld)
    report: dict[str, Any] = {"withheld_buildings": len(ids), "files": {}}
    filters = {
        "csv": filter_csv,
        "log": filter_lines,
        "geojson": filter_geojson,
        "workbook": filter_workbook,
    }
    for src in sorted(p for p in assets.iterdir() if p.is_file() and p.name != "SHA256SUMS"):
        dst = out / src.name
        kind = _kind(src)
        if kind == "copy":
            shutil.copyfile(src, dst)
            removed = 0
        else:
            removed = filters[kind](src, dst, ids)
        remaining = leaks(dst, ids)
        if remaining:
            raise RuntimeError(f"{dst.name}: {remaining} lines still name a withheld building")
        report["files"][src.name] = {"kind": kind, "removed": removed}
    sums = [
        f"{sha256(p)}  {p.name}\n"
        for p in sorted(out.iterdir())
        if p.is_file() and p.name != "SHA256SUMS"
    ]
    (out / "SHA256SUMS").write_text("".join(sums))
    return report
