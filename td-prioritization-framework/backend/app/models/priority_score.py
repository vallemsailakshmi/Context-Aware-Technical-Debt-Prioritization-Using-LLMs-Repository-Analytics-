"""Priority score model."""

from pydantic import BaseModel, Field


class PriorityScore(BaseModel):
    """Computed priority score and ranking for an artifact."""

    score: float = Field(0.0, description="Composite priority score (0-1)")
    rank: int = Field(0, description="Rank among all analyzed artifacts (1 = highest)")
    risk_level: str = Field(
        "Low", description="Risk classification: High, Medium, or Low"
    )
