"""Unit tests for git ingestion service — Stage 2."""

import json
import os
import tempfile
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.services.git_ingestion import (
    _cache_key,
    _is_bug_fix,
    clone_repository,
    extract_file_history,
    get_tracked_files,
    load_history_cache,
    save_history_cache,
    ingest_repository,
    BUG_FIX_KEYWORDS,
)


# ── Bug-fix detection ──────────────────────────────────────────────────────

class TestBugFixDetection:
    def test_fix_keyword(self):
        assert _is_bug_fix("fix: resolve login issue") is True

    def test_bug_keyword(self):
        assert _is_bug_fix("Bug in user registration") is True

    def test_no_keywords(self):
        assert _is_bug_fix("feat: add new dashboard") is False

    def test_case_insensitive(self):
        assert _is_bug_fix("FIX: uppercase fix") is True

    def test_patch_keyword(self):
        assert _is_bug_fix("patch: security vulnerability") is True

    def test_regression_keyword(self):
        assert _is_bug_fix("regression in sorting algorithm") is True


# ── Cache key ──────────────────────────────────────────────────────────────

class TestCacheKey:
    def test_deterministic(self):
        k1 = _cache_key("https://github.com/a/b.git", "abc123", False)
        k2 = _cache_key("https://github.com/a/b.git", "abc123", False)
        assert k1 == k2

    def test_different_url_gives_different_key(self):
        k1 = _cache_key("https://github.com/a/b.git", "abc123", False)
        k2 = _cache_key("https://github.com/a/c.git", "abc123", False)
        assert k1 != k2

    def test_different_sha_gives_different_key(self):
        k1 = _cache_key("https://github.com/a/b.git", "abc123", False)
        k2 = _cache_key("https://github.com/a/b.git", "def456", False)
        assert k1 != k2

    def test_different_history_gives_different_key(self):
        k1 = _cache_key("https://github.com/a/b.git", "abc123", False)
        k2 = _cache_key("https://github.com/a/b.git", "abc123", True)
        assert k1 != k2


# ── Cache save / load ─────────────────────────────────────────────────────

class TestCache:
    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            history = {
                "src/main.py": {
                    "commit_count": 5,
                    "contributors": ["Alice"],
                    "additions": 100,
                    "deletions": 20,
                    "churn": 120,
                    "bug_fix_count": 1,
                    "first_commit_date": "2024-01-01T00:00:00+00:00",
                    "last_commit_date": "2024-06-01T00:00:00+00:00",
                    "file_age_days": 150.0,
                    "days_since_last_change": 10.0,
                    "recent_commit_messages": ["fix: bug"],
                    "contributor_count": 1,
                }
            }

            path = save_history_cache(
                "https://github.com/a/b.git", "sha123", False,
                history, cache_dir=tmpdir
            )
            assert os.path.isfile(path)

            loaded = load_history_cache(
                "https://github.com/a/b.git", "sha123", False,
                cache_dir=tmpdir
            )
            assert loaded is not None
            assert loaded["src/main.py"]["commit_count"] == 5

    def test_load_missing_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            result = load_history_cache(
                "https://github.com/x/y.git", "missing", False,
                cache_dir=tmpdir
            )
            assert result is None

    def test_load_corrupt_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            key = _cache_key("https://github.com/a/b.git", "sha", False)
            path = os.path.join(tmpdir, f"{key}.json")
            with open(path, "w") as f:
                f.write("not valid json{{{")

            result = load_history_cache(
                "https://github.com/a/b.git", "sha", False,
                cache_dir=tmpdir
            )
            assert result is None


# ── Integration with a real local git repo ─────────────────────────────────

class TestLocalGitRepo:
    """Create a temporary Git repo and test history extraction."""

    @pytest.fixture
    def local_repo(self, tmp_path):
        """Create a small git repo with known commits."""
        from git import Repo as GitRepo

        repo_dir = str(tmp_path / "test_repo")
        repo = GitRepo.init(repo_dir)

        # Configure git user
        repo.config_writer().set_value("user", "name", "Test User").release()
        repo.config_writer().set_value("user", "email", "test@test.com").release()

        # Commit 1: add file
        file_path = os.path.join(repo_dir, "main.py")
        with open(file_path, "w") as f:
            f.write("print('hello')\n")
        repo.index.add(["main.py"])
        repo.index.commit("feat: initial commit")

        # Commit 2: modify file
        with open(file_path, "a") as f:
            f.write("print('world')\n")
        repo.index.add(["main.py"])
        repo.index.commit("fix: bug in greeting")

        # Commit 3: add another file
        util_path = os.path.join(repo_dir, "utils.py")
        with open(util_path, "w") as f:
            f.write("def helper(): pass\n")
        repo.index.add(["utils.py"])
        repo.index.commit("feat: add utils")

        return repo_dir

    def test_get_tracked_files(self, local_repo):
        files = get_tracked_files(local_repo)
        assert "main.py" in files
        assert "utils.py" in files

    def test_extract_file_history(self, local_repo):
        history = extract_file_history(local_repo)

        assert "main.py" in history
        assert "utils.py" in history

        main_hist = history["main.py"]
        assert main_hist["commit_count"] >= 2
        assert main_hist["contributor_count"] >= 1
        assert "Test User" in main_hist["contributors"]
        assert main_hist["bug_fix_count"] >= 1
        assert main_hist["first_commit_date"] is not None
        assert main_hist["last_commit_date"] is not None
        assert main_hist["file_age_days"] >= 0

        utils_hist = history["utils.py"]
        assert utils_hist["commit_count"] >= 1

    def test_extract_file_history_records_issue_references(self, local_repo):
        from git import Repo as GitRepo

        repo = GitRepo(local_repo)
        main_path = os.path.join(local_repo, "main.py")
        with open(main_path, "a", encoding="utf-8") as source:
            source.write("print('fixed')\n")
        repo.index.add(["main.py"])
        repo.index.commit("fix: handle regression, closes #42")

        history = extract_file_history(local_repo)

        assert history["main.py"]["issue_references"] == {42: True}
        assert history["utils.py"]["issue_references"] == {}

    def test_extract_specific_files(self, local_repo):
        history = extract_file_history(local_repo, file_paths=["main.py"])
        assert "main.py" in history
        assert "utils.py" not in history

    def test_cache_roundtrip(self, local_repo):
        from git import Repo as GitRepo

        with tempfile.TemporaryDirectory() as cache_dir:
            repo = GitRepo(local_repo)
            head = str(repo.head.commit.hexsha)

            history = extract_file_history(local_repo)
            save_history_cache(
                "test://repo", head, False, history, cache_dir=cache_dir
            )

            loaded = load_history_cache(
                "test://repo", head, False, cache_dir=cache_dir
            )
            assert loaded is not None
            assert set(loaded.keys()) == set(history.keys())
            assert loaded["main.py"]["commit_count"] == history["main.py"]["commit_count"]
