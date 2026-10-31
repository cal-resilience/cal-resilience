"""California Title 24 climate zones used by cal-resilience EPW generation.

Per proposal 0003 v2 the v0.1.x deliverable covers all 16 Title 24
climate zones across 64 reference and secondary cities. The registry is
keyed by ``zone_id`` and maps to a *list* of cities (each a
:class:`T24ClimateZone`) so a zone can carry multiple cities — CZ 3
has both Oakland and San Francisco as reference cities per the CEC
Building Climate Zones guide.

As of step 5 of the v0.1.x EPW track (2026-05-25) the registry
covers the full 64-city CEC canonical scope plus one cal-resilience
extension:

  - 17 reference entries (one per zone except CZ 3 which has two:
    Oakland and San Francisco)
  - 47 secondary entries (three per zone except CZ 3 which has two,
    and CZ 9 which has three: Pasadena, Burbank, Pomona)
  - 1 extension entry (Sacramento in CZ 12, anchored to the v0.1
    prototype's CZ 12 station for state-facility coverage outside
    the CEC published scope)

Total: 65 entries spanning all 16 Title 24 climate zones. Default
pipeline output: 65 cities x 3 horizons = 195 EPWs (SSP3-7.0 primary).

Per Decision 7 (proposal 0003 v2 addendum), each entry's
latitude / longitude / elevation_m / station_name are the NREL TMY3
station's published values (not the city centroid). The
``city_name`` is the human-search label. ``tmy3_station_code``
links each entry to its NREL TMY3 reference file at the same
station — every cal-resilience EPW is directly comparable to a
canonical TMY3 reference for the same station.

The optional ``sample_latitude / sample_longitude / sample_elevation_m``
fields (issue #48) decouple the WRF *sampling* coordinate from that
station: for complex-terrain secondary sites the snapped station is a poor
place to sample the WRF grid (a mis-placed, wrong-elevation cell), so the
pipeline samples WRF at the true town coordinate when these are set while
the station keeps its header / HDD-CDD role. When unset (reference airports
and valley sites where station ≈ town) the station coordinate is also the
sampling coordinate, so behaviour is unchanged.

A handful of mountain and edge-of-domain cities snap >30 km from
their nearest TMY3 station (Hetch Hetchy -> Merced at 97.9 km,
Mount Shasta -> Montague at 53.8 km, Fort Bragg -> Ukiah at 62.7 km,
etc.). Snap distance is flagged in inline comments on each affected
entry; step 6 (EPW validators) will surface it in the EPW COMMENTS
header so downstream readers see the methodology caveat at the
data-product level.

Per-city stations follow the **nearest TMY3 station** convention
(proposal 0003 v2 addendum, decision 1) so every cal-resilience
EPW has a directly-comparable NREL TMY3 reference. The
``tmy3_station_code`` field carries the 6-digit USAF/WBAN station
identifier that prefixes the NREL TMY3 file name
(e.g. ``724930_TY.epw`` for Oakland Intl).

See :doc:`/methods/tmy_methodology` (the methodology document) for
the full Title-24 framing rationale and the WeatherShift
comparison.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class T24ClimateZone(BaseModel):
    """A California Title 24 climate zone descriptor.

    Carries the zone identity plus the canonical weather-station
    record used as the climate reference point. Each city in a zone
    is one ``T24ClimateZone`` instance — zones with multiple cities
    (CZ 3 = Oakland + San Francisco + Half Moon Bay + Redwood City)
    have multiple instances at the same ``zone_id``.
    """

    model_config = ConfigDict(frozen=True)

    zone_id: int = Field(..., ge=1, le=16, description="Title 24 climate zone (1-16)")
    zone_label: str = Field(..., description="Display label, e.g. 'CZ 3'")
    city_name: str = Field(..., description="Representative city name")
    station_name: str = Field(..., description="Long station name")
    station_iata: str | None = Field(
        None,
        description=(
            "3-letter IATA airport code, when the TMY3 station is at an "
            "airport with one. None for stations without an IATA (rural "
            "AWOS sites, military fields with no civil aviation designator)."
        ),
    )
    latitude: float = Field(..., ge=32.0, le=42.5)
    longitude: float = Field(..., ge=-125.0, le=-113.0)
    elevation_m: float = Field(..., description="Station elevation in metres")
    state: str = "CA"
    tier: Literal["reference", "secondary", "extension"] = Field(
        "reference",
        description=(
            "Where this city sits relative to the CEC Building Climate "
            "Zones guide:\n"
            "  - 'reference': primary CEC reference city for its zone "
            "(one per zone, except CZ 3 which has two: Oakland and SF).\n"
            "  - 'secondary': CEC secondary city for the zone "
            "(three per zone, except CZ 3 which has two).\n"
            "  - 'extension': cal-resilience addition outside the CEC "
            "canonical 64-city scope. Used for cities with significant "
            "California state-facility presence that are not in the "
            "published CEC list (Sacramento is the v0.1.x example: "
            "geographically in CZ 12, used as the v0.1-prototype CZ 12 "
            "anchor, and hosts a large share of state facilities)."
        ),
    )
    tmy3_station_code: str | None = Field(
        None,
        description=(
            "6-digit USAF/WBAN station identifier (e.g. '724930' for "
            "Oakland Intl) of the nearest NREL TMY3 station. The TMY3 "
            "file name is '<code>_TY.epw'. None if no TMY3 station is "
            "co-located, in which case cal-resilience EPWs at this site "
            "have no directly-comparable NREL TMY3 reference."
        ),
    )
    snap_distance_km: float | None = Field(
        None,
        ge=0.0,
        description=(
            "Haversine distance in km from the canonical CEC city "
            "centroid to the snapped TMY3 station whose coords are in "
            "this entry's latitude / longitude. Zero (or None) when the "
            "city has no offset from its station (the v0.1 reference "
            "airports all coincide). The EPW writer surfaces this in "
            "the COMMENTS header when it exceeds the methodology-doc "
            "threshold (currently 10 km) so downstream readers see the "
            "'nearest TMY3 reference is X km away' caveat at the data-"
            "product level per Decision 7 in the proposal 0003 v2 "
            "addendum."
        ),
    )
    # --- WRF sampling coordinate (issue #48) -------------------------------
    # latitude/longitude above are the *TMY3 bias-anchor station* — the right
    # reference for HDD/CDD validation and the EPW header. But for
    # complex-terrain secondary sites the snapped station can be tens of km
    # away and at a very different elevation than the town the entry names, so
    # sampling the WRF grid *at the station* pulls a mis-placed grid cell
    # (issue #48: Grass Valley/Sierra City both landed on the shared Blue
    # Canyon cell at 1609 m; Hetch Hetchy on the Merced valley floor). The
    # sample_* fields below decouple the WRF *sampling* point from the station:
    # the pipeline samples WRF at (sample_latitude, sample_longitude) when set,
    # while the station keeps its header / HDD-CDD role. None = station is also
    # the sampling point (station == town; the v0.1 default for reference
    # airports and valley sites).
    sample_latitude: float | None = Field(
        None,
        ge=32.0,
        le=42.5,
        description="WRF sampling latitude (true town/site); see class note.",
    )
    sample_longitude: float | None = Field(
        None,
        ge=-125.0,
        le=-113.0,
        description="WRF sampling longitude (true town/site); see class note.",
    )
    sample_elevation_m: float | None = Field(
        None,
        description=(
            "True ground elevation (m) at the sampling coordinate. None falls "
            "back to the station elevation_m."
        ),
    )
    sample_coord_source: str | None = Field(
        None,
        description=(
            "Provenance of sample_latitude/longitude/elevation_m, e.g. "
            "'Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation "
            "USGS EPQS 3DEP'. Recorded so the coordinate is auditable."
        ),
    )
    wrf_cell_elevation_m: float | None = Field(
        None,
        description=(
            "Model-terrain (orography/HGT) elevation of the WRF nearest cell "
            "actually sampled, when known from a single-point HGT lookup. "
            "Enables the optional complex-terrain lapse-rate correction "
            "(see cal_resilience.weather_library.tmy.lapse_rate_adjust). None "
            "means unknown -> the correction is skipped. See issue #48. Two "
            "documented complex-terrain known limitations where re-sampling "
            "does not fix the absolute baseline: Bishop (station == town yet "
            "warm-biased, an Owens-Valley representation issue) and Sierra City "
            "(town-cell still lands on higher Sierra Buttes terrain, cold-biased)."
        ),
    )

    @property
    def file_slug(self) -> str:
        """Slug used in EPW filenames, e.g. 'cz03_oakland'."""
        city_slug = self.city_name.lower().replace(" ", "_").replace("-", "_")
        return f"cz{self.zone_id:02d}_{city_slug}"

    @property
    def wrf_sample_latitude(self) -> float:
        """Latitude the WRF grid is sampled at (town if set, else station)."""
        return self.sample_latitude if self.sample_latitude is not None else self.latitude

    @property
    def wrf_sample_longitude(self) -> float:
        """Longitude the WRF grid is sampled at (town if set, else station)."""
        return self.sample_longitude if self.sample_longitude is not None else self.longitude

    @property
    def wrf_sample_elevation_m(self) -> float:
        """True elevation at the sampling coordinate (town if set, else station)."""
        return self.sample_elevation_m if self.sample_elevation_m is not None else self.elevation_m


T24_ZONES_V0_1: dict[int, list[T24ClimateZone]] = {
    1: [
        T24ClimateZone(
            zone_id=1,
            zone_label="CZ 1",
            city_name="Eureka",
            station_name="Arcata Airport",
            station_iata="ACV",
            latitude=40.983,
            longitude=-124.1,
            elevation_m=62.0,
            tier="reference",
            tmy3_station_code="725945",
            snap_distance_km=22.05,
        ),
        T24ClimateZone(  # snaps 55.5 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=1,
            zone_label="CZ 1",
            city_name="Scotia",
            station_name="Arcata Airport",
            station_iata="ACV",
            latitude=40.983,
            longitude=-124.1,
            elevation_m=62.0,
            tier="secondary",
            tmy3_station_code="725945",
            snap_distance_km=55.47,
        ),
        T24ClimateZone(  # snaps 32.3 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=1,
            zone_label="CZ 1",
            city_name="Klamath",
            station_name="Crescent City FAA AI",
            station_iata="CEC",
            latitude=41.783,
            longitude=-124.233,
            elevation_m=17.0,
            tier="secondary",
            tmy3_station_code="725946",
            snap_distance_km=32.26,
        ),
        T24ClimateZone(  # snaps 62.7 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=1,
            zone_label="CZ 1",
            city_name="Fort Bragg",
            station_name="Ukiah Municipal AP",
            station_iata="UKI",
            latitude=39.133,
            longitude=-123.2,
            elevation_m=189.0,
            tier="secondary",
            tmy3_station_code="725905",
            snap_distance_km=62.66,
        ),
    ],
    2: [
        T24ClimateZone(
            zone_id=2,
            zone_label="CZ 2",
            city_name="Napa",
            station_name="Napa County Airport",
            station_iata="APC",
            latitude=38.217,
            longitude=-122.283,
            elevation_m=10.0,
            tier="reference",
            tmy3_station_code="724955",
            snap_distance_km=9.08,
        ),
        T24ClimateZone(
            zone_id=2,
            zone_label="CZ 2",
            city_name="Ukiah",
            station_name="Ukiah Municipal AP",
            station_iata="UKI",
            latitude=39.133,
            longitude=-123.2,
            elevation_m=189.0,
            tier="secondary",
            tmy3_station_code="725905",
            snap_distance_km=2.01,
        ),
        T24ClimateZone(  # snaps 33.8 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=2,
            zone_label="CZ 2",
            city_name="Willits",
            station_name="Ukiah Municipal AP",
            station_iata="UKI",
            latitude=39.133,
            longitude=-123.2,
            elevation_m=189.0,
            tier="secondary",
            tmy3_station_code="725905",
            snap_distance_km=33.8,
        ),
        T24ClimateZone(  # snaps 34.7 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=2,
            zone_label="CZ 2",
            city_name="San Rafael",
            station_name="Napa CO. Airport",
            station_iata="APC",
            latitude=38.217,
            longitude=-122.283,
            elevation_m=10.0,
            tier="secondary",
            tmy3_station_code="724955",
            snap_distance_km=34.67,
        ),
    ],
    3: [
        T24ClimateZone(
            zone_id=3,
            zone_label="CZ 3",
            city_name="Oakland",
            station_name="Oakland Metropolitan Airport",
            station_iata="OAK",
            latitude=37.717,
            longitude=-122.217,
            elevation_m=2.0,
            tier="reference",
            tmy3_station_code="724930",
            snap_distance_km=10.89,
        ),
        T24ClimateZone(
            zone_id=3,
            zone_label="CZ 3",
            city_name="San Francisco",
            station_name="San Francisco International Airport",
            station_iata="SFO",
            latitude=37.617,
            longitude=-122.4,
            elevation_m=2.0,
            tier="reference",
            tmy3_station_code="724940",
            snap_distance_km=18.12,
        ),
        T24ClimateZone(
            zone_id=3,
            zone_label="CZ 3",
            city_name="Half Moon Bay",
            station_name="San Francisco Intl AP",
            station_iata="SFO",
            latitude=37.617,
            longitude=-122.4,
            elevation_m=2.0,
            tier="secondary",
            tmy3_station_code="724940",
            snap_distance_km=17.25,
        ),
        T24ClimateZone(
            zone_id=3,
            zone_label="CZ 3",
            city_name="Redwood City",
            station_name="Mountain View Moffett Fld NAS",
            station_iata="NUQ",
            latitude=37.4,
            longitude=-122.05,
            elevation_m=12.0,
            tier="secondary",
            tmy3_station_code="745090",
            snap_distance_km=18.75,
        ),
    ],
    4: [
        T24ClimateZone(
            zone_id=4,
            zone_label="CZ 4",
            city_name="San Jose",
            station_name="San Jose International Airport",
            station_iata="SJC",
            latitude=37.367,
            longitude=-121.933,
            elevation_m=16.0,
            tier="reference",
            tmy3_station_code="724945",
            snap_distance_km=5.08,
        ),
        T24ClimateZone(  # snaps 37.9 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=4,
            zone_label="CZ 4",
            city_name="Gilroy",
            station_name="Salinas Municipal AP",
            station_iata="SNS",
            latitude=36.667,
            longitude=-121.6,
            elevation_m=21.0,
            tier="secondary",
            tmy3_station_code="724917",
            snap_distance_km=37.89,
        ),
        T24ClimateZone(
            zone_id=4,
            zone_label="CZ 4",
            city_name="Sunnyvale",
            station_name="Mountain View Moffett Fld NAS",
            station_iata="NUQ",
            latitude=37.4,
            longitude=-122.05,
            elevation_m=12.0,
            tier="secondary",
            tmy3_station_code="745090",
            snap_distance_km=3.14,
        ),
        T24ClimateZone(
            zone_id=4,
            zone_label="CZ 4",
            city_name="Paso Robles",
            station_name="Paso Robles Municipal Arpt",
            station_iata="PRB",
            latitude=35.667,
            longitude=-120.633,
            elevation_m=244.0,
            tier="secondary",
            tmy3_station_code="723965",
            snap_distance_km=6.67,
        ),
    ],
    5: [
        T24ClimateZone(
            zone_id=5,
            zone_label="CZ 5",
            city_name="Santa Maria",
            station_name="Santa Maria Public Airport",
            station_iata="SMX",
            latitude=34.917,
            longitude=-120.467,
            elevation_m=77.0,
            tier="reference",
            tmy3_station_code="723940",
            snap_distance_km=4.91,
        ),
        T24ClimateZone(
            zone_id=5,
            zone_label="CZ 5",
            city_name="San Luis Obispo",
            station_name="San Luis CO Rgnl",
            station_iata="SBP",
            latitude=35.233,
            longitude=-120.633,
            elevation_m=66.0,
            tier="secondary",
            tmy3_station_code="722897",
            snap_distance_km=5.88,
        ),
        T24ClimateZone(
            zone_id=5,
            zone_label="CZ 5",
            city_name="Lompoc",
            station_name="Lompoc (AWOS)",
            station_iata="LPC",
            latitude=34.667,
            longitude=-120.467,
            elevation_m=27.0,
            tier="secondary",
            tmy3_station_code="722895",
            snap_distance_km=3.38,
        ),
        T24ClimateZone(
            zone_id=5,
            zone_label="CZ 5",
            city_name="Pismo Beach",
            station_name="San Luis CO Rgnl",
            station_iata="SBP",
            latitude=35.233,
            longitude=-120.633,
            elevation_m=66.0,
            tier="secondary",
            tmy3_station_code="722897",
            snap_distance_km=10.3,
        ),
    ],
    6: [
        T24ClimateZone(
            zone_id=6,
            zone_label="CZ 6",
            city_name="LAX",
            station_name="Los Angeles International Airport",
            station_iata="LAX",
            latitude=33.933,
            longitude=-118.4,
            elevation_m=30.0,
            tier="reference",
            tmy3_station_code="722950",
            snap_distance_km=1.29,
        ),
        T24ClimateZone(
            zone_id=6,
            zone_label="CZ 6",
            city_name="Santa Barbara",
            station_name="Santa Barbara Municipal AP",
            station_iata="SBA",
            latitude=34.433,
            longitude=-119.85,
            elevation_m=3.0,
            tier="secondary",
            tmy3_station_code="723925",
            snap_distance_km=13.49,
        ),
        T24ClimateZone(
            zone_id=6,
            zone_label="CZ 6",
            city_name="Long Beach",
            station_name="Long Beach Daugherty Fld",
            station_iata="LGB",
            latitude=33.833,
            longitude=-118.167,
            elevation_m=8.0,
            tier="secondary",
            tmy3_station_code="722970",
            snap_distance_km=7.5,
        ),
        T24ClimateZone(
            zone_id=6,
            zone_label="CZ 6",
            city_name="Torrance",
            station_name="Jack Northrop Fld H",
            station_iata="HHR",
            latitude=33.917,
            longitude=-118.333,
            elevation_m=21.0,
            tier="secondary",
            tmy3_station_code="722956",
            snap_distance_km=8.91,
        ),
    ],
    7: [
        T24ClimateZone(
            zone_id=7,
            zone_label="CZ 7",
            city_name="San Diego",
            station_name="San Diego Lindbergh Field",
            station_iata="SAN",
            latitude=32.733,
            longitude=-117.167,
            elevation_m=4.0,
            tier="reference",
            tmy3_station_code="722900",
            snap_distance_km=2.25,
        ),
        T24ClimateZone(
            zone_id=7,
            zone_label="CZ 7",
            city_name="Oceanside",
            station_name="Carlsbad/Palomar",
            station_iata="CRQ",
            latitude=33.133,
            longitude=-117.283,
            elevation_m=100.0,
            tier="secondary",
            tmy3_station_code="722927",
            snap_distance_km=11.39,
        ),
        T24ClimateZone(
            zone_id=7,
            zone_label="CZ 7",
            city_name="Chula Vista",
            station_name="Chula Vista Brown Field NAAS",
            station_iata=None,
            latitude=32.583,
            longitude=-116.983,
            elevation_m=159.0,
            tier="secondary",
            tmy3_station_code="722904",
            snap_distance_km=11.16,
        ),
        T24ClimateZone(
            zone_id=7,
            zone_label="CZ 7",
            city_name="La Mesa",
            station_name="San Diego/Montgomery",
            station_iata="MYF",
            latitude=32.817,
            longitude=-117.133,
            elevation_m=129.0,
            tier="secondary",
            tmy3_station_code="722903",
            snap_distance_km=11.91,
        ),
    ],
    8: [
        T24ClimateZone(
            zone_id=8,
            zone_label="CZ 8",
            city_name="Long Beach",
            station_name="Long Beach Daugherty Field",
            station_iata="LGB",
            latitude=33.833,
            longitude=-118.167,
            elevation_m=8.0,
            tier="reference",
            tmy3_station_code="722970",
            snap_distance_km=7.5,
        ),
        T24ClimateZone(
            zone_id=8,
            zone_label="CZ 8",
            city_name="Anaheim",
            station_name="Fullerton Municipal",
            station_iata="FUL",
            latitude=33.867,
            longitude=-117.983,
            elevation_m=29.0,
            tier="secondary",
            tmy3_station_code="722976",
            snap_distance_km=7.45,
        ),
        T24ClimateZone(
            zone_id=8,
            zone_label="CZ 8",
            city_name="Tustin",
            station_name="Santa Ana John Wayne AP",
            station_iata="SNA",
            latitude=33.683,
            longitude=-117.867,
            elevation_m=16.0,
            tier="secondary",
            tmy3_station_code="722977",
            snap_distance_km=7.7,
        ),
        T24ClimateZone(
            zone_id=8,
            zone_label="CZ 8",
            city_name="El Toro",
            station_name="Santa Ana John Wayne AP",
            station_iata="SNA",
            latitude=33.683,
            longitude=-117.867,
            elevation_m=16.0,
            tier="secondary",
            tmy3_station_code="722977",
            snap_distance_km=17.07,
        ),
    ],
    9: [
        T24ClimateZone(
            zone_id=9,
            zone_label="CZ 9",
            city_name="LA Civic Center",
            station_name="Jack Northrop Field (Hawthorne Municipal)",
            station_iata="HHR",
            latitude=33.917,
            longitude=-118.333,
            elevation_m=21.0,
            tier="reference",
            tmy3_station_code="722956",
            snap_distance_km=17.25,
        ),
        T24ClimateZone(
            zone_id=9,
            zone_label="CZ 9",
            city_name="Burbank",
            station_name="Burbank-Glendale-Pasadena AP",
            station_iata="BUR",
            latitude=34.2,
            longitude=-118.35,
            elevation_m=226.0,
            tier="secondary",
            tmy3_station_code="722880",
            snap_distance_km=4.34,
        ),
        T24ClimateZone(
            zone_id=9,
            zone_label="CZ 9",
            city_name="Pasadena",
            station_name="Burbank-Glendale-Pasadena AP",
            station_iata="BUR",
            latitude=34.2,
            longitude=-118.35,
            elevation_m=226.0,
            tier="secondary",
            tmy3_station_code="722880",
            snap_distance_km=19.32,
        ),
        T24ClimateZone(
            zone_id=9,
            zone_label="CZ 9",
            city_name="Pomona",
            station_name="Chino Airport",
            station_iata="CNO",
            latitude=33.967,
            longitude=-117.633,
            elevation_m=198.0,
            tier="secondary",
            tmy3_station_code="722899",
            snap_distance_km=14.79,
        ),
    ],
    10: [
        T24ClimateZone(
            zone_id=10,
            zone_label="CZ 10",
            city_name="Riverside",
            station_name="Riverside Municipal Airport",
            station_iata="RAL",
            latitude=33.95,
            longitude=-117.45,
            elevation_m=256.0,
            tier="reference",
            tmy3_station_code="722869",
            snap_distance_km=7.86,
        ),
        T24ClimateZone(
            zone_id=10,
            zone_label="CZ 10",
            city_name="Redlands",
            station_name="March AFB",
            station_iata=None,
            latitude=33.9,
            longitude=-117.25,
            elevation_m=462.0,
            tier="secondary",
            tmy3_station_code="722860",
            snap_distance_km=18.38,
        ),
        T24ClimateZone(
            zone_id=10,
            zone_label="CZ 10",
            city_name="El Cajon",
            station_name="San Diego/Montgomery",
            station_iata="MYF",
            latitude=32.817,
            longitude=-117.133,
            elevation_m=129.0,
            tier="secondary",
            tmy3_station_code="722903",
            snap_distance_km=16.14,
        ),
        T24ClimateZone(
            zone_id=10,
            zone_label="CZ 10",
            city_name="San Bernardino",
            station_name="Riverside Muni",
            station_iata="RAL",
            latitude=33.95,
            longitude=-117.45,
            elevation_m=256.0,
            tier="secondary",
            tmy3_station_code="722869",
            snap_distance_km=22.69,
        ),
    ],
    11: [
        T24ClimateZone(
            zone_id=11,
            zone_label="CZ 11",
            city_name="Red Bluff",
            station_name="Red Bluff Municipal Airport",
            station_iata="RBL",
            latitude=40.15,
            longitude=-122.25,
            elevation_m=106.0,
            tier="reference",
            tmy3_station_code="725910",
            snap_distance_km=3.25,
            sample_latitude=40.1766,
            sample_longitude=-122.2341,
            sample_elevation_m=93.5,
            sample_coord_source="Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation USGS EPQS 3DEP",
        ),
        T24ClimateZone(  # snaps 40.5 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=11,
            zone_label="CZ 11",
            city_name="Auburn",
            station_name="Beale AFB",
            station_iata=None,
            latitude=39.133,
            longitude=-121.433,
            elevation_m=38.0,
            tier="secondary",
            tmy3_station_code="724837",
            snap_distance_km=40.51,
            sample_latitude=38.8969,
            sample_longitude=-121.0759,
            sample_elevation_m=376.2,
            sample_coord_source="Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation USGS EPQS 3DEP",
        ),
        T24ClimateZone(  # snaps 31.0 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=11,
            zone_label="CZ 11",
            city_name="Grass Valley",
            station_name="Blue Canyon AP",
            station_iata="BLU",
            latitude=39.3,
            longitude=-120.717,
            elevation_m=1609.0,
            tier="secondary",
            tmy3_station_code="725845",
            snap_distance_km=31.04,
            sample_latitude=39.2191,
            sample_longitude=-121.0621,
            sample_elevation_m=738.1,
            sample_coord_source="Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation USGS EPQS 3DEP",
        ),
        T24ClimateZone(
            zone_id=11,
            zone_label="CZ 11",
            city_name="Marysville",
            station_name="Yuba CO",
            station_iata="MYV",
            latitude=39.1,
            longitude=-121.567,
            elevation_m=19.0,
            tier="secondary",
            tmy3_station_code="724838",
            snap_distance_km=4.84,
            sample_latitude=39.1405,
            sample_longitude=-121.5875,
            sample_elevation_m=19.4,
            sample_coord_source="Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation USGS EPQS 3DEP",
        ),
    ],
    12: [
        T24ClimateZone(
            zone_id=12,
            zone_label="CZ 12",
            city_name="Stockton",
            station_name="Stockton Metropolitan Airport",
            station_iata="SCK",
            latitude=37.9,
            longitude=-121.233,
            elevation_m=7.0,
            tier="reference",
            tmy3_station_code="724920",
            snap_distance_km=7.63,
        ),
        T24ClimateZone(
            zone_id=12,
            zone_label="CZ 12",
            city_name="Sacramento",
            station_name="Sacramento Executive Airport",
            station_iata="SAC",
            latitude=38.5,
            longitude=-121.5,
            elevation_m=5.0,
            tier="extension",
            tmy3_station_code="724830",
            snap_distance_km=9.09,
        ),
        T24ClimateZone(
            zone_id=12,
            zone_label="CZ 12",
            city_name="Merced",
            station_name="Merced/Macready Fld",
            station_iata="MCE",
            latitude=37.283,
            longitude=-120.517,
            elevation_m=47.0,
            tier="secondary",
            tmy3_station_code="724815",
            snap_distance_km=3.76,
        ),
        T24ClimateZone(
            zone_id=12,
            zone_label="CZ 12",
            city_name="Concord",
            station_name="Concord Concord-Buchanan Fiel",
            station_iata="CCR",
            latitude=38.0,
            longitude=-122.05,
            elevation_m=7.0,
            tier="secondary",
            tmy3_station_code="724936",
            snap_distance_km=2.95,
        ),
        T24ClimateZone(
            zone_id=12,
            zone_label="CZ 12",
            city_name="Lafayette",
            station_name="Concord Concord-Buchanan Fiel",
            station_iata="CCR",
            latitude=38.0,
            longitude=-122.05,
            elevation_m=7.0,
            tier="secondary",
            tmy3_station_code="724936",
            snap_distance_km=13.51,
        ),
    ],
    13: [
        T24ClimateZone(
            zone_id=13,
            zone_label="CZ 13",
            city_name="Fresno",
            station_name="Fresno Yosemite International Airport",
            station_iata="FAT",
            latitude=36.783,
            longitude=-119.717,
            elevation_m=102.0,
            tier="reference",
            tmy3_station_code="723890",
            snap_distance_km=8.14,
        ),
        T24ClimateZone(
            zone_id=13,
            zone_label="CZ 13",
            city_name="Bakersfield",
            station_name="Bakersfield Meadows Field",
            station_iata="BFL",
            latitude=35.433,
            longitude=-119.05,
            elevation_m=149.0,
            tier="secondary",
            tmy3_station_code="723840",
            snap_distance_km=7.1,
        ),
        T24ClimateZone(
            zone_id=13,
            zone_label="CZ 13",
            city_name="Visalia",
            station_name="Visalia Muni (AWOS)",
            station_iata="VIS",
            latitude=36.317,
            longitude=-119.4,
            elevation_m=89.0,
            tier="secondary",
            tmy3_station_code="723896",
            snap_distance_km=9.77,
        ),
        T24ClimateZone(
            zone_id=13,
            zone_label="CZ 13",
            city_name="Porterville",
            station_name="Porterville (AWOS)",
            station_iata="PTV",
            latitude=36.033,
            longitude=-119.067,
            elevation_m=135.0,
            tier="secondary",
            tmy3_station_code="723895",
            snap_distance_km=6.19,
        ),
    ],
    14: [
        T24ClimateZone(
            zone_id=14,
            zone_label="CZ 14",
            city_name="Barstow",
            station_name="Daggett Barstow-Daggett Airport",
            station_iata="DAG",
            latitude=34.85,
            longitude=-116.8,
            elevation_m=586.0,
            tier="reference",
            tmy3_station_code="723815",
            snap_distance_km=21.18,
        ),
        T24ClimateZone(
            zone_id=14,
            zone_label="CZ 14",
            city_name="Trona",
            station_name="China Lake NAF",
            station_iata="NID",
            latitude=35.683,
            longitude=-117.683,
            elevation_m=677.0,
            tier="secondary",
            tmy3_station_code="746120",
            snap_distance_km=28.86,
        ),
        T24ClimateZone(
            zone_id=14,
            zone_label="CZ 14",
            city_name="Palmdale",
            station_name="Palmdale Airport",
            station_iata="PMD",
            latitude=34.633,
            longitude=-118.083,
            elevation_m=769.0,
            tier="secondary",
            tmy3_station_code="723820",
            snap_distance_km=6.7,
        ),
        T24ClimateZone(
            zone_id=14,
            zone_label="CZ 14",
            city_name="Twentynine Palms",
            station_name="Twentynine Palms",
            station_iata="NXP",
            latitude=34.3,
            longitude=-116.167,
            elevation_m=626.0,
            tier="secondary",
            tmy3_station_code="690150",
            snap_distance_km=20.76,
        ),
    ],
    15: [
        T24ClimateZone(
            zone_id=15,
            zone_label="CZ 15",
            city_name="Brawley",
            station_name="Imperial",
            station_iata="IPL",
            latitude=32.833,
            longitude=-115.583,
            elevation_m=-17.0,
            tier="reference",
            tmy3_station_code="747185",
            snap_distance_km=16.84,
        ),
        T24ClimateZone(
            zone_id=15,
            zone_label="CZ 15",
            city_name="Blythe",
            station_name="Blythe Riverside CO Arpt",
            station_iata="BLH",
            latitude=33.617,
            longitude=-114.717,
            elevation_m=119.0,
            tier="secondary",
            tmy3_station_code="747188",
            snap_distance_km=11.13,
        ),
        T24ClimateZone(
            zone_id=15,
            zone_label="CZ 15",
            city_name="El Centro",
            station_name="Imperial",
            station_iata="IPL",
            latitude=32.833,
            longitude=-115.583,
            elevation_m=-17.0,
            tier="secondary",
            tmy3_station_code="747185",
            snap_distance_km=4.93,
        ),
        T24ClimateZone(
            zone_id=15,
            zone_label="CZ 15",
            city_name="Needles",
            station_name="Needles Airport",
            station_iata="EED",
            latitude=34.767,
            longitude=-114.617,
            elevation_m=279.0,
            tier="secondary",
            tmy3_station_code="723805",
            snap_distance_km=8.14,
        ),
    ],
    16: [
        T24ClimateZone(
            zone_id=16,
            zone_label="CZ 16",
            city_name="Bishop",
            station_name="Bishop Airport",
            station_iata="BIH",
            latitude=37.367,
            longitude=-118.35,
            elevation_m=1250.0,
            tier="reference",
            tmy3_station_code="724800",
            snap_distance_km=4.05,
            # Bishop's station == town (sample ~= station), so re-sampling does
            # NOT fix its +4.97 C warm bias: that is a WRF valley-representation
            # issue (Owens Valley), a documented KNOWN LIMITATION under issue
            # #48. sample_* set to the town for consistency/auditing only.
            sample_latitude=37.3614,
            sample_longitude=-118.3953,
            sample_elevation_m=1263.6,
            sample_coord_source="Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation USGS EPQS 3DEP",
        ),
        T24ClimateZone(  # snaps 30.4 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=16,
            zone_label="CZ 16",
            city_name="Sierra City",
            station_name="Blue Canyon AP",
            station_iata="BLU",
            latitude=39.3,
            longitude=-120.717,
            elevation_m=1609.0,
            tier="secondary",
            tmy3_station_code="725845",
            snap_distance_km=30.36,
            # Shared the identical Blue Canyon sampling point with Grass Valley
            # (both 39.300,-120.717) -> byte-identical baselines. Re-sampling at
            # the true Sierra City town splits them apart. See issue #48.
            #
            # KNOWN LIMITATION (Bishop-style complex terrain, cold sign): the
            # town sits in a deep North-Yuba canyon under the Sierra Buttes, so
            # WRF's coarse nearest-cell at the town coordinate still lands on
            # higher surrounding terrain. Town-sampled baseline ~= 8.47 C vs
            # ~12-13 C expected for the ~1275 m town; there is no co-located
            # observation to validate it. The sampling fix resolved the
            # shared-cell defect but the *absolute* baseline here remains a
            # complex-terrain limitation (horizon deltas are unaffected).
            sample_latitude=39.5657,
            sample_longitude=-120.6355,
            sample_elevation_m=1275.4,
            sample_coord_source="Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation USGS EPQS 3DEP",
        ),
        T24ClimateZone(  # snaps 53.8 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=16,
            zone_label="CZ 16",
            city_name="Mount Shasta",
            station_name="Montague Siskiyou County AP",
            station_iata=None,
            latitude=41.783,
            longitude=-122.467,
            elevation_m=803.0,
            tier="secondary",
            tmy3_station_code="725955",
            snap_distance_km=53.8,
            sample_latitude=41.3132,
            sample_longitude=-122.3123,
            sample_elevation_m=1086.9,
            sample_coord_source="Mapbox forward-geocode rel=1.0 (t24_cities_ca.yaml); elevation USGS EPQS 3DEP",
        ),
        T24ClimateZone(  # snaps 97.9 km to nearest TMY3 — flag for step-6 EPW-header annotation
            zone_id=16,
            zone_label="CZ 16",
            city_name="Hetch Hetchy",
            station_name="Merced/Macready Fld",
            station_iata="MCE",
            latitude=37.283,
            longitude=-120.517,
            elevation_m=47.0,
            tier="secondary",
            tmy3_station_code="724815",
            snap_distance_km=97.86,
            # Worst case: sampled WRF at Merced (47 m, Central Valley floor,
            # ~98 km away) for a 1210 m Sierra reservoir -> baseline ~+7 C too
            # warm. Excluded from the TMYx batch (no representative station).
            sample_latitude=37.9463,
            sample_longitude=-119.7868,
            sample_elevation_m=1209.7,
            sample_coord_source="USGS GNIS feature 252608 (t24_cities_ca.yaml override); elevation USGS EPQS 3DEP",
        ),
    ],
}


def cities_for_zone(zone_id: int) -> list[T24ClimateZone]:
    """Return all cities (reference + secondary) registered for ``zone_id``.

    Raises
    ------
    KeyError
        If the zone is not in the registry. The current registry
        carries only five zones; v0.1.x build-out extends to all 16.
    """
    if zone_id not in T24_ZONES_V0_1:
        raise KeyError(
            f"climate zone CZ{zone_id} not in registry; available zones: {sorted(T24_ZONES_V0_1)}"
        )
    return list(T24_ZONES_V0_1[zone_id])


def reference_city(zone_id: int) -> T24ClimateZone:
    """Return the first ``tier='reference'`` city for ``zone_id``.

    For zones with multiple reference cities (CZ 3 = Oakland + San
    Francisco) this returns the first one in registry order. Use
    :func:`cities_for_zone` to enumerate all reference cities.

    Raises
    ------
    KeyError
        If the zone is not in the registry.
    ValueError
        If the zone exists but has no reference-tier city.
    """
    for c in cities_for_zone(zone_id):
        if c.tier == "reference":
            return c
    raise ValueError(f"zone CZ{zone_id} has no tier='reference' city in registry")


def iter_all_cities() -> Iterable[T24ClimateZone]:
    """Flat iterator over every city in every zone, registry-key order."""
    for zone_id in sorted(T24_ZONES_V0_1):
        yield from T24_ZONES_V0_1[zone_id]


def get_city_by_slug(zone_id: int, file_slug: str) -> T24ClimateZone:
    """Return the city in ``zone_id`` whose ``file_slug`` matches.

    Used by the EPW pipeline to resolve the specific secondary city
    a request targets, rather than always defaulting to the zone's
    reference city. ``file_slug`` is the lowercase
    ``cz<NN>_<station>`` identifier (e.g. ``cz01_scotia``).

    Raises
    ------
    KeyError
        If the zone is not in the registry, or if no city in the zone
        has the requested slug.
    """
    for c in cities_for_zone(zone_id):
        if c.file_slug == file_slug:
            return c
    available = sorted(c.file_slug for c in cities_for_zone(zone_id))
    raise KeyError(f"no city with file_slug={file_slug!r} in CZ{zone_id}; available: {available}")


def get_zone(zone_id: int) -> T24ClimateZone:
    """Return the reference city for ``zone_id`` (backward-compat alias).

    Equivalent to :func:`reference_city`. Retained because earlier
    callers (CLI, tests) reach for ``get_zone``; new code should
    prefer :func:`reference_city` / :func:`cities_for_zone` /
    :func:`iter_all_cities` because the explicit names make the
    multi-city zone shape readable at call sites.
    """
    return reference_city(zone_id)
