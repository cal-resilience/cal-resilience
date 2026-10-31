"""The GeoJSON export must be styleable by GIS tools (statewide run 008).

The statewide export carried risk as a NESTED object::

    "risk": {"drought": "high", "wildfire": "high", ...}

GeoJSON permits that, and no map can use it. Leaflet and Mapbox filter
expressions, QGIS categorized styling and every vector-tile pipeline address a
property by a single key -- ``["get", "risk_wildfire"]`` works, ``risk.wildfire``
does not. A 26,206-feature export that nothing can colour is data, not a
deliverable.

Both forms are written. The nested one stays for whatever already reads it;
silently changing the shape of a published export is its own failure.
"""

from __future__ import annotations

import json
from pathlib import Path

from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment
from cal_resilience.portfolio.schema import Facility


def _facility(bldg_id: str, lat: float = 34.05, lon: float = -118.25) -> Facility:
    return Facility(
        bldg_id=bldg_id,
        bldg_name=f"Building {bldg_id}",
        address="1 Test Way",
        city="Testville",
        county="Los Angeles",
        latitude=lat,
        longitude=lon,
    )


def _assessment() -> PortfolioAssessment:
    """Two facilities, several hazards, including an NA and a hazard id with an
    underscore -- the shape that produces `risk_water_supply_drought`."""
    fa1 = FacilityAssessment(
        facility=_facility("LA-1"),
        hazard_results=[],
        leed_row={
            "drought": {"risk": "high"},
            "wildfire": {"risk": "medium"},
            "water_supply_drought": {"risk": "low"},
        },
    )
    fa2 = FacilityAssessment(
        facility=_facility("SD-1", 32.7, -117.1),
        hazard_results=[],
        leed_row={
            "drought": {"risk": "high"},
            "wildfire": {"risk": "NA"},
            "water_supply_drought": {"risk": "NA"},
        },
    )
    return PortfolioAssessment(facilities=[fa1, fa2], scenario="ssp370", horizons=[])


def _load(path: Path) -> dict:
    with path.open() as fh:
        return json.load(fh)


class TestFlatRiskKeys:
    def test_every_hazard_gets_a_flat_key(self, tmp_path) -> None:
        out = _assessment().to_geojson(tmp_path / "p.geojson")
        props = _load(out)["features"][0]["properties"]
        assert props["risk_drought"] == "high"
        assert props["risk_wildfire"] == "medium"
        assert props["risk_water_supply_drought"] == "low"

    def test_flat_and_nested_never_disagree(self, tmp_path) -> None:
        """Two representations of one value is a divergence hazard. Derive one
        from the other and assert they match, rather than trusting it."""
        out = _assessment().to_geojson(tmp_path / "p.geojson")
        for feature in _load(out)["features"]:
            props = feature["properties"]
            for hazard_id, value in props["risk"].items():
                assert props[f"risk_{hazard_id}"] == value

    def test_the_nested_form_is_kept(self, tmp_path) -> None:
        """Callers that already read `risk` must not break."""
        out = _assessment().to_geojson(tmp_path / "p.geojson")
        assert isinstance(_load(out)["features"][0]["properties"]["risk"], dict)

    def test_na_is_carried_through_not_dropped(self, tmp_path) -> None:
        """An unassessed hazard must remain visible as NA. A missing key would
        render as 'no data' styling that is indistinguishable from a facility
        the export never covered."""
        out = _assessment().to_geojson(tmp_path / "p.geojson")
        sd = next(f for f in _load(out)["features"] if f["properties"]["bldg_id"] == "SD-1")
        assert sd["properties"]["risk_wildfire"] == "NA"

    def test_flat_keys_are_scalars(self, tmp_path) -> None:
        """A styling expression cannot read a dict or a list. If a flat key is
        ever assigned a container, the export is silently unstyleable again."""
        out = _assessment().to_geojson(tmp_path / "p.geojson")
        for feature in _load(out)["features"]:
            for key, value in feature["properties"].items():
                if key.startswith("risk_"):
                    assert isinstance(
                        value, (str, int, float, type(None))
                    ), f"{key} is {type(value).__name__}; styling needs a scalar"

    def test_geometry_is_a_point_with_lon_lat_order(self, tmp_path) -> None:
        """GeoJSON is x,y -- longitude first. Reversed coordinates put a
        California portfolio in the Indian Ocean, and it is the single most
        common way a working export renders as an empty map."""
        out = _assessment().to_geojson(tmp_path / "p.geojson")
        geom = _load(out)["features"][0]["geometry"]
        assert geom["type"] == "Point"
        lon, lat = geom["coordinates"]
        assert -125 < lon < -114, "longitude out of California range"
        assert 32 < lat < 43, "latitude out of California range"
