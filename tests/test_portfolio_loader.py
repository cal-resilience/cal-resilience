"""Unit tests for ``cal_resilience.portfolio.loader``.

These tests synthesise small property-list-shaped Excel workbooks in
``tmp_path`` and exercise the loader's tolerant header-detection,
column mapping, ownership normalisation, and row-skipping behaviour
without touching the real workbook.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from cal_resilience.portfolio.loader import (
    _normalize_ownership,
    _row_to_facility,
    load_property_list,
)
from cal_resilience.portfolio.schema import Facility, Portfolio

# ---------------------------------------------------------------------------
# Test fixtures: synthetic property-list workbook builder
# ---------------------------------------------------------------------------


# A canonical row that maps cleanly to a Facility. The keys match the source
# workbook column labels in COLUMN_MAP.
_GOOD_ROW: dict[str, Any] = {
    "Line": 1,
    "County": "San Francisco",
    "Region": "Region 4",
    "Service Location": "SF Civic Center",
    "Bldg ID": "1-A1",
    "Bldg Name": "SF Civic Center",
    "Address": "100 Example St",
    "City": "San Francisco",
    "Zip Code": 94102.0,  # Excel typically stores as float
    "Org": "STATE",
    "Owned/ Leased": "Owned",
    "Title Holder": "STATE",
    "Managing Party": "STATE",
    "% Share": 100.0,
    "Building Gross SF (BGSF)": 100000.0,
    "Property Type": "Courthouse",
    "Orig Construction": 1985,
}


def _write_property_xlsx(
    path: Path,
    rows: list[dict[str, Any]],
    *,
    preamble_rows: int = 4,
    header_columns: list[str] | None = None,
    sheet_name: str = "Sheet1",
) -> Path:
    """Write a property-list-shaped workbook with a preamble + header + data rows.

    The preamble simulates the title / sort-order / generation-date /
    blank-row stack the real workbook ships with. Tests vary ``preamble_rows``
    to exercise the loader's tolerant header detection.
    """
    if header_columns is None:
        # Default to the columns present in the canonical good row.
        header_columns = list(_GOOD_ROW.keys())

    rendered_rows: list[list[Any]] = []
    rendered_rows.extend([[None] * len(header_columns)] * preamble_rows)
    rendered_rows.append(header_columns)
    for row in rows:
        rendered_rows.append([row.get(col) for col in header_columns])

    df = pd.DataFrame(rendered_rows)
    df.to_excel(path, index=False, header=False, sheet_name=sheet_name)
    return path


# ---------------------------------------------------------------------------
# load_property_list — happy path + header detection
# ---------------------------------------------------------------------------


def test_load_one_facility(tmp_path: Path) -> None:
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", [_GOOD_ROW])
    portfolio = load_property_list(xlsx)

    assert isinstance(portfolio, Portfolio)
    assert portfolio.source == "property_list.xlsx"
    assert len(portfolio) == 1

    f = portfolio[0]
    # Loader uses the raw Bldg ID verbatim (no prefix).
    assert f.bldg_id == "1-A1"
    assert f.bldg_name == "SF Civic Center"
    assert f.address == "100 Example St"
    assert f.city == "San Francisco"
    assert f.county == "San Francisco"
    assert f.region == "Region 4"
    assert f.zip_code == "94102"
    assert f.ownership == "Owned"
    assert f.property_type == "Courthouse"
    assert f.construction_year == 1985
    # Coordinates not populated by the loader.
    assert f.latitude is None and f.longitude is None


def test_load_multiple_facilities(tmp_path: Path) -> None:
    rows = [
        _GOOD_ROW,
        {**_GOOD_ROW, "Bldg ID": "2-B1", "City": "Oakland", "County": "Alameda"},
        {**_GOOD_ROW, "Bldg ID": "3-C1", "City": "Sacramento", "County": "Sacramento"},
    ]
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", rows)
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 3
    assert {f.bldg_id for f in portfolio} == {"1-A1", "2-B1", "3-C1"}


@pytest.mark.parametrize("preamble", [0, 1, 4, 7, 14])
def test_header_detection_at_various_offsets(tmp_path: Path, preamble: int) -> None:
    """Loader scans up to 15 rows for the sentinel ``County`` column."""
    xlsx = _write_property_xlsx(
        tmp_path / "property_list.xlsx", [_GOOD_ROW], preamble_rows=preamble
    )
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 1


def test_header_detection_beyond_scan_window_raises(tmp_path: Path) -> None:
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", [_GOOD_ROW], preamble_rows=20)
    with pytest.raises(ValueError, match="Could not find header row"):
        load_property_list(xlsx, max_header_scan=10)


def test_workbook_with_no_required_columns_raises(tmp_path: Path) -> None:
    xlsx = _write_property_xlsx(
        tmp_path / "property_list.xlsx",
        [{}],
        header_columns=["foo", "bar", "baz"],  # no County / Bldg ID etc.
    )
    with pytest.raises(ValueError, match="Could not find header row"):
        load_property_list(xlsx)


# ---------------------------------------------------------------------------
# Tolerant column handling
# ---------------------------------------------------------------------------


def test_owned_leased_spacing_variant(tmp_path: Path) -> None:
    # Same canonical row but with the no-space header variant.
    cols_no_space = [c if c != "Owned/ Leased" else "Owned/Leased" for c in _GOOD_ROW]
    row = {("Owned/Leased" if k == "Owned/ Leased" else k): v for k, v in _GOOD_ROW.items()}

    xlsx = _write_property_xlsx(
        tmp_path / "property_list.xlsx", [row], header_columns=cols_no_space
    )
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 1
    assert portfolio[0].ownership == "Owned"


def test_unknown_columns_are_silently_dropped(tmp_path: Path) -> None:
    row_with_extra = {
        **_GOOD_ROW,
        "Some Extra Column": "ignored",
        "Another Mystery": 42,
    }
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", [row_with_extra])
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 1
    # The Facility model should not have absorbed the extra columns.
    assert "Some Extra Column" not in portfolio[0].model_fields_set


# ---------------------------------------------------------------------------
# Row skipping
# ---------------------------------------------------------------------------


def test_blank_bldg_id_row_skipped(tmp_path: Path) -> None:
    rows = [
        _GOOD_ROW,
        {**_GOOD_ROW, "Bldg ID": None, "Address": "999 Nowhere"},  # skip
    ]
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", rows)
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 1


def test_blank_address_row_kept_for_manual_coordinates(tmp_path: Path) -> None:
    """A row with a Bldg ID and no Address is a facility, not a footer: it is
    kept with an empty address so --manual-coordinates can place it (#93)."""
    rows = [
        _GOOD_ROW,
        {**_GOOD_ROW, "Bldg ID": "X-Y", "Address": None},
    ]
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", rows)
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 2
    kept = {f.bldg_id: f for f in portfolio}["X-Y"]
    assert kept.address == ""
    assert kept.latitude is None


def test_totals_footer_row_skipped(tmp_path: Path) -> None:
    """A common workbook tail is a totals row with text in one cell only."""
    totals_row = {col: None for col in _GOOD_ROW}
    totals_row["Bldg Name"] = "TOTAL"
    totals_row["Building Gross SF (BGSF)"] = 1234567
    rows = [_GOOD_ROW, totals_row]

    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", rows)
    portfolio = load_property_list(xlsx)
    # The totals row has no Bldg ID and no Address — must be skipped.
    assert len(portfolio) == 1


def test_unknown_property_type_is_left_blank_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An unrecognised property type no longer drops the facility (#94): the
    field is left blank (scored as "Other") and the value is logged."""
    odd = {**_GOOD_ROW, "Bldg ID": "ODD-1", "Property Type": "Spaceship"}
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", [_GOOD_ROW, odd])

    with caplog.at_level("WARNING", logger="cal_resilience.portfolio.loader"):
        portfolio = load_property_list(xlsx)

    assert len(portfolio) == 2
    assert {f.bldg_id: f for f in portfolio}["ODD-1"].property_type is None
    assert any("ODD-1" in r.message and "Spaceship" in r.message for r in caplog.records)


def test_row_missing_a_required_field_is_skipped_and_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A row the model cannot build (here: no County) is still skipped, but
    the end-of-load summary names it."""
    bad = {**_GOOD_ROW, "Bldg ID": "BAD-1", "County": None}
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", [_GOOD_ROW, bad])

    with caplog.at_level("WARNING", logger="cal_resilience.portfolio.loader"):
        portfolio = load_property_list(xlsx)

    assert len(portfolio) == 1
    assert any(
        r.message.startswith("skipped 1 row(s)") and "BAD-1" in r.message for r in caplog.records
    )


@pytest.mark.parametrize(
    "column",
    [
        "Line",
        "Region",
        "Service Location",
        "Org",
        "Title Holder",
        "Managing Party",
        "Property Type",
    ],
)
def test_blank_descriptive_cell_keeps_the_facility(tmp_path: Path, column: str) -> None:
    """A blank descriptive cell must not cost a facility its assessment (#94)."""
    rows = [_GOOD_ROW, {**_GOOD_ROW, "Bldg ID": "BLANK-1", column: None}]
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", rows)
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 2


def test_unknown_ownership_is_left_blank_with_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    row = {**_GOOD_ROW, "Bldg ID": "TBD-1", "Owned/ Leased": "TBD"}
    with caplog.at_level("WARNING", logger="cal_resilience.portfolio.loader"):
        f = _row_to_facility(row)
    assert isinstance(f, Facility)
    assert f.ownership is None
    assert any("TBD-1" in r.message and "TBD" in r.message for r in caplog.records)


def test_property_type_matches_case_insensitively() -> None:
    f = _row_to_facility({**_GOOD_ROW, "Property Type": "  office "})
    assert isinstance(f, Facility)
    assert f.property_type == "Office"


def test_blank_bldg_name_falls_back_to_bldg_id() -> None:
    f = _row_to_facility({**_GOOD_ROW, "Bldg ID": "N-1", "Bldg Name": None})
    assert isinstance(f, Facility)
    assert f.bldg_name == "N-1"


# ---------------------------------------------------------------------------
# Ownership normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Owned", "Owned"),
        ("owned", "Owned"),
        (" OWNED ", "Owned"),
        ("Leased", "Leased"),
        ("leased", "Leased"),
        ("Owned/Leased", "Owned/Leased"),
        ("Owned / Leased", "Owned/Leased"),
        ("OWNED LEASED", "Owned/Leased"),  # normalised variant
        (None, None),
        (float("nan"), None),
        ("Mystery", "Mystery"),  # preserved as-is for the schema validator
    ],
)
def test_normalize_ownership(raw: object, expected: object) -> None:
    assert _normalize_ownership(raw) == expected


# ---------------------------------------------------------------------------
# Excel quirks: zip codes and construction years
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_zip", "expected_zip"),
    [
        (94102.0, "94102"),
        (94102, "94102"),
        ("94102", "94102"),
        ("94102-1234", "94102-1234"),  # hyphenated extension preserved
        (None, None),
        (float("nan"), None),
    ],
)
def test_zip_code_coercion_via_loader(
    tmp_path: Path, raw_zip: object, expected_zip: object
) -> None:
    row = {**_GOOD_ROW, "Zip Code": raw_zip}
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", [row])
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 1
    assert portfolio[0].zip_code == expected_zip


@pytest.mark.parametrize(
    ("raw_year", "expected_year"),
    [
        (1985, 1985),
        (1985.0, 1985),
        ("1985", 1985),
        ("UNK", None),
        ("UNKNOWN", None),
        ("", None),
        (None, None),
        ("not-a-year", None),
    ],
)
def test_construction_year_coercion_via_loader(
    tmp_path: Path, raw_year: object, expected_year: object
) -> None:
    row = {**_GOOD_ROW, "Orig Construction": raw_year}
    xlsx = _write_property_xlsx(tmp_path / "property_list.xlsx", [row])
    portfolio = load_property_list(xlsx)
    assert len(portfolio) == 1
    assert portfolio[0].construction_year == expected_year


# ---------------------------------------------------------------------------
# _row_to_facility — direct unit tests
# ---------------------------------------------------------------------------


def test_row_to_facility_returns_none_on_blank_bldg_id() -> None:
    assert _row_to_facility({"Address": "1 Main"}) is None


def test_row_to_facility_keeps_a_blank_address_as_empty() -> None:
    f = _row_to_facility({"Bldg ID": "X-1", "City": "Fresno", "County": "Fresno"})
    assert isinstance(f, Facility)
    assert f.address == ""


def test_row_to_facility_returns_facility_on_minimal_row() -> None:
    row = {
        "Bldg ID": "1-A1",
        "Bldg Name": "Foo",
        "Address": "1 Main St",
        "City": "Sacramento",
        "County": "Sacramento",
    }
    f = _row_to_facility(row)
    assert isinstance(f, Facility)
    assert f.bldg_id == "1-A1"


def test_row_to_facility_preserves_raw_bldg_id() -> None:
    """The loader uses the raw Bldg ID verbatim — no prefix is added, and
    an already-prefixed ID is carried through unchanged."""
    row = {
        "Bldg ID": "PREFIX-1-A1",
        "Bldg Name": "Foo",
        "Address": "1 Main St",
        "City": "Sacramento",
        "County": "Sacramento",
    }
    f = _row_to_facility(row)
    assert isinstance(f, Facility)
    assert f.bldg_id == "PREFIX-1-A1"
