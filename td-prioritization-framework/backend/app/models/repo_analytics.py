"""Repository analytics model."""

from pydantic import BaseModel, Field


class GitHubIssueContext(BaseModel):
    """Bounded public issue or pull-request context linked to a source file."""

    number: int
    title: str
    url: str
    state: str
    labels: list[str] = Field(default_factory=list)
    body_excerpt: str = ""
    discussion_excerpt: str = ""
    comments_count: int = 0


class RepoAnalytics(BaseModel):
    """Version-control / repository analytics for a single code artifact."""

    churn: int = Field(0, description="Total additions + deletions")
    change_frequency: int = Field(0, description="Number of commits affecting the file")
    contributor_count: int = Field(0, description="Number of unique contributors")
    bug_fix_ratio: float = Field(
        0.0, description="Ratio of bug-fix commits to total commits"
    )
    days_since_last_change: float = Field(
        0.0, description="Days since the latest modification"
    )
    file_age_days: float = Field(
        0.0, description="Days from first recorded modification to analysis time"
    )
    recent_commit_messages: list[str] = Field(
        default_factory=list,
        description="Recent commit messages affecting the file",
    )
    issue_risk_score: float = Field(
        0.0, ge=0.0, le=1.0, description="Risk signal from linked GitHub issues and PRs"
    )
    linked_issues: list[GitHubIssueContext] = Field(default_factory=list)
