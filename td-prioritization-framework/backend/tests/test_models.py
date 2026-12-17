"""Unit tests for all domain models — Stage 1."""

import os
import tempfile

import pytest

from app.models.repository import Repository
from app.models.code_artifact import CodeArtifact
from app.models.static_metrics import StaticMetrics
from app.models.repo_analytics import RepoAnalytics
from app.models.llm_analysis import LLMSemanticAnalysis
from app.models.priority_score import PriorityScore
from app.models.explanation import ExplanationReport, ContributingFactor
from app.models.fusion import FusionWeights
from app.models.evaluation import EvaluationResult, RankShiftEntry


# ── Repository ──────────────────────────────────────────────────────────────

class TestRepository:
    def test_name_derived_from_url(self):
        repo = Repository(repo_url="https://github.com/psf/requests.git")
        assert repo.name == "requests"

    def test_name_derived_from_url_no_git_suffix(self):
        repo = Repository(repo_url="https://github.com/psf/requests")
        assert repo.name == "requests"

    def test_explicit_name_overrides_derived(self):
        repo = Repository(repo_url="https://github.com/psf/requests.git", name="my-repo")
        assert repo.name == "my-repo"

    def test_default_language(self):
        repo = Repository(repo_url="https://github.com/psf/requests.git")
        assert repo.language == "python"

    def test_custom_language(self):
        repo = Repository(
            repo_url="https://github.com/example/app", language="javascript"
        )
        assert repo.language == "javascript"


# ── CodeArtifact ────────────────────────────────────────────────────────────

class TestCodeArtifact:
    def test_minimal_creation(self):
        artifact = CodeArtifact(file_path="src/utils.py")
        assert artifact.file_path == "src/utils.py"
        assert artifact.class_name is None
        assert artifact.source_code is None

    def test_get_source_code_reads_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            filepath = os.path.join(tmpdir, "hello.py")
            with open(filepath, "w") as f:
                f.write("print('hello')")

            artifact = CodeArtifact(file_path="hello.py")
            code = artifact.get_source_code(tmpdir)
            assert code == "print('hello')"
            # Should be cached now
            assert artifact.source_code == "print('hello')"

    def test_get_source_code_missing_file(self):
        artifact = CodeArtifact(file_path="nonexistent.py")
        code = artifact.get_source_code("/tmp/no_such_dir")
        assert code == ""

    def test_get_source_code_caches(self):
        artifact = CodeArtifact(file_path="x.py", source_code="cached")
        code = artifact.get_source_code("/does/not/matter")
        assert code == "cached"


# ── StaticMetrics ───────────────────────────────────────────────────────────

class TestStaticMetrics:
    def test_defaults(self):
        metrics = StaticMetrics()
        assert metrics.complexity_avg == 0.0
        assert metrics.complexity_max == 0.0
        assert metrics.maintainability_index == 100.0
        assert metrics.duplication_proxy == 0.0
        assert metrics.code_smell_count == 0

    def test_custom_values(self):
        metrics = StaticMetrics(
            complexity_avg=5.2,
            complexity_max=15.0,
            maintainability_index=42.0,
            duplication_proxy=0.3,
            code_smell_count=7,
        )
        assert metrics.complexity_avg == 5.2
        assert metrics.complexity_max == 15.0
        assert metrics.maintainability_index == 42.0
        assert metrics.duplication_proxy == 0.3
        assert metrics.code_smell_count == 7


# ── RepoAnalytics ──────────────────────────────────────────────────────────

class TestRepoAnalytics:
    def test_defaults(self):
        analytics = RepoAnalytics()
        assert analytics.churn == 0
        assert analytics.change_frequency == 0
        assert analytics.contributor_count == 0
        assert analytics.bug_fix_ratio == 0.0
        assert analytics.days_since_last_change == 0.0
        assert analytics.file_age_days == 0.0
        assert analytics.recent_commit_messages == []

    def test_with_values(self):
        analytics = RepoAnalytics(
            churn=500,
            change_frequency=30,
            contributor_count=5,
            bug_fix_ratio=0.25,
            days_since_last_change=10.5,
            file_age_days=365.0,
            recent_commit_messages=["fix: bug #123", "feat: new feature"],
        )
        assert analytics.churn == 500
        assert analytics.contributor_count == 5
        assert len(analytics.recent_commit_messages) == 2


# ── LLMSemanticAnalysis ────────────────────────────────────────────────────

class TestLLMSemanticAnalysis:
    def test_defaults(self):
        analysis = LLMSemanticAnalysis()
        assert analysis.debt_present is False
        assert analysis.debt_severity == 0.0
        assert analysis.urgency == 0.0
        assert analysis.maintainability_risk == 0.0
        assert analysis.debt_type == "Other"
        assert analysis.source == "heuristic_fallback"

    def test_full_analysis(self):
        analysis = LLMSemanticAnalysis(
            debt_present=True,
            debt_severity=8.2,
            urgency=7.5,
            maintainability_risk=8.0,
            debt_type="Code Complexity",
            intent_summary="Complex implementation.",
            rationale="High complexity and repeated modifications.",
            source="llm_api",
        )
        assert analysis.debt_present is True
        assert analysis.debt_severity == 8.2
        assert analysis.source == "llm_api"

    def test_severity_bounds(self):
        with pytest.raises(Exception):
            LLMSemanticAnalysis(debt_severity=11.0)
        with pytest.raises(Exception):
            LLMSemanticAnalysis(debt_severity=-1.0)

    def test_urgency_bounds(self):
        with pytest.raises(Exception):
            LLMSemanticAnalysis(urgency=10.5)

    def test_maintainability_risk_bounds(self):
        with pytest.raises(Exception):
            LLMSemanticAnalysis(maintainability_risk=-0.1)


# ── PriorityScore ──────────────────────────────────────────────────────────

class TestPriorityScore:
    def test_defaults(self):
        score = PriorityScore()
        assert score.score == 0.0
        assert score.rank == 0
        assert score.risk_level == "Low"

    def test_custom(self):
        score = PriorityScore(score=0.85, rank=1, risk_level="High")
        assert score.score == 0.85
        assert score.rank == 1
        assert score.risk_level == "High"


# ── ExplanationReport ──────────────────────────────────────────────────────

class TestExplanationReport:
    def test_empty(self):
        report = ExplanationReport()
        assert report.rationale == ""
        assert report.contributing_factors == []

    def test_with_factors(self):
        factors = [
            ContributingFactor(
                factor="High code complexity",
                normalized_value=0.87,
                contribution=0.35,
            ),
            ContributingFactor(
                factor="High churn",
                normalized_value=0.72,
                contribution=0.25,
            ),
        ]
        report = ExplanationReport(
            rationale="This file has high complexity and churn.",
            contributing_factors=factors,
        )
        assert len(report.contributing_factors) == 2
        assert report.contributing_factors[0].factor == "High code complexity"


# ── FusionWeights ──────────────────────────────────────────────────────────

class TestFusionWeights:
    def test_defaults(self):
        weights = FusionWeights()
        # Baseline weights sum to 1.0
        baseline_sum = (
            weights.baseline_complexity
            + weights.baseline_duplication
            + weights.baseline_maintainability
        )
        assert abs(baseline_sum - 1.0) < 1e-9

        # Proposed weights sum to 1.0
        proposed_sum = (
            weights.proposed_static
            + weights.proposed_repo
            + weights.proposed_llm
        )
        assert abs(proposed_sum - 1.0) < 1e-9

    def test_risk_thresholds(self):
        weights = FusionWeights()
        assert weights.risk_high_threshold > weights.risk_medium_threshold

    def test_custom_weights(self):
        weights = FusionWeights(
            baseline_complexity=0.50,
            baseline_duplication=0.25,
            baseline_maintainability=0.25,
        )
        assert weights.baseline_complexity == 0.50


# ── EvaluationResult ──────────────────────────────────────────────────────

class TestEvaluationResult:
    def test_defaults(self):
        result = EvaluationResult()
        assert result.spearman_correlation == 0.0
        assert result.kendall_tau == 0.0
        assert result.rank_shifts == []
        assert "ground-truth" in result.note.lower()

    def test_rank_shift_entry(self):
        entry = RankShiftEntry(
            file_path="src/core.py",
            baseline_rank=5,
            proposed_rank=2,
            rank_shift=3,
            absolute_shift=3,
        )
        assert entry.rank_shift == 3
        assert entry.absolute_shift == 3

    def test_with_shifts(self):
        shifts = [
            RankShiftEntry(
                file_path="a.py",
                baseline_rank=1, proposed_rank=3,
                rank_shift=-2, absolute_shift=2,
            ),
            RankShiftEntry(
                file_path="b.py",
                baseline_rank=3, proposed_rank=1,
                rank_shift=2, absolute_shift=2,
            ),
        ]
        result = EvaluationResult(
            spearman_correlation=0.85,
            kendall_tau=0.78,
            rank_shifts=shifts,
            most_reprioritized=shifts,
        )
        assert result.spearman_correlation == 0.85
        assert len(result.most_reprioritized) == 2
