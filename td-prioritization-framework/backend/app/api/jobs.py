"""Job management endpoints."""

import csv
import io
import json
import re
import textwrap
from collections import Counter
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import Response
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from app.models.jobs import JobStatus, CreateJobRequest
from app.models.pipeline import PipelineConfig
from app.services.job_manager import (
    _save_job_history,
    create_job,
    get_job,
    list_jobs,
    normalize_weights,
    recompute_job_result,
    run_job_sync,
)

router = APIRouter()

CSV_HEADERS = [
    "repository_url",
    "commit_sha",
    "analysis_timestamp",
    "rank",
    "file_path",
    "priority_score",
    "risk_level",
    "static_baseline_score",
    "repository_score",
    "semantic_score",
    "baseline_rank",
    "rank_shift",
    "complexity",
    "maintainability_index",
    "code_churn",
    "change_frequency",
    "contributor_count",
    "bugfix_ratio_estimate",
    "semantic_confidence",
    "analysis_method",
    "analysis_provider",
    "analysis_model",
    "issue_risk_score",
    "linked_issue_count",
    "linked_issues",
    "top_factors",
    "explanation",
    "warnings",
    "active_weights",
]


def _serialize_weights(value: Any) -> dict[str, Any]:
    """Normalize weight payloads from either Pydantic models or plain dictionaries."""
    if value is None:
        return {}
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump()
        except TypeError:
            return dict(value)
    if isinstance(value, dict):
        return value
    return {}


def build_export_dataset(job: JobStatus) -> dict[str, Any]:
    """Build the shared export payload used by CSV/PDF exports."""
    if not job.result:
        raise HTTPException(status_code=409, detail={
            "error": "job_not_completed",
            "message": "Job has no completed result to export.",
            "status": job.status,
        })

    result = job.result
    rows: list[dict[str, Any]] = []
    active_weights = _serialize_weights(getattr(job.config, "weights", None) if job.config else None)
    for artifact in result.artifacts:
        explanation = artifact.explanation or None
        contributing_factors = explanation.contributing_factors if explanation else []
        top_factors = ", ".join(factor.factor for factor in contributing_factors[:3]) if contributing_factors else "N/A"
        row = {
            "repository_url": result.repo_url,
            "commit_sha": result.commit_sha,
            "analysis_timestamp": (job.completed_at or datetime.now(timezone.utc)).isoformat(),
            "rank": artifact.proposed_priority.rank,
            "file_path": artifact.file_path,
            "priority_score": artifact.proposed_priority.score,
            "risk_level": artifact.risk_level or artifact.proposed_priority.risk_level,
            "static_baseline_score": _get_numeric_value(artifact.normalized_features_raw, [
                "static_baseline_score", "static_score", "baseline_score", "static_priority_score"
            ]),
            "repository_score": _get_numeric_value(artifact.normalized_features_raw, [
                "repository_score", "repo_score", "analytics_score", "repository_analytics_score"
            ]),
            "semantic_score": _get_numeric_value(artifact.normalized_features_raw, [
                "semantic_score", "llm_score", "semantic_context_score", "analysis_score"
            ]),
            "baseline_rank": artifact.baseline_priority.rank,
            "rank_shift": artifact.rank_shift,
            "complexity": _get_numeric_value(artifact.normalized_features_raw, [
                "complexity", "complexity_avg", "complexity_score"
            ]),
            "maintainability_index": _get_numeric_value(artifact.normalized_features_raw, [
                "maintainability_index", "maintainability"
            ]),
            "code_churn": _get_numeric_value(artifact.normalized_features_raw, [
                "code_churn", "churn", "repo_churn"
            ]),
            "change_frequency": _get_numeric_value(artifact.normalized_features_raw, [
                "change_frequency", "frequency"
            ]),
            "contributor_count": _get_numeric_value(artifact.normalized_features_raw, [
                "contributor_count", "contributors"
            ]),
            "bugfix_ratio_estimate": _get_numeric_value(artifact.normalized_features_raw, [
                "bugfix_ratio_estimate", "bugfix_ratio"
            ]),
            "semantic_confidence": _get_numeric_value(artifact.normalized_features_raw, [
                "semantic_confidence", "confidence"
            ]),
            "analysis_method": artifact.analysis_method,
            "analysis_provider": artifact.analysis_provider or "N/A",
            "analysis_model": artifact.analysis_model or "N/A",
            "issue_risk_score": _get_numeric_value(
                artifact.normalized_features_raw, ["issue_risk_score"]
            ),
            "linked_issue_count": len(artifact.linked_issues),
            "linked_issues": "; ".join(
                f"#{issue.number} {issue.title} ({issue.url})"
                for issue in artifact.linked_issues
            ) or "N/A",
            "top_factors": top_factors,
            "explanation": explanation.rationale if explanation else "N/A",
            "warnings": result.errors if result.errors else "N/A",
            "active_weights": json.dumps({"weights": active_weights}, ensure_ascii=False),
        }
        rows.append(row)

    return {
        "repository_url": result.repo_url,
        "commit_sha": result.commit_sha,
        "analysis_timestamp": (job.completed_at or datetime.now(timezone.utc)).isoformat(),
        "total_files_analyzed": result.total_files_analyzed,
        "active_weights": active_weights,
        "warnings": result.errors,
        "rows": rows,
    }


def _safe_text(value: Any) -> str:
    """Convert arbitrary values into CSV-safe text without leaking secrets."""
    if value is None:
        return "N/A"
    if isinstance(value, (dict, list, tuple, set)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if text == "":
        return "N/A"
    return text


def _extract_value(obj: Any, keys: list[str]) -> Any:
    """Read a nested value from a result object using common field aliases."""
    if obj is None:
        return "N/A"
    for key in keys:
        if hasattr(obj, key):
            return getattr(obj, key)
        if isinstance(obj, dict) and key in obj:
            return obj[key]
    for key in keys:
        if isinstance(obj, dict):
            for candidate_key, candidate_value in obj.items():
                if candidate_key.lower() == key.lower():
                    return candidate_value
    return "N/A"


def _get_numeric_value(obj: Any, keys: list[str]) -> Any:
    """Return a numeric-like value or N/A when none is available."""
    value = _extract_value(obj, keys)
    if value in (None, "", "N/A"):
        return "N/A"
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return "N/A"
        try:
            return float(stripped)
        except ValueError:
            return "N/A"
    return value


def _normalise_csv_value(value: Any) -> str:
    """Escape values and neutralise CSV formula injection."""
    if value in (None, "", "N/A"):
        return "N/A"
    if isinstance(value, (int, float)):
        return str(value)

    text = str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        text = "'" + text
    return text


def _slugify_repo_name(repo_url: str | None) -> str:
    """Generate a safe repository filename fragment."""
    if not repo_url:
        return "repository"
    path = urlparse(repo_url).path.rstrip("/")
    if not path:
        path = repo_url.rstrip("/")
    name = path.split("/")[-1]
    name = name.removesuffix(".git")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")
    return slug or "repository"


def _build_export_filename(repo_url: str | None, kind: str = "csv") -> str:
    """Build a file name using the repository slug and current date."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    label = "technical_debt_analysis" if kind == "csv" else "technical_debt_report"
    return f"{label}_{_slugify_repo_name(repo_url)}_{stamp}.{kind}"


def _build_csv_content(job: JobStatus) -> tuple[str, str]:
    """Create the CSV payload and its filename for a completed job."""
    dataset = build_export_dataset(job)
    filename = _build_export_filename(dataset["repository_url"], "csv")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    writer.writerow(CSV_HEADERS)
    for row in dataset["rows"]:
        writer.writerow([_normalise_csv_value(row.get(column, "N/A")) for column in CSV_HEADERS])
    return "\ufeff" + buffer.getvalue(), filename


def _build_pdf_content(job: JobStatus) -> tuple[bytes, str]:
    """Create a simple PDF export for a completed job."""
    dataset = build_export_dataset(job)
    filename = _build_export_filename(dataset["repository_url"], "pdf")
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    pdf.setTitle(f"Technical Debt Report for {dataset['repository_url']}")
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawString(72, 760, _pdf_safe_text("Technical Debt Prioritization Report"))
    pdf.setFont("Helvetica", 11)
    y = 730
    for line in [
        f"Repository: {dataset['repository_url']}",
        f"Commit SHA: {dataset['commit_sha']}",
        f"Generated: {dataset['analysis_timestamp']}",
        f"Files analyzed: {dataset['total_files_analyzed']}",
        f"Active weights: {json.dumps(dataset['active_weights'], ensure_ascii=False)}",
    ]:
        pdf.drawString(72, y, _pdf_safe_text(line[:110]))
        y -= 18

    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(72, y, _pdf_safe_text("Risk summary"))
    y -= 18
    pdf.setFont("Helvetica", 11)
    risk_counts = Counter(row["risk_level"] for row in dataset["rows"])
    for risk_name, count in risk_counts.items():
        pdf.drawString(72, y, _pdf_safe_text(f"- {risk_name}: {count}"))
        y -= 18

    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(72, y, _pdf_safe_text("Top files"))
    y -= 18
    pdf.setFont("Helvetica", 11)
    for row in dataset["rows"][:5]:
        label = f"#{row['rank']} {row['file_path']} ({row['risk_level']})"
        wrapped = textwrap.wrap(label, width=90)
        for part in wrapped:
            if y < 90:
                pdf.showPage()
                y = 760
            pdf.drawString(72, y, _pdf_safe_text(part))
            y -= 16

    pdf.save()
    return buffer.getvalue(), filename


def _pdf_safe_text(value: Any) -> str:
    """Keep user-controlled repository and file text within ReportLab's core font encoding."""
    return str(value).encode("latin-1", errors="replace").decode("latin-1")


@router.post("/jobs", response_model=JobStatus)
def submit_job(request: CreateJobRequest, background_tasks: BackgroundTasks):
    """Submit a repository for asynchronous technical debt analysis."""
    config = PipelineConfig(
        repo_url=request.repo_url,
        branch=request.branch,
        shallow_clone=request.shallow_clone,
    )

    job = create_job(config)
    background_tasks.add_task(run_job_sync, job.job_id, config)
    return job


@router.get("/jobs", response_model=list[JobStatus])
def get_all_jobs(limit: int = Query(default=50, ge=1, le=200)):
    """Retrieve all jobs (most recent first)."""
    return list_jobs(limit=limit)


@router.get("/jobs/{job_id}", response_model=JobStatus)
def get_job_status(job_id: str):
    """Retrieve the status and potentially the result of a specific job."""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    return job


@router.get("/jobs/{job_id}/export")
def export_job_csv(job_id: str):
    """Download the completed analysis for a specific job as CSV."""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail={
            "error": "job_not_found",
            "message": "Job not found.",
        })
    if job.status != "completed" or job.result is None:
        raise HTTPException(status_code=409, detail={
            "error": "job_not_completed",
            "message": f"Job is currently {job.status}. Export is only available for completed jobs.",
            "status": job.status,
        })

    csv_content, filename = _build_csv_content(job)
    return Response(
        content=csv_content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/jobs/{job_id}/weights")
def apply_job_weights(job_id: str, payload: dict[str, float]):
    """Apply updated scoring weights to a completed analysis without rerunning the pipeline."""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail={"error": "job_not_found", "message": "Job not found."})
    if job.status != "completed" or job.result is None:
        raise HTTPException(status_code=409, detail={"error": "job_not_completed", "message": "The job must be completed before weights can be changed."})

    try:
        weights = normalize_weights(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": "invalid_weights", "message": str(exc)}) from exc

    updated_job = job.model_copy(deep=True)
    recompute_job_result(updated_job, weights)
    if not _save_job_history(updated_job):
        raise HTTPException(
            status_code=500,
            detail={"error": "history_save_failed", "message": "Could not save the updated weights and ranking to analysis history."},
        )
    job.config = updated_job.config
    job.result = updated_job.result
    return {
        "job_id": updated_job.job_id,
        "weights": weights,
        "result": updated_job.result.model_dump() if updated_job.result else None,
    }


@router.post("/jobs/{job_id}/weights/reset")
def reset_job_weights(job_id: str):
    """Reset a job to the project's default weights."""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail={"error": "job_not_found", "message": "Job not found."})
    if job.status != "completed" or job.result is None:
        raise HTTPException(status_code=409, detail={"error": "job_not_completed", "message": "The job must be completed before weights can be reset."})

    default_weights = {"proposed_static": 35.0, "proposed_repo": 35.0, "proposed_llm": 30.0}
    updated_job = job.model_copy(deep=True)
    recompute_job_result(updated_job, default_weights)
    if not _save_job_history(updated_job):
        raise HTTPException(
            status_code=500,
            detail={"error": "history_save_failed", "message": "Could not save the reset weights and ranking to analysis history."},
        )
    job.config = updated_job.config
    job.result = updated_job.result
    return {
        "job_id": updated_job.job_id,
        "weights": default_weights,
        "result": updated_job.result.model_dump() if updated_job.result else None,
    }


@router.get("/jobs/{job_id}/export/pdf")
def export_job_pdf(job_id: str):
    """Download the completed analysis for a specific job as a PDF."""
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail={
            "error": "job_not_found",
            "message": "Job not found.",
        })
    if job.status != "completed" or job.result is None:
        raise HTTPException(status_code=409, detail={
            "error": "job_not_completed",
            "message": f"Job is currently {job.status}. Export is only available for completed jobs.",
            "status": job.status,
        })

    pdf_content, filename = _build_pdf_content(job)
    return Response(
        content=pdf_content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
