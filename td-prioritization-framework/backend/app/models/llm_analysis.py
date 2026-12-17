"""LLM semantic analysis model."""

from pydantic import BaseModel, Field


class LLMSemanticAnalysis(BaseModel):
    """LLM-based semantic technical-debt analysis for a single artifact."""

    debt_present: bool = Field(False, description="Whether technical debt is detected")
    debt_severity: float = Field(
        0.0, ge=0, le=10, description="Severity of technical debt (0-10)"
    )
    urgency: float = Field(
        0.0, ge=0, le=10, description="Urgency of addressing the debt (0-10)"
    )
    maintainability_risk: float = Field(
        0.0, ge=0, le=10, description="Risk to future maintainability (0-10)"
    )
    debt_type: str = Field(
        "Other",
        description=(
            "Category of debt: Code Complexity, Duplication, Poor Maintainability, "
            "Architecture, Documentation, Testing, Performance, Security, Other"
        ),
    )
    intent_summary: str = Field(
        "", description="Brief summary of technical-debt intent"
    )
    rationale: str = Field(
        "", description="Explanation of why the debt assessment was made"
    )
    source: str = Field(
        "heuristic_fallback",
        description="How the analysis was produced: 'llm_api' or 'heuristic_fallback'",
    )
    provider: str | None = None
    model: str | None = None
