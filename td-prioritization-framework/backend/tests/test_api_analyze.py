"""Unit tests for the API analyze full endpoint — Stage 11."""

from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.main import app
from app.models.pipeline import PipelineResult
from app.models.evaluation import EvaluationResult

client = TestClient(app)

@patch("app.api.analyze.run_full_analysis")
def test_analyze_full_success(mock_run):
    """Test successful API call to /api/analyze/full."""
    mock_run.return_value = PipelineResult(
        repo_url="https://mock",
        commit_sha="abcd",
        total_files_analyzed=1,
        evaluation=EvaluationResult(),
        artifacts=[],
        errors=[]
    )
    
    response = client.post("/api/analyze/full", json={
        "repo_url": "https://mock",
        "shallow_clone": True
    })
    
    assert response.status_code == 200
    data = response.json()
    assert data["repo_url"] == "https://mock"
    assert data["commit_sha"] == "abcd"
    assert data["total_files_analyzed"] == 1


@patch("app.api.analyze.run_full_analysis")
def test_analyze_full_exception(mock_run):
    """Test API error handling when pipeline fails."""
    mock_run.side_effect = RuntimeError("Pipeline crashed")
    
    response = client.post("/api/analyze/full", json={
        "repo_url": "https://mock",
        "shallow_clone": False
    })
    
    assert response.status_code == 500
    assert "crashed" in response.json()["detail"]
