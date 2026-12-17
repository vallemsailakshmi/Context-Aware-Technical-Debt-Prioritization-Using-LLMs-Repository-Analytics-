"""Analysis endpoints."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.models.pipeline import PipelineConfig, PipelineResult
from app.services.pipeline import run_full_analysis

router = APIRouter()


class AnalyzeRequest(BaseModel):
    """Request payload for full analysis."""
    repo_url: str
    branch: str = "main"
    shallow_clone: bool = True


@router.post("/analyze/full", response_model=PipelineResult)
def run_analysis_endpoint(request: AnalyzeRequest) -> PipelineResult:
    """Synchronous endpoint to run the full analysis pipeline.
    
    WARNING: For large repositories, this will block and potentially time out.
    Future stages will implement async background jobs.
    """
    config = PipelineConfig(
        repo_url=request.repo_url,
        branch=request.branch,
        shallow_clone=request.shallow_clone,
    )

    try:
        result = run_full_analysis(config)
        return result
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Analysis pipeline failed: {str(exc)}"
        )
