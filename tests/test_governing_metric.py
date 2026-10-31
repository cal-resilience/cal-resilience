"""Every category travels with the number behind it and the bands that set it.

A low / medium / high category is a threshold applied to a quantity. The outputs
carry, per (facility, hazard), the governing indicator, its value and likely
range, units, the bands, and its current value (scoring/metric.py). Validated
against statewide-run-015: on every scored row the governing indicator
reproduces the published category.
"""

from __future__ import annotations

import json

import pytest

from cal_resilience import load_config
from cal_resilience.hazards.base import HazardResult, IndicatorResult
from cal_resilience.pipeline import FacilityAssessment, PortfolioAssessment
from cal_resilience.portfolio.schema import Facility
from cal_resilience.scoring.leed_v5 import METRIC_COLUMN_KEYS, assess_to_leed_row
from cal_resilience.scoring.metric import NO_METRIC, describe_bands, governing_metric


@pytest.fixture(scope="module")
def th():
    return load_config().thresholds


def _ens(name, horizon, p17, p50, p83, units="days_per_year", **meta):
    return IndicatorResult(
        indicator_name=name,
        horizon_id=horizon,
        value=p50,
        units=units,
        source_metadata=meta,
        ensemble=(p17, p50, p83),
        p17=p17,
        p50=p50,
        p83=p83,
    )


def _heat(service_life: str) -> HazardResult:
    irs = [
        _ens("days_above_threshold", "baseline", 7.0, 7.3, 7.5),
        _ens("days_above_95f", "baseline", 1.0, 2.0, 3.0),
        # end-century: the relative indicator is HIGH (>= 30), the absolute one medium
        _ens("days_above_threshold", "end_century", 38.0, 44.5, 49.0),
        _ens("days_above_95f", "end_century", 20.0, 25.0, 30.0),
    ]
    return HazardResult(
        hazard_id="extreme_heat",
        facility_bldg_id="T",
        current_score="low",
        service_life_score=service_life,
        indicator_results=irs,
        risk_class=1,
    )


class TestGoverningMetric:
    def test_worst_of_picks_the_indicator_that_set_the_category(self, th) -> None:
        gm = governing_metric(_heat("high"), th)
        assert gm.metric == "days_above_threshold"
        assert gm.value == "44.5"
        assert gm.likely_range == "38 to 49"
        assert gm.units == "days_per_year"
        assert gm.current_value == "7.3"
        assert gm.bands == "low < 15 <= medium < 30 <= high"

    def test_unscored_companion_never_governs(self, th) -> None:
        """The Penman-Monteith companion can read higher than the scored SPEI;
        it must never be reported as what set the category. Values sit in the
        0.13 / 0.27 bands (#383): SPEI medium, the companion high."""
        irs = [
            _ens("spei_drought_fraction_12mo", "baseline", 0.0, 0.02, 0.03, "fraction"),
            _ens("spei_drought_fraction_12mo", "end_century", 0.15, 0.2, 0.25, "fraction"),
            _ens(
                "spei_pm_drought_fraction_12mo",
                "end_century",
                0.4,
                0.5,
                0.6,
                "fraction",
                scored=False,
            ),
        ]
        hr = HazardResult(
            hazard_id="drought",
            facility_bldg_id="T",
            current_score="low",
            service_life_score="medium",
            indicator_results=irs,
            risk_class=1,
        )
        gm = governing_metric(hr, th)
        assert gm.metric == "spei_drought_fraction_12mo"
        assert gm.value == "0.2"

    def test_no_number_shown_when_no_indicator_reproduces_the_category(self, th) -> None:
        """A category set by a rule no single indicator reproduces gets a dash,
        not a number that did not set it."""
        assert governing_metric(_heat("low"), th).metric == NO_METRIC
        assert governing_metric(_heat("NA"), th).metric == NO_METRIC

    def test_groundwater_band_shows_the_sgma_priority(self, th) -> None:
        meta = {
            "groundwater_sources": [
                {
                    "basin_number": "5-022.08",
                    "basin_name": "Kings",
                    "priority": "High",
                    "band": "high",
                }
            ]
        }
        irs = [
            IndicatorResult(
                indicator_name="groundwater_sustainability",
                horizon_id=h,
                value="high",
                units="sgma_priority_band",
                source_metadata=meta,
            )
            for h in ("baseline", "end_century")
        ]
        hr = HazardResult(
            hazard_id="water_supply_drought",
            facility_bldg_id="T",
            current_score="high",
            service_life_score="high",
            indicator_results=irs,
            risk_class=1,
        )
        gm = governing_metric(hr, th)
        assert gm.value == "SGMA High priority: Kings [5-022.08]"
        assert "SGMA" in gm.bands

    def test_categorical_bands_are_listed(self, th) -> None:
        assert "very_high -> high" in describe_bands("landslides", "susceptibility_class", th)


class TestOutputsCarryTheMetric:
    def _fa(self, th):
        f = Facility(
            bldg_id="T",
            bldg_name="t",
            address="1 Main",
            city="Sacramento",
            county="Sacramento",
            latitude=38.58,
            longitude=-121.49,
        )
        hr = _heat("high")
        return FacilityAssessment(
            facility=f, hazard_results=[hr], leed_row=assess_to_leed_row(f, [hr], thresholds=th)
        )

    def test_leed_row(self, th) -> None:
        row = self._fa(th).leed_row["extreme_heat"]
        assert row["governing_metric"] == "days_above_threshold"
        assert row["governing_value"] == "44.5"
        assert row["governing_bands"] == "low < 15 <= medium < 30 <= high"

    def test_without_thresholds_the_metric_is_unknown_not_guessed(self) -> None:
        f = Facility(bldg_id="T", bldg_name="t", address="1", city="c", county="c")
        row = assess_to_leed_row(f, [_heat("high")])["extreme_heat"]
        assert all(row[k] == NO_METRIC for k in METRIC_COLUMN_KEYS)

    def test_geojson_and_summary_csv(self, th, tmp_path) -> None:
        pa = PortfolioAssessment(facilities=[self._fa(th)], scenario="ssp370", horizons=[])
        props = json.loads(pa.to_geojson(tmp_path / "m.geojson").read_text())["features"][0][
            "properties"
        ]
        assert props["governing_metric_extreme_heat"] == "days_above_threshold"
        assert props["governing_value_extreme_heat"] == "44.5"
        assert props["governing_bands_extreme_heat"] == "low < 15 <= medium < 30 <= high"
        import csv

        with pa.to_summary_csv(tmp_path / "s.csv").open() as fh:
            rows = list(csv.DictReader(fh))
        assert rows[0]["governing_metric"] == "days_above_threshold"
        assert rows[0]["governing_value"] == "44.5"
        assert rows[0]["governing_bands"] == "low < 15 <= medium < 30 <= high"


class TestEveryIndicatorIsShown:
    """The full breakdown: every indicator behind a hazard, not just the one
    that set its category."""

    def _heat_with_companion(self):
        hr = _heat("high")
        # annual_mean_max_temp is reported but has no bands: listed, never scored
        hr.indicator_results.append(
            _ens("annual_mean_max_temp", "end_century", 80.0, 82.0, 84.0, "degF")
        )
        return hr

    def test_every_service_life_indicator_is_listed(self, th) -> None:
        from cal_resilience.scoring.metric import indicator_metrics

        rows = {m["indicator"]: m for m in indicator_metrics(self._heat_with_companion(), th)}
        assert set(rows) == {"days_above_threshold", "days_above_95f", "annual_mean_max_temp"}
        assert rows["days_above_threshold"]["category"] == "high"
        assert rows["days_above_threshold"]["role"] == "governing"
        assert rows["days_above_95f"]["category"] == "medium"
        assert rows["days_above_95f"]["role"] == "contributing"
        assert rows["days_above_95f"]["value"] == "25"
        assert rows["days_above_95f"]["bands"].startswith("low < ")
        assert rows["annual_mean_max_temp"]["role"] == "reported (not scored)"
        assert rows["annual_mean_max_temp"]["category"] == NO_METRIC
        assert sum(m["role"] == "governing" for m in rows.values()) == 1

    def test_hazard_metrics_csv_geojson_and_workbook(self, th, tmp_path) -> None:
        import csv

        import openpyxl

        from cal_resilience.scoring.metric import indicator_metrics

        f = Facility(
            bldg_id="T",
            bldg_name="t",
            address="1 Main",
            city="Sacramento",
            county="Sacramento",
            latitude=38.58,
            longitude=-121.49,
        )
        hr = self._heat_with_companion()
        fa = FacilityAssessment(
            facility=f,
            hazard_results=[hr],
            leed_row=assess_to_leed_row(f, [hr], thresholds=th),
            indicator_metrics=indicator_metrics(hr, th),
        )
        pa = PortfolioAssessment(facilities=[fa], scenario="ssp370", horizons=[])

        with pa.to_hazard_metrics_csv(tmp_path / "m.csv").open() as fh:
            rows = list(csv.DictReader(fh))
        assert len(rows) == 3
        dat = next(r for r in rows if r["indicator"] == "days_above_threshold")
        assert dat["value"] == "44.5" and dat["category"] == "high" and dat["role"] == "governing"

        props = json.loads(pa.to_geojson(tmp_path / "m.geojson").read_text())["features"][0][
            "properties"
        ]
        # Option B: the map carries the governing metric only; every other
        # indicator is in the hazard-metrics CSV (join on bldg_id).
        assert props["governing_metric_extreme_heat"] == "days_above_threshold"
        assert not any(k.startswith(("value_", "category_")) for k in props)

        wb = openpyxl.load_workbook(pa.to_leed_workbook(tmp_path / "m.xlsx"))
        bands = wb["Indicator Bands"]
        found = [
            r
            for r in bands.iter_rows(min_row=5, values_only=True)
            if r[1] == "days_above_threshold"
        ]
        assert found and found[0][4] == "low < 15 <= medium < 30 <= high"


class TestTies:
    """When several scored indicators reach the hazard's category, the hazard
    holds it through any of them: the first is governing, the rest are named."""

    def _tied_heat(self):
        irs = [
            _ens("days_above_threshold", "baseline", 7.0, 7.3, 7.5),
            _ens("days_above_95f", "baseline", 1.0, 2.0, 3.0),
            _ens("days_above_threshold", "end_century", 38.0, 44.5, 49.0),  # high (>= 30)
            _ens("days_above_95f", "end_century", 50.0, 55.0, 60.0),  # high (>= 45)
            _ens("days_above_100f", "end_century", 2.0, 3.0, 4.0),  # low
        ]
        return HazardResult(
            hazard_id="extreme_heat",
            facility_bldg_id="T",
            current_score="low",
            service_life_score="high",
            indicator_results=irs,
            risk_class=1,
        )

    def test_tie_is_named_not_hidden(self, th) -> None:
        gm = governing_metric(self._tied_heat(), th)
        assert gm.metric == "days_above_threshold"
        assert gm.also == "days_above_95f"
        assert gm.as_row()["governing_also"] == "days_above_95f"

    def test_no_tie_reads_dash(self, th) -> None:
        assert governing_metric(_heat("high"), th).also == NO_METRIC

    def test_roles_mark_the_tie(self, th) -> None:
        from cal_resilience.scoring.metric import indicator_metrics

        roles = {m["indicator"]: m["role"] for m in indicator_metrics(self._tied_heat(), th)}
        assert roles == {
            "days_above_threshold": "governing",
            "days_above_95f": "co-governing",
            "days_above_100f": "contributing",
        }
