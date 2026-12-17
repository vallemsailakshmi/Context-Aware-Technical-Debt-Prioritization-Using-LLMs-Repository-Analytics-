"""Static code metrics model."""

from pydantic import BaseModel, Field


class StaticMetrics(BaseModel):
    """Static analysis metrics for a single code artifact."""

    complexity_avg: float = Field(0.0, description="Average cyclomatic complexity")
    complexity_max: float = Field(0.0, description="Maximum cyclomatic complexity")
    maintainability_index: float = Field(
        100.0, description="Maintainability index (0-100, higher is better)"
    )
    duplication_proxy: float = Field(
        0.0, description="Duplication proxy score (line-repetition based)"
    )
    code_smell_count: int = Field(0, description="Number of detected code smells")
