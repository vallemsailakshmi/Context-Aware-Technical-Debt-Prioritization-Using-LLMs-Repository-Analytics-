"""Unit tests for feature integration — Stage 5."""

import os
import tempfile

import pytest

from app.models.static_metrics import StaticMetrics
from app.models.repo_analytics import RepoAnalytics
from app.services.feature_integration import integrate_features, ArtifactFeatures


def _sm(complexity_avg=5.0, **kw) -> dict:
    """Shortcut to build a static_results entry."""
    return {
        "metrics": StaticMetrics(complexity_avg=complexity_avg, **kw),
        "smells": [],
        "error": None,
    }


def _ra(**kw) -> RepoAnalytics:
    """Shortcut to build a RepoAnalytics."""
    return RepoAnalytics(**kw)


class TestIntegrateFeatures:
    def test_all_data_attached(self):
        file_paths = ["a.py", "b.py"]
        static = {
            "a.py": _sm(complexity_avg=3.0),
            "b.py": _sm(complexity_avg=7.0),
        }
        analytics = {
            "a.py": _ra(churn=100, change_frequency=5),
            "b.py": _ra(churn=200, change_frequency=10),
        }

        result = integrate_features(file_paths, static, analytics)

        assert len(result) == 2
        assert result["a.py"].static_metrics.complexity_avg == 3.0
        assert result["a.py"].repo_analytics.churn == 100
        assert result["a.py"].has_static_metrics is True
        assert result["a.py"].has_repo_analytics is True
        assert result["b.py"].static_metrics.complexity_avg == 7.0
        assert result["b.py"].repo_analytics.change_frequency == 10

    def test_missing_static_uses_defaults(self):
        file_paths = ["a.py"]
        static = {}  # no static data
        analytics = {"a.py": _ra(churn=50)}

        result = integrate_features(file_paths, static, analytics)

        assert result["a.py"].has_static_metrics is False
        assert result["a.py"].static_metrics.complexity_avg == 0.0
        assert result["a.py"].has_repo_analytics is True

    def test_missing_analytics_uses_defaults(self):
        file_paths = ["a.py"]
        static = {"a.py": _sm()}
        analytics = {}  # no analytics

        result = integrate_features(file_paths, static, analytics)

        assert result["a.py"].has_repo_analytics is False
        assert result["a.py"].repo_analytics.churn == 0
        assert result["a.py"].has_static_metrics is True

    def test_no_artifacts_silently_discarded(self):
        """All paths from all sources must appear in the result."""
        file_paths = ["a.py"]
        static = {"b.py": _sm()}  # extra file only in static
        analytics = {"c.py": _ra()}  # extra file only in analytics

        result = integrate_features(file_paths, static, analytics)

        assert "a.py" in result
        assert "b.py" in result
        assert "c.py" in result
        assert len(result) == 3

    def test_analysis_error_preserved(self):
        static = {
            "bad.py": {
                "metrics": StaticMetrics(),
                "smells": [],
                "error": "Could not read file",
            }
        }
        result = integrate_features(["bad.py"], static, {})
        assert result["bad.py"].analysis_error == "Could not read file"

    def test_recent_commit_messages_from_analytics(self):
        msgs = ["fix: bug", "feat: new"]
        analytics = {"a.py": _ra(recent_commit_messages=msgs)}
        result = integrate_features(["a.py"], {}, analytics)
        assert result["a.py"].recent_commit_messages == msgs

    def test_source_code_loaded_when_repo_root_given(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "main.py"), "w") as f:
                f.write("print('hello')")

            result = integrate_features(["main.py"], {}, {}, repo_root=tmpdir)
            assert result["main.py"].source_code == "print('hello')"

    def test_empty_inputs(self):
        result = integrate_features([], {}, {})
        assert len(result) == 0

    def test_both_missing_uses_all_defaults(self):
        result = integrate_features(["orphan.py"], {}, {})
        f = result["orphan.py"]
        assert f.has_static_metrics is False
        assert f.has_repo_analytics is False
        assert f.static_metrics.complexity_avg == 0.0
        assert f.repo_analytics.churn == 0
