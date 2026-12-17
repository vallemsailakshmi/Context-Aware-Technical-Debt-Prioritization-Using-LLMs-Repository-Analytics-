"""Unit tests for the jobs API and job manager."""

import csv
import io

import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.main import app
from app.models.jobs import JobStatus
from app.models.pipeline import PipelineConfig, PipelineResult, ArtifactResult
from app.models.fusion import FusionWeights
from app.models.priority_score import PriorityScore
from app.models.explanation import ExplanationReport
from app.models.repo_analytics import GitHubIssueContext

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolate_job_history(tmp_path, monkeypatch):
    """Keep job API tests from writing into the application's persistent history."""
    from app.services import job_manager

    monkeypatch.setattr(job_manager, "_DB_PATH", tmp_path / "analysis_history.db")
    monkeypatch.setattr(job_manager, "_history_initialized", False)
    monkeypatch.setattr(job_manager, "_jobs", {})


def test_submit_job():
    """Verify that submitting a job returns a valid pending job_id."""
    # We patch run_job_sync so it doesn't actually run in the background
    with patch("app.api.jobs.run_job_sync") as mock_run:
        response = client.post("/api/jobs", json={
            "repo_url": "https://github.com/mock/repo.git",
            "branch": "main",
            "shallow_clone": True
        })
        
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "pending"
        assert "job_id" in data
        assert data["config"]["repo_url"] == "https://github.com/mock/repo.git"
        
        # Verify background task was armed
        mock_run.assert_called_once()
        args, _ = mock_run.call_args
        # First arg is job_id, second is PipelineConfig
        assert args[0] == data["job_id"]


def test_get_job_status():
    """Verify we can fetch the status of a specific job and 404s for invalid ones."""
    # Submit first
    with patch("app.api.jobs.run_job_sync"):
        resp1 = client.post("/api/jobs", json={"repo_url": "repo"})
        job_id = resp1.json()["job_id"]
        
    # Poll status
    resp2 = client.get(f"/api/jobs/{job_id}")
    assert resp2.status_code == 200
    assert resp2.json()["job_id"] == job_id
    
    # 404 for missing
    resp3 = client.get("/api/jobs/missing-id")
    assert resp3.status_code == 404


def test_list_jobs():
    """Verify listing all jobs."""
    with patch("app.api.jobs.run_job_sync"):
        # Make a couple requests
        client.post("/api/jobs", json={"repo_url": "r1"})
        client.post("/api/jobs", json={"repo_url": "r2"})
        
    resp = client.get("/api/jobs")
    assert resp.status_code == 200
    jobs = resp.json()
    assert len(jobs) >= 2


@patch("app.services.job_manager.run_full_analysis")
def test_job_manager_sync_execution_success(mock_run_full):
    """Verify that run_job_sync correctly updates status to completed."""
    from app.services.job_manager import create_job, run_job_sync, _jobs
    from app.models.pipeline import PipelineConfig, EvaluationResult
    
    mock_run_full.return_value = PipelineResult(
        repo_url="repo",
        commit_sha="sha",
        total_files_analyzed=5,
        evaluation=EvaluationResult(),
    )
    
    config = PipelineConfig(repo_url="x")
    job = create_job(config)
    assert _jobs[job.job_id].status == "pending"
    
    # run synchronously as the background worker would
    run_job_sync(job.job_id, config)
    
    assert _jobs[job.job_id].status == "completed"
    assert _jobs[job.job_id].progress == "Analysis completed successfully."
    assert _jobs[job.job_id].result.total_files_analyzed == 5


@patch("app.services.job_manager.run_full_analysis")
def test_job_manager_sync_execution_failure(mock_run_full):
    """Verify that run_job_sync correctly catches errors and sets status to failed."""
    from app.services.job_manager import create_job, run_job_sync, _jobs
    from app.models.pipeline import PipelineConfig
    
    mock_run_full.side_effect = ValueError("Some weird failure")
    
    config = PipelineConfig(repo_url="y")
    job = create_job(config)
    
    run_job_sync(job.job_id, config)
    
    assert _jobs[job.job_id].status == "failed"
    assert "weird failure" in _jobs[job.job_id].error


def test_export_job_csv_success():
    """Verify the CSV endpoint exports a completed job with proper headers."""
    from app.services.job_manager import _jobs

    result = PipelineResult(
        repo_url="https://github.com/example/repo.git",
        commit_sha="abc123",
        total_files_analyzed=1,
        evaluation={
            "spearman_correlation": 1.0,
            "kendall_tau": 1.0,
            "rank_shifts": [],
            "most_reprioritized": [],
            "note": ""
        },
        artifacts=[
            ArtifactResult(
                file_path="src/example.py",
                analysis_method="llm_api",
                baseline_priority=PriorityScore(score=0.5, rank=2),
                proposed_priority=PriorityScore(score=0.9, rank=1),
                rank_shift=1,
                risk_level="High",
                explanation=ExplanationReport(
                    rationale="=1+2 ; leading file",
                    contributing_factors=[{"factor": "Complexity", "normalized_value": 0.9, "contribution": 0.6}],
                ),
                analysis_provider="openai",
                analysis_model="gpt-4o-mini",
                normalized_features_raw={"issue_risk_score": 0.75},
                linked_issues=[
                    GitHubIssueContext(
                        number=42,
                        title="Parser bug",
                        url="https://github.com/example/repo/issues/42",
                        state="open",
                        labels=["bug"],
                    )
                ],
            )
        ],
    )

    with patch("app.api.jobs.get_job") as mock_get_job:
        mock_get_job.return_value = JobStatus(
            job_id="job-123",
            status="completed",
            created_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:00Z",
            result=result,
            config=PipelineConfig(
                repo_url="https://github.com/example/repo.git",
                weights=FusionWeights(proposed_static=35, proposed_repo=40, proposed_llm=25),
            )
        )

        response = client.get("/api/jobs/job-123/export")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=" in response.headers["content-disposition"]
    body = response.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(body)))
    assert rows[0][0] == "repository_url"
    assert rows[1][4] == "src/example.py"
    assert rows[1][6] == "High"
    assert rows[1][19] == "llm_api"
    headers = rows[0]
    row = dict(zip(headers, rows[1]))
    assert row["analysis_provider"] == "openai"
    assert row["analysis_model"] == "gpt-4o-mini"
    assert row["issue_risk_score"] == "0.75"
    assert row["linked_issue_count"] == "1"
    assert "#42 Parser bug" in row["linked_issues"]


def test_export_job_csv_rejects_non_completed_jobs():
    """Verify export is rejected until the job has completed."""
    from app.services.job_manager import _jobs

    with patch("app.api.jobs.get_job") as mock_get_job:
        mock_get_job.return_value = JobStatus(
            job_id="job-456",
            status="running",
            created_at="2024-01-01T00:00:00Z",
            config=PipelineConfig(
                repo_url="https://github.com/example/repo.git",
                weights=FusionWeights(proposed_static=35, proposed_repo=40, proposed_llm=25),
            )
        )

        response = client.get("/api/jobs/job-456/export")

    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "job_not_completed"


def test_export_job_csv_unknown_job():
    """Verify export 404s for unknown jobs."""
    with patch("app.api.jobs.get_job") as mock_get_job:
        mock_get_job.return_value = None
        response = client.get("/api/jobs/does-not-exist/export")

    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "job_not_found"


def test_export_job_pdf_success():
    """Verify the PDF endpoint generates a valid PDF file."""
    result = PipelineResult(
        repo_url="https://github.com/example/repo.git",
        commit_sha="abc123",
        total_files_analyzed=1,
        evaluation={
            "spearman_correlation": 1.0,
            "kendall_tau": 1.0,
            "rank_shifts": [],
            "most_reprioritized": [],
            "note": ""
        },
        artifacts=[
            ArtifactResult(
                file_path="src/☃.py",
                baseline_priority=PriorityScore(score=0.5, rank=2),
                proposed_priority=PriorityScore(score=0.9, rank=1),
                rank_shift=1,
                risk_level="High",
                explanation=ExplanationReport(
                    rationale="Potential risk area",
                    contributing_factors=[{"factor": "Complexity", "normalized_value": 0.9, "contribution": 0.6}],
                ),
            )
        ],
    )

    with patch("app.api.jobs.get_job") as mock_get_job:
        mock_get_job.return_value = JobStatus(
            job_id="job-789",
            status="completed",
            created_at="2024-01-01T00:00:00Z",
            completed_at="2024-01-01T00:00:00Z",
            result=result,
            config=PipelineConfig(
                repo_url="https://github.com/example/repo.git",
                weights=FusionWeights(proposed_static=35, proposed_repo=40, proposed_llm=25),
            )
        )

        response = client.get("/api/jobs/job-789/export/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.content.startswith(b"%PDF")
    assert "attachment; filename=" in response.headers["content-disposition"]


def test_weight_normalization_rejects_non_finite_values_and_handles_large_values():
    from app.services.job_manager import normalize_weights

    with pytest.raises(ValueError, match="finite"):
        normalize_weights({
            "proposed_static": float("nan"),
            "proposed_repo": 50,
            "proposed_llm": 50,
        })

    normalized = normalize_weights({
        "proposed_static": 1e308,
        "proposed_repo": 1e308,
        "proposed_llm": 1e308,
    })
    assert sum(normalized.values()) == pytest.approx(100)
    assert normalized["proposed_static"] == pytest.approx(100 / 3)


def test_reweighted_analysis_persists_and_reopens_without_api_keys(tmp_path, monkeypatch):
    from app.models.evaluation import EvaluationResult
    from app.models.pipeline import PipelineConfig
    from app.services import job_manager

    monkeypatch.setattr(job_manager, "_DB_PATH", tmp_path / "history.db")
    monkeypatch.setattr(job_manager, "_history_initialized", False)
    monkeypatch.setattr(job_manager, "_jobs", {})

    def artifact(path, static_value, repo_value, rank):
        return ArtifactResult(
            file_path=path,
            baseline_priority=PriorityScore(score=static_value, rank=rank),
            proposed_priority=PriorityScore(score=static_value, rank=rank),
            rank_shift=0,
            risk_level="Medium",
            explanation=ExplanationReport(rationale="Evidence recorded"),
            normalized_features_raw={},
            normalized_features_norm={
                "complexity_avg": static_value,
                "duplication_proxy": 0,
                "maintainability_risk": 0,
                "code_smell_count": 0,
                "churn": repo_value,
                "change_frequency": 0,
                "contributor_count": 0,
                "bug_fix_ratio": 0,
                "debt_severity": 0,
                "urgency": 0,
                "llm_maintainability_risk": 0,
            },
        )

    job = JobStatus(
        job_id="persistent-reweighted-job",
        status="completed",
        created_at="2025-01-01T00:00:00Z",
        config=PipelineConfig(
            repo_url="https://github.com/example/repo",
            openai_api_key="do-not-persist-this",
            anthropic_api_key="do-not-persist-this-either",
        ),
        result=PipelineResult(
            repo_url="https://github.com/example/repo",
            commit_sha="abc123",
            total_files_analyzed=2,
            evaluation=EvaluationResult(),
            artifacts=[
                artifact("static.py", 1, 0, 1),
                artifact("repository.py", 0, 1, 2),
            ],
        ),
    )
    job_manager._jobs[job.job_id] = job
    assert job_manager._save_job_history(job)

    response = client.post(
        f"/api/jobs/{job.job_id}/weights",
        json={"proposed_static": 0, "proposed_repo": 100, "proposed_llm": 0},
    )
    assert response.status_code == 200
    assert [item["file_path"] for item in response.json()["result"]["artifacts"]] == [
        "repository.py",
        "static.py",
    ]

    job_manager._jobs.clear()
    reopened = job_manager.get_job(job.job_id)
    assert reopened is not None
    assert reopened.config.weights.proposed_repo == pytest.approx(100)
    assert reopened.result.artifacts[0].file_path == "repository.py"
    assert reopened.config.openai_api_key is None
    assert reopened.config.anthropic_api_key is None

    stored_config = job_manager.list_history(limit=1)[0]["config"]
    assert "openai_api_key" not in stored_config
    assert "anthropic_api_key" not in stored_config
    listed_jobs = client.get("/api/jobs?limit=10").json()
    assert any(item["job_id"] == job.job_id for item in listed_jobs)

    reset_response = client.post(f"/api/jobs/{job.job_id}/weights/reset")
    assert reset_response.status_code == 200
    assert reset_response.json()["weights"] == {
        "proposed_static": 35.0,
        "proposed_repo": 35.0,
        "proposed_llm": 30.0,
    }


def test_interrupted_jobs_are_marked_failed_on_history_recovery(tmp_path, monkeypatch):
    import sqlite3

    from app.services import job_manager

    database_path = tmp_path / "interrupted.db"
    monkeypatch.setattr(job_manager, "_DB_PATH", database_path)
    monkeypatch.setattr(job_manager, "_history_initialized", False)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE analysis_history (
                job_id TEXT PRIMARY KEY, repo_url TEXT, commit_sha TEXT, status TEXT,
                created_at TEXT, started_at TEXT, completed_at TEXT, config_json TEXT,
                result_json TEXT, error_text TEXT, warnings_json TEXT
            )
            """
        )
        connection.execute(
            "INSERT INTO analysis_history (job_id, status, created_at) VALUES (?, ?, ?)",
            ("interrupted", "running", "2025-01-01T00:00:00+00:00"),
        )
    connection.close()

    recovered = job_manager.get_job("interrupted")
    assert recovered.status == "failed"
    assert "restarted" in recovered.error
