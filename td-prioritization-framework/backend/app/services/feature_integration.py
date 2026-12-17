"""Feature integration service.

Combines StaticMetrics and RepoAnalytics into a unified per-artifact
feature representation, keyed by file_path.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field

from app.models.static_metrics import StaticMetrics
from app.models.repo_analytics import RepoAnalytics

logger = logging.getLogger(__name__)


class ArtifactFeatures(BaseModel):
    """Integrated feature representation for a single artifact."""

    file_path: str
    source_code: str | None = None
    static_metrics: StaticMetrics = Field(default_factory=StaticMetrics)
    repo_analytics: RepoAnalytics = Field(default_factory=RepoAnalytics)
    recent_commit_messages: list[str] = Field(default_factory=list)
    has_static_metrics: bool = Field(False, description="True if real metrics were attached")
    has_repo_analytics: bool = Field(False, description="True if real analytics were attached")
    analysis_error: str | None = None


def integrate_features(
    file_paths: list[str],
    static_results: dict[str, dict[str, Any]],
    analytics_results: dict[str, RepoAnalytics],
    repo_root: str | None = None,
) -> dict[str, ArtifactFeatures]:
    """Combine static metrics and repo analytics for every tracked artifact.

    Args:
        file_paths: All tracked artifact file paths.
        static_results: Output of static_analysis.analyze_repository() —
                        maps file_path → {"metrics": StaticMetrics, "smells": [...], "error": ...}.
        analytics_results: Output of repo_analytics.compute_repo_analytics() —
                           maps file_path → RepoAnalytics.
        repo_root: Optional repo root for loading source code.

    Returns:
        Dict mapping file_path → ArtifactFeatures.
        No artifact is silently discarded.
    """
    integrated: dict[str, ArtifactFeatures] = {}

    # Build a set of all known file paths (union of all sources)
    all_paths = set(file_paths)
    all_paths.update(static_results.keys())
    all_paths.update(analytics_results.keys())

    for fp in sorted(all_paths):
        features = ArtifactFeatures(file_path=fp)

        # Attach static metrics
        if fp in static_results:
            entry = static_results[fp]
            features.static_metrics = entry.get("metrics", StaticMetrics())
            features.has_static_metrics = True
            error = entry.get("error")
            if error:
                features.analysis_error = error
        else:
            logger.debug("No static metrics for %s — using defaults", fp)

        # Attach repo analytics
        if fp in analytics_results:
            analytics = analytics_results[fp]
            features.repo_analytics = analytics
            features.recent_commit_messages = analytics.recent_commit_messages
            features.has_repo_analytics = True
        else:
            logger.debug("No repo analytics for %s — using defaults", fp)

        # Optionally load source code
        if repo_root:
            import os
            full_path = os.path.join(repo_root, fp)
            try:
                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    features.source_code = f.read()
            except (OSError, IOError):
                pass

        integrated[fp] = features

    logger.info(
        "Integrated %d artifacts (%d with static, %d with analytics)",
        len(integrated),
        sum(1 for f in integrated.values() if f.has_static_metrics),
        sum(1 for f in integrated.values() if f.has_repo_analytics),
    )

    return integrated
