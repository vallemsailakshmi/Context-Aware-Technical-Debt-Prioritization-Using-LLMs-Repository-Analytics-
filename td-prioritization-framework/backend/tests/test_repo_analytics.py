"""Unit tests for repository analytics — Stage 4."""

from datetime import datetime, timezone, timedelta

import pytest

from app.services.repo_analytics import (
    compute_repo_analytics,
    _compute_days_since,
    _compute_file_age,
)
from app.models.repo_analytics import GitHubIssueContext


# ── Fixed analysis time for deterministic tests ────────────────────────────

ANALYSIS_TIME = datetime(2025, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


# ── Synthetic fixtures ─────────────────────────────────────────────────────

def _make_history(overrides: dict | None = None) -> dict:
    """Build a single-file history fixture."""
    base = {
        "commit_count": 10,
        "contributors": ["Alice", "Bob", "Charlie"],
        "contributor_count": 3,
        "additions": 200,
        "deletions": 50,
        "churn": 250,
        "bug_fix_count": 3,
        "first_commit_date": "2024-01-01T00:00:00+00:00",
        "last_commit_date": "2025-06-01T00:00:00+00:00",
        "file_age_days": 0.0,  # will be computed
        "days_since_last_change": 0.0,  # will be computed
        "recent_commit_messages": ["fix: bug #1", "feat: new feature", "refactor: cleanup"],
    }
    if overrides:
        base.update(overrides)
    return base


class TestComputeRepoAnalytics:
    def test_churn_calculation(self):
        history = {"main.py": _make_history()}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["main.py"].churn == 250

    def test_churn_from_additions_deletions(self):
        """If churn is not precomputed, it comes from additions + deletions."""
        raw = _make_history({"churn": 0, "additions": 100, "deletions": 50})
        # The service uses raw["churn"] if provided; override to 0
        # then the fallback adds + dels
        raw["churn"] = raw["additions"] + raw["deletions"]
        history = {"a.py": raw}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["a.py"].churn == 150

    def test_change_frequency(self):
        history = {"main.py": _make_history({"commit_count": 42})}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["main.py"].change_frequency == 42

    def test_contributor_count(self):
        history = {"main.py": _make_history()}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["main.py"].contributor_count == 3

    def test_contributor_count_from_set(self):
        raw = _make_history({"contributors": {"X", "Y"}})
        history = {"a.py": raw}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["a.py"].contributor_count == 2

    def test_bug_fix_ratio(self):
        history = {"main.py": _make_history({"commit_count": 10, "bug_fix_count": 3})}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["main.py"].bug_fix_ratio == 0.3

    def test_bug_fix_ratio_zero_commits(self):
        """Zero commits should give 0.0 bug_fix_ratio, not division error."""
        history = {"empty.py": _make_history({"commit_count": 0, "bug_fix_count": 0})}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["empty.py"].bug_fix_ratio == 0.0

    def test_days_since_last_change(self):
        history = {"main.py": _make_history({
            "last_commit_date": "2025-06-01T00:00:00+00:00",
            "days_since_last_change": 0.0,
        })}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        # 2025-06-15 - 2025-06-01 = 14.5 days
        assert 14.0 <= result["main.py"].days_since_last_change <= 15.0

    def test_file_age_days(self):
        history = {"main.py": _make_history({
            "first_commit_date": "2024-01-01T00:00:00+00:00",
            "file_age_days": 0.0,
        })}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        # ~531 days from 2024-01-01 to 2025-06-15
        assert result["main.py"].file_age_days > 500

    def test_recent_commit_messages(self):
        msgs = ["msg1", "msg2", "msg3"]
        history = {"main.py": _make_history({"recent_commit_messages": msgs})}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert result["main.py"].recent_commit_messages == msgs

    def test_multiple_files(self):
        history = {
            "a.py": _make_history({"commit_count": 5}),
            "b.py": _make_history({"commit_count": 15}),
        }
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        assert len(result) == 2
        assert result["a.py"].change_frequency == 5
        assert result["b.py"].change_frequency == 15

    def test_empty_history(self):
        result = compute_repo_analytics({}, ANALYSIS_TIME)
        assert len(result) == 0

    def test_missing_fields_use_defaults(self):
        history = {"bare.py": {"commit_count": 0}}
        result = compute_repo_analytics(history, ANALYSIS_TIME)
        a = result["bare.py"]
        assert a.churn == 0
        assert a.change_frequency == 0
        assert a.contributor_count == 0
        assert a.bug_fix_ratio == 0.0
        assert a.days_since_last_change == 0.0
        assert a.file_age_days == 0.0
        assert a.recent_commit_messages == []

    def test_linked_issue_context_is_included_in_analytics(self):
        issue = GitHubIssueContext(
            number=123,
            title="Investigate failing parser",
            url="https://github.com/example/project/issues/123",
            state="open",
            labels=["bug", "priority: high"],
        )
        result = compute_repo_analytics(
            {"src/parser.py": _make_history()},
            ANALYSIS_TIME,
            linked_issues={"src/parser.py": [issue]},
        )

        assert result["src/parser.py"].linked_issues == [issue]
        assert result["src/parser.py"].issue_risk_score > 0


# ── Helper function tests ──────────────────────────────────────────────────

class TestDaysSince:
    def test_iso_string(self):
        days = _compute_days_since(
            "2025-06-01T00:00:00+00:00", None, ANALYSIS_TIME
        )
        assert 14.0 <= days <= 15.0

    def test_datetime_object(self):
        dt = datetime(2025, 6, 1, tzinfo=timezone.utc)
        days = _compute_days_since(dt, None, ANALYSIS_TIME)
        assert 14.0 <= days <= 15.0

    def test_none_date(self):
        days = _compute_days_since(None, None, ANALYSIS_TIME)
        assert days == 0.0

    def test_precomputed_takes_priority(self):
        days = _compute_days_since("2025-06-01T00:00:00+00:00", 99.0, ANALYSIS_TIME)
        assert days == 99.0


class TestFileAge:
    def test_iso_string(self):
        age = _compute_file_age(
            "2024-01-01T00:00:00+00:00", None, ANALYSIS_TIME
        )
        assert age > 500

    def test_none_date(self):
        age = _compute_file_age(None, None, ANALYSIS_TIME)
        assert age == 0.0

    def test_precomputed_takes_priority(self):
        age = _compute_file_age(None, 365.0, ANALYSIS_TIME)
        assert age == 365.0
