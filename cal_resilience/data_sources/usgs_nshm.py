"""USGS National Seismic Hazard Model (NSHM 2018, via ASCE 7-22) adapter.

Returns peak ground acceleration (PGA) at the design-basis return
period (2% probability of exceedance in 50 years; ~2,475-year return)
for the BC site class (Vs30 = 760 m/s, the boundary between NEHRP
site classes B and C).

Implementation
--------------
The adapter queries the USGS web service that publishes ASCE 7-22
design parameters, which are built from the 2018 NSHM (the service reports
model version v5.0.x; the 2023 NSHM is the basis of the next edition, ASCE 7-28):

    https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate

USGS moved the service there from ``ws/designmaps/asce7-22.json``, which
now redirects to it; the parameters and the response are unchanged.

The response carries three at-point PGA values:

* ``pgauh`` — uniform-hazard PGA at 2% in 50 years (the strict
  scientific 2%/50yr value).
* ``pga84th`` — 84th-percentile deterministic ground motion (an
  upper-bound scenario for sites near major faults).
* ``pgam`` — the ASCE 7-22 design PGA, equal to ``min(pgauh,
  pga84th)``. For low-to-moderate hazard areas this equals
  ``pgauh``; for very-high hazard areas (e.g. directly above the
  Hayward Fault) it is capped by the 84th percentile.

The adapter exposes :meth:`get_pga_2pct_50yr` returning ``pgam`` —
the methodologically authoritative single PGA value at the point
per ASCE 7-22 (which the LEED v5 template references for
earthquake design). ``pgauh`` and ``pga84th`` travel through the
adapter's ``describe()`` block for transparency. See
``docs/methods/earthquake_indicator_choice.md`` for the rationale.

Caching
-------
Results are cached in a JSON-on-disk file keyed by
``f"{lat:.4f},{lon:.4f}"`` (~10 m precision). The NSHM is a
static map — cached responses are valid indefinitely.

Limitations
-----------
* **Reference site class only.** The adapter queries ``siteClass=BC``
  (Vs30 = 760 m/s). Real PGA at a facility on softer soil is
  amplified relative to the BC value. v0.2 will apply NEHRP site-
  class amplification factors when ``site_class_asce_7`` is
  populated in Tier 2 facility detail.
* **Risk Category II only.** ``riskCategory=II`` (ordinary
  buildings) is the default. ASCE 7 Risk Categories III and IV
  apply marginally different deterministic-cap rules; v0.2 may
  expose risk category as a parameter.
* **Web-service dependency.** The adapter has no offline gridded
  fallback in v0.1. The USGS designmaps endpoint has been
  reliable through Round 4 reconnaissance; if it goes down the
  earthquake hazard fails fast rather than degrading gracefully.
  v0.2 may add a CONUS-wide gridded NetCDF fallback.

References
----------
* Petersen, M.D., et al. (2024), *The 2023 US 50-State National
  Seismic Hazard Model: Overview and implications*, Earthquake
  Spectra, https://doi.org/10.1177/87552930231215428.
* USGS Earthquake Hazard Toolbox —
  https://earthquake.usgs.gov/nshmp/.
* ASCE 7-22, Chapter 11 — Seismic Design Criteria.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import ClassVar

from cal_resilience.data_sources.base import DataSource
from cal_resilience.data_sources.registry import register

log = logging.getLogger(__name__)

DEFAULT_CACHE_PATH = Path("data/interim/usgs_nshm/designmaps_cache.json")
#: Keys a cached record must carry to be usable. The assessor reads all three
#: (pgam is the design PGA it classifies; pgauh and pga84th travel in
#: provenance), so a dict missing any of them is as unusable as a str.
REQUIRED_RECORD_KEYS = frozenset({"pgam", "pgauh", "pga84th"})

#: The ASCE 7-22 service. The old ``ws/designmaps/asce7-22.json`` address
#: redirects here (seen 2026-10-20); calling it directly takes the redirect
#: out of the path, so the adapter does not depend on it lasting.
DESIGNMAPS_URL = "https://earthquake.usgs.gov/ws/building-codes/asce7-22/calculate"
#: Waits before the second and third attempts. The designmaps service
#: answers a few queries per statewide run with a transient 502 or a
#: timeout; statewide-run-018's first rerun lost one facility's earthquake
#: assessment to a single 502.
RETRY_DELAYS_S: tuple[float, ...] = (2.0, 8.0)
DEFAULT_RISK_CATEGORY = "II"
DEFAULT_SITE_CLASS = "BC"  # Vs30 = 760 m/s (B/C boundary)
DEFAULT_VS30 = 760


@register("usgs_nshm")
class UsgsNshmSource(DataSource):
    """USGS National Seismic Hazard Model (2018 edition, via ASCE 7-22), point query.

    Wraps the USGS designmaps web service that publishes ASCE 7-22
    design parameters built from the 2018 NSHM. Returns peak ground
    acceleration at 2% probability of exceedance in 50 years for the
    BC site class (Vs30 = 760 m/s).
    """

    source_metadata_key: ClassVar[str] = "usgs_nshm_2023"

    def __init__(
        self,
        cache_path: str | Path | None = DEFAULT_CACHE_PATH,
        risk_category: str = DEFAULT_RISK_CATEGORY,
        site_class: str = DEFAULT_SITE_CLASS,
        timeout: float = 20.0,
    ) -> None:
        self._cache_path = Path(cache_path) if cache_path is not None else None
        self._risk_category = risk_category
        self._site_class = site_class
        self._timeout = float(timeout)
        self._cache: dict[str, dict] | None = None

    # ------------------------------------------------------------------
    # DataSource contract
    # ------------------------------------------------------------------
    def is_available(self) -> bool:
        # The endpoint is publicly accessible without auth; treat as
        # always available and let the network call surface a clear
        # error if it isn't.
        return True

    def describe(self) -> dict:
        return {
            "source_metadata_key": self.source_metadata_key,
            "vintage": "USGS NSHM 2018 (via ASCE 7-22 designmaps web service)",
            "url": DESIGNMAPS_URL,
            "site_class": self._site_class,
            "vs30_m_per_s": DEFAULT_VS30,
            "risk_category": self._risk_category,
            "indicator_definition": (
                "ASCE 7-22 design PGA = min(pgauh, pga84th); equals the "
                "2% in 50 years uniform-hazard PGA except where capped "
                "by the 84th-percentile deterministic ground motion."
            ),
        }

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def get_pga_2pct_50yr(self, lat: float, lon: float) -> float:
        """Return the design-basis PGA in g at the point.

        Equals ``pgam`` from the USGS designmaps response (= ``min(
        pgauh, pga84th)``). Reference site class Vs30 = 760 m/s.
        """
        record = self._fetch(lat, lon)
        return float(record["pgam"])

    def get_full_record(self, lat: float, lon: float) -> dict:
        """Return the full {pgam, pgauh, pga84th} record for the point.

        Useful for diagnostic columns and for the methods note that
        explains the deterministic cap. ``pga84th`` may be ``None``
        when the response carried it as null (low-hazard areas where
        the deterministic cap does not apply).
        """
        return dict(self._fetch(lat, lon))

    # ------------------------------------------------------------------
    # Cache
    # ------------------------------------------------------------------
    def _cache_load(self) -> dict[str, dict]:
        if self._cache is not None:
            return self._cache
        if self._cache_path and self._cache_path.exists():
            with self._cache_path.open("r", encoding="utf-8") as fh:
                self._cache = json.load(fh)
        else:
            self._cache = {}
        return self._cache

    def _cache_save(self) -> None:
        """Merge this instance's entries into the cache file.

        Statewide runs assess in several worker processes, each with its own
        instance. Writing the in-memory dict over the file let each worker
        erase the entries the others had fetched, so the cache never filled
        and every run re-queried the service for some facilities. Under an
        exclusive lock the file is re-read, merged and replaced atomically,
        so no entry is lost and a reader never sees a half-written file.
        """
        if not self._cache_path or self._cache is None:
            return
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self._cache_path.with_name(self._cache_path.name + ".lock")
        with lock_path.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            on_disk: dict = {}
            if self._cache_path.exists():
                try:
                    with self._cache_path.open("r", encoding="utf-8") as fh:
                        on_disk = json.load(fh)
                except json.JSONDecodeError:
                    log.warning(
                        "NSHM cache %s is unreadable; rewriting it from this " "process's entries.",
                        self._cache_path,
                    )
            merged = {**on_disk, **self._cache}
            fd, tmp = tempfile.mkstemp(
                dir=self._cache_path.parent, prefix=self._cache_path.name, suffix=".tmp"
            )
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(merged, fh, indent=2, sort_keys=True)
            os.replace(tmp, self._cache_path)
            self._cache = merged

    def _cache_key(self, lat: float, lon: float) -> str:
        # Site-class and risk-category are part of the key so the same
        # disk cache can serve different parameter combinations.
        return (
            f"{float(lat):.4f},{float(lon):.4f}|"
            f"site={self._site_class}|rc={self._risk_category}"
        )

    # ------------------------------------------------------------------
    # Network call
    # ------------------------------------------------------------------
    def _get_with_retry(self, req: urllib.request.Request, lat: float, lon: float) -> dict:
        """GET and decode, retrying transient failures.

        A 5xx or 429 answer, a connection error or a timeout is retried after
        each delay in ``RETRY_DELAYS_S``. Any other HTTP error is the
        service's answer about the request and is raised at once.
        """
        for attempt, delay in enumerate((*RETRY_DELAYS_S, None), start=1):
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if delay is None or not (exc.code >= 500 or exc.code == 429):
                    raise
                reason = f"HTTP {exc.code}"
            except (urllib.error.URLError, TimeoutError) as exc:
                if delay is None:
                    raise
                reason = str(exc)
            log.warning(
                "USGS NSHM designmaps attempt %d failed for lat=%s lon=%s (%s); "
                "retrying in %.0f s",
                attempt,
                lat,
                lon,
                reason,
                delay,
            )
            time.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover

    def _fetch(self, lat: float, lon: float) -> dict:
        cache = self._cache_load()
        key = self._cache_key(lat, lon)
        cached = cache.get(key)
        if isinstance(cached, dict) and cached.keys() >= REQUIRED_RECORD_KEYS:
            return cached
        if cached is not None:
            # A malformed entry is treated as a MISS, not as data. Returning it
            # sent a str down a path that calls .get() on it, and statewide run
            # 008 lost one facility's earthquake assessment to
            # AttributeError("'str' object has no attribute 'get'").
            #
            # The count is not the point -- one entry in 26,206. The lifetime
            # is: nothing re-fetches a cached key, so that coordinate would
            # have returned the same broken value on every future run. Falling
            # through to the fetch makes it self-heal instead.
            log.warning(
                "NSHM cache entry for %s is unusable (%s); re-fetching. "
                "Likely a partial write or an older cache format.",
                key,
                type(cached).__name__ if not isinstance(cached, dict) else "missing keys",
            )

        params = {
            "latitude": f"{float(lat):.4f}",
            "longitude": f"{float(lon):.4f}",
            "riskCategory": self._risk_category,
            "siteClass": self._site_class,
            "title": "cal-resilience",
        }
        url = f"{DESIGNMAPS_URL}?{urllib.parse.urlencode(params)}"
        log.info("USGS NSHM designmaps fetch lat=%s lon=%s", lat, lon)
        req = urllib.request.Request(url, headers={"User-Agent": "cal-resilience-earthquake/0.1"})
        try:
            payload = self._get_with_retry(req, lat, lon)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"USGS NSHM designmaps query failed for lat={lat}, lon={lon}: {exc}. "
                f"The earthquake hazard has no offline fallback in v0.1; check "
                f"network connectivity and the USGS service status at "
                f"https://earthquake.usgs.gov/nshmp/."
            ) from exc

        # The service answers an out-of-coverage point with `response` as a
        # STRING -- "Location [122.6412, 41.7022] out of bounds" -- not a dict.
        # `payload.get("response", {}).get("status")` then calls .get() on a
        # str, and statewide run 008 lost a facility's earthquake assessment to
        # exactly that AttributeError. A `{}` default only guards a MISSING
        # key, never a present one of the wrong type.
        response = payload.get("response")
        if not isinstance(response, dict):
            raise RuntimeError(
                f"USGS NSHM designmaps has no coverage for lat={lat}, lon={lon}: "
                f"{response!r}. The NSHM covers the United States; a "
                f"coordinate outside it is almost always a data error -- check "
                f"the sign of the longitude, which must be negative in "
                f"California."
            )

        request = payload.get("request")
        request_status = request.get("status") if isinstance(request, dict) else None
        if response.get("status") != "success" and request_status != "success":
            raise RuntimeError(
                f"USGS NSHM designmaps returned non-success status for "
                f"lat={lat}, lon={lon}: {response.get('message') or payload}"
            )

        data = response["data"]
        underlying = data.get("underlyingData", {}) or {}
        record = {
            "pgam": float(data["pgam"]),
            "pgauh": (float(underlying["pgauh"]) if underlying.get("pgauh") is not None else None),
            "pga84th": (
                float(underlying["pga84th"]) if underlying.get("pga84th") is not None else None
            ),
        }
        cache[key] = record
        self._cache_save()
        return record
