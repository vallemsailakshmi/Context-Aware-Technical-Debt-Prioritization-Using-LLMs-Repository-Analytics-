"""Run a chronological future-bug-fix evaluation across Git repositories."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import inspect
import json
import os
import shutil
import stat
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from statistics import mean
from typing import Any

from git import Repo
from git.objects.commit import Commit

from app.models.pipeline import PipelineConfig
from app.services.evaluation import collect_future_bug_fix_counts, evaluate_risk_proxy
from app.services.pipeline import analyze_repository_checkout


def _remove_readonly(function: Any, path: str, error: BaseException) -> None:
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    function(path)


def _remove_readonly_legacy(
    function: Any, path: str, exc_info: tuple[Any, Any, Any]
) -> None:
    _remove_readonly(function, path, exc_info[1])


@contextmanager
def _temporary_repository_dir():
    root = tempfile.mkdtemp(prefix="td-temporal-eval-")
    try:
        yield root
    finally:
        if "onexc" in inspect.signature(shutil.rmtree).parameters:
            cleanup_options = {"onexc": _remove_readonly}
        else:
            cleanup_options = {"onerror": _remove_readonly_legacy}
        shutil.rmtree(root, **cleanup_options)


def _select_cutoff(repo: Repo, cutoff_date: date) -> Commit:
    target = datetime.combine(cutoff_date, time.max, tzinfo=timezone.utc)
    before = target.strftime("%Y-%m-%d %H:%M:%S %z")
    cutoff_sha = repo.git.rev_list(
        "--first-parent",
        f"--before={before}",
        "--max-count=1",
        "HEAD",
    ).strip()
    if not cutoff_sha:
        raise ValueError(f"No first-parent commit exists on or before {cutoff_date}.")
    return repo.commit(cutoff_sha)


def _run_repository(
    repo_url: str,
    cutoff_date: date,
    future_days: int,
    history_commits: int,
    k: int,
    openai_api_key: str | None,
    anthropic_api_key: str | None,
    use_llm: bool = True,
) -> dict[str, Any]:
    with _temporary_repository_dir() as temporary_root:
        source_root = Path(temporary_root) / "source"
        snapshot_root = Path(temporary_root) / "snapshot"
        report_repo_url = repo_url
        if Path(repo_url).is_dir():
            original_repo = Repo(repo_url)
            try:
                if original_repo.remotes:
                    origin_url = original_repo.remotes.origin.url
                    if origin_url.startswith(("http://", "https://", "git@", "ssh://")):
                        report_repo_url = origin_url
            finally:
                original_repo.close()
        source_repo = Repo.clone_from(repo_url, str(source_root))
        try:
            cutoff = _select_cutoff(source_repo, cutoff_date)
            follow_up_end = cutoff.committed_datetime + timedelta(days=future_days)
            head_date = source_repo.head.commit.committed_datetime
            if head_date < follow_up_end:
                raise ValueError(
                    f"{repo_url} has no complete {future_days}-day follow-up after "
                    f"cutoff {cutoff.committed_datetime.date()}."
                )

            source_repo.git.worktree(
                "add", "--detach", str(snapshot_root), cutoff.hexsha
            )
            try:
                config = PipelineConfig(
                    repo_url=repo_url,
                    shallow_clone=True,
                    history_commit_limit=history_commits,
                    use_llm=use_llm,
                    openai_api_key=openai_api_key if use_llm else None,
                    anthropic_api_key=anthropic_api_key if use_llm else None,
                )
                result = analyze_repository_checkout(
                    config=config,
                    repo_root=str(snapshot_root),
                    repo_url=report_repo_url,
                    commit_sha=cutoff.hexsha,
                    include_issue_context=False,
                    analysis_time=cutoff.committed_datetime,
                )
                if result.errors:
                    raise RuntimeError(
                        f"Analysis of {repo_url} at {cutoff.hexsha} reported: "
                        + "; ".join(result.errors)
                    )

                file_paths = {artifact.file_path for artifact in result.artifacts}
                future_fixes = collect_future_bug_fix_counts(
                    str(source_root),
                    cutoff.hexsha,
                    file_paths,
                    future_days=future_days,
                )
                ranked_artifacts = {
                    artifact.file_path: {
                        "baseline_rank": artifact.baseline_priority.rank,
                        "proposed_rank": artifact.proposed_priority.rank,
                    }
                    for artifact in result.artifacts
                }
                window = (
                    f"Features at {cutoff.committed_datetime.isoformat()}; outcomes in the "
                    f"following {future_days} days"
                )
                metrics = evaluate_risk_proxy(
                    ranked_artifacts,
                    future_fixes,
                    k=k,
                    label_source=(
                        "Files modified by keyword-classified bug-fix commits after "
                        "the cutoff"
                    ),
                    evaluation_window=window,
                    limitation=(
                        "Prospective chronological proxy, not expert-verified defect "
                        "ground truth. Bug-fix labels use commit-message keywords. "
                        "GitHub issue context is disabled to avoid using present-day "
                        "issue data at a historical cutoff."
                    ),
                )
                return {
                    "repo_url": report_repo_url,
                    "cutoff_commit": cutoff.hexsha,
                    "cutoff_date": cutoff.committed_datetime.isoformat(),
                    "follow_up_days": future_days,
                    "follow_up_end": follow_up_end.isoformat(),
                    "history_commit_limit": history_commits,
                    "files_analyzed": result.total_files_analyzed,
                    "files_with_future_bug_fixes": metrics.positive_file_count,
                    "ranked_files": [
                        {
                            "file_path": artifact.file_path,
                            "baseline_rank": artifact.baseline_priority.rank,
                            "proposed_rank": artifact.proposed_priority.rank,
                            "future_bug_fix_count": future_fixes.get(
                                artifact.file_path, 0
                            ),
                        }
                        for artifact in result.artifacts
                    ],
                    "metrics": metrics.model_dump(mode="json"),
                    "semantic_analysis": result.semantic_analysis.model_dump(mode="json"),
                }
            finally:
                source_repo.git.worktree(
                    "remove", "--force", str(snapshot_root)
                )
        finally:
            source_repo.close()


def _macro_average(rows: list[dict[str, Any]], method: str) -> dict[str, float]:
    measures = ("precision_at_k", "recall_at_k", "ndcg_at_k")
    return {
        measure: round(
            mean(row["metrics"][method][measure] for row in rows),
            4,
        )
        for measure in measures
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Rank each repository at a historical cutoff and evaluate against "
            "bug-fix commits in a later, fixed follow-up window."
        )
    )
    parser.add_argument(
        "--repo",
        action="append",
        required=True,
        help="Repository URL; repeat this option for each repository.",
    )
    parser.add_argument(
        "--cutoff-date",
        required=True,
        type=date.fromisoformat,
        help="Use the latest first-parent commit on or before YYYY-MM-DD.",
    )
    parser.add_argument("--future-days", type=int, default=365)
    parser.add_argument("--history-commits", type=int, default=500)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Use the built-in heuristic analyzer; do not call paid LLM APIs.",
    )
    parser.add_argument("--output", type=Path, default=Path("temporal-evaluation.json"))
    args = parser.parse_args()
    if args.future_days <= 0 or args.history_commits <= 0 or args.k <= 0:
        parser.error("--future-days, --history-commits, and --k must be positive integers.")

    results = [
        _run_repository(
            repo_url=repo_url,
            cutoff_date=args.cutoff_date,
            future_days=args.future_days,
            history_commits=args.history_commits,
            k=args.k,
            openai_api_key=os.environ.get("OPENAI_API_KEY"),
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY"),
            use_llm=not args.no_llm,
        )
        for repo_url in args.repo
    ]
    report = {
        "evaluation": "chronological future-bug-fix holdout",
        "cutoff_date_requested": args.cutoff_date.isoformat(),
        "follow_up_days": args.future_days,
        "history_commit_limit": args.history_commits,
        "llm_enabled": not args.no_llm,
        "k": args.k,
        "repositories": results,
        "macro_average": {
            "static_baseline": _macro_average(results, "static_baseline"),
            "proposed": _macro_average(results, "proposed"),
        },
        "interpretation": (
            "Exploratory prospective proxy only; bug-fix commits are classified by "
            "message keywords, not expert-verified defects. Historical GitHub issue "
            "context is excluded to prevent temporal leakage. Provider/model counts "
            "show whether configured LLM calls or heuristic fallbacks were used. "
            "When llm_enabled is false, all semantic assessments use the built-in "
            "heuristic analyzer and no LLM API is called."
        ),
    }
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved evaluation for {len(results)} repositories to {args.output}")
    print(json.dumps(report["macro_average"], indent=2))


if __name__ == "__main__":
    main()
