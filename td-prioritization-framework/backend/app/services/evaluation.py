"""Evaluation service.

Computes statistical comparisons (Spearman Rank Correlation, Kendall's Tau)
between the baseline (static-only) and proposed (context-aware) rankings,
and identifies the top rank-shifted artifacts.
"""

from __future__ import annotations

import logging
import math
from datetime import timedelta
from typing import Any

from git import GitCommandError, Repo
from scipy.stats import spearmanr, kendalltau

from app.models.evaluation import EvaluationResult, RankShiftEntry
from app.models.evaluation import RankingMetrics, RiskProxyEvaluation
from app.services.git_ingestion import _is_bug_fix

logger = logging.getLogger(__name__)


def _ranking_metrics_at_k(
    ordered_files: list[str],
    relevance: dict[str, int],
    k: int,
) -> RankingMetrics:
    """Calculate precision, recall, and NDCG for a ranked file list."""
    cutoff = min(max(k, 1), len(ordered_files))
    top_files = ordered_files[:cutoff]
    positive_files = {path for path, count in relevance.items() if count > 0}
    hits = sum(path in positive_files for path in top_files)
    precision = hits / cutoff if cutoff else 0.0
    recall = hits / len(positive_files) if positive_files else 0.0

    def dcg(paths: list[str]) -> float:
        return sum(
            (2**min(relevance.get(path, 0), 10) - 1) / math.log2(index + 2)
            for index, path in enumerate(paths)
        )

    actual_dcg = dcg(top_files)
    ideal_relevance = sorted(relevance.values(), reverse=True)[:cutoff]
    ideal_dcg = sum(
        (2**min(score, 10) - 1) / math.log2(index + 2)
        for index, score in enumerate(ideal_relevance)
    )
    return RankingMetrics(
        precision_at_k=round(precision, 4),
        recall_at_k=round(recall, 4),
        ndcg_at_k=round(actual_dcg / ideal_dcg, 4) if ideal_dcg else 0.0,
    )


def evaluate_risk_proxy(
    ranked_artifacts: dict[str, dict[str, Any]],
    bug_fix_counts: dict[str, int],
    k: int = 10,
    *,
    label_source: str | None = None,
    evaluation_window: str | None = None,
    limitation: str | None = None,
) -> RiskProxyEvaluation:
    """Compare baseline and proposed rankings against retrospective bug-fix labels.

    This intentionally uses a transparent, imperfect proxy and records its
    same-window limitation in the serialized result.
    """
    if not ranked_artifacts:
        return RiskProxyEvaluation(k=k)

    relevance = {
        path: max(0, int(bug_fix_counts.get(path, 0)))
        for path in ranked_artifacts
    }
    baseline = sorted(
        ranked_artifacts,
        key=lambda path: ranked_artifacts[path].get("baseline_rank", float("inf")),
    )
    proposed = sorted(
        ranked_artifacts,
        key=lambda path: ranked_artifacts[path].get("proposed_rank", float("inf")),
    )
    return RiskProxyEvaluation(
        label_source=label_source
        or "Files changed by keyword-classified bug-fix commits",
        evaluation_window=evaluation_window
        or "Same repository history window used to compute ranking features",
        k=k,
        labeled_file_count=len(relevance),
        positive_file_count=sum(count > 0 for count in relevance.values()),
        static_baseline=_ranking_metrics_at_k(baseline, relevance, k),
        proposed=_ranking_metrics_at_k(proposed, relevance, k),
        limitation=limitation
        or RiskProxyEvaluation.model_fields["limitation"].default,
    )


def collect_future_bug_fix_counts(
    repo_root: str,
    cutoff_sha: str,
    analyzed_files: set[str],
    future_days: int = 365,
) -> dict[str, int]:
    """Count bug-fix commits affecting cutoff-snapshot files after the cutoff.

    Only commits reachable from HEAD and descended from the cutoff are included.
    The cutoff commit itself is excluded, and commits beyond the fixed follow-up
    window are ignored.
    """
    if future_days <= 0:
        raise ValueError("future_days must be a positive integer.")

    repo = Repo(repo_root)
    cutoff = repo.commit(cutoff_sha)
    try:
        repo.git.merge_base("--is-ancestor", cutoff.hexsha, "HEAD")
    except GitCommandError as exc:
        raise ValueError(
            f"Cutoff commit {cutoff_sha} is not an ancestor of repository HEAD."
        ) from exc

    cutoff_time = cutoff.committed_datetime
    follow_up_end = cutoff_time + timedelta(days=future_days)
    counts = {path: 0 for path in analyzed_files}
    reached_cutoff = False

    for commit in repo.iter_commits("HEAD"):
        if commit.hexsha == cutoff.hexsha:
            reached_cutoff = True
            break
        if not cutoff_time < commit.committed_datetime <= follow_up_end:
            continue
        if not _is_bug_fix(commit.message):
            continue

        try:
            diffs = (
                commit.parents[0].diff(commit, create_patch=False)
                if commit.parents
                else commit.diff(None, create_patch=False)
            )
        except GitCommandError as exc:
            raise RuntimeError(
                f"Unable to inspect future commit {commit.hexsha}."
            ) from exc

        changed_paths = {
            path
            for diff in diffs
            for path in (diff.a_path, diff.b_path)
            if path in counts
        }
        for path in changed_paths:
            counts[path] += 1

    if not reached_cutoff:
        raise ValueError(
            f"Cutoff commit {cutoff_sha} was not found while traversing repository history."
        )
    return counts


def evaluate_expert_labels(
    ranked_files: list[dict[str, Any]],
    risk_labels: dict[str, int],
    k: int = 10,
) -> RiskProxyEvaluation:
    """Compare both rankings against supplied expert-reviewed graded labels."""
    if not ranked_files:
        raise ValueError("No ranked files were provided for expert-label evaluation.")
    if not risk_labels:
        raise ValueError("At least one reviewed risk label is required.")
    if k <= 0:
        raise ValueError("k must be a positive integer.")

    ranked_by_path = {
        row["file_path"]: row
        for row in ranked_files
        if isinstance(row.get("file_path"), str)
    }
    unknown_paths = sorted(set(risk_labels) - set(ranked_by_path))
    if unknown_paths:
        raise ValueError(
            "Expert labels contain files absent from the ranking: "
            + ", ".join(unknown_paths[:10])
        )
    for path, label in risk_labels.items():
        if isinstance(label, bool) or not isinstance(label, int) or not 0 <= label <= 3:
            raise ValueError(
                f"Expert risk label for {path} must be an integer from 0 to 3."
            )

    evaluated = {
        path: ranked_by_path[path]
        for path in risk_labels
    }
    return evaluate_risk_proxy(
        evaluated,
        risk_labels,
        k=k,
        label_source="Human expert-reviewed technical-debt risk labels (0-3)",
        evaluation_window="Independent expert review of the historical cutoff snapshot",
        limitation=(
            "Evaluation uses only files with completed expert labels. The ranking "
            "is compared with human-reviewed labels; the quality and independence "
            "of those labels depend on reviewer expertise, blinding, and the supplied "
            "adjudication protocol."
        ),
    )


def evaluate_rankings(
    ranked_artifacts: dict[str, dict[str, Any]],
    top_k_shifts: int = 10,
) -> EvaluationResult:
    """Evaluate the shift between baseline and proposed rankings.

    Args:
        ranked_artifacts: Output of fusion_engine.rank_artifacts().
                          dict[str, dict[str, Any]] containing 'baseline_rank', 'proposed_rank', etc.
        top_k_shifts: Number of top shifted artifacts to return in most_reprioritized.

    Returns:
        EvaluationResult containing correlations and rank shifts.
    """
    if not ranked_artifacts:
        return EvaluationResult()

    baseline_ranks = []
    proposed_ranks = []
    rank_shifts = []

    for file_path, data in ranked_artifacts.items():
        br = data.get("baseline_rank", 0)
        pr = data.get("proposed_rank", 0)
        baseline_ranks.append(br)
        proposed_ranks.append(pr)

        shift = br - pr
        rank_shifts.append(
            RankShiftEntry(
                file_path=file_path,
                baseline_rank=br,
                proposed_rank=pr,
                rank_shift=shift,
                absolute_shift=abs(shift),
            )
        )

    # Scipy expects arrays/lists of length > 1 for reliable correlation
    if len(baseline_ranks) > 1:
        # We catch warnings in case all ranks are identical (e.g. ties) which might yield NaN
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            spearman_corr, _ = spearmanr(baseline_ranks, proposed_ranks)
            kendall_corr, _ = kendalltau(baseline_ranks, proposed_ranks)
    else:
        # Correlation is undefined for a single point, default to 1.0 (perfect correlation with itself)
        spearman_corr = 1.0
        kendall_corr = 1.0

    # Ensure correlations are numbers (NaN can happen if variance is 0)
    if spearman_corr is None or math.isnan(spearman_corr):
        spearman_corr = 0.0
    if kendall_corr is None or math.isnan(kendall_corr):
        kendall_corr = 0.0

    # Sort to find the most dynamically reprioritized artifacts
    # Sort primarily by absolute shift (descending), then by baseline rank (ascending) to break ties
    rank_shifts.sort(key=lambda x: (x.absolute_shift, -x.baseline_rank), reverse=True)

    most_reprioritized = rank_shifts[:top_k_shifts]

    return EvaluationResult(
        spearman_correlation=round(spearman_corr, 4),
        kendall_tau=round(kendall_corr, 4),
        rank_shifts=rank_shifts,
        most_reprioritized=most_reprioritized,
    )
