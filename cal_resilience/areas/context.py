"""Vulnerability context per tract (``tract_surface.md`` §9; proposal 0012 PR 9).

Each lens in ``config/area_context.yaml`` is read from its publisher's file
(``config/sources.yaml``) and joined on the 2020 tract GEOID **unchanged**: the
columns are renamed with the lens prefix and nothing is recomputed. A tract the
publisher does not list has blanks, never a value; ``<lens>_listed`` says which.

A lens's IDs must all be 2020 tracts (:func:`check_ids`): a lens on another
vintage needs a crosswalk, which this module does not do. No lens is preferred,
combined with a hazard, used as a weight or used to rank.

A lens under its publisher's own terms (HPI 3.0) names an ``output_file`` and a
``notice``: its columns are written to that file, with the notice beside it, and
left out of ``tract_context.csv`` (``writers.write_context``).

The one derived step is for survey estimates (ACS, :func:`add_estimate_columns`):
each group's share of the total with its margin of error, and each estimate's
coefficient of variation with a reliability class. The counts themselves are unchanged.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

CONFIG_PATH = Path("config/area_context.yaml")
#: where a lens's columns go unless it names its own ``output_file``
DEFAULT_FILE = "tract_context.csv"
SOURCES_YAML = Path("config/sources.yaml")
ID_FORMS = ("integer", "float", "geoid", "ucgid")
# z for the 90% margins of error the ACS publishes
ACS_Z90 = 1.645


@dataclass(frozen=True)
class Lens:
    lens_id: str
    title: str
    publisher: str
    release: str
    tract_vintage: int
    source: str
    id: str
    id_form: str
    licence: str
    columns: Mapping[str, str]
    missing: tuple[str, ...] = ()
    flag: str | None = None
    sep: str = ","
    keep_prefix: str | None = None
    sheet: str | None = None
    output_file: str | None = None
    notice: str | None = None
    extra: Mapping[str, object] = field(default_factory=dict)

    @property
    def file(self) -> str:
        """The output file that carries this lens's columns."""
        return self.output_file or DEFAULT_FILE

    @property
    def listed_column(self) -> str:
        return f"{self.lens_id}_listed"

    @property
    def estimates(self) -> Mapping | None:
        """``{denominator, reliability, moe: {estimate column: its MOE column}}``."""
        return self.extra.get("estimates")

    @property
    def derived_columns(self) -> list[str]:
        e = self.estimates
        if not e:
            return []
        groups = [c for c in e["moe"] if c != e["denominator"]]
        return [
            *(c for g in groups for c in (f"{g}_share", f"{g}_share_moe")),
            *(c for est in e["moe"] for c in (f"{est}_cv", f"{est}_reliability")),
        ]

    @property
    def output_columns(self) -> list[str]:
        return [
            self.listed_column,
            *([self.flag] if self.flag else []),
            *self.columns.values(),
            *self.derived_columns,
        ]


def load_lenses(path: Path = CONFIG_PATH) -> list[Lens]:
    raw = yaml.safe_load(Path(path).read_text())["lenses"]
    lenses = []
    for lens_id, spec in raw.items():
        spec = dict(spec)
        if spec["id_form"] not in ID_FORMS:
            raise ValueError(f"{lens_id}: id_form {spec['id_form']!r} not in {ID_FORMS}")
        if spec["tract_vintage"] != 2020:
            raise ValueError(f"{lens_id}: tract vintage {spec['tract_vintage']} needs a crosswalk")
        if spec.get("output_file") and not spec.get("notice"):
            raise ValueError(f"{lens_id}: a lens in its own file carries its publisher's notice")
        known = {f for f in Lens.__dataclass_fields__ if f not in ("lens_id", "extra")}
        lenses.append(
            Lens(
                lens_id=lens_id,
                **{k: spec[k] for k in known if k in spec and k not in ("missing",)},
                missing=tuple(str(m) for m in spec.get("missing", ())),
                extra={k: v for k, v in spec.items() if k not in known},
            )
        )
    return lenses


def source_path(lens: Lens, sources_yaml: Path = SOURCES_YAML) -> Path:
    """The lens's file: the one ``target`` of its ``config/sources.yaml`` entry."""
    reg = yaml.safe_load(Path(sources_yaml).read_text())["sources"]
    (f,) = reg[lens.source]["download"]["files"]
    return Path(f["target"])


def tract_ids(raw: pd.Series, form: str) -> pd.Series:
    """Publisher tract IDs as 11-character 2020 GEOIDs."""
    s = raw.astype(str).str.strip()
    if form == "ucgid":  # Census GEO_ID, e.g. 1400000US06001400100
        s = s.str.split("US").str[-1]
    if form == "float":
        s = s.str.split(".").str[0]
    if form in ("integer", "float"):
        s = s.str.zfill(11)
    return s


def read_lens(lens: Lens, path: Path | None = None) -> pd.DataFrame:
    """The lens's columns, renamed, indexed by ``tract_geoid``.

    A spreadsheet (``.xlsx``) is read from the lens's ``sheet``. Every cell is
    read as text, and numbers are parsed from it exactly.
    """
    path = source_path(lens) if path is None else Path(path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        if not lens.sheet:
            raise ValueError(f"{lens.lens_id}: a spreadsheet lens names its sheet")
        df = pd.read_excel(path, sheet_name=lens.sheet, dtype=str, keep_default_na=False).fillna("")
    else:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, sep=lens.sep)
    if lens.keep_prefix:  # a national file: keep California's tract rows
        df = df[df[lens.id].str.startswith(lens.keep_prefix)]
    missing = {"", *lens.missing}
    ids = tract_ids(df[lens.id], lens.id_form)
    if ids.duplicated().any():
        raise ValueError(f"{lens.lens_id}: duplicate tract IDs {sorted(ids[ids.duplicated()])[:5]}")
    out = pd.DataFrame(index=pd.Index(ids.to_numpy(), name="tract_geoid"))
    for src, dst in lens.columns.items():
        col = df[src].where(~df[src].isin(missing)).to_numpy()
        # numbers stay numbers; text (e.g. a designation type) stays text.
        # to_numeric only decides which: it can misread the last digit of a
        # 15-17 digit number, so the values themselves are parsed by astype.
        is_text = pd.to_numeric(pd.Series(col), errors="coerce").isna().to_numpy() & pd.notna(col)
        out[dst] = col if is_text.any() else pd.Series(col, dtype=object).astype(float).to_numpy()
    if lens.estimates:
        out = add_estimate_columns(out, **lens.estimates)
    out.insert(0, lens.listed_column, True)
    if lens.flag:
        out.insert(1, lens.flag, True)
    return out


def add_estimate_columns(
    frame: pd.DataFrame,
    denominator: str,
    moe: Mapping[str, str],
    reliability: Mapping[str, float],
) -> pd.DataFrame:
    """Shares of ``denominator`` with their MOEs, and each estimate's CV and reliability.

    The share MOE is the Census Bureau's formula for a proportion (ACS General
    Handbook, ch. 8): ``sqrt(MOE_x**2 - p**2 * MOE_y**2) / y``, with ``+`` in place
    of ``-`` where the term under the root is negative. A share is blank where
    the total is zero.

    ``<estimate>_cv`` is ``(MOE / 1.645) / estimate``. ``<estimate>_reliability``
    is ``high`` up to ``reliability["high_max"]``, ``medium`` up to
    ``reliability["medium_max"]`` and ``low`` above it. A zero estimate has no
    CV and is ``zero_estimate``: its MOE is still wide, so it is not a reliable
    zero. Both are blank where the estimate itself is blank.
    """
    out = frame.copy()
    y, my = out[denominator].astype(float), out[moe[denominator]].astype(float)
    for est, m in moe.items():
        if est == denominator:
            continue
        x, mx = out[est].astype(float), out[m].astype(float)
        p = (x / y).where(y > 0)
        under = mx**2 - p**2 * my**2
        under = under.where(under >= 0, mx**2 + p**2 * my**2)
        out[f"{est}_share"] = p
        out[f"{est}_share_moe"] = np.sqrt(under) / y.where(y > 0)
    for est, m in moe.items():
        x, mx = out[est].astype(float), out[m].astype(float)
        cv = (mx / ACS_Z90) / x.where(x > 0)
        cls = pd.Series(
            np.select(
                [x.isna(), x == 0, cv <= reliability["high_max"], cv <= reliability["medium_max"]],
                [None, "zero_estimate", "high", "medium"],
                default="low",
            ),
            index=out.index,
            dtype="string",
        )
        out[f"{est}_cv"] = cv
        out[f"{est}_reliability"] = cls
    return out


def check_ids(lens: Lens, ids: Iterable[str], tracts: Iterable[str]) -> list[str]:
    """IDs the lens lists that are not 2020 tracts (empty when all match)."""
    return sorted(set(ids) - set(tracts))


def context_table(tracts: Iterable[str], lenses: list[Lens], frames: Mapping) -> pd.DataFrame:
    """One row per tract: every lens's columns, blank where it lists no value.

    ``frames`` maps a lens id to :func:`read_lens` output. Raises when a lens
    lists an ID that is not one of ``tracts``.
    """
    tracts = sorted(set(tracts))
    out = pd.DataFrame(index=pd.Index(tracts, name="tract_geoid"))
    for lens in lenses:
        f = frames[lens.lens_id]
        bad = check_ids(lens, f.index, tracts)
        if bad:
            raise ValueError(f"{lens.lens_id}: {len(bad)} IDs are not 2020 tracts, e.g. {bad[:5]}")
        j = f.reindex(out.index)
        j[lens.listed_column] = j[lens.listed_column].eq(True)
        if lens.flag:
            j[lens.flag] = j[lens.flag].eq(True)
        out = out.join(j)
    return out.reset_index()


def provenance(lenses: list[Lens], sha256: Mapping[str, str]) -> pd.DataFrame:
    """One row per lens: what it is, who publishes it, and the file's sha256."""
    return pd.DataFrame(
        [
            {
                "lens": lens.lens_id,
                "title": lens.title,
                "publisher": lens.publisher,
                "release": str(lens.release),
                "tract_vintage": lens.tract_vintage,
                "source_id": lens.source,
                "licence": lens.licence,
                "file": lens.file,
                "sha256": sha256[lens.lens_id],
                "columns": ";".join(lens.output_columns),
            }
            for lens in lenses
        ]
    )
