import csv
import json

import pytest

from scripts.evaluate_expert_labels import create_template, evaluate_labels


def _results_file(tmp_path):
    path = tmp_path / "results.json"
    path.write_text(
        json.dumps(
            {
                "k": 1,
                "repositories": [
                    {
                        "repo_url": "https://github.com/example/project",
                        "cutoff_commit": "abc123",
                        "metrics": {"k": 1},
                        "ranked_files": [
                            {
                                "file_path": "high.py",
                                "baseline_rank": 2,
                                "proposed_rank": 1,
                            },
                            {
                                "file_path": "low.py",
                                "baseline_rank": 1,
                                "proposed_rank": 2,
                            },
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_create_template_has_all_files_and_unfilled_labels(tmp_path):
    results_path = _results_file(tmp_path)
    template_path = tmp_path / "labels.csv"

    count = create_template(results_path, template_path)

    with template_path.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert count == 2
    assert [row["file_path"] for row in rows] == ["high.py", "low.py"]
    assert all(row["adjudicated_label"] == "" for row in rows)


def test_evaluate_labels_reports_metrics_and_reviewer_agreement(tmp_path):
    results_path = _results_file(tmp_path)
    labels_path = tmp_path / "labels.csv"
    template_path = tmp_path / "template.csv"
    create_template(results_path, template_path)
    with template_path.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    rows[0].update(
        reviewer_1_label="3",
        reviewer_2_label="3",
        adjudicated_label="3",
        review_basis="linked defect evidence",
    )
    rows[1].update(
        reviewer_1_label="0",
        reviewer_2_label="1",
        adjudicated_label="0",
        review_basis="no maintenance-risk evidence",
    )
    with labels_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    report = evaluate_labels(results_path, labels_path, tmp_path / "expert.json")

    repository = report["repositories"][0]
    assert repository["reviewed_file_count"] == 2
    assert repository["paired_reviewer_count"] == 2
    assert repository["reviewer_exact_agreement"] == 0.5
    assert repository["metrics"]["proposed"]["precision_at_k"] == 1


def test_evaluate_labels_requires_adjudicated_values(tmp_path):
    results_path = _results_file(tmp_path)
    template_path = tmp_path / "labels.csv"
    create_template(results_path, template_path)

    with pytest.raises(ValueError, match="adjudicated_label is required"):
        evaluate_labels(results_path, template_path, tmp_path / "expert.json")


def test_evaluate_labels_requires_two_reviewers_and_evidence(tmp_path):
    results_path = _results_file(tmp_path)
    labels_path = tmp_path / "labels.csv"
    template_path = tmp_path / "template.csv"
    create_template(results_path, template_path)
    with template_path.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    rows[0].update(
        reviewer_1_label="3",
        reviewer_2_label="",
        adjudicated_label="3",
        review_basis="",
    )
    with labels_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    with pytest.raises(ValueError, match="both independent reviewer labels"):
        evaluate_labels(results_path, labels_path, tmp_path / "expert.json")
