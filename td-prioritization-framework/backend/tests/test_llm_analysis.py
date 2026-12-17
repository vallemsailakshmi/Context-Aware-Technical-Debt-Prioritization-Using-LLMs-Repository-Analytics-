"""Unit tests for LLM semantic analysis — Stage 6.

All tests use mocked LLM APIs — no real API keys required.
"""

import json
import os
import tempfile
from unittest.mock import patch, MagicMock

import pytest

from app.models.static_metrics import StaticMetrics
from app.models.repo_analytics import RepoAnalytics
from app.models.llm_analysis import LLMSemanticAnalysis
from app.services.llm_analysis import (
    _build_prompt,
    _llm_cache_key,
    _semantic_cache_config_hash,
    _load_llm_cache,
    _parse_llm_response,
    _save_llm_cache,
    analyze_artifact,
    heuristic_analysis,
)
from app.models.repo_analytics import GitHubIssueContext


# ── Fixtures ────────────────────────────────────────────────────────────────

SM = StaticMetrics(complexity_avg=8.0, complexity_max=15.0, maintainability_index=35.0,
                   duplication_proxy=0.2, code_smell_count=5)
RA = RepoAnalytics(churn=500, change_frequency=30, contributor_count=5,
                   bug_fix_ratio=0.3, days_since_last_change=10.0, file_age_days=300.0,
                   recent_commit_messages=["fix: crash", "feat: add cache"])

VALID_LLM_JSON = json.dumps({
    "debt_present": True,
    "debt_severity": 7.5,
    "urgency": 6.0,
    "maintainability_risk": 8.0,
    "debt_type": "Code Complexity",
    "intent_summary": "Complex implementation.",
    "rationale": "High complexity and frequent modifications.",
})


# ── JSON parsing ───────────────────────────────────────────────────────────

class TestParseLLMResponse:
    def test_valid_json(self):
        data = _parse_llm_response(VALID_LLM_JSON)
        assert data["debt_present"] is True
        assert data["debt_severity"] == 7.5
        assert data["debt_type"] == "Code Complexity"

    def test_json_with_code_fences(self):
        wrapped = f"```json\n{VALID_LLM_JSON}\n```"
        data = _parse_llm_response(wrapped)
        assert data["debt_present"] is True

    def test_invalid_json_raises(self):
        with pytest.raises(json.JSONDecodeError):
            _parse_llm_response("not json at all")

    def test_missing_fields_raises(self):
        incomplete = json.dumps({"debt_present": True})
        with pytest.raises(ValueError, match="Missing fields"):
            _parse_llm_response(incomplete)

    def test_values_clamped(self):
        data = json.dumps({
            "debt_present": True, "debt_severity": 15.0,
            "urgency": -3.0, "maintainability_risk": 10.0,
            "debt_type": "Other", "intent_summary": "x", "rationale": "y",
        })
        parsed = _parse_llm_response(data)
        assert parsed["debt_severity"] == 10.0
        assert parsed["urgency"] == 0.0

    def test_invalid_debt_type_defaults_to_other(self):
        data = json.dumps({
            "debt_present": True, "debt_severity": 5.0,
            "urgency": 5.0, "maintainability_risk": 5.0,
            "debt_type": "InvalidType", "intent_summary": "x", "rationale": "y",
        })
        parsed = _parse_llm_response(data)
        assert parsed["debt_type"] == "Other"


# ── Heuristic fallback ────────────────────────────────────────────────────

class TestHeuristicAnalysis:
    def test_returns_heuristic_source(self):
        result = heuristic_analysis("test.py", SM, RA)
        assert result.source == "heuristic_fallback"

    def test_severity_in_range(self):
        result = heuristic_analysis("test.py", SM, RA)
        assert 0.0 <= result.debt_severity <= 10.0

    def test_urgency_in_range(self):
        result = heuristic_analysis("test.py", SM, RA)
        assert 0.0 <= result.urgency <= 10.0

    def test_maintainability_risk_in_range(self):
        result = heuristic_analysis("test.py", SM, RA)
        assert 0.0 <= result.maintainability_risk <= 10.0

    def test_debt_type_is_valid(self):
        from app.services.llm_analysis import VALID_DEBT_TYPES
        result = heuristic_analysis("test.py", SM, RA)
        assert result.debt_type in VALID_DEBT_TYPES

    def test_high_metrics_produce_debt(self):
        high_sm = StaticMetrics(complexity_avg=20.0, complexity_max=40.0,
                                maintainability_index=10.0,
                                duplication_proxy=0.5, code_smell_count=15)
        high_ra = RepoAnalytics(churn=2000, change_frequency=80,
                                bug_fix_ratio=0.6, days_since_last_change=5.0)
        result = heuristic_analysis("risky.py", high_sm, high_ra)
        assert result.debt_present is True
        assert result.debt_severity >= 5.0

    def test_low_metrics_may_not_have_debt(self):
        low_sm = StaticMetrics(complexity_avg=1.0, maintainability_index=95.0,
                               duplication_proxy=0.0, code_smell_count=0)
        low_ra = RepoAnalytics(churn=10, change_frequency=2, bug_fix_ratio=0.0,
                               days_since_last_change=200.0)
        result = heuristic_analysis("clean.py", low_sm, low_ra)
        assert result.debt_severity < 5.0

    def test_deterministic(self):
        r1 = heuristic_analysis("a.py", SM, RA)
        r2 = heuristic_analysis("a.py", SM, RA)
        assert r1.debt_severity == r2.debt_severity
        assert r1.urgency == r2.urgency


# ── Cache ──────────────────────────────────────────────────────────────────

class TestLLMCache:
    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            analysis = LLMSemanticAnalysis(
                debt_present=True, debt_severity=5.0, urgency=4.0,
                maintainability_risk=6.0, debt_type="Other",
                intent_summary="test", rationale="test", source="llm_api",
            )
            key = _llm_cache_key("sha123", "main.py")
            _save_llm_cache(key, analysis, cache_dir=tmpdir)

            loaded = _load_llm_cache(key, cache_dir=tmpdir)
            assert loaded is not None
            assert loaded.debt_severity == 5.0
            assert loaded.source == "llm_api"

    def test_cache_miss(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            loaded = _load_llm_cache("nonexistent", cache_dir=tmpdir)
            assert loaded is None


# ── analyze_artifact (integration) ────────────────────────────────────────

class TestAnalyzeArtifact:
    def test_missing_api_key_uses_fallback(self, monkeypatch):
        """Without API keys, should use heuristic fallback."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        with tempfile.TemporaryDirectory() as tmpdir:
            result = analyze_artifact(
                file_path="test.py",
                source_code="def foo(): pass",
                static_metrics=SM,
                repo_analytics=RA,
                openai_api_key="",
                anthropic_api_key="",
                use_cache=False,
                cache_dir=tmpdir,
            )
            assert result.source == "heuristic_fallback"

    @patch("app.services.llm_analysis._call_anthropic")
    @patch("app.services.llm_analysis._call_openai")
    def test_disabled_llm_uses_fallback_even_with_environment_key(
        self, mock_openai, mock_anthropic, monkeypatch
    ):
        monkeypatch.setenv("OPENAI_API_KEY", "configured-key")
        with tempfile.TemporaryDirectory() as tmpdir:
            result = analyze_artifact(
                file_path="test.py",
                source_code="def foo(): pass",
                static_metrics=SM,
                repo_analytics=RA,
                use_llm=False,
                use_cache=False,
                cache_dir=tmpdir,
            )

        assert result.source == "heuristic_fallback"
        mock_openai.assert_not_called()
        mock_anthropic.assert_not_called()

    @patch("app.services.llm_analysis._call_openai")
    def test_openai_success(self, mock_openai):
        mock_openai.return_value = VALID_LLM_JSON
        with tempfile.TemporaryDirectory() as tmpdir:
            result = analyze_artifact(
                file_path="test.py",
                source_code="def foo(): pass",
                static_metrics=SM,
                repo_analytics=RA,
                openai_api_key="sk-test-key",
                use_cache=False,
                cache_dir=tmpdir,
            )
            assert result.source == "llm_api"
            assert result.provider == "openai"
            assert result.model == "gpt-4o-mini"
            assert result.debt_severity == 7.5
            mock_openai.assert_called_once()

    @patch("app.services.llm_analysis._call_openai")
    def test_openai_failure_falls_back(self, mock_openai):
        mock_openai.side_effect = RuntimeError("API error")
        with tempfile.TemporaryDirectory() as tmpdir:
            result = analyze_artifact(
                file_path="test.py",
                source_code="def foo(): pass",
                static_metrics=SM,
                repo_analytics=RA,
                openai_api_key="sk-test-key",
                anthropic_api_key="",
                use_cache=False,
                cache_dir=tmpdir,
            )
            assert result.source == "heuristic_fallback"

    @patch("app.services.llm_analysis._call_openai")
    def test_cache_hit_skips_api(self, mock_openai):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Pre-populate cache
            cached = LLMSemanticAnalysis(
                debt_present=True, debt_severity=9.0, urgency=8.0,
                maintainability_risk=7.0, debt_type="Security",
                intent_summary="cached", rationale="cached", source="llm_api",
            )
            from app.services.llm_analysis import _build_prompt

            prompt = _build_prompt("test.py", "def foo(): pass", SM, RA)
            key = _llm_cache_key(
                "unknown",
                "test.py",
                config_hash=_semantic_cache_config_hash(prompt, "openai"),
            )
            _save_llm_cache(key, cached, cache_dir=tmpdir)

            result = analyze_artifact(
                file_path="test.py",
                source_code="def foo(): pass",
                static_metrics=SM,
                repo_analytics=RA,
                openai_api_key="sk-test-key",
                use_cache=True,
                cache_dir=tmpdir,
            )
            assert result.debt_severity == 9.0
            mock_openai.assert_not_called()

    @patch("app.services.llm_analysis._call_openai")
    def test_cached_fallback_does_not_mask_configured_llm(self, mock_openai):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_openai.side_effect = RuntimeError("temporary provider error")
            first = analyze_artifact(
                file_path="test.py",
                source_code="def foo(): pass",
                static_metrics=SM,
                repo_analytics=RA,
                repo_commit="sha",
                openai_api_key="sk-test-key",
                use_cache=True,
                cache_dir=tmpdir,
            )
            assert first.source == "heuristic_fallback"

            mock_openai.side_effect = None
            mock_openai.return_value = VALID_LLM_JSON
            second = analyze_artifact(
                file_path="test.py",
                source_code="def foo(): pass",
                static_metrics=SM,
                repo_analytics=RA,
                repo_commit="sha",
                openai_api_key="sk-test-key",
                use_cache=True,
                cache_dir=tmpdir,
            )

        assert second.source == "llm_api"
        assert mock_openai.call_count == 2

    @patch("app.services.llm_analysis._call_openai")
    def test_invalid_json_from_llm_falls_back(self, mock_openai):
        mock_openai.return_value = "not valid json {{"
        with tempfile.TemporaryDirectory() as tmpdir:
            result = analyze_artifact(
                file_path="test.py",
                source_code="x=1",
                static_metrics=SM,
                repo_analytics=RA,
                openai_api_key="sk-test-key",
                anthropic_api_key="",
                use_cache=False,
                cache_dir=tmpdir,
            )
            assert result.source == "heuristic_fallback"


# ── Prompt building ───────────────────────────────────────────────────────

class TestBuildPrompt:
    def test_contains_file_path(self):
        prompt = _build_prompt("src/main.py", "x = 1", SM, RA)
        assert "src/main.py" in prompt

    def test_contains_metrics(self):
        prompt = _build_prompt("x.py", "pass", SM, RA)
        assert "8.0" in prompt  # complexity_avg
        assert "35.0" in prompt  # maintainability_index

    def test_truncates_source(self):
        long_src = "\n".join([f"line_{i} = {i}" for i in range(500)])
        prompt = _build_prompt("x.py", long_src, SM, RA)
        # Should only include first 200 lines
        assert "line_199" in prompt
        assert "line_200" not in prompt

    def test_includes_linked_issue_and_discussion_context(self):
        analytics = RA.model_copy(deep=True)
        analytics.linked_issues = [
            GitHubIssueContext(
                number=42,
                title="Parser regression",
                url="https://github.com/example/project/issues/42",
                state="open",
                labels=["bug"],
                discussion_excerpt="Fails when the input is empty.",
            )
        ]

        prompt = _build_prompt("src/parser.py", "pass", SM, analytics)

        assert "#42 Parser regression" in prompt
        assert "Fails when the input is empty." in prompt
