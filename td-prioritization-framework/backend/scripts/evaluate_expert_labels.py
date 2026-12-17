"""Create reviewer templates or score rankings against adjudicated expert labels."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from app.services.evaluation import evaluate_expert_labels

_LABEL_COLUMNS = (
    "repo_url",
    "cutoff_commit",
    "file_path",
    "reviewer_1_label",
    "reviewer_2_label",
    "adjudicated_label",
    "review_basis",
)


def create_template(results_path: Path, template_path: Path) -> int:
    """Write one row per ranked file for independent review."""
    report = json.loads(results_path.read_text(encoding="utf-8"))
    rows: list[dict[str, str]] = []
    for repository in report.get("repositories", []):
        ranked_files = repository.get("ranked_files")
        if not isinstance(ranked_files, list):
            raise ValueError(
                "The results report has no per-file ranks. Re-run the temporal "
                "evaluation with the current version before creating the template."
            )
        for ranked_file in ranked_files:
            rows.append(
                {
                    "repo_url": str(repository["repo_url"]),
                    "cutoff_commit": str(repository["cutoff_commit"]),
                    "file_path": str(ranked_file["file_path"]),
                    "reviewer_1_label": "",
                    "reviewer_2_label": "",
                    "adjudicated_label": "",
                    "review_basis": "",
                }
            )
    if not rows:
        raise ValueError("The results report contains no ranked files to review.")

    template_path.parent.mkdir(parents=True, exist_ok=True)
    with template_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=_LABEL_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def _parse_label(value: str, column: str, row_number: int) -> int | None:
    value = value.strip()
    if not value:
        return None
    try:
        label = int(value)
    except ValueError as exc:
        raise ValueError(
            f"Row {row_number}: {column} must be an integer from 0 to 3."
        ) from exc
    if not 0 <= label <= 3:
        raise ValueError(
            f"Row {row_number}: {column} must be an integer from 0 to 3."
        )
    return label


def evaluate_labels(
    results_path: Path,
    labels_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    """Evaluate proposed and baseline ranks against adjudicated human labels."""
    report = json.loads(results_path.read_text(encoding="utf-8"))
    repository_index = {
        (str(repo["repo_url"]), str(repo["cutoff_commit"])): repo
        for repo in report.get("repositories", [])
    }
    labels_by_repository: dict[tuple[str, str], dict[str, int]] = {}
    agreements: dict[tuple[str, str], list[bool]] = {}
    seen: set[tuple[str, str, str]] = set()

    with labels_path.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        missing_columns = set(_LABEL_COLUMNS) - set(reader.fieldnames or [])
        if missing_columns:
            raise ValueError(
                "Label CSV is missing required columns: "
                + ", ".join(sorted(missing_columns))
            )
        for row_number, row in enumerate(reader, start=2):
            key = (row["repo_url"].strip(), row["cutoff_commit"].strip())
            file_path = row["file_path"].strip()
            if key not in repository_index:
                raise ValueError(
                    f"Row {row_number}: repository/cutoff is absent from the results "
                    "report."
                )
            if not file_path:
                raise ValueError(f"Row {row_number}: file_path cannot be empty.")
            unique_key = (*key, file_path)
            if unique_key in seen:
                raise ValueError(
                    f"Row {row_number}: duplicate annotation for {file_path}."
                )
            seen.add(unique_key)

            first = _parse_label(
                row.get("reviewer_1_label") or "", "reviewer_1_label", row_number
            )
            second = _parse_label(
                row.get("reviewer_2_label") or "", "reviewer_2_label", row_number
            )
            adjudicated = _parse_label(
                row.get("adjudicated_label") or "", "adjudicated_label", row_number
            )
            if adjudicated is None:
                raise ValueError(
                    f"Row {row_number}: adjudicated_label is required before evaluation."
                )
            if first is None or second is None:
                raise ValueError(
                    f"Row {row_number}: both independent reviewer labels are required."
                )
            if not row.get("review_basis", "").strip():
                raise ValueError(
                    f"Row {row_number}: review_basis must document the evidence."
                )
            labels_by_repository.setdefault(key, {})[file_path] = adjudicated
            agreements.setdefault(key, []).append(first == second)

    results: list[dict[str, Any]] = []
    for key, labels in labels_by_repository.items():
        repository = repository_index[key]
        ranked_files = repository.get("ranked_files")
        if not isinstance(ranked_files, list):
            raise ValueError(
                f"Results for {key[0]} have no per-file ranks; rerun the temporal evaluation."
            )
        k = int(repository.get("metrics", {}).get("k", report.get("k", 10)))
        metrics = evaluate_expert_labels(ranked_files, labels, k=k)
        paired_ratings = agreements.get(key, [])
        results.append(
            {
                "repo_url": key[0],
                "cutoff_commit": key[1],
                "reviewed_file_count": len(labels),
                "paired_reviewer_count": len(paired_ratings),
                "reviewer_exact_agreement": (
                    round(sum(paired_ratings) / len(paired_ratings), 4)
                    if paired_ratings
                    else None
                ),
                "metrics": metrics.model_dump(mode="json"),
            }
        )

    if not results:
        raise ValueError("No adjudicated expert labels were supplied.")
    measures = ("precision_at_k", "recall_at_k", "ndcg_at_k")
    report_out = {
        "evaluation": "adjudicated expert-reviewed labels",
        "results_source": str(results_path),
        "labels_source": str(labels_path),
        "repositories": results,
        "macro_average": {
            method: {
                measure: round(
                    sum(
                        row["metrics"][method][measure]
                        for row in results
                    )
                    / len(results),
                    4,
                )
                for measure in measures
            }
            for method in ("static_baseline", "proposed")
        },
        "interpretation": (
            "Metrics are based on supplied adjudicated expert labels. Report reviewer "
            "selection, blinding, rubric, agreement, and label coverage; results do "
            "not independently validate the labels themselves."
        ),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report_out, indent=2), encoding="utf-8")
    return report_out


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prepare or score independent expert-reviewed risk labels."
    )
    parser.add_argument("--results", type=Path, required=True)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--template", type=Path)
    operation.add_argument("--labels", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.template:
        count = create_template(args.results, args.template)
        print(f"Created reviewer template with {count} file rows: {args.template}")
        return
    if args.output is None:
        parser.error("--output is required when using --labels.")
    result = evaluate_labels(args.results, args.labels, args.output)
    print(f"Saved expert-label evaluation to {args.output}")
    print(json.dumps(result["macro_average"], indent=2))


if __name__ == "__main__":
    main()
