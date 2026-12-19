"""Geocode facility addresses to latitude/longitude.

Why this is a separate step: geocoding is slow (1 request/second rate limit
for free Nominatim) and network-dependent. Isolating it lets us cache
results aggressively and swap in a commercial provider (Mapbox, Google,
Esri) by implementing a different :class:`Geocoder`.

Usage::

    from cal_resilience.portfolio import load_property_list
    from cal_resilience.portfolio.geocoder import NominatimGeocoder, geocode_portfolio

    portfolio = load_property_list("data/raw/property_list.xlsx")
    geocoder = NominatimGeocoder(user_agent="cal-resilience-research")
    geocoded = geocode_portfolio(portfolio, geocoder, cache_path="data/interim/geocode_cache.parquet")
    geocoded.to_parquet("data/interim/portfolio_geocoded.parquet")

When running against a few-hundred-facility portfolio for the first time,
expect ~8 minutes at the Nominatim rate limit. Subsequent runs are instant
because the cache handles everything.
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from typing import NamedTuple, Protocol

import pandas as pd
import yaml

from cal_resilience.portfolio.coordinate_bounds import CA_LAT_RANGE, CA_LON_RANGE
from cal_resilience.portfolio.schema import Facility, GeocodePrecision, Portfolio

log = logging.getLogger(__name__)

DEFAULT_MANUAL_COORDINATES_PATH = Path("data/raw/manual_coordinates.yaml")


class Bounds(NamedTuple):
    """A latitude/longitude box, in degrees."""

    south: float
    west: float
    north: float
    east: float

    def contains(self, lat: float, lon: float) -> bool:
        return self.south <= lat <= self.north and self.west <= lon <= self.east


#: The padded California box from :mod:`coordinate_bounds`, the same one the
#: pipeline uses to skip a facility outside California. Applying it here as
#: well means geocoders search inside it, the cascade falls through to the
#: next provider instead of keeping an out-of-state point, and such a point is
#: never cached (#95). A gross-error check, not a state-boundary test.
CALIFORNIA_BOUNDS = Bounds(
    south=CA_LAT_RANGE[0], west=CA_LON_RANGE[0], north=CA_LAT_RANGE[1], east=CA_LON_RANGE[1]
)


#: Nominatim ``addresstype`` values that pin a specific structure or entrance.
#: Anything narrower than a street is treated as building-level.
_NOMINATIM_EXACT_TYPES = frozenset(
    {
        "building",
        "house",
        "residential",
        "commercial",
        "industrial",
        "retail",
        "office",
        "amenity",
        "yes",
        "civic",
        "government",
        "public",
        "school",
        "hospital",
        "university",
        "college",
        "courthouse",
        "prison",
        "house_number",
    }
)
#: Street-level: right block, not the right door.
_NOMINATIM_STREET_TYPES = frozenset(
    {"road", "street", "highway", "footway", "path", "pedestrian", "service"}
)

#: Mapbox ``place_type`` values, in the same three bands.
_MAPBOX_EXACT_TYPES = frozenset({"address", "poi", "poi.landmark"})
_MAPBOX_STREET_TYPES = frozenset({"street", "neighborhood"})


class GeocodeResult(NamedTuple):
    """One geocoded address.

    The first three fields keep the historical ``(lat, lon, confidence)``
    positional order, so a caller that unpacks three values still works.

    ``confidence`` is the provider's RAW score and is not comparable across
    providers; ``basis`` names which metric it is and ``precision`` is the
    provider-independent ordinal callers should filter on (#188).
    """

    latitude: float
    longitude: float
    confidence: float
    precision: GeocodePrecision = "unknown"
    basis: str = "unknown"


def _nominatim_precision(raw: dict) -> GeocodePrecision:
    """Map a Nominatim result onto :data:`GeocodePrecision`.

    Uses ``addresstype`` first and ``place_rank`` as the fallback. place_rank is
    Nominatim's own granularity scale -- 30 is a building, 26-27 a street, lower
    numbers progressively coarser (suburb, city, county, country). Unlike
    ``importance`` it actually measures how precisely the place is located,
    which is what a confidence column should be reporting.
    """
    addresstype = str(raw.get("addresstype") or raw.get("type") or "").lower()
    if addresstype in _NOMINATIM_EXACT_TYPES:
        return "exact"
    if addresstype in _NOMINATIM_STREET_TYPES:
        return "interpolated"

    rank = raw.get("place_rank")
    try:
        rank_i = int(rank)
    except (TypeError, ValueError):
        return "unknown"
    if rank_i >= 28:
        return "exact"
    if rank_i >= 26:
        return "interpolated"
    return "approximate"


def _mapbox_precision(feat: dict) -> GeocodePrecision:
    """Map a Mapbox feature onto :data:`GeocodePrecision`.

    ``place_type`` carries the granularity. ``relevance`` is a query-match score
    and is used only to demote a result whose match was poor -- a weak match on
    an address feature is not address-level knowledge.
    """
    types = {str(t).lower() for t in (feat.get("place_type") or [])}
    try:
        relevance = float(feat.get("relevance", 0.0))
    except (TypeError, ValueError):
        relevance = 0.0

    if types & _MAPBOX_EXACT_TYPES:
        return "exact" if relevance >= 0.8 else "interpolated"
    if types & _MAPBOX_STREET_TYPES:
        return "interpolated"
    if types:
        return "approximate"
    return "unknown"


class Geocoder(Protocol):
    """Geocoder interface.

    Implementations must be idempotent: calling with the same address should
    return the same coordinates (modulo upstream data updates).
    """

    provider_name: str

    def geocode(self, address: str) -> GeocodeResult | None:
        """Return a :class:`GeocodeResult`, or None if not found.

        A bare ``(lat, lon, confidence)`` tuple is still accepted from
        third-party implementations -- :func:`geocode_portfolio` normalises it,
        recording ``precision="unknown"``. New implementations should return a
        ``GeocodeResult`` and set ``precision``, because that is the only field
        a caller can compare across providers (#188).
        """
        ...


class NominatimGeocoder:
    """Free Nominatim geocoder (OpenStreetMap).

    Respects the Nominatim usage policy: at most 1 request per second, with a
    descriptive User-Agent. For heavy batch work, run your own Nominatim or
    use a commercial provider.
    """

    provider_name = "nominatim"

    def __init__(
        self,
        user_agent: str = "cal-resilience-research",
        min_delay_seconds: float = 1.0,
        timeout: int = 10,
        bounds: Bounds | None = CALIFORNIA_BOUNDS,
    ) -> None:
        # Import lazily so the package remains usable without geopy installed
        # for users who plan to use a different geocoder or pre-geocoded data.
        try:
            from geopy.geocoders import Nominatim
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "geopy is required for NominatimGeocoder. Install with:\n"
                "    pip install cal-resilience[geocoding]"
            ) from exc

        self._client = Nominatim(user_agent=user_agent, timeout=timeout)
        self._bounds = bounds
        self._min_delay = min_delay_seconds
        self._last_call_time = 0.0

    def geocode(self, address: str) -> tuple[float, float, float] | None:
        # Enforce per-request delay
        elapsed = time.monotonic() - self._last_call_time
        if elapsed < self._min_delay:
            time.sleep(self._min_delay - elapsed)

        # Search only inside the bounds (#95); geocode_portfolio still checks.
        kwargs: dict[str, object] = {}
        if self._bounds is not None:
            b = self._bounds
            kwargs = {
                "country_codes": "us",
                "viewbox": [(b.north, b.west), (b.south, b.east)],
                "bounded": True,
            }
        try:
            location = self._client.geocode(address, **kwargs)
        except Exception as exc:  # geopy wraps many transient errors
            log.warning("geocode error for %r: %s", address, exc)
            return None
        finally:
            self._last_call_time = time.monotonic()

        if location is None:
            return None

        raw = getattr(location, "raw", {}) or {}
        # importance is a notability score (Wikipedia pagerank), NOT a match
        # quality. It is carried through for provenance only; precision is what
        # callers should read. See #188.
        importance = raw.get("importance", 0.5)
        return GeocodeResult(
            float(location.latitude),
            float(location.longitude),
            float(importance),
            _nominatim_precision(raw),
            "nominatim_importance",
        )


class MapboxGeocoder:
    """Mapbox Geocoding v5 geocoder (optional paid fallback).

    Reads the API token from the ``MAPBOX_TOKEN`` environment variable. This
    class is opt-in: the framework does not call it unless a caller picks
    ``--provider mapbox`` in the CLI or passes an instance directly to
    :func:`geocode_portfolio`. Mapbox has a free tier (100k requests/month
    as of 2024) but exceeding it or running it for commercial deployments
    requires a paid plan, so we keep it off the default path.

    Applies the same 1-request/second self-rate-limit as
    :class:`NominatimGeocoder` so side-by-side comparisons are fair and so
    free-tier users do not hit provider-side rate limits with surprise.

    Parameters
    ----------
    token
        Mapbox access token. Defaults to ``os.environ["MAPBOX_TOKEN"]``.
    min_delay_seconds
        Minimum spacing between requests, in seconds. Default 1.0.
    timeout
        Per-request HTTP timeout in seconds.
    country
        ISO 3166-1 alpha-2 country code the forward-geocoder biases to.
        Default ``"us"``; set to ``None`` to disable the bias.
    proximity
        Optional ``(lon, lat)`` tuple biasing the response toward a point.
        Default ``(-119.5, 37.0)`` — the centroid of California.
    """

    provider_name = "mapbox"

    def __init__(
        self,
        token: str | None = None,
        *,
        min_delay_seconds: float = 1.0,
        timeout: int = 10,
        country: str | None = "us",
        proximity: tuple[float, float] | None = (-119.5, 37.0),
        bounds: Bounds | None = CALIFORNIA_BOUNDS,
    ) -> None:
        import os

        # Accept both MAPBOX_TOKEN (the framework's preferred name) and
        # MAPBOX_ACCESS_TOKEN (Mapbox's official documentation name) so
        # an account already exporting either works without a rename.
        self._token = (
            token
            if token is not None
            else (os.environ.get("MAPBOX_TOKEN") or os.environ.get("MAPBOX_ACCESS_TOKEN"))
        )
        if not self._token:
            raise ValueError(
                "Mapbox token not set. Export MAPBOX_TOKEN or "
                "MAPBOX_ACCESS_TOKEN, or pass token=... explicitly."
            )
        self._min_delay = min_delay_seconds
        self._timeout = timeout
        self._country = country
        self._proximity = proximity
        self._bounds = bounds
        self._last_call_time = 0.0

    def geocode(self, address: str) -> tuple[float, float, float] | None:
        import json as _json
        import urllib.error
        import urllib.parse
        import urllib.request

        elapsed = time.monotonic() - self._last_call_time
        if elapsed < self._min_delay:
            time.sleep(self._min_delay - elapsed)

        # Mapbox v5 forward-geocoding endpoint. The path segment is URL-
        # encoded; a semicolon would otherwise be interpreted as a batch
        # delimiter.
        encoded = urllib.parse.quote(address, safe="")
        params: dict[str, str] = {"access_token": self._token, "limit": "1"}
        if self._country:
            params["country"] = self._country
        if self._proximity is not None:
            params["proximity"] = f"{self._proximity[0]},{self._proximity[1]}"
        if self._bounds is not None:  # a limit, unlike proximity (#95)
            b = self._bounds
            params["bbox"] = f"{b.west},{b.south},{b.east},{b.north}"
        url = (
            "https://api.mapbox.com/geocoding/v5/mapbox.places/"
            f"{encoded}.json?{urllib.parse.urlencode(params)}"
        )

        try:
            with urllib.request.urlopen(url, timeout=self._timeout) as resp:
                payload = _json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, _json.JSONDecodeError) as exc:
            log.warning("mapbox geocode error for %r: %s", address, exc)
            return None
        finally:
            self._last_call_time = time.monotonic()

        features = payload.get("features") or []
        if not features:
            return None
        feat = features[0]
        # Mapbox returns [lon, lat] in GeoJSON order; ours is (lat, lon, ...).
        lon, lat = feat["center"]
        # relevance is a query-match score. This used to be described as
        # mirroring Nominatim's "importance" and passed through as one
        # interchangeable "confidence" -- they measure different things on
        # incomparable scales, which is #188. Both are kept raw, and the
        # comparable signal is precision.
        relevance = float(feat.get("relevance", 0.5))
        return GeocodeResult(
            float(lat),
            float(lon),
            relevance,
            _mapbox_precision(feat),
            "mapbox_relevance",
        )


class CascadeGeocoder:
    """Compose multiple geocoders into a primary → fallback cascade.

    The cascade calls each underlying geocoder in order, returning the
    first successful match. Use this to layer a paid provider behind a
    free one — e.g. Nominatim primary, Mapbox fallback for the address-
    quality cases Nominatim cannot resolve. Failures of an earlier
    provider trigger the next; a single overall ``None`` return means
    every provider in the cascade failed.

    The cascade reports the *successful* provider's name as
    ``provider_name`` for cache-row labelling. The default name is
    ``"cascade"`` until the first geocode call resolves; thereafter the
    last successful provider's name is sticky for the most recent call.

    Parameters
    ----------
    geocoders
        Ordered list of geocoders. The first call attempts
        ``geocoders[0].geocode(address)``; if the result is ``None`` it
        falls through to the next, and so on.
    """

    def __init__(
        self, geocoders: list[Geocoder], *, bounds: Bounds | None = CALIFORNIA_BOUNDS
    ) -> None:
        if not geocoders:
            raise ValueError("CascadeGeocoder requires at least one geocoder")
        self._geocoders = list(geocoders)
        self._bounds = bounds
        # Initial provider_name reflects the cascade composition; updated
        # to the actual succeeding provider after each successful call.
        self.provider_name = "+".join(g.provider_name for g in self._geocoders)

    def geocode(self, address: str) -> GeocodeResult | None:
        for geocoder in self._geocoders:
            result = geocoder.geocode(address)
            checked = _as_result(result)
            if checked is not None and not _in_bounds(checked, self._bounds):
                log.warning(
                    "cascade: %s placed %r outside the bounds at (%.4f, %.4f); falling through",
                    geocoder.provider_name,
                    address,
                    checked.latitude,
                    checked.longitude,
                )
                continue
            if result is not None:
                self.provider_name = geocoder.provider_name
                return result
            log.info("cascade: %s failed for %r; falling through", geocoder.provider_name, address)
        return None


_VALID_PRECISIONS = frozenset({"exact", "interpolated", "approximate", "unknown"})


def _in_bounds(result: GeocodeResult, bounds: Bounds | None) -> bool:
    return bounds is None or bounds.contains(result.latitude, result.longitude)


def _coerce_precision(value: object) -> GeocodePrecision:
    """Accept anything, return a valid ordinal. Unrecognised becomes 'unknown'.

    Nothing should silently carry an out-of-vocabulary precision forward: the
    whole value of the field is that a caller can compare it.
    """
    text = str(value).strip().lower() if value is not None else ""
    return text if text in _VALID_PRECISIONS else "unknown"  # type: ignore[return-value]


def _as_result(value: object) -> GeocodeResult | None:
    """Normalise a geocoder return into a :class:`GeocodeResult`.

    Third-party and test geocoders predate GeocodeResult and return a bare
    ``(lat, lon, confidence)`` tuple. Those keep working, and are recorded as
    ``precision="unknown"`` -- honest about the fact that no granularity signal
    was supplied, rather than inventing one.
    """
    if value is None:
        return None
    if isinstance(value, GeocodeResult):
        return value._replace(precision=_coerce_precision(value.precision))
    lat, lon, conf = value[0], value[1], value[2]  # type: ignore[index]
    return GeocodeResult(float(lat), float(lon), float(conf), "unknown", "unknown")


class GeocodeCache:
    """On-disk cache for geocoded addresses.

    Stored as a Parquet file with columns: address_hash, address, latitude,
    longitude, confidence, provider, precision, basis. The address hash key
    means a trivial punctuation/casing change won't cause a re-lookup.

    A cache written before ``precision``/``basis` existed still loads: the
    missing columns read back as ``"unknown"`` rather than forcing every
    address through the provider again (#188).
    """

    #: Added in #188. Absent from caches written before then.
    _COLUMNS = (
        "address_hash",
        "address",
        "latitude",
        "longitude",
        "confidence",
        "provider",
        "precision",
        "basis",
    )

    def __init__(self, path: Path | str | None) -> None:
        self.path = Path(path) if path is not None else None
        self._df: pd.DataFrame = self._load()

    @staticmethod
    def _hash(address: str) -> str:
        return hashlib.sha1(address.strip().lower().encode("utf-8")).hexdigest()[:16]

    def _load(self) -> pd.DataFrame:
        if self.path is not None and self.path.exists():
            df = pd.read_parquet(self.path)
            for col in ("precision", "basis"):
                if col not in df.columns:
                    df[col] = "unknown"
            return df
        return pd.DataFrame(columns=list(self._COLUMNS))

    def get(self, address: str) -> tuple[GeocodeResult, str] | None:
        """Return ``(result, provider)``, or None on a miss.

        The provider is returned alongside rather than folded into the result:
        it labels which service produced the row, not anything about the match.
        """
        h = self._hash(address)
        matches = self._df[self._df["address_hash"] == h]
        if matches.empty:
            return None
        row = matches.iloc[0]
        return (
            GeocodeResult(
                float(row["latitude"]),
                float(row["longitude"]),
                float(row["confidence"]),
                _coerce_precision(row.get("precision")),
                str(row.get("basis") or "unknown"),
            ),
            str(row["provider"]),
        )

    def put(
        self,
        address: str,
        lat: float,
        lon: float,
        confidence: float,
        provider: str,
        precision: GeocodePrecision = "unknown",
        basis: str = "unknown",
    ) -> None:
        h = self._hash(address)
        # Replace any existing entry for the same hash (last write wins)
        self._df = self._df[self._df["address_hash"] != h]
        new_row = pd.DataFrame(
            [
                {
                    "address_hash": h,
                    "address": address,
                    "latitude": lat,
                    "longitude": lon,
                    "confidence": confidence,
                    "provider": provider,
                    "precision": precision,
                    "basis": basis,
                }
            ]
        )
        self._df = pd.concat([self._df, new_row], ignore_index=True)

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._df.to_parquet(self.path, index=False)


def load_manual_coordinates(path: Path | str) -> dict[str, dict]:
    """Load the bldg_id → {lat, lon, source, ...} override map from YAML.

    Returns an empty dict if the file is missing or has no ``facilities``
    entries. The on-disk schema is intentionally loose — every field except
    ``lat`` and ``lon`` is free-form audit metadata (``source``,
    ``verified_by``, etc.) preserved into ``geocoding_source``.
    """
    path = Path(path)
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    facilities = data.get("facilities") or {}
    if not isinstance(facilities, dict):
        raise ValueError(
            f"expected `facilities:` in {path} to be a mapping, got {type(facilities).__name__}"
        )
    cleaned: dict[str, dict] = {}
    for bldg_id, entry in facilities.items():
        if entry is None:
            continue
        if "lat" not in entry or "lon" not in entry:
            log.warning("manual-coordinates entry %r missing lat/lon; skipping", bldg_id)
            continue
        cleaned[str(bldg_id)] = entry
    return cleaned


def geocode_portfolio(
    portfolio: Portfolio,
    geocoder: Geocoder,
    *,
    cache_path: Path | str | None = None,
    manual_coordinates_path: Path | str | None = DEFAULT_MANUAL_COORDINATES_PATH,
    progress: bool = True,
    bounds: Bounds | None = CALIFORNIA_BOUNDS,
) -> Portfolio:
    """Geocode every facility in a portfolio and return a new portfolio.

    Resolution order per facility:

    1. If the facility already carries coordinates, keep them.
    2. If ``bldg_id`` appears in the manual-coordinates YAML, use that
       entry and do not hit the network. Audit fields from the YAML
       (``source``, etc.) are recorded in :attr:`Facility.geocoding_source`.
    3. If the address hash is present in the on-disk cache, use the
       cached result.
    4. Otherwise call ``geocoder.geocode(address)``. Failures leave lat/lon
       as None and log a warning — the caller should decide whether to
       retry with a better geocoder or add a manual override.

    A cached or new result outside ``bounds`` (California by default) is
    never used: a cached one is ignored and the address geocoded again, and a
    new one is logged, counted as a failure and not cached (#95). Manual and
    existing coordinates are trusted as given.
    """
    cache = GeocodeCache(cache_path)
    manual = load_manual_coordinates(manual_coordinates_path) if manual_coordinates_path else {}
    if manual:
        log.info(
            "loaded %d manual coordinate overrides from %s", len(manual), manual_coordinates_path
        )
    try:
        from rich.progress import BarColumn, Progress, TextColumn

        _HAS_RICH = progress
    except ImportError:  # pragma: no cover
        _HAS_RICH = False

    results: list[Facility] = []
    n_existing = 0
    n_manual = 0
    n_cached = 0
    n_geocoded = 0
    n_failed = 0
    failed_bldg_ids: list[str] = []

    def _apply_manual(f: Facility, entry: dict) -> Facility:
        nonlocal n_manual
        n_manual += 1
        source = entry.get("source") or "manual"
        return f.model_copy(
            update={
                "latitude": float(entry["lat"]),
                "longitude": float(entry["lon"]),
                "geocoding_source": f"manual: {source}",
                # A curated coordinate is building-level by construction --
                # someone looked it up. 1.0 is an assumption, not a measurement,
                # and the basis says so (#188).
                "geocoding_confidence": 1.0,
                "geocoding_confidence_basis": "assumed",
                "geocoding_precision": "exact",
            }
        )

    def _process(f: Facility) -> Facility:
        nonlocal n_existing, n_cached, n_geocoded, n_failed
        if f.has_coordinates:
            n_existing += 1
            return f
        if f.bldg_id in manual:
            return _apply_manual(f, manual[f.bldg_id])
        if not f.address.strip():
            # Geocoding the bare "City, CA" would quietly place the site at the
            # city centre; report it instead (#93).
            log.warning("no address and no manual coordinate for %s; not geocoded", f.bldg_id)
            n_failed += 1
            failed_bldg_ids.append(f.bldg_id)
            return f
        address = f.full_address
        cached = cache.get(address)
        if cached is not None and not _in_bounds(cached[0], bounds):
            log.warning(
                "ignoring cached result for %s outside the bounds at (%.4f, %.4f)",
                f.bldg_id,
                cached[0].latitude,
                cached[0].longitude,
            )
            cached = None
        if cached is not None:
            hit, prov = cached
            n_cached += 1
            return f.model_copy(
                update={
                    "latitude": hit.latitude,
                    "longitude": hit.longitude,
                    "geocoding_source": prov,
                    "geocoding_confidence": hit.confidence,
                    "geocoding_confidence_basis": hit.basis,
                    "geocoding_precision": hit.precision,
                }
            )
        result = _as_result(geocoder.geocode(address))
        if result is not None and not _in_bounds(result, bounds):
            log.warning(
                "rejected geocode for %s (%s): (%.4f, %.4f) is outside the bounds",
                f.bldg_id,
                address,
                result.latitude,
                result.longitude,
            )
            result = None
        if result is None:
            log.warning("failed to geocode %s (%s)", f.bldg_id, address)
            n_failed += 1
            failed_bldg_ids.append(f.bldg_id)
            return f
        cache.put(
            address,
            result.latitude,
            result.longitude,
            result.confidence,
            geocoder.provider_name,
            result.precision,
            result.basis,
        )
        n_geocoded += 1
        return f.model_copy(
            update={
                "latitude": result.latitude,
                "longitude": result.longitude,
                "geocoding_source": geocoder.provider_name,
                "geocoding_confidence": result.confidence,
                "geocoding_confidence_basis": result.basis,
                "geocoding_precision": result.precision,
            }
        )

    if _HAS_RICH:
        from rich.progress import BarColumn, Progress, TextColumn

        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            TextColumn("({task.completed}/{task.total})"),
        ) as pbar:
            task = pbar.add_task("Geocoding", total=len(portfolio))
            for f in portfolio:
                results.append(_process(f))
                pbar.advance(task)
    else:
        for f in portfolio:
            results.append(_process(f))

    cache.save()
    log.info(
        "Geocoding complete: %d pre-existing, %d manual, %d from cache, "
        "%d newly geocoded (%s), %d failed",
        n_existing,
        n_manual,
        n_cached,
        n_geocoded,
        geocoder.provider_name,
        n_failed,
    )
    # Report the precision mix. The raw confidence numbers are not comparable
    # across providers and reading them as a quality score is what #188 was:
    # a portfolio looked like it had "failed on a few" when every coordinate
    # was correct, because most rows carried a near-zero Nominatim importance.
    tally: dict[str, int] = {}
    for f in results:
        if f.has_coordinates:
            tally[f.geocoding_precision or "unknown"] = (
                tally.get(f.geocoding_precision or "unknown", 0) + 1
            )
    if tally:
        log.info(
            "Geocoding precision: %s",
            ", ".join(f"{k}={v}" for k, v in sorted(tally.items())),
        )
        coarse = tally.get("approximate", 0)
        if coarse:
            log.warning(
                "%d facility/facilities resolved only to a locality or larger. "
                "For ~3 km LOCA2 cells that is the level worth reviewing; "
                "filter on geocoding_precision, not geocoding_confidence.",
                coarse,
            )
    if failed_bldg_ids:
        log.warning(
            "bldg_ids still without coordinates (%d): %s",
            len(failed_bldg_ids),
            ", ".join(failed_bldg_ids),
        )
    return Portfolio(facilities=results, source=portfolio.source)
