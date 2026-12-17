"""Unit tests for feature normalization — Stage 7."""

import pytest

from app.models.static_metrics import StaticMetrics
from app.models.repo_analytics import RepoAnalytics
from app.models.llm_analysis import LLMSemanticAnalysis
from app.services.feature_integration import ArtifactFeatures
from app.services.normalization import (
    NormalizedFeatures,
    min_max_normalize,
    normalize_features,
)


# ── min_max_normalize ──────────────────────────────────────────────────────

class TestMinMaxNormalize:
    def test_normal_range(self):
        result = min_max_normalize([10.0, 20.0, 30.0])
        assert result == [0.0, 0.5, 1.0]

    def test_identical_values(self):
        """max == min should return all zeros, no division by zero."""
        result = min_max_normalize([5.0, 5.0, 5.0])
        assert result == [0.0, 0.0, 0.0]

    def test_empty_list(self):
        result = min_max_normalize([])
        assert result == []

    def test_single_value(self):
        result = min_max_normalize([42.0])
        assert result == [0.0]

    def test_two_values(self):
        result = min_max_normalize([0.0, 100.0])
        assert result == [0.0, 1.0]

    def test_negative_values(self):
        result = min_max_normalize([-10.0, 0.0, 10.0])
        assert result == [0.0, 0.5, 1.0]

    def test_all_zeros(self):
        result = min_max_normalize([0.0, 0.0, 0.0])
        assert result == [0.0, 0.0, 0.0]


# ── Helpers ────────────────────────────────────────────────────────────────

def _af(fp: str, sm_kw: dict | None = None, ra_kw: dict | None = None) -> ArtifactFeatures:
    return ArtifactFeatures(
        file_path=fp,
        static_metrics=StaticMetrics(**(sm_kw or {})),
        repo_analytics=RepoAnalytics(**(ra_kw or {})),
        has_static_metrics=True,
        has_repo_analytics=True,
    )


# ── normalize_features ────────────────────────────────────────────────────

class TestNormalizeFeatures:
    def test_basic_normalization(self):
        artifacts = {
            "a.py": _af("a.py", {"complexity_avg": 2.0, "maintainability_index": 80.0}),
            "b.py": _af("b.py", {"complexity_avg": 10.0, "maintainability_index": 40.0}),
        }
        result = normalize_features(artifacts)

        assert result["a.py"].normalized["complexity_avg"] == 0.0
        assert result["b.py"].normalized["complexity_avg"] == 1.0

    def test_maintainability_inversion(self):
        """Higher MI → lower maintainability_risk."""
        artifacts = {
            "high.py": _af("high.py", {"maintainability_index": 90.0}),
            "low.py": _af("low.py", {"maintainability_index": 30.0}),
        }
        result = normalize_features(artifacts)

        # high MI → normalized MI close to 1 → m_risk = 1-1 = 0
        assert result["high.py"].normalized["maintainability_risk"] < \
               result["low.py"].normalized["maintainability_risk"]

    def test_preserves_raw_values(self):
        artifacts = {
            "a.py": _af("a.py", {"complexity_avg": 5.5}),
        }
        result = normalize_features(artifacts)
        assert result["a.py"].raw["complexity_avg"] == 5.5

    def test_missing_llm_uses_defaults(self):
        artifacts = {
            "a.py": _af("a.py"),
        }
        result = normalize_features(artifacts, llm_results=None)
        assert "debt_severity" in result["a.py"].normalized
        assert result["a.py"].raw["debt_severity"] == 0.0

    def test_with_llm_results(self):
        artifacts = {
            "a.py": _af("a.py"),
            "b.py": _af("b.py"),
        }
        llm = {
            "a.py": LLMSemanticAnalysis(debt_severity=2.0, urgency=1.0, maintainability_risk=3.0),
            "b.py": LLMSemanticAnalysis(debt_severity=8.0, urgency=9.0, maintainability_risk=7.0),
        }
        result = normalize_features(artifacts, llm)
        assert result["a.py"].normalized["debt_severity"] == 0.0
        assert result["b.py"].normalized["debt_severity"] == 1.0

    def test_identical_values_no_crash(self):
        """All identical values should produce 0.0 normalized, no division error."""
        artifacts = {
            "a.py": _af("a.py", {"complexity_avg": 5.0}),
            "b.py": _af("b.py", {"complexity_avg": 5.0}),
        }
        result = normalize_features(artifacts)
        assert result["a.py"].normalized["complexity_avg"] == 0.0
        assert result["b.py"].normalized["complexity_avg"] == 0.0

    def test_empty_artifacts(self):
        result = normalize_features({})
        assert len(result) == 0

    def test_all_zero_values(self):
        artifacts = {
            "a.py": _af("a.py", {"complexity_avg": 0.0, "complexity_max": 0.0}),
            "b.py": _af("b.py", {"complexity_avg": 0.0, "complexity_max": 0.0}),
        }
        result = normalize_features(artifacts)
        assert result["a.py"].normalized["complexity_avg"] == 0.0

    def test_normalized_values_in_range(self):
        """All normalized values should be in [0, 1]."""
        artifacts = {
            "a.py": _af("a.py", {"complexity_avg": 1.0, "maintainability_index": 90.0},
                         {"churn": 10, "change_frequency": 2}),
            "b.py": _af("b.py", {"complexity_avg": 20.0, "maintainability_index": 20.0},
                         {"churn": 1000, "change_frequency": 50}),
            "c.py": _af("c.py", {"complexity_avg": 8.0, "maintainability_index": 55.0},
                         {"churn": 400, "change_frequency": 20}),
        }
        result = normalize_features(artifacts)
        for fp, nf in result.items():
            for key, val in nf.normalized.items():
                assert 0.0 <= val <= 1.0, f"{fp}.{key} = {val} out of range"
