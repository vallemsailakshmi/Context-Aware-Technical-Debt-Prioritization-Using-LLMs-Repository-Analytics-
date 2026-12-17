"""Feature normalization service.

Normalizes all numeric features using min-max normalization before fusion.
Preserves both raw and normalized values.
"""

from __future__ import annotations

from typing import Any

from app.models.static_metrics import StaticMetrics
from app.models.repo_analytics import RepoAnalytics
from app.models.llm_analysis import LLMSemanticAnalysis
from app.services.feature_integration import ArtifactFeatures


def min_max_normalize(values: list[float]) -> list[float]:
    """Apply min-max normalization to a list of values.

    Returns values scaled to [0, 1].
    Handles max == min without division by zero (returns 0.0 for all).
    """
    if not values:
        return []

    min_val = min(values)
    max_val = max(values)

    if max_val == min_val:
        return [0.0] * len(values)

    return [(v - min_val) / (max_val - min_val) for v in values]


class NormalizedFeatures:
    """Container for raw and normalized feature values for a single artifact."""

    def __init__(self, file_path: str):
        self.file_path = file_path

        # Raw values
        self.raw: dict[str, float] = {}
        # Normalized values [0, 1]
        self.normalized: dict[str, float] = {}

    def __repr__(self) -> str:
        return f"NormalizedFeatures({self.file_path}, norm_keys={list(self.normalized.keys())})"


def normalize_features(
    artifacts: dict[str, ArtifactFeatures],
    llm_results: dict[str, LLMSemanticAnalysis] | None = None,
) -> dict[str, NormalizedFeatures]:
    """Normalize all numeric features across all artifacts.

    For maintainability: maintainability_risk = 1 - normalized_maintainability_index
    (higher maintainability should mean lower risk).

    Args:
        artifacts: Output of integrate_features().
        llm_results: Optional LLM analysis results per file_path.

    Returns:
        Dict mapping file_path → NormalizedFeatures with both raw and normalized values.
    """
    if not artifacts:
        return {}

    file_paths = sorted(artifacts.keys())
    llm_results = llm_results or {}

    # ── Collect raw values ──────────────────────────────────────────────

    raw_data: dict[str, list[float]] = {
        # Static metrics
        "complexity_avg": [],
        "complexity_max": [],
        "maintainability_index": [],
        "duplication_proxy": [],
        "code_smell_count": [],
        # Repo analytics
        "churn": [],
        "change_frequency": [],
        "contributor_count": [],
        "bug_fix_ratio": [],
        "days_since_last_change": [],
        "file_age_days": [],
        "issue_risk_score": [],
        # LLM analysis
        "debt_severity": [],
        "urgency": [],
        "llm_maintainability_risk": [],
    }

    for fp in file_paths:
        af = artifacts[fp]
        sm = af.static_metrics
        ra = af.repo_analytics
        llm = llm_results.get(fp, LLMSemanticAnalysis())

        raw_data["complexity_avg"].append(sm.complexity_avg)
        raw_data["complexity_max"].append(sm.complexity_max)
        raw_data["maintainability_index"].append(sm.maintainability_index)
        raw_data["duplication_proxy"].append(sm.duplication_proxy)
        raw_data["code_smell_count"].append(float(sm.code_smell_count))

        raw_data["churn"].append(float(ra.churn))
        raw_data["change_frequency"].append(float(ra.change_frequency))
        raw_data["contributor_count"].append(float(ra.contributor_count))
        raw_data["bug_fix_ratio"].append(ra.bug_fix_ratio)
        raw_data["days_since_last_change"].append(ra.days_since_last_change)
        raw_data["file_age_days"].append(ra.file_age_days)
        raw_data["issue_risk_score"].append(ra.issue_risk_score)

        raw_data["debt_severity"].append(llm.debt_severity)
        raw_data["urgency"].append(llm.urgency)
        raw_data["llm_maintainability_risk"].append(llm.maintainability_risk)

    # ── Normalize each feature ──────────────────────────────────────────

    normalized_data: dict[str, list[float]] = {}
    for key, values in raw_data.items():
        normalized_data[key] = min_max_normalize(values)

    # ── Build per-artifact result ───────────────────────────────────────

    results: dict[str, NormalizedFeatures] = {}

    for i, fp in enumerate(file_paths):
        nf = NormalizedFeatures(fp)

        # Store raw values
        for key in raw_data:
            nf.raw[key] = raw_data[key][i]

        # Store normalized values
        for key in normalized_data:
            nf.normalized[key] = round(normalized_data[key][i], 6)

        # Maintainability inversion:
        # Higher maintainability_index → lower risk
        # maintainability_risk = 1 - normalized_maintainability_index
        nf.normalized["maintainability_risk"] = round(
            1.0 - nf.normalized["maintainability_index"], 6
        )
        nf.raw["maintainability_risk"] = round(
            100.0 - nf.raw["maintainability_index"], 2
        )

        results[fp] = nf

    return results
