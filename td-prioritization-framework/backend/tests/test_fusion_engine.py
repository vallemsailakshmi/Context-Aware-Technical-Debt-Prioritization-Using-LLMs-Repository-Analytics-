"""Unit tests for the fusion engine — Stage 8."""

import pytest

from app.models.fusion import FusionWeights
from app.services.normalization import NormalizedFeatures
from app.services.fusion_engine import (
    classify_risk,
    compute_baseline_score,
    compute_proposed_score,
    rank_artifacts,
)


# ── Helpers ────────────────────────────────────────────────────────────────

def _nf(fp: str, **norm_kw) -> NormalizedFeatures:
    """Build a NormalizedFeatures with given normalized values."""
    nf = NormalizedFeatures(fp)
    defaults = {
        "complexity_avg": 0.0, "complexity_max": 0.0,
        "maintainability_index": 1.0, "maintainability_risk": 0.0,
        "duplication_proxy": 0.0, "code_smell_count": 0.0,
        "churn": 0.0, "change_frequency": 0.0,
        "contributor_count": 0.0, "bug_fix_ratio": 0.0,
        "issue_risk_score": 0.0,
        "days_since_last_change": 0.0, "file_age_days": 0.0,
        "debt_severity": 0.0, "urgency": 0.0,
        "llm_maintainability_risk": 0.0,
    }
    defaults.update(norm_kw)
    nf.normalized = defaults
    nf.raw = {k: v * 100 for k, v in defaults.items()}
    return nf


W = FusionWeights()


# ── Score calculation ──────────────────────────────────────────────────────

class TestBaselineScore:
    def test_zero_inputs(self):
        nf = _nf("a.py")
        score = compute_baseline_score(nf, W)
        assert score == 0.0

    def test_max_inputs(self):
        nf = _nf("a.py", complexity_avg=1.0, duplication_proxy=1.0, maintainability_risk=1.0)
        score = compute_baseline_score(nf, W)
        assert abs(score - 1.0) < 1e-6

    def test_partial_inputs(self):
        nf = _nf("a.py", complexity_avg=0.5, duplication_proxy=0.0, maintainability_risk=0.0)
        score = compute_baseline_score(nf, W)
        expected = 0.40 * 0.5  # = 0.2
        assert abs(score - expected) < 1e-6

    def test_score_in_range(self):
        nf = _nf("a.py", complexity_avg=0.7, duplication_proxy=0.3, maintainability_risk=0.5)
        score = compute_baseline_score(nf, W)
        assert 0.0 <= score <= 1.0


class TestProposedScore:
    def test_zero_inputs(self):
        nf = _nf("a.py")
        score = compute_proposed_score(nf, W)
        assert score == 0.0

    def test_max_inputs(self):
        nf = _nf("a.py",
                  complexity_avg=1.0, duplication_proxy=1.0,
                  maintainability_risk=1.0, code_smell_count=1.0,
                  churn=1.0, change_frequency=1.0,
                  contributor_count=1.0, bug_fix_ratio=1.0,
                  issue_risk_score=1.0,
                  debt_severity=1.0, urgency=1.0,
                  llm_maintainability_risk=1.0)
        score = compute_proposed_score(nf, W)
        assert abs(score - 1.0) < 1e-6

    def test_score_in_range(self):
        nf = _nf("a.py", complexity_avg=0.5, churn=0.8, debt_severity=0.6)
        score = compute_proposed_score(nf, W)
        assert 0.0 <= score <= 1.0

    def test_differs_from_baseline(self):
        """Proposed score uses repo+LLM, so should differ when those are non-zero."""
        nf = _nf("a.py", complexity_avg=0.5, churn=0.9, debt_severity=0.8)
        bs = compute_baseline_score(nf, W)
        ps = compute_proposed_score(nf, W)
        assert bs != ps

    def test_linked_issue_risk_increases_proposed_score(self):
        without_issue_context = _nf("a.py")
        with_issue_context = _nf("a.py", issue_risk_score=1.0)

        assert compute_proposed_score(with_issue_context, W) > compute_proposed_score(
            without_issue_context, W
        )


# ── Risk classification ───────────────────────────────────────────────────

class TestRiskClassification:
    def test_high_risk(self):
        assert classify_risk(0.85, W) == "High"

    def test_medium_risk(self):
        assert classify_risk(0.55, W) == "Medium"

    def test_low_risk(self):
        assert classify_risk(0.2, W) == "Low"

    def test_at_high_threshold(self):
        assert classify_risk(W.risk_high_threshold, W) == "High"

    def test_at_medium_threshold(self):
        assert classify_risk(W.risk_medium_threshold, W) == "Medium"

    def test_just_below_medium(self):
        assert classify_risk(W.risk_medium_threshold - 0.01, W) == "Low"


# ── Ranking ────────────────────────────────────────────────────────────────

class TestRanking:
    def test_rank_ordering(self):
        artifacts = {
            "low.py": _nf("low.py", complexity_avg=0.1),
            "high.py": _nf("high.py", complexity_avg=0.9, duplication_proxy=0.8,
                            maintainability_risk=0.7),
            "mid.py": _nf("mid.py", complexity_avg=0.5, duplication_proxy=0.3),
        }
        result = rank_artifacts(artifacts)

        # Highest score gets rank 1
        assert result["high.py"]["baseline_rank"] == 1
        assert result["low.py"]["baseline_rank"] == 3

    def test_ranks_are_unique(self):
        artifacts = {
            f"file_{i}.py": _nf(f"file_{i}.py", complexity_avg=i * 0.1)
            for i in range(5)
        }
        result = rank_artifacts(artifacts)
        baseline_ranks = [r["baseline_rank"] for r in result.values()]
        proposed_ranks = [r["proposed_rank"] for r in result.values()]
        assert sorted(baseline_ranks) == list(range(1, 6))
        assert sorted(proposed_ranks) == list(range(1, 6))

    def test_ranks_form_1_to_n(self):
        n = 4
        artifacts = {
            f"f{i}.py": _nf(f"f{i}.py", complexity_avg=i * 0.2)
            for i in range(n)
        }
        result = rank_artifacts(artifacts)
        for approach in ("baseline_rank", "proposed_rank"):
            ranks = sorted(r[approach] for r in result.values())
            assert ranks == list(range(1, n + 1))

    def test_rank_shift_calculation(self):
        """rank_shift = baseline_rank - proposed_rank. Positive = moved up."""
        artifacts = {
            "a.py": _nf("a.py", complexity_avg=0.9, churn=0.1),
            "b.py": _nf("b.py", complexity_avg=0.1, churn=0.9,
                         debt_severity=0.9, urgency=0.9),
        }
        result = rank_artifacts(artifacts)
        for item in result.values():
            assert item["rank_shift"] == item["baseline_rank"] - item["proposed_rank"]

    def test_risk_level_assigned(self):
        artifacts = {
            "risky.py": _nf("risky.py", complexity_avg=1.0, duplication_proxy=1.0,
                             maintainability_risk=1.0, churn=1.0, debt_severity=1.0,
                             urgency=1.0, llm_maintainability_risk=1.0,
                             change_frequency=1.0, contributor_count=1.0,
                             bug_fix_ratio=1.0, code_smell_count=1.0),
        }
        result = rank_artifacts(artifacts)
        assert result["risky.py"]["risk_level"] in {"High", "Medium", "Low"}

    def test_priority_score_objects(self):
        artifacts = {"a.py": _nf("a.py", complexity_avg=0.5)}
        result = rank_artifacts(artifacts)
        assert result["a.py"]["baseline_priority"].rank == 1
        assert result["a.py"]["proposed_priority"].rank == 1

    def test_empty_artifacts(self):
        result = rank_artifacts({})
        assert len(result) == 0
