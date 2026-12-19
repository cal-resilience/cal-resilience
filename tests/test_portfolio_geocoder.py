"""Unit tests for :mod:`cal_resilience.portfolio.geocoder`.

Focuses on the non-network parts of the geocoder — the cache, the manual-
coordinates YAML override, and the ``geocode_portfolio`` dispatcher. A
deterministic mock stands in for any real :class:`Geocoder` implementation
so these tests run offline and in under a second.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cal_resilience.portfolio.geocoder import (
    GeocodeCache,
    geocode_portfolio,
    load_manual_coordinates,
)
from cal_resilience.portfolio.schema import Facility, Portfolio


class _StaticGeocoder:
    """Deterministic stand-in for :class:`Geocoder`."""

    provider_name = "static_mock"

    def __init__(self, mapping: dict[str, tuple[float, float, float] | None]) -> None:
        self._mapping = mapping
        self.calls: list[str] = []

    def geocode(self, address: str) -> tuple[float, float, float] | None:
        self.calls.append(address)
        return self._mapping.get(address)


@pytest.fixture()
def mini_portfolio() -> Portfolio:
    return Portfolio(
        facilities=[
            Facility(
                bldg_id="AAA-1",
                bldg_name="Already geocoded",
                address="1 Alpha Way",
                city="Alphaville",
                county="Alameda",
                latitude=37.0,
                longitude=-122.0,
            ),
            Facility(
                bldg_id="BBB-1",
                bldg_name="Manual override",
                address="2 Beta Blvd",
                city="Betatown",
                county="Butte",
            ),
            Facility(
                bldg_id="CCC-1",
                bldg_name="Nominatim succeeds",
                address="3 Gamma Ct",
                city="Gammadale",
                county="Contra Costa",
            ),
            Facility(
                bldg_id="DDD-1",
                bldg_name="Nominatim fails",
                address="4 Delta Dr",
                city="Deltaview",
                county="Del Norte",
            ),
        ]
    )


class TestLoadManualCoordinates:
    def test_missing_file_returns_empty_dict(self, tmp_path: Path) -> None:
        assert load_manual_coordinates(tmp_path / "absent.yaml") == {}

    def test_valid_yaml_roundtrips(self, tmp_path: Path) -> None:
        p = tmp_path / "coords.yaml"
        p.write_text(
            "facilities:\n"
            "  BBB-1:\n"
            "    lat: 39.5\n"
            "    lon: -121.5\n"
            "    source: 'hand-verified'\n"
        )
        got = load_manual_coordinates(p)
        assert got == {"BBB-1": {"lat": 39.5, "lon": -121.5, "source": "hand-verified"}}

    def test_entry_without_lat_is_skipped(self, tmp_path: Path) -> None:
        p = tmp_path / "bad.yaml"
        p.write_text("facilities:\n  XXX-1:\n    source: 'no coords'\n")
        assert load_manual_coordinates(p) == {}

    def test_facilities_not_a_mapping_raises(self, tmp_path: Path) -> None:
        p = tmp_path / "wrong.yaml"
        p.write_text("facilities:\n  - just a list\n")
        with pytest.raises(ValueError, match="facilities"):
            load_manual_coordinates(p)


class TestGeocodePortfolio:
    def test_manual_override_takes_precedence_over_geocoder(
        self, mini_portfolio: Portfolio, tmp_path: Path
    ) -> None:
        manual_path = tmp_path / "manual.yaml"
        manual_path.write_text(
            "facilities:\n"
            "  BBB-1:\n"
            "    lat: 39.5\n"
            "    lon: -121.5\n"
            "    source: 'hand-verified, 2026-04-24'\n"
        )
        geocoder = _StaticGeocoder(
            {
                "3 Gamma Ct, Gammadale, CA": (37.5, -122.5, 0.7),
                # DDD-1 not in mapping → geocoder returns None
            }
        )
        result = geocode_portfolio(
            mini_portfolio,
            geocoder,
            cache_path=tmp_path / "cache.parquet",
            manual_coordinates_path=manual_path,
            progress=False,
        )
        by_id = {f.bldg_id: f for f in result}
        assert by_id["BBB-1"].latitude == pytest.approx(39.5)
        assert by_id["BBB-1"].longitude == pytest.approx(-121.5)
        assert by_id["BBB-1"].geocoding_source == "manual: hand-verified, 2026-04-24"
        assert by_id["BBB-1"].geocoding_confidence == 1.0
        # Manual override must prevent the geocoder call.
        assert "2 Beta Blvd, Betatown, CA" not in geocoder.calls

    def test_unknown_id_falls_through_to_geocoder(
        self, mini_portfolio: Portfolio, tmp_path: Path
    ) -> None:
        geocoder = _StaticGeocoder(
            {
                "3 Gamma Ct, Gammadale, CA": (37.5, -122.5, 0.7),
                "2 Beta Blvd, Betatown, CA": (38.5, -121.5, 0.6),
            }
        )
        result = geocode_portfolio(
            mini_portfolio,
            geocoder,
            cache_path=tmp_path / "cache.parquet",
            manual_coordinates_path=None,  # bypass default file
            progress=False,
        )
        by_id = {f.bldg_id: f for f in result}
        assert by_id["BBB-1"].geocoding_source == "static_mock"
        assert by_id["DDD-1"].latitude is None  # unknown → remains ungeocoded

    def test_existing_coordinates_are_preserved(
        self, mini_portfolio: Portfolio, tmp_path: Path
    ) -> None:
        geocoder = _StaticGeocoder({})
        result = geocode_portfolio(
            mini_portfolio,
            geocoder,
            cache_path=tmp_path / "cache.parquet",
            manual_coordinates_path=None,
            progress=False,
        )
        by_id = {f.bldg_id: f for f in result}
        # AAA-1 already had coordinates → geocoder never called for it.
        assert "1 Alpha Way, Alphaville, CA" not in geocoder.calls
        assert by_id["AAA-1"].latitude == pytest.approx(37.0)


class TestMapboxGeocoder:
    def test_missing_token_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from cal_resilience.portfolio.geocoder import MapboxGeocoder

        monkeypatch.delenv("MAPBOX_TOKEN", raising=False)
        monkeypatch.delenv("MAPBOX_ACCESS_TOKEN", raising=False)
        with pytest.raises(ValueError, match="Mapbox token"):
            MapboxGeocoder()

    def test_access_token_env_var_works(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Mapbox's official env var name is MAPBOX_ACCESS_TOKEN.
        from cal_resilience.portfolio.geocoder import MapboxGeocoder

        monkeypatch.delenv("MAPBOX_TOKEN", raising=False)
        monkeypatch.setenv("MAPBOX_ACCESS_TOKEN", "pk.fake-token")
        geocoder = MapboxGeocoder()
        assert geocoder._token == "pk.fake-token"  # type: ignore[attr-defined]

    def test_mapbox_token_env_var_takes_precedence(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # When both env vars are set, MAPBOX_TOKEN wins (it's the
        # framework's preferred name; user can override Mapbox's
        # default by setting it explicitly).
        from cal_resilience.portfolio.geocoder import MapboxGeocoder

        monkeypatch.setenv("MAPBOX_TOKEN", "pk.framework")
        monkeypatch.setenv("MAPBOX_ACCESS_TOKEN", "pk.mapbox-default")
        geocoder = MapboxGeocoder()
        assert geocoder._token == "pk.framework"  # type: ignore[attr-defined]

    def test_parses_forward_geocode_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A Mapbox v5 /places response maps to ``(lat, lon, relevance)``."""
        import io
        import json
        from unittest.mock import MagicMock

        from cal_resilience.portfolio.geocoder import MapboxGeocoder

        payload = {
            "features": [
                {
                    "center": [-121.4944, 38.5816],  # Mapbox returns [lon, lat]
                    "relevance": 0.93,
                }
            ]
        }
        body = io.BytesIO(json.dumps(payload).encode("utf-8"))
        fake_response = MagicMock()
        fake_response.__enter__ = MagicMock(return_value=MagicMock(read=body.read))
        fake_response.__exit__ = MagicMock(return_value=False)

        def fake_urlopen(url, timeout=None):
            return fake_response

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        geocoder = MapboxGeocoder(token="fake-token", min_delay_seconds=0)
        assert geocoder.provider_name == "mapbox"
        result = geocoder.geocode("100 First St, Sacramento, CA 95814")
        assert result is not None
        lat, lon, conf = result.latitude, result.longitude, result.confidence
        assert lat == pytest.approx(38.5816)
        assert lon == pytest.approx(-121.4944)
        assert conf == pytest.approx(0.93)

    def test_empty_features_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import io
        import json
        from unittest.mock import MagicMock

        from cal_resilience.portfolio.geocoder import MapboxGeocoder

        body = io.BytesIO(json.dumps({"features": []}).encode("utf-8"))
        fake_response = MagicMock()
        fake_response.__enter__ = MagicMock(return_value=MagicMock(read=body.read))
        fake_response.__exit__ = MagicMock(return_value=False)
        monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout=None: fake_response)
        geocoder = MapboxGeocoder(token="fake-token", min_delay_seconds=0)
        assert geocoder.geocode("somewhere unknown") is None


class _FakeGeocoder:
    """Minimal stand-in matching the Geocoder protocol."""

    def __init__(self, provider_name: str, response: tuple[float, float, float] | None) -> None:
        self.provider_name = provider_name
        self._response = response
        self.calls = 0

    def geocode(self, address: str) -> tuple[float, float, float] | None:
        self.calls += 1
        return self._response


class TestCascadeGeocoder:
    def test_first_provider_wins_when_succeeds(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        primary = _FakeGeocoder("nominatim", (37.0, -122.0, 0.9))
        fallback = _FakeGeocoder("mapbox", (38.0, -121.0, 0.8))
        cascade = CascadeGeocoder([primary, fallback])
        result = cascade.geocode("1 Main St")
        assert result == (37.0, -122.0, 0.9)
        assert primary.calls == 1
        # Fallback never called.
        assert fallback.calls == 0
        assert cascade.provider_name == "nominatim"

    def test_fallback_used_when_primary_fails(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        primary = _FakeGeocoder("nominatim", None)
        fallback = _FakeGeocoder("mapbox", (38.0, -121.0, 0.8))
        cascade = CascadeGeocoder([primary, fallback])
        result = cascade.geocode("1 Hard-To-Find Way")
        assert result == (38.0, -121.0, 0.8)
        assert primary.calls == 1
        assert fallback.calls == 1
        # The successful provider is recorded for cache labelling.
        assert cascade.provider_name == "mapbox"

    def test_returns_none_when_all_providers_fail(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        primary = _FakeGeocoder("nominatim", None)
        fallback = _FakeGeocoder("mapbox", None)
        cascade = CascadeGeocoder([primary, fallback])
        assert cascade.geocode("nowhere") is None
        assert primary.calls == 1
        assert fallback.calls == 1

    def test_initial_provider_name_composes(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        cascade = CascadeGeocoder([_FakeGeocoder("nominatim", None), _FakeGeocoder("mapbox", None)])
        # Before any successful call, the cascade's name reflects its
        # composition.
        assert cascade.provider_name == "nominatim+mapbox"

    def test_empty_list_raises(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        with pytest.raises(ValueError, match="at least one geocoder"):
            CascadeGeocoder([])


class TestGeocodeCache:
    def test_put_get_roundtrip(self, tmp_path: Path) -> None:
        cache = GeocodeCache(tmp_path / "cache.parquet")
        cache.put("1 Main St, Town, CA, 94000", 37.0, -122.0, 0.8, "nominatim")
        got = cache.get("1 Main St, Town, CA, 94000")
        assert got is not None
        result, provider = got
        assert (result.latitude, result.longitude, result.confidence) == (37.0, -122.0, 0.8)
        assert provider == "nominatim"


# --------------------------------------------------------------------------- #
# Provider-independent precision (#188)
# --------------------------------------------------------------------------- #
class TestGeocodePrecision:
    """The bug this replaces: `geocoding_confidence` carried Mapbox *relevance*
    (query-match quality) for some rows and Nominatim *importance* (Wikipedia
    notability) for others, as if they were one scale. On a real 420-facility
    cascade run, Nominatim's median was 0.00001 and Mapbox's was 1.00, with
    every coordinate correct. `df[df.geocoding_confidence > 0.5]` would have
    dropped half the portfolio and looked like a data-quality finding.
    """

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ({"addresstype": "building"}, "exact"),
            ({"addresstype": "house"}, "exact"),
            ({"addresstype": "courthouse"}, "exact"),
            ({"addresstype": "road"}, "interpolated"),
            ({"type": "residential"}, "exact"),
            ({"place_rank": 30}, "exact"),
            ({"place_rank": 26}, "interpolated"),
            ({"place_rank": 16}, "approximate"),
            ({"place_rank": "30"}, "exact"),
            ({}, "unknown"),
            ({"place_rank": None}, "unknown"),
            ({"place_rank": "not-a-number"}, "unknown"),
        ],
    )
    def test_nominatim_precision_uses_granularity_not_notability(
        self, raw: dict, expected: str
    ) -> None:
        from cal_resilience.portfolio.geocoder import _nominatim_precision

        assert _nominatim_precision(raw) == expected

    def test_a_perfectly_geocoded_building_is_exact_despite_a_near_zero_score(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The exact shape of the reported bug: 172 of 335 rows at 0.00001."""
        from cal_resilience.portfolio.geocoder import _nominatim_precision

        raw = {"importance": 0.00001, "addresstype": "building", "place_rank": 30}
        assert _nominatim_precision(raw) == "exact"

    @pytest.mark.parametrize(
        "feat,expected",
        [
            ({"place_type": ["address"], "relevance": 1.0}, "exact"),
            ({"place_type": ["poi"], "relevance": 0.95}, "exact"),
            # A weak match on an address feature is not address-level knowledge.
            ({"place_type": ["address"], "relevance": 0.4}, "interpolated"),
            ({"place_type": ["street"], "relevance": 1.0}, "interpolated"),
            ({"place_type": ["place"], "relevance": 1.0}, "approximate"),
            ({"place_type": ["postcode"], "relevance": 1.0}, "approximate"),
            ({"relevance": 1.0}, "unknown"),
            ({"place_type": ["address"], "relevance": "bad"}, "interpolated"),
        ],
    )
    def test_mapbox_precision_uses_place_type_gated_by_relevance(
        self, feat: dict, expected: str
    ) -> None:
        from cal_resilience.portfolio.geocoder import _mapbox_precision

        assert _mapbox_precision(feat) == expected

    def test_the_two_providers_land_on_a_comparable_field(self) -> None:
        """The whole point. Same building, both providers, same ordinal --
        even though the raw scores differ by five orders of magnitude."""
        from cal_resilience.portfolio.geocoder import _mapbox_precision, _nominatim_precision

        nominatim_raw = {"importance": 0.00001, "addresstype": "building"}
        mapbox_feat = {"place_type": ["address"], "relevance": 1.0}
        assert _nominatim_precision(nominatim_raw) == _mapbox_precision(mapbox_feat) == "exact"

    def test_unknown_values_never_leak_through(self) -> None:
        from cal_resilience.portfolio.geocoder import _coerce_precision

        assert _coerce_precision("exact") == "exact"
        assert _coerce_precision("EXACT") == "exact"
        assert _coerce_precision("rooftop") == "unknown"
        assert _coerce_precision(None) == "unknown"
        assert _coerce_precision(3) == "unknown"

    def test_a_bare_three_tuple_geocoder_still_works(self) -> None:
        """Third-party implementations predate GeocodeResult. They must keep
        working, and must NOT be credited with a precision they never gave."""
        from cal_resilience.portfolio.geocoder import _as_result

        got = _as_result((37.0, -122.0, 0.9))
        assert got is not None
        assert (got.latitude, got.longitude, got.confidence) == (37.0, -122.0, 0.9)
        assert got.precision == "unknown"
        assert got.basis == "unknown"
        assert _as_result(None) is None


class TestPrecisionReachesTheFacility:
    def test_geocoded_facility_carries_precision_and_basis(self, tmp_path: Path) -> None:
        from cal_resilience.portfolio.geocoder import GeocodeResult, geocode_portfolio

        class _Stub:
            provider_name = "stub"

            def geocode(self, address: str):
                return GeocodeResult(38.0, -121.0, 0.00001, "exact", "nominatim_importance")

        pf = Portfolio(
            facilities=[
                Facility(
                    bldg_id="X1",
                    bldg_name="X1",
                    address="1 Main St",
                    city="Town",
                    county="Alameda",
                )
            ]
        )
        out = geocode_portfolio(pf, geocoder=_Stub(), cache_path=tmp_path / "c.parquet")
        f = out.facilities[0]
        assert f.geocoding_precision == "exact"
        assert f.geocoding_confidence_basis == "nominatim_importance"
        assert f.geocoding_confidence == pytest.approx(0.00001)

    def test_precision_survives_the_cache_round_trip(self, tmp_path: Path) -> None:
        """A cache hit must not silently downgrade a row to 'unknown' --
        otherwise precision would depend on whether you had run before."""
        from cal_resilience.portfolio.geocoder import GeocodeResult, geocode_portfolio

        calls = {"n": 0}

        class _Stub:
            provider_name = "stub"

            def geocode(self, address: str):
                calls["n"] += 1
                return GeocodeResult(38.0, -121.0, 0.5, "interpolated", "mapbox_relevance")

        def _pf():
            return Portfolio(
                facilities=[
                    Facility(
                        bldg_id="X1",
                        bldg_name="X1",
                        address="1 Main St",
                        city="Town",
                        county="Alameda",
                    )
                ]
            )

        cache = tmp_path / "c.parquet"
        geocode_portfolio(_pf(), geocoder=_Stub(), cache_path=cache)
        out = geocode_portfolio(_pf(), geocoder=_Stub(), cache_path=cache)

        assert calls["n"] == 1, "second run should have hit the cache"
        f = out.facilities[0]
        assert f.geocoding_precision == "interpolated"
        assert f.geocoding_confidence_basis == "mapbox_relevance"

    def test_a_manual_coordinate_is_exact_and_says_the_1_0_is_assumed(self, tmp_path: Path) -> None:
        from cal_resilience.portfolio.geocoder import geocode_portfolio

        manual = tmp_path / "manual.yaml"
        manual.write_text(
            "facilities:\n  X1:\n    lat: 38.0\n    lon: -121.0\n    source: site visit\n"
        )
        pf = Portfolio(
            facilities=[
                Facility(
                    bldg_id="X1",
                    bldg_name="X1",
                    address="1 Main St",
                    city="Town",
                    county="Alameda",
                )
            ]
        )

        class _NeverCalled:
            provider_name = "never"

            def geocode(self, address: str):
                raise AssertionError("a manual override must short-circuit the geocoder")

        out = geocode_portfolio(
            pf,
            geocoder=_NeverCalled(),
            cache_path=tmp_path / "c.parquet",
            manual_coordinates_path=manual,
        )
        f = out.facilities[0]
        assert f.geocoding_precision == "exact"
        assert f.geocoding_confidence_basis == "assumed"


class TestGeocodeCacheBackCompat:
    def test_a_cache_written_before_188_still_loads(self, tmp_path: Path) -> None:
        """Otherwise the upgrade silently re-geocodes every address that was
        already resolved -- for Nominatim at 1 req/s, that is hours."""
        import pandas as pd

        path = tmp_path / "old.parquet"
        pd.DataFrame(
            [
                {
                    "address_hash": GeocodeCache._hash("1 Main St, Town, CA"),
                    "address": "1 Main St, Town, CA",
                    "latitude": 37.0,
                    "longitude": -122.0,
                    "confidence": 0.8,
                    "provider": "nominatim",
                }
            ]
        ).to_parquet(path, index=False)

        hit = GeocodeCache(path).get("1 Main St, Town, CA")
        assert hit is not None
        result, provider = hit
        assert (result.latitude, result.longitude) == (37.0, -122.0)
        assert provider == "nominatim"
        assert result.precision == "unknown"
        assert result.basis == "unknown"


class TestFacilityWithoutAddress:
    """A facility kept by the loader with no address (#93)."""

    @staticmethod
    def _no_address() -> Portfolio:
        return Portfolio(
            facilities=[
                Facility(
                    bldg_id="NA-1",
                    bldg_name="No address",
                    address="",
                    city="Fresno",
                    county="Fresno",
                )
            ]
        )

    def test_is_placed_from_manual_coordinates(self, tmp_path: Path) -> None:
        manual_path = tmp_path / "manual.yaml"
        manual_path.write_text(
            "facilities:\n  NA-1:\n    lat: 36.74\n    lon: -119.79\n    source: 'city centre'\n"
        )
        geocoder = _StaticGeocoder({})
        result = geocode_portfolio(
            self._no_address(),
            geocoder,
            cache_path=tmp_path / "cache.parquet",
            manual_coordinates_path=manual_path,
            progress=False,
        )
        f = next(iter(result))
        assert f.latitude == pytest.approx(36.74)
        assert geocoder.calls == []

    def test_is_not_geocoded_from_the_bare_city(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Without a manual entry it is reported, not placed at the city centre."""
        geocoder = _StaticGeocoder({"Fresno, CA": (36.74, -119.79, 0.9)})
        with caplog.at_level("WARNING", logger="cal_resilience.portfolio.geocoder"):
            result = geocode_portfolio(
                self._no_address(),
                geocoder,
                cache_path=tmp_path / "cache.parquet",
                manual_coordinates_path=None,
                progress=False,
            )
        f = next(iter(result))
        assert f.latitude is None
        assert geocoder.calls == []
        assert any("NA-1" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# California bounds (#95)
# --------------------------------------------------------------------------- #
_NEBRASKA = (41.0, -99.0, 0.44)
_SACRAMENTO = (38.58, -121.49, 0.9)


class TestCaliforniaBounds:
    def test_box_contains_california_and_not_another_state(self) -> None:
        from cal_resilience.portfolio.geocoder import CALIFORNIA_BOUNDS

        assert CALIFORNIA_BOUNDS.contains(38.58, -121.49)  # Sacramento
        assert CALIFORNIA_BOUNDS.contains(32.72, -117.16)  # San Diego
        assert CALIFORNIA_BOUNDS.contains(41.75, -124.20)  # Crescent City
        assert not CALIFORNIA_BOUNDS.contains(*_NEBRASKA[:2])

    def test_cascade_falls_through_an_out_of_state_result(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        wrong = _FakeGeocoder("first", _NEBRASKA)
        right = _FakeGeocoder("second", _SACRAMENTO)
        cascade = CascadeGeocoder([wrong, right])
        assert cascade.geocode("x") == _SACRAMENTO
        assert cascade.provider_name == "second"

    def test_cascade_returns_none_when_every_result_is_out_of_state(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        cascade = CascadeGeocoder(
            [_FakeGeocoder("first", None), _FakeGeocoder("second", _NEBRASKA)]
        )
        assert cascade.geocode("x") is None

    def test_cascade_bounds_can_be_switched_off(self) -> None:
        from cal_resilience.portfolio.geocoder import CascadeGeocoder

        cascade = CascadeGeocoder([_FakeGeocoder("only", _NEBRASKA)], bounds=None)
        assert cascade.geocode("x") == _NEBRASKA

    def test_portfolio_rejects_and_does_not_cache_an_out_of_state_result(
        self, mini_portfolio: Portfolio, tmp_path: Path
    ) -> None:
        cache_path = tmp_path / "cache.parquet"
        geocoder = _StaticGeocoder({"3 Gamma Ct, Gammadale, CA": _NEBRASKA})
        result = geocode_portfolio(
            mini_portfolio,
            geocoder,
            cache_path=cache_path,
            manual_coordinates_path=None,
            progress=False,
        )
        assert {f.bldg_id: f for f in result}["CCC-1"].latitude is None
        assert GeocodeCache(cache_path).get("3 Gamma Ct, Gammadale, CA") is None

    def test_portfolio_ignores_an_out_of_state_cached_result(
        self, mini_portfolio: Portfolio, tmp_path: Path
    ) -> None:
        """A wrong point already in a cache from before the check is not reused."""
        cache_path = tmp_path / "cache.parquet"
        seed = GeocodeCache(cache_path)
        seed.put("3 Gamma Ct, Gammadale, CA", *_NEBRASKA, "mapbox")
        seed.save()
        geocoder = _StaticGeocoder({"3 Gamma Ct, Gammadale, CA": _SACRAMENTO})
        result = geocode_portfolio(
            mini_portfolio,
            geocoder,
            cache_path=cache_path,
            manual_coordinates_path=None,
            progress=False,
        )
        f = {f.bldg_id: f for f in result}["CCC-1"]
        assert f.latitude == pytest.approx(_SACRAMENTO[0])
        assert "3 Gamma Ct, Gammadale, CA" in geocoder.calls

    def test_nominatim_searches_inside_the_bounds(self) -> None:
        from unittest.mock import MagicMock

        from cal_resilience.portfolio.geocoder import NominatimGeocoder

        geocoder = NominatimGeocoder(min_delay_seconds=0)
        geocoder._client = MagicMock()  # type: ignore[attr-defined]
        geocoder._client.geocode.return_value = None  # type: ignore[attr-defined]
        geocoder.geocode("1 Main St, Fresno, CA")
        kwargs = geocoder._client.geocode.call_args.kwargs  # type: ignore[attr-defined]
        assert kwargs["bounded"] is True
        assert kwargs["country_codes"] == "us"
        assert kwargs["viewbox"] == [(42.1, -124.6), (32.4, -114.0)]

    def test_mapbox_searches_inside_the_bounds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import io
        import json
        from unittest.mock import MagicMock

        from cal_resilience.portfolio.geocoder import MapboxGeocoder

        seen: list[str] = []
        body = io.BytesIO(json.dumps({"features": []}).encode("utf-8"))
        fake_response = MagicMock()
        fake_response.__enter__ = MagicMock(return_value=MagicMock(read=body.read))
        fake_response.__exit__ = MagicMock(return_value=False)

        def fake_urlopen(url, timeout=None):
            seen.append(url)
            return fake_response

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        MapboxGeocoder(token="fake-token", min_delay_seconds=0).geocode("1 Main St, Fresno, CA")
        assert "bbox=-124.6%2C32.4%2C-114.0%2C42.1" in seen[0]
