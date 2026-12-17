"""Unit tests for the explainability service — Stage 9."""

import pytest


from app.models.priority_score import PriorityScore
from app.models.fusion import FusionWeights
from app.models.llm_analysis import LLMSemanticAnalysis
from app.services.normalization import NormalizedFeatures
from app.services.explainability import (
    generate_explanation,
    _determine_impact,
)


def _nf(fp: str, **norm_kw) -> NormalizedFeatures:
    nf = NormalizedFeatures(fp)
    nf.normalized = {k: 0.0 for k in [
        "complexity_avg", "maintainability_risk", "churn",
        "change_frequency", "debt_severity",
    ]}
    nf.normalized.update(norm_kw)
    nf.raw = {k: v * 100 for k, v in nf.normalized.items()}
    return nf


class TestExplainability:
    def test_determine_impact(self):
        assert _determine_impact(0.8, 1.0) == "High"
        assert _determine_impact(0.5, 1.0) == "Medium"
        assert _determine_impact(0.2, 1.0) == "Low"

    def test_generate_explanation_high_risk(self):
        nf = _nf("main.py", complexity_avg=0.9, churn=0.8, debt_severity=0.7)
        priority = PriorityScore(score=0.85, rank=1, risk_level="High")
        llm = LLMSemanticAnalysis(
            debt_present=True, debt_severity=7.0, urgency=5.0,
            maintainability_risk=6.0, debt_type="Code Complexity",
            intent_summary="test", rationale="The code is very complex.",
            source="heuristic_fallback"
        )
        
        report = generate_explanation("main.py", nf, llm, priority)

        assert "immediate attention" in report.rationale
        assert "Cyclomatic Complexity" in report.rationale
        assert "LLM Rationale: The code is very complex." in report.rationale
        
        # Check factors
        assert len(report.contributing_factors) == 3
        factor_names = [f.factor.split(' (')[0] for f in report.contributing_factors]
        assert "Cyclomatic Complexity" in factor_names
        assert "Code Churn" in factor_names
        assert "Semantic Debt Severity" in factor_names

        # Check sorting (highest value first)
        assert report.contributing_factors[0].factor.startswith("Cyclomatic Complexity")  # 0.9
        assert report.contributing_factors[1].factor.startswith("Code Churn")             # 0.8
        assert report.contributing_factors[2].factor.startswith("Semantic Debt Severity") # 0.7

    def test_generate_explanation_low_risk_no_factors(self):
        nf = _nf("clean.py")
        priority = PriorityScore(score=0.1, rank=50, risk_level="Low")
        
        report = generate_explanation("clean.py", nf, None, priority)

        assert "healthy" in report.rationale
        assert "No significant risk factors" in report.rationale
        assert len(report.contributing_factors) == 0

    def test_generate_explanation_medium_risk(self):
        nf = _nf("utils.py", maintainability_risk=0.5)
        priority = PriorityScore(score=0.5, rank=20, risk_level="Medium")
        
        report = generate_explanation("utils.py", nf, None, priority)

        assert "moderate technical debt" in report.rationale
        assert len(report.contributing_factors) == 1
        assert report.contributing_factors[0].factor.startswith("Maintainability Risk")
        assert "Value: 50" in report.contributing_factors[0].factor

    def test_significance_threshold(self):
        """Values below 0.3 should not appear in factors."""
        nf = _nf("test.py", churn=0.29, complexity_avg=0.31)
        priority = PriorityScore(score=0.4, rank=10, risk_level="Low")
        
        report = generate_explanation("test.py", nf, None, priority)
        
        assert len(report.contributing_factors) == 1
        assert report.contributing_factors[0].factor.startswith("Cyclomatic Complexity")
