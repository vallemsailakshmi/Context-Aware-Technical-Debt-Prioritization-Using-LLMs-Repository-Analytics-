"""Unit tests for the evaluation service — Stage 10."""

import pytest

from app.models.evaluation import EvaluationResult, RankShiftEntry
from app.services.evaluation import (
    collect_future_bug_fix_counts,
    evaluate_expert_labels,
    evaluate_rankings,
    evaluate_risk_proxy,
)


def test_evaluate_rankings_perfect_correlation():
    """When proposed ranks equal baseline ranks, correlations should be 1.0."""
    ranked = {
        "a.py": {"baseline_rank": 1, "proposed_rank": 1},
        "b.py": {"baseline_rank": 2, "proposed_rank": 2},
        "c.py": {"baseline_rank": 3, "proposed_rank": 3},
    }
    result = evaluate_rankings(ranked)
    
    assert result.spearman_correlation == 1.0
    assert result.kendall_tau == 1.0
    
    for shift in result.rank_shifts:
        assert shift.rank_shift == 0
        assert shift.absolute_shift == 0


def test_evaluate_rankings_inverse_correlation():
    """When ranks are exactly reversed, correlations should be -1.0."""
    ranked = {
        "a.py": {"baseline_rank": 1, "proposed_rank": 3},
        "b.py": {"baseline_rank": 2, "proposed_rank": 2},
        "c.py": {"baseline_rank": 3, "proposed_rank": 1},
    }
    result = evaluate_rankings(ranked)
    
    assert result.spearman_correlation == -1.0
    assert result.kendall_tau == -1.0
    assert len(result.rank_shifts) == 3


def test_evaluate_rankings_top_k_shifts():
    """It should correctly identify the most reprioritized artifacts."""
    ranked = {
        "a.py": {"baseline_rank": 1, "proposed_rank": 10}, # Shift: -9
        "b.py": {"baseline_rank": 2, "proposed_rank": 2},  # Shift: 0
        "c.py": {"baseline_rank": 10, "proposed_rank": 1}, # Shift: 9
        "d.py": {"baseline_rank": 5, "proposed_rank": 3},  # Shift: 2
    }
    
    result = evaluate_rankings(ranked, top_k_shifts=2)
    
    top = result.most_reprioritized
    assert len(top) == 2
    
    # Both a.py and c.py have absolute shift of 9
    shifted_files = {entry.file_path for entry in top}
    assert shifted_files == {"a.py", "c.py"}
    
    # Check the explicit shift values
    shifts = {entry.file_path: entry.rank_shift for entry in top}
    assert shifts["a.py"] == -9
    assert shifts["c.py"] == 9


def test_evaluate_rankings_single_artifact():
    """A single artifact should not blow up correlation calculations."""
    ranked = {
        "a.py": {"baseline_rank": 1, "proposed_rank": 1},
    }
    result = evaluate_rankings(ranked)
    assert result.spearman_correlation == 1.0
    assert result.kendall_tau == 1.0
    assert len(result.rank_shifts) == 1


def test_evaluate_rankings_empty():
    """Empty dict should return default EvaluationResult."""
    result = evaluate_rankings({})
    assert len(result.rank_shifts) == 0
    assert result.spearman_correlation == 0.0


def test_evaluate_rankings_identical_ranks():
    """If all ranks are identical (e.g. everything tied at 1), math.isnan should be caught."""
    ranked = {
        "a.py": {"baseline_rank": 1, "proposed_rank": 1},
        "b.py": {"baseline_rank": 1, "proposed_rank": 1},
    }
    result = evaluate_rankings(ranked)
    
    # In scipy, spearman correlation of constant array gives NaN.
    # Our function catches NaN and converts to 0.0.
    assert result.spearman_correlation == 0.0
    assert result.kendall_tau == 0.0


def test_risk_proxy_metrics_compare_both_rankings_to_bug_fix_files():
    ranked = {
        "unfixed.py": {"baseline_rank": 1, "proposed_rank": 3},
        "fixed_often.py": {"baseline_rank": 2, "proposed_rank": 1},
        "fixed_once.py": {"baseline_rank": 3, "proposed_rank": 2},
    }

    result = evaluate_risk_proxy(
        ranked,
        {"unfixed.py": 0, "fixed_often.py": 4, "fixed_once.py": 1},
        k=1,
    )

    assert result.positive_file_count == 2
    assert result.labeled_file_count == 3
    assert result.static_baseline.precision_at_k == 0
    assert result.proposed.precision_at_k == 1
    assert result.proposed.recall_at_k == 0.5
    assert result.proposed.ndcg_at_k > result.static_baseline.ndcg_at_k
    assert "same history window" in result.limitation


def test_collect_future_bug_fixes_only_counts_within_fixed_horizon(tmp_path):
    from datetime import datetime, timedelta, timezone

    from git import Actor, Repo

    repo = Repo.init(tmp_path)
    actor = Actor("Test", "test@example.com")
    cutoff_time = datetime(2020, 1, 1, tzinfo=timezone.utc)

    def commit(path, content, message, days_after_cutoff):
        (tmp_path / path).write_text(content, encoding="utf-8")
        repo.index.add([path])
        commit_time = cutoff_time + timedelta(days=days_after_cutoff)
        timestamp = commit_time.strftime("%Y-%m-%dT%H:%M:%S+0000")
        return repo.index.commit(
            message,
            author=actor,
            committer=actor,
            author_date=timestamp,
            commit_date=timestamp,
        )

    (tmp_path / "a.py").write_text("initial\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("initial\n", encoding="utf-8")
    repo.index.add(["a.py", "b.py"])
    timestamp = cutoff_time.strftime("%Y-%m-%dT%H:%M:%S+0000")
    cutoff = repo.index.commit(
        "initial version",
        author=actor,
        committer=actor,
        author_date=timestamp,
        commit_date=timestamp,
    )
    commit("a.py", "fixed\n", "fix: resolve regression", 30)
    commit("a.py", "later\n", "fix: outside validation window", 400)

    counts = collect_future_bug_fix_counts(
        str(tmp_path),
        cutoff.hexsha,
        {"a.py", "b.py"},
        future_days=365,
    )

    assert counts == {"a.py": 1, "b.py": 0}


def test_collect_future_bug_fixes_rejects_non_ancestor_cutoff(tmp_path):
    from git import Actor, Repo

    repo = Repo.init(tmp_path)
    actor = Actor("Test", "test@example.com")
    (tmp_path / "a.py").write_text("one\n", encoding="utf-8")
    repo.index.add(["a.py"])
    first = repo.index.commit("initial", author=actor, committer=actor)
    repo.git.checkout("--orphan", "other")
    repo.git.rm("-rf", "--cached", ".")
    (tmp_path / "a.py").write_text("other\n", encoding="utf-8")
    repo.index.add(["a.py"])
    repo.index.commit("unrelated history", author=actor, committer=actor)

    with pytest.raises(ValueError, match="not an ancestor"):
        collect_future_bug_fix_counts(str(tmp_path), first.hexsha, {"a.py"})


def test_expert_labels_measure_only_reviewed_files():
    ranked_files = [
        {"file_path": "high.py", "baseline_rank": 2, "proposed_rank": 1},
        {"file_path": "low.py", "baseline_rank": 1, "proposed_rank": 2},
        {"file_path": "unreviewed.py", "baseline_rank": 3, "proposed_rank": 3},
    ]

    result = evaluate_expert_labels(
        ranked_files,
        {"high.py": 3, "low.py": 0},
        k=1,
    )

    assert result.label_source.startswith("Human expert-reviewed")
    assert result.labeled_file_count == 2
    assert result.positive_file_count == 1
    assert result.static_baseline.precision_at_k == 0
    assert result.proposed.precision_at_k == 1
    assert result.proposed.ndcg_at_k == 1


@pytest.mark.parametrize(
    ("labels", "message"),
    [
        ({"missing.py": 1}, "absent from the ranking"),
        ({"a.py": 4}, "integer from 0 to 3"),
        ({"a.py": True}, "integer from 0 to 3"),
    ],
)
def test_expert_labels_reject_invalid_annotations(labels, message):
    with pytest.raises(ValueError, match=message):
        evaluate_expert_labels(
            [{"file_path": "a.py", "baseline_rank": 1, "proposed_rank": 1}],
            labels,
        )
