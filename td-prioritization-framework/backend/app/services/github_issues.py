"""Bounded GitHub issue and pull-request context ingestion."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.models.repo_analytics import GitHubIssueContext

logger = logging.getLogger(__name__)

_MAX_ISSUES_PER_REPOSITORY = 20
_MAX_FALLBACK_ISSUE_LOOKUPS = 5
_MAX_DISCUSSIONS_PER_REPOSITORY = 3
_MAX_COMMENTS_PER_ISSUE = 3
_RISK_LABEL_WORDS = {"bug", "defect", "security", "critical", "high", "priority"}


def _github_owner_repo(repo_url: str) -> tuple[str, str] | None:
    """Return an owner/repository pair only for GitHub repository URLs."""
    ssh_match = re.fullmatch(r"git@github\.com:([^/]+)/([^/]+?)(?:\.git)?", repo_url.strip())
    if ssh_match:
        owner, repository = ssh_match.groups()
        return (owner, repository) if _valid_repo_parts(owner, repository) else None

    parsed = urlsplit(repo_url)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        return None
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 2:
        return None
    owner, repository = parts[0], parts[1].removesuffix(".git")
    return (owner, repository) if _valid_repo_parts(owner, repository) else None


def _valid_repo_parts(owner: str, repository: str) -> bool:
    return bool(
        re.fullmatch(r"[A-Za-z0-9_.-]+", owner)
        and re.fullmatch(r"[A-Za-z0-9_.-]+", repository)
    )


def _github_get(url: str, token: str | None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "technical-debt-prioritization-framework",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    with urlopen(request, timeout=12) as response:
        return json.loads(response.read().decode("utf-8"))


def _clean_excerpt(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def fetch_linked_issues(
    repo_url: str,
    file_history: dict[str, dict[str, Any]],
) -> tuple[dict[str, list[GitHubIssueContext]], list[str]]:
    """Fetch bounded issue/PR details referenced by commits affecting each file."""
    owner_repo = _github_owner_repo(repo_url)
    if owner_repo is None:
        return {}, []

    owner, repository = owner_repo
    references_by_file = {
        path: [int(number) for number in (history.get("issue_references") or {})]
        for path, history in file_history.items()
    }
    reference_order = list(dict.fromkeys(
        number for numbers in references_by_file.values() for number in numbers
    ))
    reference_counts = {
        number: sum(number in numbers for numbers in references_by_file.values())
        for number in reference_order
    }
    reference_positions = {number: index for index, number in enumerate(reference_order)}
    referenced_numbers = sorted(
        reference_order,
        key=lambda number: (-reference_counts[number], reference_positions[number]),
    )
    warnings: list[str] = []
    if len(referenced_numbers) > _MAX_ISSUES_PER_REPOSITORY:
        warnings.append(
            f"GitHub issue context was limited to {_MAX_ISSUES_PER_REPOSITORY} of "
            f"{len(referenced_numbers)} referenced issues."
        )
        referenced_numbers = referenced_numbers[:_MAX_ISSUES_PER_REPOSITORY]

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    issue_contexts: dict[int, GitHubIssueContext] = {}
    api_root = f"https://api.github.com/repos/{owner}/{repository}/issues"
    rate_limited = False
    try:
        recent_issues = _github_get(
            f"{api_root}?state=all&per_page=100&sort=updated&direction=desc",
            token,
        )
        if not isinstance(recent_issues, list):
            raise ValueError("GitHub issues endpoint returned an unexpected response.")
        issue_payloads = {
            int(issue["number"]): issue
            for issue in recent_issues
            if isinstance(issue, dict) and issue.get("number") is not None
        }
    except HTTPError as exc:
        if exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0":
            warnings.append(
                "GitHub API rate limit was reached; issue context was unavailable."
            )
            rate_limited = True
            issue_payloads = {}
        else:
            warnings.append(f"GitHub issues could not be listed (HTTP {exc.code}).")
            logger.warning("GitHub issues list failed with HTTP %s", exc.code)
            issue_payloads = {}
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        warnings.append(f"GitHub issues could not be listed ({type(exc).__name__}).")
        logger.warning("GitHub issues list failed: %s", exc)
        issue_payloads = {}

    missing_numbers = [number for number in referenced_numbers if number not in issue_payloads]
    fallback_numbers = missing_numbers[:_MAX_FALLBACK_ISSUE_LOOKUPS]
    if len(missing_numbers) > len(fallback_numbers):
        warnings.append(
            f"{len(missing_numbers) - len(fallback_numbers)} older referenced issues were "
            "outside the recent issue list and omitted to limit API requests."
        )
    if not rate_limited:
        for number in fallback_numbers:
            try:
                issue_payloads[number] = _github_get(f"{api_root}/{number}", token)
            except HTTPError as exc:
                if exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0":
                    warnings.append(
                        "GitHub API rate limit was reached; remaining issue context was unavailable."
                    )
                    rate_limited = True
                    break
                warnings.append(
                    f"GitHub issue #{number} could not be retrieved (HTTP {exc.code})."
                )
                logger.warning("GitHub issue #%s fetch failed with HTTP %s", number, exc.code)
            except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
                warnings.append(
                    f"GitHub issue #{number} could not be retrieved ({type(exc).__name__})."
                )
                logger.warning("GitHub issue #%s fetch failed: %s", number, exc)

    discussion_slots = _MAX_DISCUSSIONS_PER_REPOSITORY
    for number in referenced_numbers:
        issue = issue_payloads.get(number)
        if not isinstance(issue, dict):
            continue
        comment_count = int(issue.get("comments") or 0)
        discussion: list[str] = []
        if comment_count and discussion_slots and not rate_limited:
            discussion_slots -= 1
            try:
                comments = _github_get(
                    f"{api_root}/{number}/comments?per_page={_MAX_COMMENTS_PER_ISSUE}",
                    token,
                )
                if isinstance(comments, list):
                    discussion = [
                        _clean_excerpt(comment.get("body"), 500)
                        for comment in comments
                        if isinstance(comment, dict) and comment.get("body")
                    ]
            except HTTPError as exc:
                if exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0":
                    warnings.append(
                        "GitHub API rate limit was reached; discussion comments for "
                        f"issue #{number} were unavailable."
                    )
                    rate_limited = True
                else:
                    warnings.append(
                        f"Discussion comments for GitHub issue #{number} were unavailable "
                        f"(HTTP {exc.code})."
                    )
            except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
                warnings.append(
                    f"Discussion comments for GitHub issue #{number} were unavailable "
                    f"({type(exc).__name__})."
                )
                logger.warning("GitHub issue #%s comments fetch failed: %s", number, exc)

        labels = [
            label["name"]
            for label in issue.get("labels", [])
            if isinstance(label, dict) and isinstance(label.get("name"), str)
        ]
        issue_contexts[number] = GitHubIssueContext(
            number=number,
            title=_clean_excerpt(issue.get("title"), 300),
            url=_clean_excerpt(issue.get("html_url"), 500),
            state=_clean_excerpt(issue.get("state"), 30),
            labels=labels[:20],
            body_excerpt=_clean_excerpt(issue.get("body"), 1500),
            discussion_excerpt="\n".join(discussion)[:1500],
            comments_count=comment_count,
        )
        if rate_limited:
            discussion_slots = 0

    by_file: dict[str, list[GitHubIssueContext]] = {}
    for file_path, numbers in references_by_file.items():
        relevant = [issue_contexts[number] for number in numbers if number in issue_contexts]
        by_file[file_path] = relevant

    for issue in issue_contexts.values():
        discussion_text = f"{issue.title}\n{issue.body_excerpt}\n{issue.discussion_excerpt}"
        for file_path in file_history:
            if file_path in discussion_text and all(
                existing.number != issue.number for existing in by_file.get(file_path, [])
            ):
                by_file.setdefault(file_path, []).append(issue)

    return by_file, warnings


def compute_issue_risk(issues: list[GitHubIssueContext]) -> float:
    """Score linked issue evidence without letting raw discussion volume dominate."""
    if not issues:
        return 0.0
    open_count = sum(issue.state.lower() == "open" for issue in issues)
    priority_count = sum(
        any(
            word in label.lower()
            for label in issue.labels
            for word in _RISK_LABEL_WORDS
        )
        for issue in issues
    )
    score = (
        min(len(issues) / 5, 1.0) * 0.4
        + min(open_count / 3, 1.0) * 0.2
        + min(priority_count / 2, 1.0) * 0.4
    )
    return round(min(score, 1.0), 4)
