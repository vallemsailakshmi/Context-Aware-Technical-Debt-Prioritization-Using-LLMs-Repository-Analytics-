"""Pipeline data models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.models.evaluation import EvaluationResult
from app.models.explanation import ExplanationReport
from app.models.fusion import FusionWeights
from app.models.priority_score import PriorityScore
from app.models.repo_analytics import GitHubIssueContext
from app.services.normalization import NormalizedFeatures


class PipelineConfig(BaseModel):
    """Configuration for a full analysis pipeline run."""

    repo_url: str
    branch: str = "main"
    shallow_clone: bool = True
    history_commit_limit: int = Field(default=3000, gt=0)
    use_llm: bool = True
    openai_api_key: str | None = Field(default=None, exclude=True)
    anthropic_api_key: str | None = Field(default=None, exclude=True)
    weights: FusionWeights = Field(default_factory=FusionWeights)


class ArtifactResult(BaseModel):
    """Complete analysis results for a single artifact."""

    file_path: str
    analysis_method: str = "unknown"
    analysis_provider: str | None = None
    analysis_model: str | None = None
    baseline_priority: PriorityScore
    proposed_priority: PriorityScore
    rank_shift: int
    risk_level: str
    explanation: ExplanationReport
    # Optionally store raw/normalized values if UI needs them
    normalized_features_raw: dict[str, float] = Field(default_factory=dict)
    normalized_features_norm: dict[str, float] = Field(default_factory=dict)
    linked_issues: list[GitHubIssueContext] = Field(default_factory=list)


class SemanticAnalysisSummary(BaseModel):
    """Counts and model provenance for semantic analysis in one repository run."""

    llm_analyzed_files: int = 0
    heuristic_fallback_files: int = 0
    provider_counts: dict[str, int] = Field(default_factory=dict)
    model_counts: dict[str, int] = Field(default_factory=dict)


class PipelineResult(BaseModel):
    """Complete output of the full analysis pipeline."""

    repo_url: str
    commit_sha: str
    total_files_analyzed: int
    evaluation: EvaluationResult
    artifacts: list[ArtifactResult] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    semantic_analysis: SemanticAnalysisSummary = Field(default_factory=SemanticAnalysisSummary)
