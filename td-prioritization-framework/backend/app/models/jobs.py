"""Job management data models."""

from datetime import datetime, timezone
from pydantic import BaseModel, Field

from app.models.pipeline import PipelineConfig, PipelineResult


class JobStatus(BaseModel):
    """Status of an asynchronous analysis job."""
    
    job_id: str
    status: str = Field(..., description="'pending', 'running', 'completed', or 'failed'")
    created_at: datetime
    completed_at: datetime | None = None
    progress: str = ""
    error: str | None = None
    result: PipelineResult | None = None
    config: PipelineConfig | None = None


class CreateJobRequest(BaseModel):
    """Request payload to create a new job."""
    
    repo_url: str
    branch: str = "main"
    shallow_clone: bool = True
