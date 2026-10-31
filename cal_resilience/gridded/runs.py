"""Run selection before reading (proposal 0012 PR 3; ``tract_surface.md`` §2).

The gridded surface reads only the runs the facility path would keep: each
GCM's ``r1i1p1f1`` run, or every run of a GCM that has none
(``ensemble_handling.md`` decision 2). The rule is applied to catalog labels
with the same helper the facility path uses on its arrays
(:func:`cal_resilience.hazards._ensemble.select_gcm_labels`), so the two cannot
disagree.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from cal_resilience.data_sources._cal_adapt_zarr import (
    DEFAULT_LOCA2_ACTIVITY_ID,
    DEFAULT_LOCA2_GRID_LABEL,
    DEFAULT_LOCA2_TABLE_ID,
    ZarrCatalog,
    loca2_hybrid_simulation_label,
    translate_experiment_id,
)
from cal_resilience.hazards._ensemble import gcm_of, select_gcm_labels


@dataclass(frozen=True)
class RunSpec:
    """One store to gather: a (variable, experiment, GCM, member) and its path."""

    variable: str
    experiment: str
    gcm: str
    member: str
    label: str
    path: str


def selected_runs(catalog: ZarrCatalog, variable: str, experiment: str) -> list[RunSpec]:
    """The stores the facility path would keep for ``variable`` x ``experiment``,
    in catalog order (by GCM, then member)."""
    exp = translate_experiment_id(experiment)
    specs = catalog.list_simulations(
        activity_id=DEFAULT_LOCA2_ACTIVITY_ID,
        experiment_id=exp,
        table_id=DEFAULT_LOCA2_TABLE_ID,
        variable_id=variable,
        grid_label=DEFAULT_LOCA2_GRID_LABEL,
    )
    labels = [loca2_hybrid_simulation_label(s) for s in specs]
    return [
        RunSpec(
            variable=variable,
            experiment=exp,
            gcm=specs[i].source_id,
            member=specs[i].member_id,
            label=labels[i],
            path=specs[i].path,
        )
        for i in select_gcm_labels(labels)
    ]


def assert_selection_commutes(
    catalog: ZarrCatalog,
    variables: Sequence[str],
    experiments: Sequence[str] = ("historical", "ssp370"),
) -> None:
    """Refuse to gather if selecting per experiment differs from selecting on
    the shared runs.

    Drought splices historical and SSP records by run label, then selects
    (``drought.py``). The gather selects each experiment on its own. The two
    agree only if, for every GCM, ``select(hist) ∩ select(ssp)`` equals
    ``select(hist ∩ ssp)``. That holds for the current catalog (only CNRM, f2,
    and HadGEM3, f3 and historical-only, lack ``r1i1p1f1``), but a catalog
    change could break it silently, so it is checked before every gather.
    """
    a, b = experiments
    for variable in variables:
        hist = {r.label for r in selected_runs(catalog, variable, a)}
        ssp = {r.label for r in selected_runs(catalog, variable, b)}
        shared = sorted(
            {loca2_hybrid_simulation_label(s) for s in _specs(catalog, variable, a)}
            & {loca2_hybrid_simulation_label(s) for s in _specs(catalog, variable, b)}
        )
        joint = {shared[i] for i in select_gcm_labels(shared)}
        if (hist & ssp) != joint:
            diff = sorted((hist & ssp) ^ joint)
            gcms = sorted({gcm_of(x) for x in diff})
            raise RuntimeError(
                f"run selection does not commute for {variable}: {diff} (GCMs {gcms}). "
                "Selecting per experiment would read different runs than the facility "
                "path's spliced drought record; resolve before gathering."
            )


def _specs(catalog: ZarrCatalog, variable: str, experiment: str):
    return catalog.list_simulations(
        activity_id=DEFAULT_LOCA2_ACTIVITY_ID,
        experiment_id=translate_experiment_id(experiment),
        table_id=DEFAULT_LOCA2_TABLE_ID,
        variable_id=variable,
        grid_label=DEFAULT_LOCA2_GRID_LABEL,
    )
