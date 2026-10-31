"""Cal Resilience — open-source climate and natural-hazard resilience
screening for California building portfolios, built on Cal-Adapt and
California's 5th Climate Change Assessment.

Covers both climate-driven hazards (extreme heat, drought, wildfire,
flooding, sea-level rise, wildfire smoke, high wind, extreme cold) and
non-climate natural hazards (earthquake, tsunami, landslides) from the
LEED v5 Climate Resilience Assessment template. The default portfolio
source is the DGS State Property Inventory (SPI); the architecture is
portfolio-agnostic — any portfolio can be supplied via ``--portfolio``.

Public API is deliberately minimal. Most work is done through the pipeline
and hazard plugin system.

Typical usage:

    from cal_resilience import Pipeline, load_config

    cfg = load_config()
    pipeline = Pipeline(cfg)
    results = pipeline.assess_portfolio("data/interim/portfolio_geocoded.parquet")
    results.to_leed_workbook("data/processed/assessment.xlsx")
"""

from __future__ import annotations

__version__ = "0.1.0"

from cal_resilience.config import AppConfig, load_config

__all__ = [
    "AppConfig",
    "__version__",
    "load_config",
]
