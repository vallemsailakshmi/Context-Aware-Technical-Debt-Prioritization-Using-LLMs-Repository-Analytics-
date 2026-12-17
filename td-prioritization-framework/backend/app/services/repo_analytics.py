"""Repository analytics service.

Transforms raw git file-history data into RepoAnalytics model instances
with churn, change_frequency, contributor_count, bug_fix_ratio,
days_since_last_change, file_age_days, and recent_commit_messages.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.models.repo_analytics import GitHubIssueContext, RepoAnalytics
from app.services.github_issues import compute_issue_risk


def compute_repo_analytics(
    file_history: dict[str, dict[str, Any]],
    analysis_time: datetime | None = None,
    linked_issues: dict[str, list[GitHubIssueContext]] | None = None,
) -> dict[str, RepoAnalytics]:
    """Convert raw file history dicts into RepoAnalytics model instances.

    Args:
        file_history: Output of extract_file_history() — maps file_path to raw stats.
        analysis_time: Reference time for recency calculations.
                       Defaults to UTC now.

    Returns:
        Dict mapping file_path → RepoAnalytics.
    """
    if analysis_time is None:
        analysis_time = datetime.now(tz=timezone.utc)
    linked_issues = linked_issues or {}

    results: dict[str, RepoAnalytics] = {}

    for file_path, raw in file_history.items():
        commit_count = raw.get("commit_count", 0)
        bug_fix_count = raw.get("bug_fix_count", 0)

        # Churn = additions + deletions
        additions = raw.get("additions", 0)
        deletions = raw.get("deletions", 0)
        churn = raw.get("churn", additions + deletions)

        # Change frequency = number of commits affecting the file
        change_frequency = commit_count

        # Contributor count
        contributors = raw.get("contributors", [])
        if isinstance(contributors, set):
            contributor_count = len(contributors)
        elif isinstance(contributors, list):
            contributor_count = len(contributors)
        else:
            contributor_count = raw.get("contributor_count", 0)

        # Bug-fix ratio (handle zero commits safely)
        if commit_count > 0:
            bug_fix_ratio = bug_fix_count / commit_count
        else:
            bug_fix_ratio = 0.0

        # Days since last change
        days_since_last_change = _compute_days_since(
            raw.get("last_commit_date"),
            raw.get("days_since_last_change"),
            analysis_time,
        )

        # File age
        file_age_days = _compute_file_age(
            raw.get("first_commit_date"),
            raw.get("file_age_days"),
            analysis_time,
        )

        # Recent commit messages
        recent_commit_messages = raw.get("recent_commit_messages", [])

        results[file_path] = RepoAnalytics(
            churn=churn,
            change_frequency=change_frequency,
            contributor_count=contributor_count,
            bug_fix_ratio=round(bug_fix_ratio, 4),
            days_since_last_change=round(days_since_last_change, 2),
            file_age_days=round(file_age_days, 2),
            recent_commit_messages=recent_commit_messages,
            issue_risk_score=compute_issue_risk(linked_issues.get(file_path, [])),
            linked_issues=linked_issues.get(file_path, []),
        )

    return results


def _compute_days_since(
    last_commit_date: str | datetime | None,
    precomputed: float | None,
    analysis_time: datetime,
) -> float:
    """Compute days since last change from a date or precomputed value."""
    if precomputed is not None and precomputed > 0:
        return precomputed

    if last_commit_date is None:
        return 0.0

    if isinstance(last_commit_date, str):
        try:
            last_commit_date = datetime.fromisoformat(last_commit_date)
        except (ValueError, TypeError):
            return 0.0

    if last_commit_date.tzinfo is None:
        last_commit_date = last_commit_date.replace(tzinfo=timezone.utc)

    delta = (analysis_time - last_commit_date).total_seconds() / 86400
    return max(0.0, delta)


def _compute_file_age(
    first_commit_date: str | datetime | None,
    precomputed: float | None,
    analysis_time: datetime,
) -> float:
    """Compute file age in days from first commit date or precomputed value."""
    if precomputed is not None and precomputed > 0:
        return precomputed

    if first_commit_date is None:
        return 0.0

    if isinstance(first_commit_date, str):
        try:
            first_commit_date = datetime.fromisoformat(first_commit_date)
        except (ValueError, TypeError):
            return 0.0

    if first_commit_date.tzinfo is None:
        first_commit_date = first_commit_date.replace(tzinfo=timezone.utc)

    delta = (analysis_time - first_commit_date).total_seconds() / 86400
    return max(0.0, delta)
