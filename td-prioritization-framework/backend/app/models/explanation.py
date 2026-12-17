"""Explanation / explainability models."""

from pydantic import BaseModel, Field


class ContributingFactor(BaseModel):
    """A single factor contributing to an artifact's priority score."""

    factor: str = Field(..., description="Human-readable factor name")
    normalized_value: float = Field(
        ..., description="Normalized value of this factor (0-1)"
    )
    contribution: float = Field(
        ..., description="Weighted contribution to the final score"
    )


class ExplanationReport(BaseModel):
    """Full explanation for an artifact's priority score."""

    rationale: str = Field(
        "", description="Human-readable explanation of the priority"
    )
    contributing_factors: list[ContributingFactor] = Field(
        default_factory=list, description="Individual contributing factors"
    )
