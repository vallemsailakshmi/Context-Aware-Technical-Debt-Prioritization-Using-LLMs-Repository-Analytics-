"""LLM semantic technical-debt analysis service.

Supports real LLM API calls (OpenAI / Anthropic) with fallback to a
deterministic heuristic when no API key is available.

Implements retries, exponential backoff, timeout, JSON validation,
and response caching.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from typing import Any

from pydantic import ValidationError

from app.models.llm_analysis import LLMSemanticAnalysis
from app.models.static_metrics import StaticMetrics
from app.models.repo_analytics import RepoAnalytics

logger = logging.getLogger(__name__)

# ── Cache directory ─────────────────────────────────────────────────────────

_DEFAULT_CACHE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "cache",
    "llm",
)

# ── Valid debt types ────────────────────────────────────────────────────────

VALID_DEBT_TYPES = {
    "Code Complexity",
    "Duplication",
    "Poor Maintainability",
    "Architecture",
    "Documentation",
    "Testing",
    "Performance",
    "Security",
    "Other",
}

# ── LLM prompt template ────────────────────────────────────────────────────

ANALYSIS_PROMPT = """You are a technical debt analysis expert. Analyze the following code artifact for technical debt.

File: {file_path}

Static Metrics:
- Average complexity: {complexity_avg}
- Max complexity: {complexity_max}
- Maintainability index: {maintainability_index}
- Duplication proxy: {duplication_proxy}
- Code smell count: {code_smell_count}

Repository Analytics:
- Churn (additions+deletions): {churn}
- Change frequency: {change_frequency}
- Contributors: {contributor_count}
- Bug-fix ratio: {bug_fix_ratio}
- Days since last change: {days_since_last_change}
- File age (days): {file_age_days}

Recent commit messages:
{recent_commit_messages}

Linked GitHub issue and pull-request context:
{issue_context}

Source code (first 200 lines):
```python
{source_code_snippet}
```

Respond with ONLY a JSON object (no markdown, no explanation) with these exact fields:
{{
  "debt_present": <true/false>,
  "debt_severity": <0.0-10.0>,
  "urgency": <0.0-10.0>,
  "maintainability_risk": <0.0-10.0>,
  "debt_type": "<one of: Code Complexity, Duplication, Poor Maintainability, Architecture, Documentation, Testing, Performance, Security, Other>",
  "intent_summary": "<brief summary>",
  "rationale": "<explanation>"
}}"""


def _build_prompt(
    file_path: str,
    source_code: str | None,
    static_metrics: StaticMetrics,
    repo_analytics: RepoAnalytics,
) -> str:
    """Build the LLM analysis prompt from artifact data."""
    snippet = ""
    if source_code:
        lines = source_code.splitlines()[:200]
        snippet = "\n".join(lines)

    msgs = "\n".join(repo_analytics.recent_commit_messages[:10]) or "(none)"

    return ANALYSIS_PROMPT.format(
        file_path=file_path,
        complexity_avg=static_metrics.complexity_avg,
        complexity_max=static_metrics.complexity_max,
        maintainability_index=static_metrics.maintainability_index,
        duplication_proxy=static_metrics.duplication_proxy,
        code_smell_count=static_metrics.code_smell_count,
        churn=repo_analytics.churn,
        change_frequency=repo_analytics.change_frequency,
        contributor_count=repo_analytics.contributor_count,
        bug_fix_ratio=repo_analytics.bug_fix_ratio,
        days_since_last_change=repo_analytics.days_since_last_change,
        file_age_days=repo_analytics.file_age_days,
        recent_commit_messages=msgs,
        issue_context="\n".join(
            f"#{issue.number} {issue.title} [{issue.state}; labels: "
            f"{', '.join(issue.labels) or 'none'}]\n"
            f"{issue.body_excerpt}\n{issue.discussion_excerpt}"
            for issue in repo_analytics.linked_issues[:5]
        ) or "(none linked)",
        source_code_snippet=snippet,
    )


# ── Cache helpers ───────────────────────────────────────────────────────────

def _llm_cache_key(repo_commit: str, file_path: str, config_hash: str = "default") -> str:
    raw = f"{repo_commit}|{file_path}|{config_hash}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _semantic_cache_config_hash(prompt: str, provider: str) -> str:
    """Keep cached semantic outputs separate across provider and context changes."""
    return hashlib.sha256(f"{provider}\0{prompt}".encode("utf-8")).hexdigest()


def _save_llm_cache(
    key: str,
    analysis: LLMSemanticAnalysis,
    cache_dir: str | None = None,
) -> None:
    cache_dir = cache_dir or _DEFAULT_CACHE_DIR
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{key}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(analysis.model_dump(), f, indent=2)


def _load_llm_cache(
    key: str,
    cache_dir: str | None = None,
) -> LLMSemanticAnalysis | None:
    cache_dir = cache_dir or _DEFAULT_CACHE_DIR
    path = os.path.join(cache_dir, f"{key}.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return LLMSemanticAnalysis(**data)
    except (json.JSONDecodeError, ValidationError, OSError):
        return None


# ── JSON parsing / validation ──────────────────────────────────────────────

def _parse_llm_response(raw: str) -> dict[str, Any]:
    """Parse and validate a raw LLM JSON response.

    Raises ValueError on invalid JSON or missing fields.
    """
    # Strip markdown code fences if present
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        # Remove first and last lines (```json and ```)
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines)

    data = json.loads(text)

    # Validate required fields
    required = {
        "debt_present", "debt_severity", "urgency",
        "maintainability_risk", "debt_type", "intent_summary", "rationale",
    }
    missing = required - set(data.keys())
    if missing:
        raise ValueError(f"Missing fields: {missing}")

    # Clamp numeric values
    for field in ("debt_severity", "urgency", "maintainability_risk"):
        data[field] = max(0.0, min(10.0, float(data[field])))

    # Validate debt_type
    if data["debt_type"] not in VALID_DEBT_TYPES:
        data["debt_type"] = "Other"

    return data


# ── Real LLM API call ─────────────────────────────────────────────────────

def _call_openai(prompt: str, api_key: str, max_retries: int = 3, timeout: int = 60) -> str:
    """Call OpenAI API with retries and exponential backoff."""
    import httpx

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 1000,
    }

    for attempt in range(max_retries):
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers=headers,
                    json=payload,
                )
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]["content"]
        except Exception as exc:
            if attempt < max_retries - 1:
                wait = 2 ** attempt
                logger.warning("OpenAI attempt %d failed: %s. Retrying in %ds...", attempt + 1, exc, wait)
                time.sleep(wait)
            else:
                raise RuntimeError(f"OpenAI API failed after {max_retries} attempts: {exc}") from exc
    return ""  # unreachable


def _call_anthropic(prompt: str, api_key: str, max_retries: int = 3, timeout: int = 60) -> str:
    """Call Anthropic API with retries and exponential backoff."""
    import httpx

    headers = {
        "x-api-key": api_key,
        "Content-Type": "application/json",
        "anthropic-version": "2023-06-01",
    }
    payload = {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1000,
        "messages": [{"role": "user", "content": prompt}],
    }

    for attempt in range(max_retries):
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers=headers,
                    json=payload,
                )
                resp.raise_for_status()
                return resp.json()["content"][0]["text"]
        except Exception as exc:
            if attempt < max_retries - 1:
                wait = 2 ** attempt
                logger.warning("Anthropic attempt %d failed: %s. Retrying in %ds...", attempt + 1, exc, wait)
                time.sleep(wait)
            else:
                raise RuntimeError(f"Anthropic API failed after {max_retries} attempts: {exc}") from exc
    return ""  # unreachable


# ── Heuristic fallback ────────────────────────────────────────────────────

def heuristic_analysis(
    file_path: str,
    static_metrics: StaticMetrics,
    repo_analytics: RepoAnalytics,
) -> LLMSemanticAnalysis:
    """Deterministic heuristic fallback when no LLM API is available.

    Uses available static/repository signals to generate reasonable
    technical-debt fields. This is NOT equivalent to an LLM analysis.
    """
    # Derive severity from static metrics
    complexity_signal = min(static_metrics.complexity_avg / 10.0, 1.0)
    mi_signal = 1.0 - (static_metrics.maintainability_index / 100.0)
    dup_signal = min(static_metrics.duplication_proxy * 5.0, 1.0)
    smell_signal = min(static_metrics.code_smell_count / 10.0, 1.0)

    # Derive urgency from repo analytics
    churn_signal = min(repo_analytics.churn / 1000.0, 1.0)
    freq_signal = min(repo_analytics.change_frequency / 50.0, 1.0)
    bugfix_signal = repo_analytics.bug_fix_ratio
    recency_signal = max(0.0, 1.0 - (repo_analytics.days_since_last_change / 365.0))

    # Combine signals
    severity = (complexity_signal * 0.3 + mi_signal * 0.3 + dup_signal * 0.2 + smell_signal * 0.2) * 10.0
    urgency = (churn_signal * 0.25 + freq_signal * 0.25 + bugfix_signal * 0.25 + recency_signal * 0.25) * 10.0
    maintainability_risk = (mi_signal * 0.4 + complexity_signal * 0.3 + smell_signal * 0.3) * 10.0

    severity = round(min(10.0, max(0.0, severity)), 1)
    urgency = round(min(10.0, max(0.0, urgency)), 1)
    maintainability_risk = round(min(10.0, max(0.0, maintainability_risk)), 1)

    debt_present = severity >= 3.0 or urgency >= 3.0

    # Determine debt type from dominant signal
    signals = {
        "Code Complexity": complexity_signal,
        "Poor Maintainability": mi_signal,
        "Duplication": dup_signal,
    }
    debt_type = max(signals, key=signals.get) if debt_present else "Other"

    # Build rationale
    parts = []
    if complexity_signal > 0.3:
        parts.append(f"cyclomatic complexity avg={static_metrics.complexity_avg}")
    if mi_signal > 0.3:
        parts.append(f"maintainability index={static_metrics.maintainability_index}")
    if dup_signal > 0.1:
        parts.append(f"duplication proxy={static_metrics.duplication_proxy}")
    if churn_signal > 0.1:
        parts.append(f"churn={repo_analytics.churn}")
    if bugfix_signal > 0.1:
        parts.append(f"bug-fix ratio={repo_analytics.bug_fix_ratio}")

    rationale = (
        f"Heuristic analysis based on: {', '.join(parts)}."
        if parts else "No significant signals detected."
    )

    return LLMSemanticAnalysis(
        debt_present=debt_present,
        debt_severity=severity,
        urgency=urgency,
        maintainability_risk=maintainability_risk,
        debt_type=debt_type,
        intent_summary=f"Heuristic assessment of {file_path}",
        rationale=rationale,
        source="heuristic_fallback",
    )


# ── Main analysis function ─────────────────────────────────────────────────

def analyze_artifact(
    file_path: str,
    source_code: str | None,
    static_metrics: StaticMetrics,
    repo_analytics: RepoAnalytics,
    repo_commit: str = "unknown",
    openai_api_key: str | None = None,
    anthropic_api_key: str | None = None,
    use_cache: bool = True,
    cache_dir: str | None = None,
    max_retries: int = 3,
    timeout: int = 60,
    use_llm: bool = True,
) -> LLMSemanticAnalysis:
    """Analyze a single artifact for technical debt using LLM or heuristic fallback.

    Priority: cache → OpenAI → Anthropic → heuristic fallback.
    Never exposes API keys in logs.
    """
    if not use_llm:
        return heuristic_analysis(file_path, static_metrics, repo_analytics)

    prompt = _build_prompt(file_path, source_code, static_metrics, repo_analytics)
    api_key = openai_api_key or os.environ.get("OPENAI_API_KEY", "")
    anthropic_key = anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")
    provider_hint = (
        "openai" if api_key.strip()
        else "anthropic" if anthropic_key.strip()
        else "heuristic"
    )
    cache_hash = _semantic_cache_config_hash(prompt, provider_hint)
    cache_key = _llm_cache_key(repo_commit, file_path, config_hash=cache_hash)

    # Check cache
    if use_cache:
        cached = _load_llm_cache(cache_key, cache_dir)
        if cached is not None and (
            cached.source == "llm_api" or provider_hint == "heuristic"
        ):
            logger.debug("LLM cache hit for %s", file_path)
            return cached

    # Try LLM APIs
    if api_key and api_key.strip():
        try:
            raw_response = _call_openai(prompt, api_key, max_retries, timeout)
            parsed = _parse_llm_response(raw_response)
            analysis = LLMSemanticAnalysis(
                **parsed, source="llm_api", provider="openai", model="gpt-4o-mini"
            )
            if use_cache:
                _save_llm_cache(cache_key, analysis, cache_dir)
            return analysis
        except Exception as exc:
            logger.warning("OpenAI failed for %s: %s — trying Anthropic", file_path, exc)

    if anthropic_key and anthropic_key.strip():
        try:
            raw_response = _call_anthropic(prompt, anthropic_key, max_retries, timeout)
            parsed = _parse_llm_response(raw_response)
            analysis = LLMSemanticAnalysis(
                **parsed,
                source="llm_api",
                provider="anthropic",
                model="claude-sonnet-4-20250514",
            )
            if use_cache:
                _save_llm_cache(cache_key, analysis, cache_dir)
            return analysis
        except Exception as exc:
            logger.warning("Anthropic failed for %s: %s — using heuristic fallback", file_path, exc)

    # Heuristic fallback
    logger.info("Using heuristic fallback for %s", file_path)
    analysis = heuristic_analysis(file_path, static_metrics, repo_analytics)
    if use_cache:
        _save_llm_cache(cache_key, analysis, cache_dir)
    return analysis


def analyze_artifacts_batch(
    artifacts: dict[str, dict[str, Any]],
    repo_commit: str = "unknown",
    openai_api_key: str | None = None,
    anthropic_api_key: str | None = None,
    use_cache: bool = True,
    cache_dir: str | None = None,
    use_llm: bool = True,
) -> dict[str, LLMSemanticAnalysis]:
    """Analyze multiple artifacts. Each maps file_path → {source_code, static_metrics, repo_analytics}.

    Returns dict mapping file_path → LLMSemanticAnalysis.
    """
    results: dict[str, LLMSemanticAnalysis] = {}

    for file_path, data in artifacts.items():
        results[file_path] = analyze_artifact(
            file_path=file_path,
            source_code=data.get("source_code"),
            static_metrics=data.get("static_metrics", StaticMetrics()),
            repo_analytics=data.get("repo_analytics", RepoAnalytics()),
            repo_commit=repo_commit,
            openai_api_key=openai_api_key,
            anthropic_api_key=anthropic_api_key,
            use_cache=use_cache,
            cache_dir=cache_dir,
            use_llm=use_llm,
        )

    return results
