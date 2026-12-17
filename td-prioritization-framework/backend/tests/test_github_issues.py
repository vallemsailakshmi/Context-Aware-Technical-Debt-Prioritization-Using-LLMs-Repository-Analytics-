"""Tests for bounded GitHub issue and discussion ingestion."""

from unittest.mock import patch
from urllib.error import HTTPError

from app.models.repo_analytics import GitHubIssueContext
from app.services.github_issues import compute_issue_risk, fetch_linked_issues


def test_fetches_linked_issue_and_attaches_discussion_to_referenced_and_mentioned_files():
    issue_payload = {
        "number": 7,
        "title": "Parser fails on empty input",
        "html_url": "https://github.com/example/project/issues/7",
        "state": "open",
        "labels": [{"name": "bug"}, {"name": "priority: high"}],
        "body": "The failure occurs in src/parser.py and also affects src/reader.py.",
        "comments": 1,
    }
    comments_payload = [{"body": "Regression began after the input refactor."}]

    with patch(
        "app.services.github_issues._github_get",
        side_effect=[[issue_payload], comments_payload],
    ) as get:
        by_file, warnings = fetch_linked_issues(
            "https://github.com/example/project.git",
            {
                "src/parser.py": {"issue_references": {7: True}},
                "src/reader.py": {"issue_references": {}},
            },
        )

    assert warnings == []
    assert [issue.number for issue in by_file["src/parser.py"]] == [7]
    assert [issue.number for issue in by_file["src/reader.py"]] == [7]
    assert "Regression began" in by_file["src/parser.py"][0].discussion_excerpt
    assert get.call_count == 2


def test_issue_list_and_discussion_fetches_are_bounded():
    issues = [
        {
            "number": number,
            "title": f"Issue {number}",
            "html_url": f"https://github.com/example/project/issues/{number}",
            "state": "open",
            "labels": [],
            "body": "",
            "comments": 1,
        }
        for number in range(1, 6)
    ]
    with patch(
        "app.services.github_issues._github_get",
        side_effect=[issues, [], [], []],
    ) as get:
        by_file, warnings = fetch_linked_issues(
            "https://github.com/example/project.git",
            {"src/main.py": {"issue_references": {number: True for number in range(1, 6)}}},
        )

    assert warnings == []
    assert len(by_file["src/main.py"]) == 5
    assert get.call_count == 4


def test_rate_limited_discussion_keeps_issue_details_and_stops_comment_requests():
    issue = {
        "number": 7,
        "title": "Keep the issue description",
        "html_url": "https://github.com/example/project/issues/7",
        "state": "open",
        "labels": [],
        "body": "The root cause is in src/main.py.",
        "comments": 2,
    }
    rate_limit = HTTPError(
        "https://api.github.com",
        403,
        "rate limited",
        {"X-RateLimit-Remaining": "0"},
        None,
    )
    with patch(
        "app.services.github_issues._github_get",
        side_effect=[[issue], rate_limit],
    ) as get:
        by_file, warnings = fetch_linked_issues(
            "https://github.com/example/project.git",
            {"src/main.py": {"issue_references": {7: True}}},
        )

    assert by_file["src/main.py"][0].title == "Keep the issue description"
    assert "rate limit" in " ".join(warnings).lower()
    assert get.call_count == 2


def test_does_not_query_non_github_repositories():
    with patch("app.services.github_issues._github_get") as get:
        result = fetch_linked_issues(
            "https://gitlab.com/example/project.git",
            {"src/main.py": {"issue_references": {1: True}}},
        )

    assert result == ({}, [])
    get.assert_not_called()


def test_issue_risk_uses_open_status_and_priority_labels():
    issues = [
        GitHubIssueContext(
            number=1,
            title="Security issue",
            url="https://github.com/example/project/issues/1",
            state="open",
            labels=["security", "critical"],
        ),
        GitHubIssueContext(
            number=2,
            title="Resolved defect",
            url="https://github.com/example/project/issues/2",
            state="closed",
            labels=["bug"],
        ),
    ]

    assert 0 < compute_issue_risk(issues) <= 1
    assert compute_issue_risk([]) == 0
