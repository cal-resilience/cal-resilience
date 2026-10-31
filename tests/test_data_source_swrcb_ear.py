"""Unit tests for :class:`SwrcbEarSource` (eAR production-by-source).

Stubs the CKAN ``_query`` with synthetic records mirroring the real 2022 eAR
split for the pilot utilities (verified live 2026-07-24): LADWP dominated by
purchased imports, Sacramento mostly surface + groundwater.
"""

from __future__ import annotations

import pytest

from cal_resilience.data_sources._swrcb_ear import (
    YEAR_RESOURCE_IDS,
    EarSourceMix,
    SwrcbEarSource,
)


def _rec(pwsid: str, code: str, af: float, produced: bool = True) -> dict:
    return {
        "PWSID": pwsid,
        "TypeCode": code,
        "CALCULATED Quantity in AF": af,
        "Water Produced or Delivered": "Water Produced" if produced else "Water Delivered",
    }


# PWSID -> records (one "year" of already-summed AF per source, plus noise rows).
_FIXTURE: dict[str, list[dict]] = {
    "CA1910067": [  # LADWP 2022-like: import-dominated
        _rec("CA1910067", "Purchased", 347766),
        _rec("CA1910067", "SW", 71148),
        _rec("CA1910067", "GW", 48088),
        _rec("CA1910067", "Recycled", 11303),
        _rec("CA1910067", "Sold", 5000),  # excluded outflow
        _rec("CA1910067", "SW", 999, produced=False),  # delivered row, ignored
    ],
    "CA3410020": [  # Sacramento: surface + groundwater
        _rec("CA3410020", "SW", 63723),
        _rec("CA3410020", "GW", 19024),
        _rec("CA3410020", "Purchased", 6610),
        _rec("CA3410020", "Sold", 1777),
    ],
}


class _StubEar(SwrcbEarSource):
    def _query(self, resource_id: str, pwsid: str) -> list[dict]:  # type: ignore[override]
        return _FIXTURE.get(pwsid, [])


@pytest.fixture()
def ear() -> _StubEar:
    return _StubEar()


def test_ladwp_import_dominated_split(ear: _StubEar) -> None:
    mix = ear.source_mix("CA1910067", years=2022)
    assert mix is not None
    # Denominator excludes Sold (5000) and the delivered row; = 478,305 AF.
    assert mix.purchased == pytest.approx(347766 / 478305, abs=1e-3)
    assert mix.surface_water == pytest.approx(71148 / 478305, abs=1e-3)
    assert mix.groundwater == pytest.approx(48088 / 478305, abs=1e-3)
    # Modellable-candidate = surface only (~15%); purchased is NOT counted (it
    # may hide a modellable wholesale transfer, so it needs UWMP tracing).
    assert mix.modelled_candidate_fraction == pytest.approx(71148 / 478305, abs=1e-3)


def test_sold_and_delivered_rows_excluded(ear: _StubEar) -> None:
    mix = ear.source_mix("CA3410020", years=2022)
    assert mix is not None
    total = 63723 + 19024 + 6610  # Sold excluded
    assert mix.total_af == pytest.approx(total)
    assert mix.surface_water == pytest.approx(63723 / total, abs=1e-3)
    assert sum(mix.fractions.values()) == pytest.approx(1.0, abs=1e-6)


def test_multiyear_is_volume_weighted(ear: _StubEar) -> None:
    # Two years of the same fixture -> same fractions (doubled AF, normalised).
    mix = ear.source_mix("CA3410020", years=(2021, 2022))
    assert mix is not None
    assert mix.years == (2021, 2022)
    assert mix.total_af == pytest.approx(2 * (63723 + 19024 + 6610))
    assert mix.surface_water == pytest.approx(63723 / (63723 + 19024 + 6610), abs=1e-3)


def test_default_year_is_latest(ear: _StubEar) -> None:
    mix = ear.source_mix("CA3410020")
    assert mix is not None
    assert mix.years == (max(YEAR_RESOURCE_IDS),)


def test_offline_bulk_cache_read(tmp_path) -> None:
    # The bulk cache path: a per-year parquet is filtered locally, no live query.
    import pandas as pd

    latest = max(YEAR_RESOURCE_IDS)
    df = pd.DataFrame(_FIXTURE["CA3410020"] + _FIXTURE["CA1910067"])
    (tmp_path / f"{latest}.parquet").write_bytes(b"")  # placeholder to be overwritten
    df.to_parquet(tmp_path / f"{latest}.parquet")
    # allow_live_query=False proves it never hits the network.
    src = SwrcbEarSource(allow_live_query=False, cache_dir=tmp_path)
    assert src.is_available() is True
    mix = src.source_mix("CA3410020", years=latest)
    assert mix is not None
    total = 63723 + 19024 + 6610
    assert mix.surface_water == pytest.approx(63723 / total, abs=1e-3)
    # A PWSID absent from the cache returns None (no records), not a live call.
    assert src.source_mix("CA9999999", years=latest) is None


def test_no_production_returns_none(ear: _StubEar) -> None:
    assert ear.source_mix("CA0000000") is None


def test_unknown_year_raises(ear: _StubEar) -> None:
    with pytest.raises(ValueError, match="no eAR resource"):
        ear.source_mix("CA3410020", years=1999)


def test_live_query_disabled_raises() -> None:
    # cache_dir=None disables the offline cache too, so live-disabled truly has no
    # data source and must raise (otherwise a prefetched cache serves the read).
    src = SwrcbEarSource(allow_live_query=False, cache_dir=None)
    with pytest.raises(RuntimeError, match="live query is disabled"):
        src.source_mix("CA3410020", years=2022)


def test_describe_serialisable(ear: _StubEar) -> None:
    import json

    d = ear.describe()
    assert d["source_metadata_key"] == "swrcb_ear"
    json.dumps(d)


def test_returns_ear_source_mix_type(ear: _StubEar) -> None:
    assert isinstance(ear.source_mix("CA3410020", years=2022), EarSourceMix)
