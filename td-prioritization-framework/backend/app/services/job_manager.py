"""In-memory job management service with lightweight SQLite history persistence."""

import json
import logging
import math
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app.models.jobs import JobStatus
from app.models.pipeline import PipelineConfig
from app.services.pipeline import run_full_analysis

logger = logging.getLogger(__name__)

# In-memory store for jobs. For production, use Redis/Celery.
_jobs: dict[str, JobStatus] = {}

_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "analysis_history.db"
_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
_db_lock = threading.RLock()
_history_initialized = False


def _init_history_db() -> None:
    """Create the history table and recover jobs interrupted by a server restart."""
    global _history_initialized
    with _db_lock:
        if _history_initialized:
            return
        with closing(sqlite3.connect(_DB_PATH, timeout=10)) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS analysis_history (
                    job_id TEXT PRIMARY KEY,
                    repo_url TEXT,
                    commit_sha TEXT,
                    status TEXT,
                    created_at TEXT,
                    started_at TEXT,
                    completed_at TEXT,
                    config_json TEXT,
                    result_json TEXT,
                    error_text TEXT,
                    warnings_json TEXT,
                    progress TEXT
                )
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(analysis_history)")}
            if "progress" not in columns:
                conn.execute("ALTER TABLE analysis_history ADD COLUMN progress TEXT")
            conn.execute(
                """
                UPDATE analysis_history
                SET status = 'failed',
                    error_text = 'The server restarted before this analysis completed.',
                    progress = 'Analysis interrupted by server restart.'
                WHERE status IN ('pending', 'running')
                """
            )
        _history_initialized = True


def _save_job_history(job: JobStatus) -> bool:
    """Persist a snapshot of the job to SQLite."""
    try:
        _init_history_db()
        config_data = job.config.model_dump(exclude={"openai_api_key", "anthropic_api_key"}) if job.config else {}
        with _db_lock, closing(sqlite3.connect(_DB_PATH, timeout=10)) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO analysis_history (
                    job_id, repo_url, commit_sha, status, created_at, started_at,
                    completed_at, config_json, result_json, error_text, warnings_json, progress
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    getattr(job.result, "repo_url", None) if job.result else (job.config.repo_url if job.config else None),
                    getattr(job.result, "commit_sha", None) if job.result else None,
                    job.status,
                    job.created_at.isoformat() if hasattr(job.created_at, "isoformat") else str(job.created_at),
                    None,
                    job.completed_at.isoformat() if job.completed_at and hasattr(job.completed_at, "isoformat") else None,
                    json.dumps(config_data, ensure_ascii=False),
                    json.dumps(job.result.model_dump() if job.result else None, ensure_ascii=False),
                    job.error,
                    json.dumps(getattr(job.result, "errors", []) or [], ensure_ascii=False),
                    job.progress,
                ),
            )
    except Exception:
        logger.exception("Failed to persist job history for %s", job.job_id)
        return False
    return True


def create_job(config: PipelineConfig) -> JobStatus:
    """Create a new job and return its initial status."""
    _init_history_db()
    job_id = str(uuid.uuid4())
    job = JobStatus(
        job_id=job_id,
        status="pending",
        created_at=datetime.now(tz=timezone.utc),
        config=config,
    )
    _jobs[job_id] = job
    if not _save_job_history(job):
        _jobs.pop(job_id, None)
        raise RuntimeError("Could not save the new analysis to history.")
    return job


def get_job(job_id: str) -> JobStatus | None:
    """Retrieve a job from memory or persisted history after a process restart."""
    job = _jobs.get(job_id)
    if job is not None:
        return job
    _init_history_db()
    with _db_lock, closing(sqlite3.connect(_DB_PATH, timeout=10)) as conn, conn:
        row = conn.execute(
            """
            SELECT job_id, status, created_at, completed_at, progress, error_text,
                   config_json, result_json
            FROM analysis_history WHERE job_id = ?
            """,
            (job_id,),
        ).fetchone()
    return _job_from_history_row(row) if row else None


def list_jobs(limit: int = 100) -> list[JobStatus]:
    """List recent persisted jobs, preferring current in-memory snapshots."""
    _init_history_db()
    with _db_lock, closing(sqlite3.connect(_DB_PATH, timeout=10)) as conn, conn:
        rows = conn.execute(
            """
            SELECT job_id, status, created_at, completed_at, progress, error_text,
                   config_json, result_json
            FROM analysis_history
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    by_id = {job.job_id: job for job in (_job_from_history_row(row) for row in rows)}
    by_id.update(_jobs)
    all_jobs = list(by_id.values())
    all_jobs.sort(key=lambda j: j.created_at, reverse=True)
    return all_jobs[:limit]


def _job_from_history_row(row: tuple) -> JobStatus:
    """Parse a persisted snapshot into the public job model without credentials."""
    config_data = json.loads(row[6]) if row[6] else {}
    config_data.pop("openai_api_key", None)
    config_data.pop("anthropic_api_key", None)
    result_data = json.loads(row[7]) if row[7] else None
    return JobStatus(
        job_id=row[0],
        status=row[1],
        created_at=row[2],
        completed_at=row[3],
        progress=row[4] or "",
        error=row[5],
        config=config_data or None,
        result=result_data,
    )


def list_history(limit: int = 50) -> list[dict]:
    """Return recent persisted analysis history rows."""
    _init_history_db()
    with _db_lock, closing(sqlite3.connect(_DB_PATH, timeout=10)) as conn:
        rows = conn.execute(
        """
            SELECT job_id, repo_url, commit_sha, status, created_at, completed_at,
                   config_json, result_json, error_text, warnings_json
            FROM analysis_history
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [
        {
            "job_id": row[0],
            "repo_url": row[1],
            "commit_sha": row[2],
            "status": row[3],
            "created_at": row[4],
            "completed_at": row[5],
            "config": json.loads(row[6]) if row[6] else {},
            "result": json.loads(row[7]) if row[7] else None,
            "error": row[8],
            "warnings": json.loads(row[9]) if row[9] else [],
        }
        for row in rows
    ]


def normalize_weights(data: dict[str, float]) -> dict[str, float]:
    """Validate and normalise weighting percentages.
    Values must be numeric and non-negative, with at least one positive value.
    """
    if not isinstance(data, dict):
        raise ValueError("Weights payload must be a JSON object.")

    values: dict[str, float] = {}
    for key in ("proposed_static", "proposed_repo", "proposed_llm"):
        raw = data.get(key)
        if raw is None:
            raise ValueError(f"Missing weight for {key}.")
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"Weight for {key} must be numeric.")
        if not math.isfinite(number) or number < 0:
            raise ValueError(f"Weight for {key} must be finite and non-negative.")
        values[key] = number

    if all(value <= 0 for value in values.values()):
        raise ValueError("At least one weight must be greater than zero.")

    scale = max(values.values())
    if scale == 0:
        raise ValueError("The total weight must be greater than zero.")

    scaled_values = {key: value / scale for key, value in values.items()}
    scaled_total = sum(scaled_values.values())
    values = {key: (value / scaled_total) * 100 for key, value in scaled_values.items()}

    return values


def recompute_job_result(job: JobStatus, weights: dict[str, float]) -> None:
    """Recompute the job result from its saved normalized feature values without rerunning the pipeline."""
    if not job.result:
        return

    from app.models.fusion import FusionWeights
    from app.models.evaluation import EvaluationResult
    from app.services.fusion_engine import rank_artifacts
    from app.services.normalization import NormalizedFeatures
    from app.services.evaluation import evaluate_rankings

    existing_weights = job.config.weights.model_dump() if job.config and job.config.weights else {}
    current_weights = FusionWeights(
        **{
            **existing_weights,
            "proposed_static": weights["proposed_static"],
            "proposed_repo": weights["proposed_repo"],
            "proposed_llm": weights["proposed_llm"],
        }
    )

    normalized_map = {}
    for artifact in job.result.artifacts:
        nf = NormalizedFeatures(artifact.file_path)
        nf.raw = artifact.normalized_features_raw or {}
        nf.normalized = artifact.normalized_features_norm or {}
        normalized_map[artifact.file_path] = nf

    ranked = rank_artifacts(normalized_map, current_weights)
    file_lookup = {artifact.file_path: artifact for artifact in job.result.artifacts}

    new_artifacts = []
    for file_path, data in ranked.items():
        artifact = file_lookup.get(file_path)
        if artifact is None:
            continue
        artifact.baseline_priority = data["baseline_priority"]
        artifact.proposed_priority = data["proposed_priority"]
        artifact.rank_shift = data["rank_shift"]
        artifact.risk_level = data["risk_level"]
        new_artifacts.append(artifact)

    new_artifacts.sort(key=lambda x: x.proposed_priority.rank)
    job.result.artifacts = new_artifacts
    job.result.evaluation = evaluate_rankings(ranked)

    if job.config is not None:
        job.config.weights = current_weights


def run_job_sync(job_id: str, config: PipelineConfig):
    """Run the job synchronously (to be called in a background task)."""
    job = _jobs.get(job_id)
    if not job:
        return

    job.status = "running"
    job.progress = "Starting full analysis pipeline..."
    _save_job_history(job)

    try:
        result = run_full_analysis(config)

        job.status = "completed"
        job.result = result
        job.progress = "Analysis completed successfully."
        if result.errors:
            job.progress += f" (Encountered {len(result.errors)} non-fatal errors)"

    except Exception as exc:
        logger.exception("Job %s failed during pipeline execution", job_id)
        job.status = "failed"
        job.error = str(exc)
        job.progress = "Analysis failed."
    finally:
        job.completed_at = datetime.now(tz=timezone.utc)
        if not _save_job_history(job):
            job.progress += " Warning: this result could not be saved to analysis history."
