"""Fusion engine service.

Implements baseline (static-only) and proposed (static + repo + LLM)
scoring, ranking, and risk classification.

NOTE: The weights used are prototype/configurable weights.
They are NOT claimed to be optimal or scientifically proven.
"""

from __future__ import annotations

from typing import Any

from app.models.fusion import FusionWeights
from app.models.priority_score import PriorityScore
from app.services.normalization import NormalizedFeatures


def compute_baseline_score(nf: NormalizedFeatures, weights: FusionWeights) -> float:
    """Compute static-metric-only baseline score.

    baseline = w_complexity * complexity + w_dup * duplication + w_mi * maintainability_risk
    """
    norm = nf.normalized
    score = (
        weights.baseline_complexity * norm.get("complexity_avg", 0.0)

++
        + weights.baseline_duplication * norm.get("duplication_proxy", 0.0)
        + weights.baseline_maintainability * norm.get("maintainability_risk", 0.0)
    )
    return round(max(0.0, min(1.0, score)), 6)


def compute_proposed_score(nf: NormalizedFeatures, weights: FusionWeights) -> float:
    """Compute context-aware proposed score.

    proposed = w_static * static_score + w_repo * repo_score + w_llm * llm_score
    """
    norm = nf.normalized

    # Static sub-score (average of static features)
    static_features = [
        norm.get("complexity_avg", 0.0),
        norm.get("duplication_proxy", 0.0),
        norm.get("maintainability_risk", 0.0),
        norm.get("code_smell_count", 0.0),
    ]
    static_score = sum(static_features) / len(static_features) if static_features else 0.0

    # Repository sub-score (average of repo features)
    repo_features = [
        norm.get("churn", 0.0),
        norm.get("change_frequency", 0.0),

        norm.get("contributor_count", 0.0),
        norm.get("bug_fix_ratio", 0.0),
        norm.get("issue_risk_score", 0.0),
    ]
    repo_score = sum(repo_features) / len(repo_features) if repo_features else 0.0

    # LLM sub-score (average of LLM features)
    llm_features = [
        norm.get("debt_severity", 0.0),
        norm.get("urgency", 0.0),
        norm.get("llm_maintainability_risk", 0.0),
    ]
    llm_score = sum(llm_features) / len(llm_features) if llm_features else 0.0

    score = (
        weights.proposed_static * static_score
        + weights.proposed_repo * repo_score
        + weights.proposed_llm * llm_score
    )
    return round(max(0.0, min(1.0, score)), 6)


def classify_risk(score: float, weights: FusionWeights) -> str:
    """Classify a score into High / Medium / Low risk using configurable thresholds."""
    if score >= weights.risk_high_threshold:
        return "High"
    elif score >= weights.risk_medium_threshold:
        return "Medium"
    else:
        return "Low"


def rank_artifacts(
    normalized: dict[str, NormalizedFeatures],
    weights: FusionWeights | None = None,
) -> dict[str, dict[str, Any]]:
    """Compute scores, ranks, and risk levels for all artifacts.

    Returns dict mapping file_path → {
        baseline_score, proposed_score,
        baseline_rank, proposed_rank,
        rank_shift, risk_level,
        baseline_priority, proposed_priority  (PriorityScore objects)
    }
    """
    if weights is None:
        weights = FusionWeights()

    # Compute scores
    scored: list[dict[str, Any]] = []
    for fp, nf in normalized.items():
        baseline = compute_baseline_score(nf, weights)
        proposed = compute_proposed_score(nf, weights)
        scored.append({
            "file_path": fp,
            "baseline_score": baseline,
            "proposed_score": proposed,
        })

    # Rank by baseline (descending score → rank 1 = highest)
    baseline_sorted = sorted(scored, key=lambda x: x["baseline_score"], reverse=True)
    for rank, item in enumerate(baseline_sorted, 1):
        item["baseline_rank"] = rank

    # Rank by proposed (descending score → rank 1 = highest)
    proposed_sorted = sorted(scored, key=lambda x: x["proposed_score"], reverse=True)
    for rank, item in enumerate(proposed_sorted, 1):
        item["proposed_rank"] = rank

    # Build result dict
    results: dict[str, dict[str, Any]] = {}
    for item in scored:
        fp = item["file_path"]
        rank_shift = item["baseline_rank"] - item["proposed_rank"]
        risk = classify_risk(item["proposed_score"], weights)

        item["rank_shift"] = rank_shift
        item["risk_level"] = risk

        item["baseline_priority"] = PriorityScore(
            score=item["baseline_score"],
            rank=item["baseline_rank"],
            risk_level=classify_risk(item["baseline_score"], weights),
        )
        item["proposed_priority"] = PriorityScore(
            score=item["proposed_score"],
            rank=item["proposed_rank"],
            risk_level=risk,
        )

        results[fp] = item

    return results
