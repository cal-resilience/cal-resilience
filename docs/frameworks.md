# Framework Mapping

A cross-walk between the four frameworks this package blends. Useful when
reading the output: every row in the LEED workbook is backed by one or more
indicators whose origin is traceable through this table.

## LEED v5 hazards × Arup sub-taxonomy × CDCR/DSH

| LEED v5 Hazard                  | CA Material | Arup sub-taxonomy | CDCR/DSH indicator parallel                   | This package's indicators                                              |
|---------------------------------|-------------|-------------------|-----------------------------------------------|------------------------------------------------------------------------|
| Drought                         | yes         | derived           | 12-month SPEI                                 | `spei_drought_fraction_12mo` (SPI and Penman-Monteith SPEI reported, not scored) |
| Earthquake                      | yes         | earthquake        | PGA(2% in 50 yr)                              | `pga_2pct_50yr`                                                        |
| Extreme Cold                    | low         | heat              | Days below 32 °F, HDD(65 °F)                  | `days_below_32f`, `hdd_65f`                                            |
| **Extreme Heat**                | **yes**     | heat              | Days above EHT, CDD(65 °F), heatwaves, mean daily max | `days_above_threshold`, `heatwave_count`, `cdd_65f`, `days_above_95f`, `days_above_100f` (`annual_mean_max_temp` reported, not scored) |
| Flooding                        | yes         | flood             | FEMA SFHA, 1-day max precipitation             | `fema_sfha_coastal_vve`, `fema_sfha_riverine_ae` (continuous-precipitation indicator deferred to v0.2) |
| High-Wind Areas                 | yes         | wind              | Max daily wind speed                          | `annual_max_daily_wind`                                                |
| Landslides and Unstable Soils   | medium      | derived           | CGS Map Sheet 58 susceptibility class         | `susceptibility_class`                                                 |
| Sea Level Rise and Storm Surge  | coastal     | flood             | Projected SLR vs ground elevation             | `exposure_at_2050`, `exposure_at_2100`                                 |
| Tsunami                         | coastal     | flood             | CGS tsunami hazard area inclusion             | `in_tsunami_hazard_area`                                               |
| Water-supply drought (framework addition) | yes | derived | Runoff deficit in source basins; groundwater basin priority | `annual_runoff_deficit`, `groundwater_sustainability` (snowpack and soil moisture reported, not scored) |
| Wildfire                        | yes         | derived           | CAL FIRE FHSZ, compound fire weather          | `fhsz_class`, `near_field_exposure_500m`, `compound_fire_weather_days` (`hectares_burned` planned) |
| Wildfire Smoke                  | yes         | derived           | Smoke days (PM2.5 > 35 µg/m³)                 | `smoke_days` _(not assessed: no Cal-Adapt PM2.5 product)_              |
| Hail / Hurricanes / Tornadoes / Winter Storms | no | wind/derived    | Not material to CA portfolio                  | Enumerated but emitted as NA                                           |

## Indicators × Arup Risk Class achieved

Every hazard result in this package reports `risk_class=1` unless the module
says otherwise. The table below records which indicators could achieve a
higher class given the data source already in place:

| Indicator                      | Implemented Class | Achievable Class with existing data | To reach Class 2/3                         |
|--------------------------------|-------------------|-------------------------------------|--------------------------------------------|
| `days_above_threshold` (heat)  | 1                 | 2 (per-facility EHT, ensemble)      | Facility-specific heat-health study        |
| `fhsz_class`                   | 1                 | 1                                   | Field-based fuel survey                    |
| `fema_sfha`                    | 1                 | 1                                   | LiDAR-based hydrologic model               |
| `exposure_at_2050`             | 1                 | 2 (DEM at 1 m)                      | Coastal-engineering storm-surge model      |
| `cdd_65f`                      | 1                 | 2 (building-envelope sim)           | EnergyPlus / IES-VE whole-building sim     |

## Scenario selection

| Framework         | Recommended scenario       | Our default                  |
|-------------------|----------------------------|------------------------------|
| CDCR 2023         | RCP 8.5 (4th Assessment)   | SSP3-7.0 (5th Assessment), comparable emissions trajectory |
| DSH 2024–25       | SSP3-7.0                   | SSP3-7.0                     |
| OPC 2024 SLR      | Intermediate-High (most structures); High (critical infrastructure) | High (long-lived civic buildings) |
| LEED v5           | "At least two scenarios"   | SSP3-7.0 default; SSP5-8.5 for sensitivity |
| J.P. Morgan 2026  | Tail-risk via SSP5-8.5     | Available via `--scenario`   |

## Reproducibility chain

```
config/hazards.yaml    (which indicators → which sources)
         │
         ▼
config/thresholds.yaml (indicator values → LEED low/medium/high)
         │
         ▼
hazards/{name}.py      (HazardAssessor subclass computes the indicator)
         │
         ▼
data_sources/{name}.py (DataSource subclass fetches the underlying data)
         │
         ▼
config/sources.yaml    (citation + vintage for the output workbook)
```

Each step is independently diffable, testable, and replaceable. This is the
essence of why the framework is modular: changing a threshold does not touch
analytics code; upgrading to the 6th CA Climate Assessment touches only
`data_sources/cal_adapt.py`.
