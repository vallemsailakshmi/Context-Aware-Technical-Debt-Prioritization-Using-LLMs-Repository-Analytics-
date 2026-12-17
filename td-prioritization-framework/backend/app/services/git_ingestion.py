"""Git repository ingestion service.

Handles cloning repositories, extracting commit history,
and computing per-file version-control statistics.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from git import Repo, InvalidGitRepositoryError, GitCommandError

logger = logging.getLogger(__name__)

# Default directory for cloned repos and cache
_DEFAULT_REPO_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "data",
    "repositories",
)
_DEFAULT_CACHE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "cache",
)

# Configurable bug-fix keywords
BUG_FIX_KEYWORDS = [
    "fix", "bug", "error", "issue", "crash",
    "fault", "patch", "regression",
]
_GITHUB_ISSUE_REFERENCE = re.compile(r"(?<![\w/])#(\d+)\b")


def _cache_key(repo_url: str, head_sha: str, full_history: bool) -> str:
    """Create a deterministic cache key."""
    raw = f"{repo_url}|{head_sha}|{full_history}"
    return hashlib.sha256(raw.encode()).hexdigest()


def clone_repository(
    repo_url: str,
    destination: str | None = None,
    depth: int = 3000,
    full_history: bool = False,
) -> str:
    """Clone a Git repository (shallow or full).

    Args:
        repo_url: HTTPS URL of the Git repository.
        destination: Local directory to clone into.
                     Defaults to data/repositories/<repo_name>.
        depth: Maximum number of commits for shallow clones.
        full_history: If True, clone with full history (no depth limit).

    Returns:
        Absolute path to the cloned repository root.
    """
    # Derive repo name from URL
    name = repo_url.rstrip("/")
    if name.endswith(".git"):
        name = name[:-4]
    name = name.rsplit("/", 1)[-1]

    if destination is None:
        destination = os.path.join(_DEFAULT_REPO_DIR, name)

    destination = os.path.abspath(destination)

    # If already cloned, fetch latest
    if os.path.isdir(os.path.join(destination, ".git")):
        logger.info("Repository already exists at %s — fetching latest.", destination)
        try:
            repo = Repo(destination)
            repo.remotes.origin.fetch()
            return destination
        except (InvalidGitRepositoryError, GitCommandError) as exc:
            logger.warning("Existing repo invalid, re-cloning: %s", exc)
            import shutil
            shutil.rmtree(destination, ignore_errors=True)

    logger.info("Cloning %s → %s (full_history=%s, depth=%d)", repo_url, destination, full_history, depth)
    os.makedirs(destination, exist_ok=True)

    clone_kwargs: dict[str, Any] = {"no_checkout": False}
    if not full_history:
        clone_kwargs["depth"] = depth

    Repo.clone_from(repo_url, destination, **clone_kwargs)
    logger.info("Clone complete: %s", destination)
    return destination


def get_tracked_files(repo_root: str, extension: str = ".py") -> list[str]:
    """Return a list of tracked files (relative paths) matching the extension."""
    repo = Repo(repo_root)
    tracked = []
    for entry in repo.head.commit.tree.traverse():
        if entry.type == "blob" and entry.path.endswith(extension):
            tracked.append(entry.path)
    return sorted(tracked)


def _is_bug_fix(message: str) -> bool:
    """Check whether a commit message indicates a bug-fix."""
    msg_lower = message.lower()
    return any(kw in msg_lower for kw in BUG_FIX_KEYWORDS)


def extract_file_history(
    repo_root: str,
    file_paths: list[str] | None = None,
    max_commits: int | None = None,
    analysis_time: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """Extract per-file commit history from the repository.

    Args:
        repo_root: Path to the cloned repo.
        file_paths: Specific files to analyze. If None, processes all .py files.
        max_commits: If set, only process this many most-recent commits.

    Returns:
        Dict mapping file_path → {
            commit_count, contributors, additions, deletions,
            churn, bug_fix_count, first_commit_date, last_commit_date,
            file_age_days, recent_commit_messages
        }
    """
    repo = Repo(repo_root)
    if file_paths is None:
        file_paths = get_tracked_files(repo_root)

    # Initialize per-file records
    history: dict[str, dict[str, Any]] = {}
    for fp in file_paths:
        history[fp] = {
            "commit_count": 0,
            "contributors": set(),
            "additions": 0,
            "deletions": 0,
            "churn": 0,
            "bug_fix_count": 0,
            "first_commit_date": None,
            "last_commit_date": None,
            "file_age_days": 0.0,
            "recent_commit_messages": [],
            "commit_hashes": [],
            "issue_references": {},
        }

    file_set = set(file_paths)

    # Walk all commits
    commits = list(repo.iter_commits("HEAD", max_count=max_commits))
    logger.info("Processing %d commits for %d files...", len(commits), len(file_paths))

    for commit in commits:
        commit_date = datetime.fromtimestamp(commit.committed_date, tz=timezone.utc)
        msg = commit.message.strip()
        is_fix = _is_bug_fix(msg)
        issue_numbers = {int(number) for number in _GITHUB_ISSUE_REFERENCE.findall(msg)}
        author = str(commit.author)

        # Get the diff stats for this commit
        try:
            if commit.parents:
                diffs = commit.parents[0].diff(commit, create_patch=False)
            else:
                # Initial commit — diff against empty tree
                diffs = commit.diff(None, create_patch=False)
        except Exception:
            continue

        # Collect changed file paths from this commit
        changed_files_in_commit: set[str] = set()
        for diff_item in diffs:
            for path in [diff_item.a_path, diff_item.b_path]:
                if path and path in file_set:
                    changed_files_in_commit.add(path)

        # Try to get stats (additions/deletions) from the commit
        try:
            stats = commit.stats.files
        except Exception:
            stats = {}

        for fp in changed_files_in_commit:
            rec = history[fp]
            rec["commit_count"] += 1
            rec["contributors"].add(author)
            rec["commit_hashes"].append(str(commit.hexsha))

            # Stats
            file_stat = stats.get(fp, {})
            adds = file_stat.get("insertions", 0)
            dels = file_stat.get("deletions", 0)
            rec["additions"] += adds
            rec["deletions"] += dels
            rec["churn"] += adds + dels

            if is_fix:
                rec["bug_fix_count"] += 1
            for issue_number in issue_numbers:
                rec["issue_references"][issue_number] = (
                    rec["issue_references"].get(issue_number, False) or is_fix
                )

            # Dates
            if rec["first_commit_date"] is None or commit_date < rec["first_commit_date"]:
                rec["first_commit_date"] = commit_date
            if rec["last_commit_date"] is None or commit_date > rec["last_commit_date"]:
                rec["last_commit_date"] = commit_date

            # Keep last 10 messages
            if len(rec["recent_commit_messages"]) < 10:
                rec["recent_commit_messages"].append(msg[:200])

    # Post-process: convert sets, compute ages
    now = analysis_time or datetime.now(tz=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    for fp, rec in history.items():
        rec["contributors"] = sorted(rec["contributors"])
        rec["contributor_count"] = len(rec["contributors"])

        if rec["last_commit_date"]:
            rec["days_since_last_change"] = (now - rec["last_commit_date"]).total_seconds() / 86400
        else:
            rec["days_since_last_change"] = 0.0

        if rec["first_commit_date"] and rec["last_commit_date"]:
            rec["file_age_days"] = (now - rec["first_commit_date"]).total_seconds() / 86400
        else:
            rec["file_age_days"] = 0.0

        # Serialize dates to ISO strings for caching
        if rec["first_commit_date"]:
            rec["first_commit_date"] = rec["first_commit_date"].isoformat()
        if rec["last_commit_date"]:
            rec["last_commit_date"] = rec["last_commit_date"].isoformat()

    return history


def save_history_cache(
    repo_url: str,
    head_sha: str,
    full_history: bool,
    history: dict[str, dict[str, Any]],
    cache_dir: str | None = None,
) -> str:
    """Persist file history to disk cache.

    Returns the path to the cache file.
    """
    if cache_dir is None:
        cache_dir = _DEFAULT_CACHE_DIR
    os.makedirs(cache_dir, exist_ok=True)

    key = _cache_key(repo_url, head_sha, full_history)
    cache_path = os.path.join(cache_dir, f"{key}.json")

    payload = {
        "repo_url": repo_url,
        "head_sha": head_sha,
        "full_history": full_history,
        "created_at": datetime.now(tz=timezone.utc).isoformat(),
        "history": history,
    }
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)

    logger.info("Cache saved: %s", cache_path)
    return cache_path


def load_history_cache(
    repo_url: str,
    head_sha: str,
    full_history: bool,
    cache_dir: str | None = None,
) -> dict[str, dict[str, Any]] | None:
    """Load file history from disk cache if it exists.

    Returns the history dict or None if no valid cache is found.
    """
    if cache_dir is None:
        cache_dir = _DEFAULT_CACHE_DIR

    key = _cache_key(repo_url, head_sha, full_history)
    cache_path = os.path.join(cache_dir, f"{key}.json")

    if not os.path.isfile(cache_path):
        return None

    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        logger.info("Cache hit: %s", cache_path)
        return payload.get("history")
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Invalid cache file %s: %s", cache_path, exc)
        return None


def ingest_repository(
    repo_url: str,
    destination: str | None = None,
    depth: int = 3000,
    full_history: bool = False,
    max_commits: int | None = None,
    use_cache: bool = True,
    cache_dir: str | None = None,
) -> tuple[str, dict[str, dict[str, Any]]]:
    """High-level: clone repo, extract history, return (repo_root, file_history).

    Uses disk cache when possible.
    """
    repo_root = clone_repository(repo_url, destination, depth, full_history)
    repo = Repo(repo_root)
    head_sha = str(repo.head.commit.hexsha)

    # Try cache
    if use_cache:
        cached = load_history_cache(repo_url, head_sha, full_history, cache_dir)
        if cached is not None:
            return repo_root, cached

    # Extract fresh history
    history = extract_file_history(repo_root, max_commits=max_commits)

    # Save cache
    save_history_cache(repo_url, head_sha, full_history, history, cache_dir)

    return repo_root, history
