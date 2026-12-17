"""Evaluation result model."""

from pydantic import BaseModel, Field


class RankingMetrics(BaseModel):
    """Ranking quality against a binary or graded maintenance-risk proxy."""

    precision_at_k: float = 0.0
    recall_at_k: float = 0.0
    ndcg_at_k: float = 0.0


class RiskProxyEvaluation(BaseModel):
    """Retrospective comparison against bug-fix-linked files."""

    label_source: str = "Files changed by keyword-classified bug-fix commits"
    evaluation_window: str = "Same repository history window used to compute ranking features"
    k: int = 10
    labeled_file_count: int = 0
    positive_file_count: int = 0
    static_baseline: RankingMetrics = Field(default_factory=RankingMetrics)
    proposed: RankingMetrics = Field(default_factory=RankingMetrics)
    limitation: str = (
        "Exploratory retrospective proxy only: bug-fix labels are derived from commit "
        "messages in the same history window as ranking features and are not independent "
        "ground truth or a prospective validation."
    )


class RankShiftEntry(BaseModel):
    """Rank-shift information for a single artifact."""

    file_path: str
    baseline_rank: int
    proposed_rank: int
    rank_shift: int = Field(
        ..., description="baseline_rank - proposed_rank (positive = moved up)"
    )
    absolute_shift: int = Field(..., description="abs(rank_shift)")


class EvaluationResult(BaseModel):
    """Statistical comparison between baseline and proposed rankings."""

    spearman_correlation: float = Field(
        0.0, description="Spearman rank correlation (-1 to 1)"
    )
    kendall_tau: float = Field(
        0.0, description="Kendall's Tau correlation (-1 to 1)"
    )
    rank_shifts: list[RankShiftEntry] = Field(
        default_factory=list, description="Per-artifact rank shift details"
    )
    most_reprioritized: list[RankShiftEntry] = Field(
        default_factory=list,
        description="Top artifacts by absolute rank shift",
    )
    note: str = Field(
        "No manually validated ground-truth technical-debt labels were supplied. "
        "Therefore Top-K accuracy cannot be claimed.",
        description="Disclaimer about ground-truth availability",
    )
    risk_proxy: RiskProxyEvaluation | None = None
