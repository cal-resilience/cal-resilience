"""Tests for CalFireFhszSource.multi_ring_exposure ocean exclusion.

These tests exercise the indicator against the real CAL FIRE FHSZ
GeoParquet and the real California land mask GeoParquet (both produced
by ``scripts/acquire_data.py``). They are marked ``slow`` because they
load tens of thousands of polygons from disk; ``pytest -m "not slow"``
skips them by default.

The non-network unit tests for the wildfire hazard module stay in
``tests/test_hazard_wildfire.py`` and run against a mock source.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cal_resilience import load_config
from cal_resilience.data_sources.calfire_fhsz import (
    DEFAULT_LAND_MASK_PATH,
    DEFAULT_LAYER_PATH,
    CalFireFhszSource,
)


def _wildfire_multi_ring_cfg() -> tuple[list[dict], dict[str, float]]:
    """Kilometre-scale rings, so the ocean-exclusion effect is large enough to see.

    These tests exercise the generic ring routine, not the scored indicator.
    The scored near-field tiers (config wildfire.near_field_exposure_500m) reach
    only 500 m, where Catalina's land clip is too small to assert on reliably;
    the class weights still come from that block.
    """
    cfg = load_config()
    block = cfg.thresholds.thresholds["wildfire"]["near_field_exposure_500m"]
    rings = [
        {"id": "r0_2km", "inner_km": 0.0, "outer_km": 2.0, "weight": 1.0},
        {"id": "r2_5km", "inner_km": 2.0, "outer_km": 5.0, "weight": 0.5},
        {"id": "r5_10km", "inner_km": 5.0, "outer_km": 10.0, "weight": 0.2},
        {"id": "r10_20km", "inner_km": 10.0, "outer_km": 20.0, "weight": 0.05},
    ]
    return rings, block["class_weights"]


def _both_layers_exist() -> bool:
    return Path(DEFAULT_LAYER_PATH).exists() and Path(DEFAULT_LAND_MASK_PATH).exists()


pytestmark = pytest.mark.skipif(
    not _both_layers_exist(),
    reason=(
        "requires both fhsz_combined.geoparquet and ca_land_mask/california.geoparquet "
        "(run scripts/acquire_data.py calfire_fhsz and scripts/acquire_data.py ca_land_mask)"
    ),
)


# Catalina Courthouse — the canonical coastal/island case from prototype run 003.
CATALINA_LAT, CATALINA_LON = 33.344, -118.326
# Sacramento Juvenile Courthouse — the inland regression case.
SACRAMENTO_LAT, SACRAMENTO_LON = 38.546, -121.341


@pytest.mark.slow
def test_multi_ring_exposure_excludes_ocean_for_coastal_facility() -> None:
    """Catalina's score should be higher with land-mask clipping than
    without — the ring denominators shrink (ocean removed) so
    fire-prone fractions grow."""
    src = CalFireFhszSource()
    rings, class_weights = _wildfire_multi_ring_cfg()

    result_clipped = src.multi_ring_exposure(
        CATALINA_LAT,
        CATALINA_LON,
        rings=rings,
        class_weights=class_weights,
        clip_to_land_mask=True,
    )
    result_unclipped = src.multi_ring_exposure(
        CATALINA_LAT,
        CATALINA_LON,
        rings=rings,
        class_weights=class_weights,
        clip_to_land_mask=False,
    )

    # The clipped score must be strictly higher because Catalina is on
    # an island — large fractions of every ring are ocean.
    assert result_clipped["score"] > result_unclipped["score"]
    # The diagnostic field should report a non-trivial amount of
    # excluded ocean.
    assert result_clipped["excluded_ocean_km2"] > 0
    # The clipping should be substantial — ocean covers most of the
    # immediate ring around an island courthouse. Empirically ~1000 km²
    # at the prototype point.
    assert result_clipped["excluded_ocean_km2"] > 500
    # The unclipped run should report zero excluded ocean (clip not applied).
    assert result_unclipped["excluded_ocean_km2"] == 0
    # Provenance: the params dict records which mode was used.
    assert result_clipped["params"]["ocean_exclusion"] == "v1.5_ca_land_mask"
    assert result_unclipped["params"]["ocean_exclusion"] == "not_applied"


@pytest.mark.slow
def test_multi_ring_exposure_inland_unchanged_by_clipping() -> None:
    """Sacramento's rings are entirely inland, so clipping to the
    California land mask should be a no-op (delta < 1e-6)."""
    src = CalFireFhszSource()
    rings, class_weights = _wildfire_multi_ring_cfg()

    result_clipped = src.multi_ring_exposure(
        SACRAMENTO_LAT,
        SACRAMENTO_LON,
        rings=rings,
        class_weights=class_weights,
        clip_to_land_mask=True,
    )
    result_unclipped = src.multi_ring_exposure(
        SACRAMENTO_LAT,
        SACRAMENTO_LON,
        rings=rings,
        class_weights=class_weights,
        clip_to_land_mask=False,
    )

    assert abs(result_clipped["score"] - result_unclipped["score"]) < 1e-6
    # No ocean within 20 km of Sacramento — every ring is fully on land.
    assert result_clipped["excluded_ocean_km2"] == pytest.approx(0.0, abs=1e-6)


@pytest.mark.slow
def test_clipped_default_is_clip_true() -> None:
    """The clip_to_land_mask flag defaults to True, so a no-flag call
    behaves the same as clip_to_land_mask=True."""
    src = CalFireFhszSource()
    rings, class_weights = _wildfire_multi_ring_cfg()

    default_result = src.multi_ring_exposure(
        CATALINA_LAT,
        CATALINA_LON,
        rings=rings,
        class_weights=class_weights,
    )
    explicit_result = src.multi_ring_exposure(
        CATALINA_LAT,
        CATALINA_LON,
        rings=rings,
        class_weights=class_weights,
        clip_to_land_mask=True,
    )
    assert default_result["score"] == pytest.approx(explicit_result["score"], abs=1e-9)
    assert default_result["excluded_ocean_km2"] == pytest.approx(
        explicit_result["excluded_ocean_km2"], abs=1e-9
    )
