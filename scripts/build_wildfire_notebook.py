#!/usr/bin/env python3
"""Render notebooks/02_wildfire_hazard_walkthrough.ipynb with executed outputs.

Runs each code cell against the live FHSZ layer (acquired via
``scripts/acquire_data.py calfire_fhsz``) and embeds the captured
output. Re-run after touching the wildfire module so the notebook stays
in sync with code.
"""

from __future__ import annotations

import io
import logging
import pathlib
import sys
import textwrap
from contextlib import redirect_stdout
from typing import Any

import nbformat

logging.getLogger().setLevel(logging.WARNING)  # quiet down climakitae

NOTEBOOK_OUT = pathlib.Path("notebooks/02_wildfire_hazard_walkthrough.ipynb")


def _run(code: str) -> tuple[str, dict[str, Any]]:
    """Exec ``code`` in a shared namespace, capture stdout, return outputs."""
    buf = io.StringIO()
    namespace = _GLOBAL_NS
    with redirect_stdout(buf):
        exec(compile(code, "<cell>", "exec"), namespace)
    text = buf.getvalue()
    out: list[dict[str, Any]] = []
    if text:
        out.append({"output_type": "stream", "name": "stdout", "text": text})
    return text, out


_GLOBAL_NS: dict[str, Any] = {}


def code_cell(src: str) -> nbformat.NotebookNode:
    src = textwrap.dedent(src).strip("\n") + "\n"
    text, _ = _run(src)
    cell = nbformat.v4.new_code_cell(src)
    cell.execution_count = code_cell._counter
    code_cell._counter += 1
    if text:
        out = nbformat.v4.new_output(output_type="stream", name="stdout", text=text)
        cell.outputs = [out]
    return cell


code_cell._counter = 1  # type: ignore[attr-defined]


def md(text: str) -> nbformat.NotebookNode:
    return nbformat.v4.new_markdown_cell(textwrap.dedent(text).strip())


def main() -> None:
    cells: list[nbformat.NotebookNode] = []

    cells.append(md("""
            # Wildfire hazard — walkthrough

            This notebook walks the wildfire hazard module step by step.
            Read it after the extreme-heat reference (`extreme_heat.py` /
            `tests/test_hazard_extreme_heat.py`); wildfire is the
            framework's *categorical, deterministic, point-in-polygon*
            counterpart.

            The full domain background lives in
            [`docs/hazards/wildfire.md`](../docs/hazards/wildfire.md).

            **Prerequisite:** the CAL FIRE FHSZ layer must be on disk.
            From the repo root:

            ```bash
            python scripts/acquire_data.py calfire_fhsz
            ```
            """))

    cells.append(md("""
            ## Step 1 — what does the CAL FIRE source say about Sacramento?

            Direct adapter call. No hazard logic yet, just the
            point-in-polygon lookup.
            """))

    cells.append(code_cell("""
            from cal_resilience.data_sources.calfire_fhsz import CalFireFhszSource

            src = CalFireFhszSource()
            sacramento_lat, sacramento_lon = 38.546, -121.341
            fhsz = src.classify(sacramento_lat, sacramento_lon)
            print(f"FHSZ class for Sacramento Juvenile Courthouse: {fhsz}")
            """))

    cells.append(md("""
            ## Step 2 — how does that class map to a LEED severity?

            Threshold mapping lives in `config/thresholds.yaml`. The
            `wildfire.fhsz_class` block is a categorical lookup (no
            numeric bands), and the `HazardAssessor.classify()` helper
            applies it.
            """))

    cells.append(code_cell("""
            from cal_resilience import load_config

            cfg = load_config()
            t = cfg.thresholds.get("wildfire", "fhsz_class")
            print("Categorical FHSZ → LEED severity map:")
            # ``t.classify(value)`` returns one of {"NA", "low", "medium", "high"}
            for cls in ["non_classified", "moderate", "high", "very_high"]:
                print(f"  {cls:<16s} → {t.classify(cls)}")
            print()
            print(f"Sacramento FHSZ={fhsz!r} maps to LEED severity: {t.classify(fhsz)}")
            """))

    cells.append(md("""
            ## Step 3 — run the full WildfireHazard module

            The module is registered automatically when
            `cal_resilience.hazards.wildfire` is imported. Same pattern
            as extreme_heat — `Pipeline.__init__` calls
            `load_builtin_hazards()` and `load_builtin_data_sources()`
            for us.
            """))

    cells.append(code_cell("""
            from cal_resilience.data_sources import load_builtin_data_sources
            from cal_resilience.hazards import load_builtin_hazards, registry as hreg
            from cal_resilience.portfolio.schema import Facility

            load_builtin_data_sources()
            load_builtin_hazards()

            sacramento = Facility(
                bldg_id="34-C2",
                bldg_name="Sacramento Juvenile Courthouse",
                address="9605 Kiefer Boulevard",
                city="Sacramento",
                county="Sacramento",
                property_type="Courthouse",
                latitude=sacramento_lat,
                longitude=sacramento_lon,
            )
            wildfire = hreg.get("wildfire", cfg)
            result = wildfire.assess(sacramento, cfg.default_horizon_specs())

            print(f"hazard_id            = {result.hazard_id}")
            print(f"current_score        = {result.current_score}")
            print(f"service_life_score   = {result.service_life_score}")
            print(f"current_score_p17    = {result.current_score_p17}")
            print(f"current_score_p83    = {result.current_score_p83}")
            print(f"ensemble_agreement   = {result.ensemble_agreement}")
            print(f"notes                = {result.notes}")
            """))

    cells.append(md("""
            ## Step 4 — why one indicator isn't enough

            Sacramento returns `non_classified` for the at-point FHSZ
            lookup, so the FHSZ-only score is `low`. But "non-classified
            at the courthouse coordinate" doesn't mean "no fire risk in
            the area" — it just means the polygon containing the building
            wasn't recommended for VHFHSZ.

            Sonoma Hall of Justice (run 002) is the canonical example:
            at-point=`non_classified` despite the 2017 Tubbs fire passing
            within ~6 km. The framework now computes a second indicator
            — **multi-ring exposure** — which buffers concentric rings
            around the facility and asks what fraction of *land* in each
            ring is in each FHSZ class. The combined wildfire rating is
            the worst of (at-point category, multi-ring category).
            """))

    cells.append(code_cell("""
            from cal_resilience.portfolio.schema import Portfolio
            geocoded = Portfolio.from_parquet("data/interim/portfolio_geocoded.parquet")
            sonoma = next(f for f in geocoded if f.bldg_id == "49-A1")
            sonoma_result = wildfire.assess(sonoma, cfg.default_horizon_specs())

            mr_ir = next(
                ir for ir in sonoma_result.indicator_results
                if ir.indicator_name == "multi_ring_exposure"
            )
            print(f"Sonoma Hall of Justice (49-A1): at-point=non_classified")
            print(f"  multi_ring_score = {mr_ir.value:.3f}")
            print(f"  combined service-life rating = {sonoma_result.service_life_score}")
            print()
            print("Per-ring breakdown (area fractions of land in each FHSZ class):")
            print(f"  {'ring':<10s} {'inner_km':>9s} {'outer_km':>9s} "
                  f"{'very_high':>10s} {'high':>6s} {'moderate':>9s} {'contrib':>8s}")
            for r in mr_ir.source_metadata['multi_ring_per_ring']:
                f = r['area_fractions']
                print(f"  {r['id']:<10s} {r['inner_km']:>9.1f} {r['outer_km']:>9.1f} "
                      f"{f.get('very_high',0):>10.3f} {f.get('high',0):>6.3f} "
                      f"{f.get('moderate',0):>9.3f} {r['ring_contribution']:>8.3f}")
            """))

    cells.append(md("""
            ## Step 5 — comparing all eight prototype facilities

            Side-by-side table for the eight prototype facilities. Note
            that for facilities already in `very_high` at the point, the
            multi-ring score is icing on the cake. The interesting cases
            are facilities with `non_classified` at-point where multi-ring
            promotes (Sonoma) or doesn't (Riverside).
            """))

    cells.append(code_cell("""
            import pandas as pd
            ids = ["38-A1", "34-C2", "19-AA1", "33-A1",
                   "31-F1", "49-A1", "09-A1", "37-E1"]
            id_to_facility = {f.bldg_id: f for f in geocoded if f.bldg_id in ids}
            rows = []
            for bid in ids:
                f = id_to_facility[bid]
                r = wildfire.assess(f, cfg.default_horizon_specs())
                fhsz_ir = next(i for i in r.indicator_results if i.indicator_name == "fhsz_class")
                mr_ir = next(i for i in r.indicator_results if i.indicator_name == "multi_ring_exposure")
                rows.append({
                    "bldg_id": bid,
                    "name": f.bldg_name,
                    "at_point_FHSZ": fhsz_ir.value,
                    "multi_ring_score": round(mr_ir.value, 3),
                    "combined": r.service_life_score,
                })
            pd.DataFrame(rows)
            """))

    cells.append(md("""
            ## Step 6 — wildfire vs extreme_heat: shape of the IndicatorResult

            Side-by-side: wildfire's IndicatorResult is *categorical*
            (one class string per horizon, no ensemble); extreme_heat's
            IndicatorResult is *continuous* (62-member ensemble per
            horizon, p17/p50/p83 derived). The framework supports both
            because the LEED v5 hazard set genuinely needs both.
            """))

    cells.append(code_cell("""
            wf_ir = next(ir for ir in result.indicator_results
                         if ir.indicator_name == "fhsz_class")
            print("=== Wildfire fhsz_class IndicatorResult ===")
            print(f"indicator_name : {wf_ir.indicator_name}")
            print(f"value          : {wf_ir.value!r}  (a class string)")
            print(f"ensemble       : {wf_ir.ensemble}  (None — no GCMs)")
            print(f"p17 / p50 / p83: {wf_ir.p17} / {wf_ir.p50} / {wf_ir.p83}  (None — not applicable)")
            print(f"deterministic_categorical : "
                  f"{wf_ir.source_metadata.get('deterministic_categorical')}")
            print()
            print("=== For comparison, extreme_heat would carry ===")
            print("  ensemble : tuple of 62 floats (one per LOCA2 simulation)")
            print("  p17, p50, p83 : the 17th/50th/83rd percentile of that tuple")
            print("  ensemble_size : 62")
            print("  ensemble_agreement[h] : 'robust' / 'likely' / 'contested'")
            print("                          based on per-GCM category consensus")
            """))

    cells.append(md("""
            ---

            ## Try this yourself — exercises

            Each exercise pre-fills the boilerplate; the `# TODO`
            comments are the parts you write.
            """))

    cells.append(md("""
            ### Exercise 0 — re-weight the rings

            The default ring weights encode a stance that proximity
            matters more than amount of fire-prone area:

            ```yaml
            rings:
              - id: immediate    # 0-2 km  weight: 1.00
              - id: proximate    # 2-5 km  weight: 0.50
              - id: regional     # 5-10 km weight: 0.20
              - id: distant      # 10-20 km weight: 0.05
            ```

            Try amending `config/thresholds.yaml::wildfire.multi_ring_exposure.rings`
            so that every ring has `weight: 0.5` (uniform across rings),
            then re-run the eight-facility comparison and report which
            facilities flip category. Write a paragraph on whether
            uniform weighting is more or less defensible than the
            proximity-biased default. Hint: the right answer depends
            on whether you're worried about direct flame impingement
            (proximity) or smoke exposure / loss-of-evacuation-routes
            (amount).
            """))

    cells.append(code_cell("""
            # TODO (Exercise 0): with uniform ring weights, recompute the
            # eight-facility multi-ring scores and compare to the
            # baseline above.
            print("(student exercise — fill in)")
            """))

    cells.append(md("""
            ### Exercise 1 — re-tune the threshold map

            Edit `config/thresholds.yaml` so that `moderate` FHSZ also
            counts as `high` LEED severity:

            ```yaml
            wildfire:
              fhsz_class:
                categorical:
                  non_classified: low
                  moderate: high     # ← was: medium
                  high: high
                  very_high: high
            ```

            Save, **restart the kernel**, then run the cell below to
            see which of the eight prototype facilities flip category.
            """))

    cells.append(code_cell("""
            # TODO (Exercise 1): with the moderate→high edit in
            # config/thresholds.yaml, run the eight-facility prototype
            # and compare LEED service_life ratings before vs. after.
            #
            # Reference: docs/prototype_runs/002_eight_facility_wildfire_extreme_heat.md
            # has the eight bldg_ids and what wildfire returned at each.
            #
            # from cal_resilience.portfolio.schema import Portfolio
            # eight = Portfolio.from_parquet("data/interim/portfolio_geocoded.parquet")
            # for f in eight:
            #     ...
            print("(student exercise — fill in)")
            """))

    cells.append(md("""
            ### Exercise 2 — find a `very_high` FHSZ in the wild

            Pick a facility in a fire-prone county (Mariposa,
            Tuolumne, El Dorado, Shasta, San Bernardino mountains).
            Use the source directly first to confirm it is `very_high`
            before running the wildfire hazard against it.
            """))

    cells.append(code_cell("""
            # TODO (Exercise 2):
            # 1. Pick a facility from data/interim/portfolio_geocoded.parquet
            #    in one of the named counties.
            # 2. src.classify(lat, lon) → confirm "very_high".
            # 3. Wrap the facility in WildfireHazard and assert
            #    result.service_life_score == "high".
            # 4. Report what facility you picked and what county it sits in.
            from cal_resilience.portfolio.schema import Portfolio

            geocoded = Portfolio.from_parquet("data/interim/portfolio_geocoded.parquet")
            candidates = [f for f in geocoded if f.county in {
                "Mariposa", "Tuolumne", "El Dorado", "Shasta", "San Bernardino"
            } and f.has_coordinates]
            print(f"{len(candidates)} candidate facilities to choose from")
            print("(student exercise — pick one and explore)")
            """))

    cells.append(md("""
            ### Exercise 3 — read the wildfire module and explain the agreement

            Open
            [`cal_resilience/hazards/wildfire.py`](../cal_resilience/hazards/wildfire.py)
            and find the line that sets

            ```python
            ensemble_agreement[horizon.id] = "robust"
            ```

            Question: Why is this `"robust"` and not `"likely"` or
            `"contested"`, given there is no ensemble at all? Write a
            two-paragraph explanation in the markdown cell below.

            Hints:
            - What does `"robust"` formally mean in `config/ensemble.yaml`
              (the `agreement_thresholds.robust_min_fraction` cutoff)?
            - What is the *fraction of members agreeing* when there is
              effectively one "member" — the deterministic lookup?
            - How does the LEED writer further annotate this case
              (`assess_to_leed_row` in
              `cal_resilience/scoring/leed_v5.py`)? What string ends up
              in the output workbook for a wildfire row?
            """))

    cells.append(md("""
            **Your answer (Exercise 3):**

            > _(replace this blockquote with two paragraphs)_
            """))

    nb = nbformat.v4.new_notebook()
    nb.cells = cells
    nb.metadata.update(
        {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python", "version": sys.version.split(" ", 1)[0]},
        }
    )
    NOTEBOOK_OUT.parent.mkdir(parents=True, exist_ok=True)
    nbformat.write(nb, NOTEBOOK_OUT)
    print(f"wrote {NOTEBOOK_OUT}")


if __name__ == "__main__":
    main()
