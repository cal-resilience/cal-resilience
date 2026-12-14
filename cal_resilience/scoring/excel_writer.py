"""LEED v5 workbook writer.

Given a portfolio of ``(Facility, hazard_results)`` tuples, produces an
Excel workbook modeled on the official LEED v5 BD+C Climate Resilience
Assessment template. When a path to the real template workbook is
provided, the writer copies its "Climate Resilience Assessment" sheet
verbatim (preserving formatting, merged cells, and drop-down validation)
and fills the appropriate cells per facility. When no template is
provided, it emits a minimal functional equivalent so the pipeline runs
in CI / offline environments.

A ``Portfolio Summary`` sheet totals the high/medium/low counts across
the portfolio.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from pathlib import Path

import openpyxl
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from cal_resilience.config import HazardsConfig, ThresholdsConfig
from cal_resilience.hazards.base import HazardResult
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.leed_v5 import (
    ENSEMBLE_COLUMN_KEYS,
    LEED_COLUMN_KEYS,
    METRIC_COLUMN_KEYS,
    PLACEHOLDER_COLUMN_KEYS,
    PLACEHOLDER_VALUE,
    extract_water_supply,
)
from cal_resilience.scoring.metric import (
    INDICATOR_METRIC_KEYS,
    ROLE_CO_GOVERNING,
    ROLE_GOVERNING,
    describe_bands,
    indicator_metrics,
)

log = logging.getLogger(__name__)

# Cell layout within the LEED template's "Climate Resilience Assessment"
# sheet. Row numbers match the published April 2026 template; column
# letters correspond to the seven LEED scoring columns (Current, Service
# Life, Risk Rating, Exposure, Sensitivity, Adaptive Capacity, Potential
# Impact) contiguously in spreadsheet columns C-I (see docs/scope.md, "the
# seven-column scoring grid this framework populates").
TEMPLATE_HAZARD_ROWS: dict[str, int] = {
    "drought": 19,
    "earthquake": 20,
    "extreme_cold": 21,
    "extreme_heat": 22,
    "flooding": 23,
    "hail": 24,
    "hurricanes": 25,
    "high_wind": 26,
    "landslides": 27,
    "sea_level_rise": 28,
    "tornadoes": 29,
    "tsunami": 30,
    "wildfire": 31,
    "wildfire_smoke": 32,
    "winter_storms": 33,
}
TEMPLATE_COLS = {
    "current": "C",
    "service_life": "D",
    "risk": "E",
    "exposure": "F",
    "sensitivity": "G",
    "adaptive_capacity": "H",
    "potential_impact": "I",
}

SCORE_FILLS = {
    "NA": PatternFill(start_color="FFD9D9D9", end_color="FFD9D9D9", fill_type="solid"),
    "low": PatternFill(start_color="FFC6EFCE", end_color="FFC6EFCE", fill_type="solid"),
    "medium": PatternFill(start_color="FFFFEB9C", end_color="FFFFEB9C", fill_type="solid"),
    "high": PatternFill(start_color="FFFFC7CE", end_color="FFFFC7CE", fill_type="solid"),
}

# Placeholder cells (Sensitivity / Adaptive Capacity / Potential Impact
# pending Tier 2 data) get a distinctive light-grey fill plus italic font
# so a reader visually distinguishes them from low/medium/high scores
# derived from Class 1 evidence. See PLACEHOLDER_VALUE / docs/scope.md.
PLACEHOLDER_FILL = PatternFill(start_color="FFF2F2F2", end_color="FFF2F2F2", fill_type="solid")
PLACEHOLDER_FONT = Font(italic=True, color="FF7F7F7F")

# Detail-derived columns (5-7) map to the provenance sidecar on HazardResult.
PROVENANCE_ATTR = {
    "sensitivity": "sensitivity_provenance",
    "adaptive_capacity": "adaptive_capacity_provenance",
    "potential_impact": "potential_impact_provenance",
}
# A derived value whose contributors are only low/unknown confidence is
# italicised (a "confidence tint") on top of its level fill, so a reader sees
# at a glance that the evidence behind it is soft. The full source + per-field
# confidence lives in the cell comment.
LOW_CONFIDENCE_FONT = Font(italic=True)


def _apply_provenance(cell, provenance) -> None:
    """Attach a source comment + confidence tint to a detail-derived cell."""
    if provenance is None:
        return
    lines = [f"Confidence: {provenance.confidence} (min across contributors)", "Derived from:"]
    for c in provenance.contributors:
        lines.append(f"  - {c.field}: {c.source} [{c.confidence}]")
    cell.comment = Comment("\n".join(lines), "Cal Resilience")
    if provenance.confidence in {"low", "unknown"}:
        cell.font = LOW_CONFIDENCE_FONT


#: Above this many facilities, per-facility sheets are omitted and only the
#: summary sheets are written. The statewide run produced 26,209 sheets in a
#: 72 MB file that takes 39 s to open read-only and is impractical in Excel;
#: nobody pages through 26,206 tabs to find a building. The per-facility sheet
#: is the right shape for the LEED deliverable at the scale it was designed
#: for, so this bounds it rather than removing it.
DEFAULT_MAX_FACILITY_SHEETS = 500


# --------------------------------------------------------------------------- #
# Workbook construction
# --------------------------------------------------------------------------- #
def build_leed_workbook(
    portfolio_results: Iterable[tuple[Facility, list[HazardResult], dict[str, dict[str, str]]]],
    hazards_config: HazardsConfig,
    *,
    template_path: str | Path | None = None,
    max_facility_sheets: int | None = DEFAULT_MAX_FACILITY_SHEETS,
    thresholds: ThresholdsConfig | None = None,
) -> Workbook:
    """Assemble the full LEED v5 workbook.

    Parameters
    ----------
    portfolio_results
        Iterable of ``(facility, [HazardResult], leed_row_dict)`` tuples.
        ``leed_row_dict`` is the output of
        :func:`cal_resilience.scoring.leed_v5.assess_to_leed_row`.
    hazards_config
        ``config.hazards`` — used to pick the LEED display name for each
        hazard id.
    template_path
        Path to the official LEED template workbook. If provided, its
        "Climate Resilience Assessment" sheet is copied once per facility
        and cells are filled in place. If None, a minimal per-facility
        sheet is written from scratch.
    max_facility_sheets
        Omit per-facility sheets when the portfolio exceeds this many
        facilities, writing only the summary sheets. ``None`` writes a sheet
        per facility however large the portfolio. The omission is always
        stated in Portfolio Summary -- a workbook silently containing 500 of
        26,206 buildings would be worse than the 72 MB version, because it
        looks complete.

    Returns
    -------
    openpyxl.Workbook
        Ready to be saved with ``.save(path)``.
    """
    results_list = list(portfolio_results)

    if template_path is not None and Path(template_path).exists():
        wb = _load_template(Path(template_path))
    else:
        wb = Workbook()
        # Remove the default empty sheet; we'll add per-facility sheets next.
        if "Sheet" in wb.sheetnames:
            del wb["Sheet"]

    omitted = 0
    if max_facility_sheets is not None and len(results_list) > max_facility_sheets:
        omitted = len(results_list)
        log.info(
            "portfolio has %d facilities (> max_facility_sheets=%d); writing summary "
            "sheets only. Per-facility detail is in the summary CSV.",
            len(results_list),
            max_facility_sheets,
        )
    else:
        for facility, hazard_results, leed_row in results_list:
            _write_facility_sheet(
                wb,
                facility,
                hazard_results,
                leed_row,
                hazards_config,
                using_template=template_path is not None,
                thresholds=thresholds,
            )

    _write_portfolio_summary(wb, results_list, hazards_config, omitted_facility_sheets=omitted)
    _write_ensemble_brackets_sheet(wb, results_list, hazards_config)
    _write_water_supply_sheet(wb, results_list)
    if thresholds is not None:
        _write_indicator_bands_sheet(wb, thresholds, hazards_config)
    return wb


#: Threshold blocks that no assessor classifies against, so the Indicator
#: Bands sheet leaves them out: a legend row would read as a band that sets a
#: category. Each is kept in config/thresholds.yaml as a planned or reported
#: indicator; whether to keep those bands is a methods decision, not this one.
NOT_SCORED_THRESHOLD_BLOCKS: frozenset[tuple[str, str]] = frozenset(
    {
        # Superseded by spei_drought_fraction_12mo; nothing computes either.
        ("drought", "spei_12mo"),
        ("drought", "consecutive_dry_days"),
        # Snowpack companion: reported beside the runoff deficit, "scored": False.
        ("water_supply_drought", "april1_swe_percentile"),
        # Continuous precipitation indicator deferred to v0.2.
        ("flooding", "extreme_precip_1day"),
        # Zone-code map; the assessor classifies the two booleans instead.
        ("flooding", "fema_sfha"),
        # Planned (wildfire.NOT_YET_IMPLEMENTED_INDICATORS).
        ("wildfire", "hectares_burned"),
        # Not assessed: no Cal-Adapt PM2.5 product.
        ("wildfire_smoke", "smoke_days"),
    }
)


def _write_indicator_bands_sheet(
    wb: Workbook, thresholds: ThresholdsConfig, hazards_config: HazardsConfig
) -> None:
    """Every indicator's bands: the rule behind each low / medium / high.

    Static -- the same for every facility -- so it is stated once here rather
    than repeated per row. The per-facility values are in the hazard-metrics
    CSV and, for small portfolios, each facility sheet. Only indicators that
    can set a category are listed (see NOT_SCORED_THRESHOLD_BLOCKS).
    """
    ws = wb.create_sheet(title="Indicator Bands")
    ws["A1"] = "Indicator Bands"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (
        "The bands each indicator is classified against. A hazard with several "
        "indicators takes the worst of them. Categories are not comparable across "
        "hazards: there is no combined score. Values per facility: the "
        "hazard-metrics CSV (one row per facility, hazard and indicator). Only "
        "indicators that set a category are listed."
    )
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[2].height = 45
    ws.merge_cells("A2:E2")
    headers = ["hazard", "indicator", "units", "direction", "bands"]
    for j, h in enumerate(headers, start=1):
        ws.cell(row=4, column=j, value=h).font = Font(bold=True)
    r = 5
    raw = thresholds.thresholds
    for hazard_id in [h for h in hazards_config.hazards if h in raw] + [
        h for h in raw if h not in hazards_config.hazards
    ]:
        block = raw.get(hazard_id) or {}
        if not isinstance(block, dict):
            continue
        name = (
            hazards_config.hazards[hazard_id].leed_name
            if hazard_id in hazards_config.hazards
            else hazard_id
        )
        for indicator, spec in block.items():
            if not isinstance(spec, dict) or (hazard_id, indicator) in NOT_SCORED_THRESHOLD_BLOCKS:
                continue
            bands = describe_bands(hazard_id, indicator, thresholds)
            if bands == "—":
                continue
            ws.cell(row=r, column=1, value=name)
            ws.cell(row=r, column=2, value=indicator)
            ws.cell(
                row=r, column=3, value=spec.get("units", "class" if "categorical" in spec else "")
            )
            ws.cell(
                row=r,
                column=4,
                value=spec.get("direction", "categorical" if "categorical" in spec else ""),
            )
            ws.cell(row=r, column=5, value=bands)
            r += 1
        if hazard_id == "water_supply_drought":
            ws.cell(row=r, column=1, value=name)
            ws.cell(row=r, column=2, value="groundwater_sustainability")
            ws.cell(row=r, column=3, value="sgma_priority_band")
            ws.cell(row=r, column=4, value="categorical")
            ws.cell(
                row=r,
                column=5,
                value=describe_bands(hazard_id, "groundwater_sustainability", thresholds),
            )
            r += 1
    ws.freeze_panes = "A5"
    for j, w in {1: 26, 2: 32, 3: 22, 4: 14, 5: 90}.items():
        ws.column_dimensions[get_column_letter(j)].width = w


def _load_template(template_path: Path) -> Workbook:
    log.info("loading LEED template from %s", template_path)
    wb = openpyxl.load_workbook(template_path)
    # Hide the instruction-only sheets for cleanliness; keep them present.
    for name in ("Instructions", "Example", "Resources", "Summary-BD+C EXAMPLE"):
        if name in wb.sheetnames:
            wb[name].sheet_state = "hidden"
    return wb


def _safe_sheet_title(text: str, used: set[str]) -> str:
    """Return an Excel-legal sheet title that isn't already in ``used``."""
    invalid = set(r"[]:*?/\ ")
    cleaned = "".join(c for c in text if c not in invalid)[:28]
    if not cleaned:
        cleaned = "Sheet"
    title = cleaned
    n = 2
    while title in used:
        title = f"{cleaned}_{n}"[:31]
        n += 1
    used.add(title)
    return title


def _write_facility_sheet(
    wb: Workbook,
    facility: Facility,
    hazard_results: list[HazardResult],
    leed_row: dict[str, dict[str, str]],
    hazards_config: HazardsConfig,
    *,
    using_template: bool,
    thresholds: ThresholdsConfig | None = None,
) -> None:
    sheet_title = _safe_sheet_title(f"{facility.bldg_id}", set(wb.sheetnames))

    if using_template and "Climate Resilience Assessment" in wb.sheetnames:
        ws = wb.copy_worksheet(wb["Climate Resilience Assessment"])
        ws.title = sheet_title
        # Fill identifying header cells (these differ by LEED version; the
        # Climate Resilience Assessment sheet has "Project name" in row 6 B.
        _set_if_none(ws, "E6", facility.bldg_name)
        _set_if_none(ws, "E7", "Cal Resilience Framework")

        # Fill per-hazard scores. TEMPLATE_COLS is the six native LEED
        # columns only; the Arup-extended ensemble columns
        # (ensemble_range, overlay_range, ensemble_agreement) are
        # deliberately NOT written in template mode because the LEED v5
        # workbook has no native column for them. Reviewers needing the
        # full ensemble + 5/95 overlay bracket must use the minimal
        # sheet (template_path=None) or the summary CSV.
        hr_by_id = {hr.hazard_id: hr for hr in hazard_results}
        for hazard_id, row in leed_row.items():
            xl_row = TEMPLATE_HAZARD_ROWS.get(hazard_id)
            if xl_row is None:
                continue
            for key, col in TEMPLATE_COLS.items():
                value = row.get(key, "NA")
                cell = ws[f"{col}{xl_row}"]
                cell.value = value
                if value == PLACEHOLDER_VALUE:
                    cell.fill = PLACEHOLDER_FILL
                    cell.font = PLACEHOLDER_FONT
                else:
                    cell.fill = SCORE_FILLS.get(value, SCORE_FILLS["NA"])
                    if key in PROVENANCE_ATTR and (hr := hr_by_id.get(hazard_id)) is not None:
                        _apply_provenance(cell, getattr(hr, PROVENANCE_ATTR[key]))
    else:
        ws = wb.create_sheet(title=sheet_title)
        _write_minimal_facility_sheet(
            ws, facility, hazard_results, leed_row, hazards_config, thresholds=thresholds
        )


def _collect_location_thresholds(hazard_results: list[HazardResult]) -> list[tuple[str, str]]:
    """Pull per-facility hazard thresholds out of HazardResult provenance.

    Returns a list of ``(label, value_str)`` pairs ready to be rendered as
    key-value rows in the facility header. Currently covers:

    * Extreme Heat — the EHT (``eht_f`` key on the extreme_heat
      ``source_metadata`` dict).

    As other hazards grow location-specific thresholds (e.g. site-specific
    FHSZ class, DEM elevation for SLR), append their extraction here so the
    facility header stays the single place a reader looks.
    """
    out: list[tuple[str, str]] = []
    for hr in hazard_results:
        if hr.hazard_id == "extreme_heat":
            eht_f: float | None = None
            for ir in hr.indicator_results:
                candidate = ir.source_metadata.get("eht_f")
                if candidate is not None:
                    eht_f = float(candidate)
                    break
            if eht_f is not None:
                out.append(
                    ("Extreme Heat Threshold (98th pct of 1961-1990 tasmax)", f"{eht_f:.1f} °F")
                )
    return out


def _write_facility_header(
    ws,
    facility: Facility,
    hazard_results: list[HazardResult],
) -> int:
    """Write the 'About this facility' block. Returns the first free row after it."""
    ws["A1"] = "LEED v5 Climate Resilience Assessment"
    ws["A1"].font = Font(bold=True, size=14)

    heading_row = 3
    ws.cell(row=heading_row, column=1, value="About this facility").font = Font(bold=True, size=12)

    rows: list[tuple[str, str]] = [
        ("Building name", facility.bldg_name),
        ("Building ID", facility.bldg_id),
        ("Address", facility.address),
        ("City", facility.city),
        ("County", facility.county),
    ]
    if facility.property_type:
        rows.append(("Property type", facility.property_type))
    if facility.construction_year is not None:
        rows.append(("Construction year", str(facility.construction_year)))
    if facility.latitude is not None and facility.longitude is not None:
        rows.append(("Geocoded latitude", f"{facility.latitude:.5f}"))
        rows.append(("Geocoded longitude", f"{facility.longitude:.5f}"))
    if facility.geocoding_source:
        rows.append(("Geocoding source", facility.geocoding_source))
    rows.extend(_collect_location_thresholds(hazard_results))

    start = heading_row + 1
    for i, (label, value) in enumerate(rows, start=start):
        key_cell = ws.cell(row=i, column=1, value=label)
        key_cell.font = Font(bold=True)
        ws.cell(row=i, column=2, value=value)
    next_free_row = start + len(rows) + 1  # blank line before the hazard table
    return next_free_row


def _write_minimal_facility_sheet(
    ws,
    facility: Facility,
    hazard_results: list[HazardResult],
    leed_row: dict[str, dict[str, str]],
    hazards_config: HazardsConfig,
    *,
    thresholds: ThresholdsConfig | None = None,
) -> None:
    """Write a stand-alone per-facility sheet when no template is supplied."""
    header_row = _write_facility_header(ws, facility, hazard_results)
    headers = ["Hazard", *LEED_COLUMN_KEYS, *ENSEMBLE_COLUMN_KEYS, *METRIC_COLUMN_KEYS]
    for j, h in enumerate(headers, start=1):
        c = ws.cell(row=header_row, column=j, value=h)
        c.font = Font(bold=True)

    category_keys = set(LEED_COLUMN_KEYS)
    placeholder_keys = set(PLACEHOLDER_COLUMN_KEYS)
    hr_by_id = {hr.hazard_id: hr for hr in hazard_results}
    # Order hazards by the config's hazard listing for stability.
    last_table_row = header_row
    for i, hazard_id in enumerate(hazards_config.hazards, start=header_row + 1):
        row = leed_row.get(hazard_id)
        ws.cell(row=i, column=1, value=hazards_config.hazards[hazard_id].leed_name)
        for j, key in enumerate(
            [*LEED_COLUMN_KEYS, *ENSEMBLE_COLUMN_KEYS, *METRIC_COLUMN_KEYS], start=2
        ):
            value = (row or {}).get(key, "NA")
            c = ws.cell(row=i, column=j, value=value)
            # Placeholder columns get italic-grey styling so the reader
            # can visually distinguish Class 1 evidence from Class 2
            # placeholders pending Tier 2 data.
            if key in placeholder_keys and value == PLACEHOLDER_VALUE:
                c.fill = PLACEHOLDER_FILL
                c.font = PLACEHOLDER_FONT
            elif key in category_keys:
                c.fill = SCORE_FILLS.get(value, SCORE_FILLS["NA"])
                if key in PROVENANCE_ATTR and (hr := hr_by_id.get(hazard_id)) is not None:
                    _apply_provenance(c, getattr(hr, PROVENANCE_ATTR[key]))
        last_table_row = i
    for j in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(j)].width = 28

    # Every indicator behind every hazard: value, likely range, bands and the
    # category each gives on its own (scoring/metric.py).
    if thresholds is not None:
        last_table_row = _write_indicator_table(ws, hazard_results, thresholds, last_table_row + 2)

    # Wildfire near-field (0-500 m) diagnostic table (when computed).
    _write_wildfire_near_field_diagnostic(ws, hazard_results, last_table_row + 2)


def _write_indicator_table(
    ws, hazard_results: list[HazardResult], thresholds: ThresholdsConfig, start_row: int
) -> int:
    """The per-indicator breakdown on a facility sheet; returns the last row."""
    ws.cell(row=start_row, column=1, value="Indicators behind each hazard (service life)").font = (
        Font(bold=True)
    )
    head = start_row + 1
    for j, h in enumerate(INDICATOR_METRIC_KEYS, start=1):
        ws.cell(row=head, column=j, value=h).font = Font(bold=True)
    r = head
    for hr in hazard_results:
        for m in indicator_metrics(hr, thresholds):
            r += 1
            for j, k in enumerate(INDICATOR_METRIC_KEYS, start=1):
                c = ws.cell(row=r, column=j, value=m.get(k, "—"))
                if k == "category":
                    c.fill = SCORE_FILLS.get(m.get(k), SCORE_FILLS["NA"])
                if m.get("role") == ROLE_GOVERNING:
                    c.font = Font(bold=True)
                elif m.get("role") == ROLE_CO_GOVERNING:
                    c.font = Font(italic=True)
    return r


def _write_wildfire_near_field_diagnostic(
    ws, hazard_results: list[HazardResult], start_row: int
) -> None:
    """Write the near-field (0-500 m) exposure breakdown for the wildfire hazard.

    Surfaces the per-tier area fractions and tier contributions that
    drove the near-field score, so a reviewer can see *why* a facility
    landed in its wildfire category -- particularly at a zone edge, where
    at-point=non_classified but the land within 500 m is fire-prone.

    Skipped silently if no wildfire result with a near-field indicator
    is present (extreme-heat-only runs, hazards without the indicator).
    """
    wf = next((r for r in hazard_results if r.hazard_id == "wildfire"), None)
    if wf is None:
        return
    mr_ir = next(
        (
            ir
            for ir in wf.indicator_results
            if ir.indicator_name == "near_field_exposure_500m"
            and ir.source_metadata.get("near_field_per_tier") is not None
        ),
        None,
    )
    if mr_ir is None:
        return

    per_tier = mr_ir.source_metadata["near_field_per_tier"]

    ws.cell(
        row=start_row, column=1, value="Wildfire exposure detail (near field, 0-500 m)"
    ).font = Font(bold=True, size=12)
    note_row = start_row + 1
    ws.cell(
        row=note_row,
        column=1,
        value=(
            f"Score: {mr_ir.value:.3f}. Per-tier area fractions of land in each "
            f"FHSZ class; tier_contribution = tier_weight * sum(class_weight * fraction)."
        ),
    )

    headers = [
        "tier",
        "inner_m",
        "outer_m",
        "weight",
        "very_high",
        "high",
        "moderate",
        "non_classified",
        "tier_contribution",
    ]
    table_header_row = note_row + 2
    for j, h in enumerate(headers, start=1):
        c = ws.cell(row=table_header_row, column=j, value=h)
        c.font = Font(bold=True)
    for offset, ring in enumerate(per_tier, start=1):
        r = table_header_row + offset
        fractions = ring.get("area_fractions") or {}
        ws.cell(row=r, column=1, value=ring["id"])
        ws.cell(row=r, column=2, value=round(ring["inner_km"] * 1000.0, 1))
        ws.cell(row=r, column=3, value=round(ring["outer_km"] * 1000.0, 1))
        ws.cell(row=r, column=4, value=ring["weight"])
        ws.cell(row=r, column=5, value=round(fractions.get("very_high", 0.0), 4))
        ws.cell(row=r, column=6, value=round(fractions.get("high", 0.0), 4))
        ws.cell(row=r, column=7, value=round(fractions.get("moderate", 0.0), 4))
        ws.cell(row=r, column=8, value=round(fractions.get("non_classified", 0.0), 4))
        ws.cell(row=r, column=9, value=round(ring["ring_contribution"], 4))


#: Portfolio Summary status values. An all-NA row is not self-explaining: the
#: statewide run produced five of them, four deliberate and one a gap.
STATUS_ASSESSED = "assessed"
STATUS_EXCLUDED = "excluded — not material in California"
#: Deliberately says "not scored in this run", not "not implemented". A hazard
#: can have no results because it has no assessor (wildfire_smoke) OR because
#: the offline-readiness guard skipped it (water_supply_drought without the
#: Noah-MP cache). This writer cannot tell those apart -- the skip reasons live
#: on PortfolioAssessment.skipped, which it is not given -- and claiming the
#: stronger one would be wrong half the time. Threading the skip reasons
#: through would let it say which; until then the honest statement is the
#: weaker one.
STATUS_NOT_SCORED = "declared material, not scored in this run"
#: The hazard ran, but every facility came back NA (for example water-supply
#: drought when no facility's utility is mapped). "assessed" alone read as if
#: categories existed (#84); the per-facility NA reasons say why.
STATUS_ASSESSED_ALL_NA = "assessed — no facility has a result (see NA reasons)"


def _hazard_status(hazards_config, hazard_id: str, hazard_results: list) -> str:
    """Why this hazard's row looks the way it does.

    Three cases, and the config alone cannot separate the last two:
    `wildfire_smoke` carries `ca_material: true` AND an indicator declaration,
    yet has no assessor, because Cal-Adapt publishes no PM2.5 variable. What
    distinguishes it from the four exclusions is that it produced no results.

    What this CANNOT distinguish is an unimplemented hazard from one the
    offline-readiness guard skipped, so the third status says "not scored in
    this run" rather than "not implemented".
    """
    if hazard_results:
        if all(
            getattr(r, "current_score", None) == "NA"
            and getattr(r, "service_life_score", None) == "NA"
            for r in hazard_results
        ):
            return STATUS_ASSESSED_ALL_NA
        return STATUS_ASSESSED
    definition = hazards_config.hazards.get(hazard_id)
    if definition is not None and not definition.ca_material:
        return STATUS_EXCLUDED
    return STATUS_NOT_SCORED


def _write_portfolio_summary(
    wb: Workbook,
    results_list: list[tuple[Facility, list[HazardResult], dict[str, dict[str, str]]]],
    hazards_config: HazardsConfig,
    *,
    omitted_facility_sheets: int = 0,
) -> None:
    if "Portfolio Summary" in wb.sheetnames:
        del wb["Portfolio Summary"]
    ws = wb.create_sheet(title="Portfolio Summary", index=0)

    ws["A1"] = "Portfolio Climate Risk Summary"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Facilities assessed: {len(results_list)}"

    header_row = 4
    if omitted_facility_sheets:
        # Stated, never silent. A workbook that quietly holds a subset looks
        # complete, which is worse than one that is honestly large.
        ws["A3"] = (
            f"Per-facility sheets omitted for all {omitted_facility_sheets:,} facilities "
            f"(portfolio exceeds the sheet cap). The summary sheets below and the "
            f"--summary-csv export carry every facility; re-run scoped to a single "
            f"facility, or raise --max-facility-sheets, for per-building detail."
        )
        ws["A3"].font = Font(italic=True)
        header_row = 5
    headers = [
        "Hazard",
        # Status, second, because it changes how the counts are read. The
        # statewide run wrote five identical all-NA rows -- four deliberate
        # exclusions and one declared-material stub -- and a reader had no way
        # to tell them apart. A count of 26,206 NA means something different in
        # each case, and the number alone cannot say which.
        "Status",
        "# high",
        "# medium",
        "# low",
        "# NA",
        "High (robust + likely)",
        "High (any member)",
    ]
    for j, h in enumerate(headers, start=1):
        c = ws.cell(row=header_row, column=j, value=h)
        c.font = Font(bold=True)

    # Build a {bldg_id -> HazardResult} lookup per hazard so we can read
    # ensemble_agreement and the p17/p83 category scores.
    results_by_hazard: dict[str, list[HazardResult]] = {}
    for _facility, hazard_results, _leed_row in results_list:
        for r in hazard_results:
            results_by_hazard.setdefault(r.hazard_id, []).append(r)

    for i, hazard_id in enumerate(hazards_config.hazards, start=header_row + 1):
        counts = {"high": 0, "medium": 0, "low": 0, "NA": 0}
        for _facility, _results, leed_row in results_list:
            row = leed_row.get(hazard_id)
            if row is None:
                counts["NA"] += 1
                continue
            counts[row["risk"]] += 1

        hazard_results = results_by_hazard.get(hazard_id, [])
        high_robust_likely = sum(
            1
            for r in hazard_results
            if r.service_life_score == "high" and _service_life_agreement(r) in {"robust", "likely"}
        )
        high_any = sum(
            1
            for r in hazard_results
            if "high" in {r.service_life_score_p17, r.service_life_score, r.service_life_score_p83}
        )

        ws.cell(row=i, column=1, value=hazards_config.hazards[hazard_id].leed_name)
        status = ws.cell(
            row=i, column=2, value=_hazard_status(hazards_config, hazard_id, hazard_results)
        )
        status.font = Font(italic=not hazard_results)
        ws.cell(row=i, column=3, value=counts["high"]).fill = SCORE_FILLS["high"]
        ws.cell(row=i, column=4, value=counts["medium"]).fill = SCORE_FILLS["medium"]
        ws.cell(row=i, column=5, value=counts["low"]).fill = SCORE_FILLS["low"]
        ws.cell(row=i, column=6, value=counts["NA"]).fill = SCORE_FILLS["NA"]
        ws.cell(row=i, column=7, value=high_robust_likely).fill = SCORE_FILLS["high"]
        ws.cell(row=i, column=8, value=high_any).fill = SCORE_FILLS["high"]

    for j in range(1, len(headers) + 1):
        # Status carries a sentence, not a count.
        ws.column_dimensions[get_column_letter(j)].width = 38 if j == 2 else 28


def _write_ensemble_brackets_sheet(
    wb: Workbook,
    results_list: list[tuple[Facility, list[HazardResult], dict[str, dict[str, str]]]],
    hazards_config: HazardsConfig,
) -> None:
    """Cross-portfolio sortable view of the ensemble + overlay brackets.

    One row per (facility, hazard). Surfaces the Arup-extended columns the
    LEED template sheet has no native slot for: the 17/50/83 likely-range
    bracket, the 5/50/95 very-likely-range overlay, and the cross-GCM
    agreement flag. The per-facility minimal sheet also renders these
    inline (column-wise); this sheet provides a single sortable /
    filterable view useful in both template and minimal modes.

    Placement: immediately after Portfolio Summary (index 1) so reviewers
    find it without scrolling past hundreds of per-facility sheets.
    """
    if "Ensemble Brackets" in wb.sheetnames:
        del wb["Ensemble Brackets"]
    ws = wb.create_sheet(title="Ensemble Brackets", index=1)

    ws["A1"] = "Ensemble Brackets (Arup-extended)"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (
        "One row per (facility, hazard). service_life is the median (p50) "
        "grade shown on the per-facility LEED sheets. ensemble_range is the "
        "IPCC AR6 'likely range' bracket [p17, p50, p83]. overlay_range is "
        "the AR6 'very likely range' overlay [p5, p50, p95] -- '—' when the "
        "hazard has no ensemble (deterministic-categorical hazards like "
        "tsunami and landslides; wildfire's compound fire-weather part has "
        "an ensemble, its fire-zone parts do not). ensemble_agreement is the cross-"
        "GCM consensus flag for Pattern A hazards; deterministic-"
        "categorical hazards show 'robust (deterministic)'. ensemble_gcms is "
        "the number of climate models behind the score, one vote per model: "
        "15 for the 1961-1990 baseline and 14 under SSP3-7.0. A '(reduced: "
        "...)' note marks an indicator that needs a variable fewer models "
        "publish (high wind; wildfire compound fire weather) -- scored, with "
        "the smaller ensemble disclosed. governing_metric / governing_value / "
        "governing_bands give the number behind each category and the rule that "
        "banded it: for a hazard with several indicators, the GOVERNING one -- the "
        "indicator that set the category; governing_also lists any other "
        "indicator that reaches the same category (a tie). See "
        "docs/methods/ensemble_handling.md decisions 1-3."
    )
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[2].height = 80
    ws.merge_cells("A2:O2")

    header_row = 4
    headers = [
        "bldg_id",
        "bldg_name",
        "hazard",
        "service_life",
        "ensemble_range",
        "overlay_range",
        "ensemble_agreement",
        "ensemble_gcms",
        *METRIC_COLUMN_KEYS,
    ]
    for j, h in enumerate(headers, start=1):
        c = ws.cell(row=header_row, column=j, value=h)
        c.font = Font(bold=True)

    r = header_row + 1
    for facility, _hazard_results, leed_row in results_list:
        # Iterate hazards in config order for stable cross-portfolio output.
        for hazard_id in hazards_config.hazards:
            row = leed_row.get(hazard_id)
            if row is None:
                continue
            ws.cell(row=r, column=1, value=facility.bldg_id)
            ws.cell(row=r, column=2, value=facility.bldg_name)
            ws.cell(row=r, column=3, value=hazards_config.hazards[hazard_id].leed_name)
            sl = row.get("service_life", "NA")
            sl_cell = ws.cell(row=r, column=4, value=sl)
            sl_cell.fill = SCORE_FILLS.get(sl, SCORE_FILLS["NA"])
            ws.cell(row=r, column=5, value=row.get("ensemble_range", "—"))
            ws.cell(row=r, column=6, value=row.get("overlay_range", "—"))
            ws.cell(row=r, column=7, value=row.get("ensemble_agreement", "na"))
            ws.cell(row=r, column=8, value=row.get("ensemble_gcms", "—"))
            for j, key in enumerate(METRIC_COLUMN_KEYS, start=9):
                ws.cell(row=r, column=j, value=row.get(key, "—"))
            r += 1

    # Freeze the header row so reviewers can scroll the table.
    ws.freeze_panes = "A5"

    widths = {
        1: 14,
        2: 36,
        3: 22,
        4: 14,
        5: 22,
        6: 22,
        7: 22,
        8: 26,
        9: 28,
        10: 32,
        11: 14,
        12: 20,
        13: 18,
        14: 44,
        15: 16,
    }
    for j, w in widths.items():
        ws.column_dimensions[get_column_letter(j)].width = w


def _service_life_agreement(result: HazardResult) -> str:
    """Look up the service-life horizon's agreement flag from a HazardResult."""
    if not result.indicator_results:
        return "na"
    horizon_id = result.indicator_results[-1].horizon_id
    return str(result.ensemble_agreement.get(horizon_id, "na"))


def _set_if_none(ws, coord: str, value: object) -> None:
    cell = ws[coord]
    if cell.value is None:
        cell.value = value


def _write_water_supply_sheet(
    wb: Workbook,
    results_list: list[tuple[Facility, list[HazardResult], dict[str, dict[str, str]]]],
) -> None:
    """Water-supply drought source-attribution sheet (proposal 0008 B2).

    One row per facility that has a ``water_supply_drought`` result. Renders the
    facility -> source chain the LEED grid has no slot for: PWSID / utility,
    modelled basins + shares, the B2 total-supply score + bracket, the B1
    conditional companion, the unassessed import fraction (named Colorado / SWP),
    KGE band, and the caveat. Facilities whose water supply could not be assessed
    (no SABL match / unmapped PWSID / all-imported) appear with the reason, so
    coverage gaps stay visible. Nothing here touches LEED columns 5-7.

    The sheet is omitted entirely when no facility has a water-supply result
    (e.g. the hazard was not part of the run).
    """
    rows = [(f, extract_water_supply(hrs)) for f, hrs, _ in results_list]
    rows = [(f, ws) for f, ws in rows if ws is not None]
    if not rows:
        return

    if "Water Supply" in wb.sheetnames:
        del wb["Water Supply"]
    ws = wb.create_sheet(title="Water Supply", index=2)

    ws["A1"] = "Water Supply Drought — source attribution (Arup-extended)"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (
        "One row per facility, tying the facility to its water source. B2 is the "
        "expected-impact score as a fraction of TOTAL supply (a lower bound: the "
        "unassessed import fraction is excluded). B1 is the companion CONDITIONAL "
        "score — deficit of the modelled supply only — and is NOT capped by the "
        "modelled fraction, so it can read higher than B2; read it as 'of the "
        "supply we can model'. This is a distinct signal from the local SPEI-12 "
        "Drought hazard (a separate row). The groundwater columns carry a PARALLEL "
        "DWR SGMA sustainability band (worst-of across the utility's groundwater "
        "sources) — reported alongside, never folded into, the B2 headline. "
        "Water-supply provenance never feeds LEED columns 5-7. See "
        "docs/methods/water_supply_drought.md."
    )
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[2].height = 90
    ws.merge_cells("A2:S2")

    header_row = 4
    headers = [
        "bldg_id",
        "bldg_name",
        "PWSID",
        "utility",
        "SABL match",
        "modelled_frac",
        "unassessed_frac",
        "modelled_basins (basin:share)",
        "imports (name:share)",
        "B2 current",
        "B2 service_life",
        "B2 bracket [p17,p50,p83]",
        "B1 conditional (band)",
        "per-basin deficit",
        "KGE band",
        "groundwater_frac",
        "groundwater band (worst-of)",
        "groundwater basins (b118:share:band)",
        "caveat / not-assessed reason",
    ]
    for j, h in enumerate(headers, start=1):
        ws.cell(row=header_row, column=j, value=h).font = Font(bold=True)

    r = header_row + 1
    for facility, w in rows:
        ws.cell(row=r, column=1, value=facility.bldg_id)
        ws.cell(row=r, column=2, value=facility.bldg_name)
        if not w.get("assessed", False):
            # PWSID is populated when SABL matched but the utility is unmapped —
            # the R3 worklist key, so keep it visible on not-assessed rows.
            ws.cell(row=r, column=3, value=w.get("pwsid"))
            ws.cell(row=r, column=10, value="NA").fill = SCORE_FILLS.get("NA", SCORE_FILLS["NA"])
            ws.cell(row=r, column=11, value="NA").fill = SCORE_FILLS.get("NA", SCORE_FILLS["NA"])
            ws.cell(row=r, column=19, value=w.get("not_assessed_reason", ""))
            r += 1
            continue
        sabl = f"{'verified' if w.get('sabl_verified') else 'provisional'} / {w.get('sabl_matched_by', '—')}"
        ws.cell(row=r, column=3, value=w.get("pwsid"))
        ws.cell(row=r, column=4, value=w.get("utility_name"))
        ws.cell(row=r, column=5, value=sabl)
        ws.cell(row=r, column=6, value=w.get("modelled_fraction"))
        ws.cell(row=r, column=7, value=w.get("unassessed_fraction"))
        ws.cell(row=r, column=8, value=w.get("modelled_basins"))
        ws.cell(row=r, column=9, value=w.get("imports"))
        c10 = ws.cell(row=r, column=10, value=w.get("b2_current"))
        c10.fill = SCORE_FILLS.get(w.get("b2_current"), SCORE_FILLS["NA"])
        c11 = ws.cell(row=r, column=11, value=w.get("b2_service_life"))
        c11.fill = SCORE_FILLS.get(w.get("b2_service_life"), SCORE_FILLS["NA"])
        ws.cell(row=r, column=12, value=w.get("b2_bracket"))
        ws.cell(row=r, column=13, value=w.get("b1_band"))
        ws.cell(row=r, column=14, value=w.get("per_basin_deficit"))
        ws.cell(row=r, column=15, value=w.get("kge_band"))
        # Parallel groundwater signal (SGMA/B118) — never folded into B2 (Q9.6).
        ws.cell(row=r, column=16, value=w.get("groundwater_fraction"))
        gwb = ws.cell(row=r, column=17, value=w.get("groundwater_band"))
        if w.get("groundwater_band") in SCORE_FILLS:
            gwb.fill = SCORE_FILLS[w.get("groundwater_band")]
        ws.cell(row=r, column=18, value=w.get("groundwater_basins"))
        ws.cell(row=r, column=19, value=w.get("source_mix_caveat"))
        r += 1

    ws.freeze_panes = "A5"
    widths = {
        1: 14,
        2: 30,
        3: 11,
        4: 26,
        5: 20,
        6: 13,
        7: 15,
        8: 30,
        9: 24,
        10: 11,
        11: 14,
        12: 22,
        13: 20,
        14: 24,
        15: 10,
        16: 13,
        17: 16,
        18: 30,
        19: 40,
    }
    for j, wdt in widths.items():
        ws.column_dimensions[get_column_letter(j)].width = wdt
