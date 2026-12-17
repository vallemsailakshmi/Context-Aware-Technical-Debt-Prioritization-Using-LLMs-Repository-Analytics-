"""Full Analysis Pipeline orchestrator."""

import logging
from datetime import datetime
from typing import Any

from app.models.pipeline import (
    ArtifactResult,
    PipelineConfig,
    PipelineResult,
    SemanticAnalysisSummary,
)
from app.services.git_ingestion import clone_repository, get_tracked_files, extract_file_history
from app.services.github_issues import fetch_linked_issues
from app.services.static_analysis import analyze_repository
from app.services.repo_analytics import compute_repo_analytics
from app.services.feature_integration import integrate_features
from app.services.llm_analysis import analyze_artifacts_batch
from app.services.normalization import normalize_features
from app.services.fusion_engine import rank_artifacts
from app.services.evaluation import evaluate_rankings, evaluate_risk_proxy
from app.services.explainability import generate_explanation

logger = logging.getLogger(__name__)


def run_full_analysis(config: PipelineConfig) -> PipelineResult:
    """Run the complete technical debt prioritization pipeline."""
    logger.info("Starting pipeline for %s...", config.repo_url)
    repo_root = clone_repository(
        repo_url=config.repo_url,
        full_history=not config.shallow_clone,
    )
    from git import Repo
    local_repo = Repo(repo_root)
    commit_sha = local_repo.head.commit.hexsha

    return analyze_repository_checkout(
        config=config,
        repo_root=repo_root,
        repo_url=config.repo_url,
        commit_sha=commit_sha,
    )


def analyze_repository_checkout(
    config: PipelineConfig,
    repo_root: str,
    repo_url: str,
    commit_sha: str,
    *,
    include_issue_context: bool = True,
    analysis_time: datetime | None = None,
) -> PipelineResult:
    """Analyze an existing checkout, optionally at a historical point in time."""
    errors: list[str] = []
    logger.info("Extracting tracked files...")
    file_paths = get_tracked_files(repo_root)
    if not file_paths:
        errors.append("No tracked Python files found in the repository.")
        return PipelineResult(
            repo_url=repo_url,
            commit_sha=commit_sha,
            total_files_analyzed=0,
            evaluation=evaluate_rankings({}),
            artifacts=[],
            errors=errors,
        )

    logger.info("Extracting git history...")
    raw_history = extract_file_history(
        repo_root=repo_root,
        file_paths=file_paths,
        max_commits=(
            None
            if not config.shallow_clone
            else config.history_commit_limit
        ),
        analysis_time=analysis_time,
    )
    linked_issues: dict[str, list[Any]] = {}
    if include_issue_context:
        linked_issues, issue_warnings = fetch_linked_issues(repo_url, raw_history)
        errors.extend(issue_warnings)

    # 2. Static Analysis
    logger.info("Running static analysis...")
    static_results = analyze_repository(repo_root, file_paths)

    # 3. Repository Analytics
    logger.info("Computing repository analytics...")
    analytics_results = compute_repo_analytics(
        raw_history,
        analysis_time=analysis_time,
        linked_issues=linked_issues,
    )

    # 4. Feature Integration
    logger.info("Integrating features...")
    integrated_artifacts = integrate_features(
        file_paths=file_paths,
        static_results=static_results,
        analytics_results=analytics_results,
        repo_root=repo_root,
    )

    # Convert to format expected by LLM batch analysis
    llm_input = {
        fp: {
            "source_code": af.source_code,
            "static_metrics": af.static_metrics,
            "repo_analytics": af.repo_analytics,
        }
        for fp, af in integrated_artifacts.items()
    }

    # 5. LLM Semantic Analysis
    logger.info("Running LLM semantic analysis...")
    llm_results = analyze_artifacts_batch(
        artifacts=llm_input,
        repo_commit=commit_sha,
        openai_api_key=config.openai_api_key,
        anthropic_api_key=config.anthropic_api_key,
        use_llm=config.use_llm,
    )

    # 6. Feature Normalization
    logger.info("Normalizing features...")
    normalized_results = normalize_features(
        artifacts=integrated_artifacts,
        llm_results=llm_results,
    )

    # 7. Fusion Engine (Scoring & Ranking)
    logger.info("Ranking artifacts...")
    ranked_results = rank_artifacts(normalized_results, config.weights)

    # 8. Evaluation
    logger.info("Evaluating rankings...")
    evaluation = evaluate_rankings(ranked_results)
    evaluation.risk_proxy = evaluate_risk_proxy(
        ranked_results,
        {
            file_path: int(history.get("bug_fix_count", 0))
            for file_path, history in raw_history.items()
        },
    )

    # 9. Explainability & Result Assembly
    logger.info("Generating explanations and assembling results...")
    final_artifacts: list[ArtifactResult] = []

    for fp, ranked_data in ranked_results.items():
        nf = normalized_results[fp]
        llm = llm_results.get(fp)
        analysis_method = getattr(llm, "source", "unknown")
        if not isinstance(analysis_method, str):
            analysis_method = "unknown"
        analysis_provider = getattr(llm, "provider", None)
        analysis_model = getattr(llm, "model", None)
        if not isinstance(analysis_provider, str):
            analysis_provider = None
        if not isinstance(analysis_model, str):
            analysis_model = None
        
        baseline_priority = ranked_data["baseline_priority"]
        proposed_priority = ranked_data["proposed_priority"]
        
        explanation = generate_explanation(
            file_path=fp,
            normalized_features=nf,
            llm_analysis=llm,
            proposed_priority=proposed_priority,
            weights=config.weights,
        )
        linked_file_issues = integrated_artifacts[fp].repo_analytics.linked_issues
        if linked_file_issues:
            issue_summaries = [
                f"#{issue.number} {issue.title} ({issue.state})"
                for issue in linked_file_issues[:3]
            ]
            explanation.rationale += (
                " Related GitHub issue/PR context: " + "; ".join(issue_summaries) + "."
            )

        final_artifacts.append(
            ArtifactResult(
                file_path=fp,
                analysis_method=analysis_method,
                analysis_provider=analysis_provider,
                analysis_model=analysis_model,
                baseline_priority=baseline_priority,
                proposed_priority=proposed_priority,
                rank_shift=ranked_data["rank_shift"],
                risk_level=ranked_data["risk_level"],
                explanation=explanation,
                normalized_features_raw=nf.raw,
                normalized_features_norm=nf.normalized,
                linked_issues=linked_file_issues,
            )
        )

    # Sort final presentation by proposed rank ascending (1 = top)
    final_artifacts.sort(key=lambda x: x.proposed_priority.rank)
    semantic_analysis = SemanticAnalysisSummary(
        llm_analyzed_files=sum(artifact.analysis_method == "llm_api" for artifact in final_artifacts),
        heuristic_fallback_files=sum(
            artifact.analysis_method == "heuristic_fallback" for artifact in final_artifacts
        ),
        provider_counts=_count_present_values(
            artifact.analysis_provider for artifact in final_artifacts
        ),
        model_counts=_count_present_values(
            artifact.analysis_model for artifact in final_artifacts
        ),
    )

    logger.info("Pipeline completed successfully for %s", repo_url)

    return PipelineResult(
        repo_url=repo_url,
        commit_sha=commit_sha,
        total_files_analyzed=len(final_artifacts),
        evaluation=evaluation,
        artifacts=final_artifacts,
        errors=errors,
        semantic_analysis=semantic_analysis,
    )


def _count_present_values(values: Any) -> dict[str, int]:
    """Count non-empty string values without exposing configuration secrets."""
    counts: dict[str, int] = {}
    for value in values:
        if isinstance(value, str) and value:
            counts[value] = counts.get(value, 0) + 1
    return counts
