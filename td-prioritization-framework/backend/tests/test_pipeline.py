"""Unit tests for the full analysis pipeline — Stage 11."""

from unittest.mock import patch, MagicMock

import pytest

from app.models.pipeline import PipelineConfig
from app.models.fusion import FusionWeights
from app.models.priority_score import PriorityScore
from app.models.explanation import ExplanationReport
from app.models.evaluation import EvaluationResult
from app.services.normalization import NormalizedFeatures
from app.services.feature_integration import ArtifactFeatures
from app.services.pipeline import run_full_analysis


@pytest.fixture
def mock_pipeline_data():
    """Mock the returns of all internal services."""
    repo_data = "/tmp/mock_repo"
    file_paths = ["a.py", "b.py"]
    history = {"a.py": {}, "b.py": {}}
    static = {"a.py": {}, "b.py": {}}
    analytics = {"a.py": MagicMock(), "b.py": MagicMock()}

    integrated = {
        "a.py": ArtifactFeatures(file_path="a.py"),
        "b.py": ArtifactFeatures(file_path="b.py"),
    }
    
    llm = {"a.py": MagicMock(), "b.py": MagicMock()}
    
    normalized = {
        "a.py": NormalizedFeatures("a.py"),
        "b.py": NormalizedFeatures("b.py"),
    }
    
    ranked = {
        "a.py": {
            "baseline_priority": PriorityScore(score=0.9, rank=1, risk_level="High"),
            "proposed_priority": PriorityScore(score=0.8, rank=2, risk_level="High"),
            "rank_shift": -1,
            "risk_level": "High",
        },
        "b.py": {
            "baseline_priority": PriorityScore(score=0.4, rank=2, risk_level="Medium"),
            "proposed_priority": PriorityScore(score=0.9, rank=1, risk_level="High"),
            "rank_shift": 1,
            "risk_level": "High",
        },
    }
    
    evaluation = EvaluationResult(spearman_correlation=0.5, kendall_tau=0.5)
    
    explanation = ExplanationReport(rationale="Test", contributing_factors=[])

    return {
        "repo_data": repo_data,
        "file_paths": file_paths,
        "history": history,
        "static": static,
        "analytics": analytics,
        "integrated": integrated,
        "llm": llm,
        "normalized": normalized,
        "ranked": ranked,
        "evaluation": evaluation,
        "explanation": explanation,
    }


@patch("git.Repo")
@patch("app.services.pipeline.clone_repository")
@patch("app.services.pipeline.get_tracked_files")
@patch("app.services.pipeline.extract_file_history")
@patch("app.services.pipeline.analyze_repository")
@patch("app.services.pipeline.compute_repo_analytics")
@patch("app.services.pipeline.integrate_features")
@patch("app.services.pipeline.analyze_artifacts_batch")
@patch("app.services.pipeline.normalize_features")
@patch("app.services.pipeline.rank_artifacts")
@patch("app.services.pipeline.evaluate_rankings")
@patch("app.services.pipeline.generate_explanation")
def test_run_full_analysis_success(
    mock_explain, mock_eval, mock_rank, mock_norm, mock_llm_batch,
    mock_integrate, mock_repo_anal, mock_static, mock_history,
    mock_tracked, mock_clone, mock_repo, mock_pipeline_data
):
    # Set up mocks
    data = mock_pipeline_data
    mock_clone.return_value = data["repo_data"]
    
    mock_repo_instance = MagicMock()
    mock_repo_instance.head.commit.hexsha = "abc12345"
    mock_repo.return_value = mock_repo_instance
    
    mock_tracked.return_value = data["file_paths"]
    mock_history.return_value = data["history"]
    mock_static.return_value = data["static"]
    mock_repo_anal.return_value = data["analytics"]
    mock_integrate.return_value = data["integrated"]
    mock_llm_batch.return_value = data["llm"]
    mock_norm.return_value = data["normalized"]
    mock_rank.return_value = data["ranked"]
    mock_eval.return_value = data["evaluation"]
    mock_explain.return_value = data["explanation"]

    config = PipelineConfig(repo_url="https://mock")
    
    result = run_full_analysis(config)
    
    # Assert successful orchestration
    assert result.repo_url == "https://mock"
    assert result.commit_sha == "abc12345"
    assert result.total_files_analyzed == 2
    assert len(result.errors) == 0
    assert result.evaluation == data["evaluation"]
    
    # Check that sorting brings rank 1 (b.py) to index 0
    assert result.artifacts[0].file_path == "b.py"
    assert result.artifacts[1].file_path == "a.py"

    # Verify that the correct pipeline stages were called once each
    mock_clone.assert_called_once()
    mock_tracked.assert_called_once()
    mock_history.assert_called_once()
    mock_static.assert_called_once()
    mock_repo_anal.assert_called_once()
    mock_integrate.assert_called_once()
    mock_llm_batch.assert_called_once()
    mock_norm.assert_called_once()
    mock_rank.assert_called_once()


@patch("git.Repo")
@patch("app.services.pipeline.clone_repository")
@patch("app.services.pipeline.get_tracked_files")
@patch("app.services.pipeline.evaluate_rankings")
def test_run_full_analysis_no_tracked_files(
    mock_eval, mock_tracked, mock_clone, mock_repo
):
    mock_clone.return_value = "/tmp"
    
    mock_repo_instance = MagicMock()
    mock_repo_instance.head.commit.hexsha = "abc12345"
    mock_repo.return_value = mock_repo_instance

    mock_tracked.return_value = []
    mock_eval.return_value = EvaluationResult()

    config = PipelineConfig(repo_url="https://github.com/mock/repo.git")
    result = run_full_analysis(config)

    assert result.total_files_analyzed == 0
    assert len(result.errors) == 1
    assert "No tracked Python files" in result.errors[0]
