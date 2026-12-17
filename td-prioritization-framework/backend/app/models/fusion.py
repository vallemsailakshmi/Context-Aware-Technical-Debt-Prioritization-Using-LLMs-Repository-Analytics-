"""Fusion engine models and weight configuration."""

from pydantic import BaseModel, Field


class FusionWeights(BaseModel):
    """Configurable fusion weights for score calculation.

    NOTE: These are prototype/configurable weights.
    They are NOT claimed to be optimal or scientifically proven.
    """

    # --- Baseline weights (static-metric-only) ---
    baseline_complexity: float = Field(0.40, description="Baseline: complexity weight")
    baseline_duplication: float = Field(0.30, description="Baseline: duplication weight")
    baseline_maintainability: float = Field(
        0.30, description="Baseline: maintainability-risk weight"
    )

    # --- Proposed category weights ---
    proposed_static: float = Field(0.35, description="Proposed: static-metrics weight")
    proposed_repo: float = Field(
        0.35, description="Proposed: repository-analytics weight"
    )
    proposed_llm: float = Field(0.30, description="Proposed: LLM-analysis weight")

    # --- Risk-level thresholds ---
    risk_high_threshold: float = Field(
        0.7, description="Score >= this → High risk"
    )
    risk_medium_threshold: float = Field(
        0.4, description="Score >= this → Medium risk"
    )
