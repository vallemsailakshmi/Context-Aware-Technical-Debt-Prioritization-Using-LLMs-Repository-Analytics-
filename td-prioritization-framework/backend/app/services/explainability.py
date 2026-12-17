"""Explainability service.

Generates human-readable explanations and identifies top contributing factors
for a given computed priority score.
"""

from __future__ import annotations

from typing import Any

from app.models.explanation import ContributingFactor, ExplanationReport
from app.models.fusion import FusionWeights
from app.models.llm_analysis import LLMSemanticAnalysis
from app.models.priority_score import PriorityScore
from app.services.normalization import NormalizedFeatures


# Mapping of internal feature names to human-readable names and descriptions
FEATURE_METADATA = {
    # Static Metrics
    "complexity_avg": ("Cyclomatic Complexity", "High average code complexity makes paths harder to test and maintain."),
    "complexity_max": ("Max Complexity", "One or more extremely complex functions detected."),
    "maintainability_risk": ("Maintainability Risk", "Low maintainability index indicating hard-to-read code."),
    "duplication_proxy": ("Code Duplication", "High presence of repeated code blocks."),
    "code_smell_count": ("Code Smells", "Number of detected code smells (e.g. large file, TODOs, long lines)."),

    # Repository Analytics
    "churn": ("Code Churn", "High volume of code additions and deletions."),
    "change_frequency": ("Change Frequency", "File is modified very frequently across commits."),
    "contributor_count": ("Contributor Count", "Many different developers modifying this file."),
    "bug_fix_ratio": ("Bug-Fix Ratio", "High percentage of commits related to fixing bugs."),
    "days_since_last_change": ("Staleness", "File has not been touched in a long time (only bad if paired with high debt)."),
    "file_age_days": ("File Age", "File is very old, potentially containing legacy patterns."),
    "issue_risk_score": ("Linked Issue Risk", "Risk signal from related GitHub issue and pull-request status and labels."),

    # LLM Semantic
    "debt_severity": ("Semantic Debt Severity", "LLM indicates severe architectural or semantic technical debt."),
    "urgency": ("Semantic Urgency", "LLM identified immediate refactoring needs."),
    "llm_maintainability_risk": ("LLM Maintainability", "LLM detected structural maintainability issues."),
}


def _determine_impact(normalized_value: float, weight: float) -> str:
    """Determine the impact level of a given contributing factor.
    
    This uses a simple threshold over the feature's activation (0-1).
    """
    if normalized_value >= 0.7:
        return "High"
    elif normalized_value >= 0.4:
        return "Medium"
    else:
        return "Low"


def generate_explanation(
    file_path: str,
    normalized_features: NormalizedFeatures,
    llm_analysis: LLMSemanticAnalysis | None,
    proposed_priority: PriorityScore,
    weights: FusionWeights | None = None,
) -> ExplanationReport:
    """Generate a human-readable explanation report for a prioritized artifact.

    Args:
        file_path: Artifact file path.
        normalized_features: Features (both raw and normalized).
        llm_analysis: Semantic analysis result.
        proposed_priority: The computed PriorityScore.
        weights: The weights used to compute the score (used to interpret factor importance).

    Returns:
        ExplanationReport detailing contributing factors and a summary.
    """
    if weights is None:
        weights = FusionWeights()

    factors: list[ContributingFactor] = []
    norm = normalized_features.normalized
    raw = normalized_features.raw

    # Only include factors that meaningfully contributed to the score (e.g. > 0.3 normalized)
    # This prevents the explanation from being cluttered with negligible factors.
    SIGNIFICANCE_THRESHOLD = 0.3

    for feature_key, (human_name, description) in FEATURE_METADATA.items():
        val = norm.get(feature_key, 0.0)
        raw_val = raw.get(feature_key, 0.0)

        if val >= SIGNIFICANCE_THRESHOLD:
            factors.append(
                ContributingFactor(
                    factor=f"{human_name} (Value: {raw_val})",
                    normalized_value=round(val, 4),
                    contribution=round(val * 1.0, 4)
                )
            )

    # Sort factors by impact/value descending
    factors.sort(key=lambda x: x.normalized_value, reverse=True)

    # Build summary
    if proposed_priority.risk_level == "High":
        summary_intro = f"Artifact '{file_path}' requires immediate attention."
    elif proposed_priority.risk_level == "Medium":
        summary_intro = f"Artifact '{file_path}' exhibits moderate technical debt."
    else:
        summary_intro = f"Artifact '{file_path}' is currently healthy."

    if factors:
        top_factor_names = [f.factor.split(' (')[0] for f in factors[:3]]
        summary_body = f" Primary risk factors include {', '.join(top_factor_names)}."
    else:
        summary_body = " No significant risk factors were identified."

    summary = summary_intro + summary_body
    
    if llm_analysis and llm_analysis.rationale:
        summary += f" LLM Rationale: {llm_analysis.rationale}"

    return ExplanationReport(
        rationale=summary,
        contributing_factors=factors,
    )
