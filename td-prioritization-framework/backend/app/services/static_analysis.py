"""Static code metrics service.

Uses radon for cyclomatic complexity and maintainability index.
Implements a simple line-repetition duplication proxy and configurable code-smell detection.
"""

from __future__ import annotations

import logging
import os
from collections import Counter
from typing import Any

from radon.complexity import cc_visit
from radon.metrics import mi_visit

from app.models.static_metrics import StaticMetrics

logger = logging.getLogger(__name__)

# ── Configurable code-smell thresholds ──────────────────────────────────────

SMELL_COMPLEXITY_THRESHOLD = 10
SMELL_LARGE_FILE_LINES = 500
SMELL_LONG_LINE_LENGTH = 120
SMELL_KEYWORDS = ["TODO", "FIXME"]


# ── Cyclomatic complexity ───────────────────────────────────────────────────

def compute_complexity(source: str) -> tuple[float, float]:
    """Return (avg_complexity, max_complexity) for Python source code.

    Returns (0.0, 0.0) if the file is empty or unparseable.
    """
    try:
        blocks = cc_visit(source)
    except Exception:
        return 0.0, 0.0

    if not blocks:
        return 0.0, 0.0

    complexities = [b.complexity for b in blocks]
    avg_cc = sum(complexities) / len(complexities)
    max_cc = max(complexities)
    return round(avg_cc, 2), round(max_cc, 2)


# ── Maintainability index ──────────────────────────────────────────────────

def compute_maintainability(source: str) -> float:
    """Return the maintainability index (0-100, higher is better).

    Returns 100.0 for empty or unparseable files (no complexity = no risk).
    """
    if not source.strip():
        return 100.0
    try:
        mi = mi_visit(source, multi=False)
        # Clamp to 0-100
        return round(max(0.0, min(100.0, mi)), 2)
    except Exception:
        return 100.0


# ── Duplication proxy ──────────────────────────────────────────────────────

def compute_duplication_proxy(source: str, min_line_length: int = 10) -> float:
    """Compute a simple line-repetition duplication proxy.

    NOTE: This is only a duplication proxy based on repeated lines.
    It is NOT full clone detection or exact duplication detection.

    Returns a ratio (0.0 to 1.0) of duplicated lines to total lines.
    """
    lines = source.splitlines()
    # Filter out short/blank lines
    meaningful = [
        line.strip() for line in lines
        if len(line.strip()) >= min_line_length
    ]

    if not meaningful:
        return 0.0

    counts = Counter(meaningful)
    duplicated_count = sum(c - 1 for c in counts.values() if c > 1)
    return round(duplicated_count / len(meaningful), 4)


# ── Code smells ────────────────────────────────────────────────────────────

def detect_code_smells(
    source: str,
    complexity_threshold: int = SMELL_COMPLEXITY_THRESHOLD,
    large_file_lines: int = SMELL_LARGE_FILE_LINES,
    long_line_length: int = SMELL_LONG_LINE_LENGTH,
    keywords: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Detect configurable code smells in Python source.

    Returns a list of smell dicts: {"type": str, "detail": str, "line": int | None}.
    """
    if keywords is None:
        keywords = SMELL_KEYWORDS

    smells: list[dict[str, Any]] = []
    lines = source.splitlines()

    # 1. High-complexity functions
    try:
        blocks = cc_visit(source)
        for block in blocks:
            if block.complexity > complexity_threshold:
                smells.append({
                    "type": "high_complexity",
                    "detail": f"{block.name} has complexity {block.complexity} (threshold: {complexity_threshold})",
                    "line": block.lineno,
                })
    except Exception:
        pass

    # 2. TODO / FIXME keywords
    for i, line in enumerate(lines, 1):
        for kw in keywords:
            if kw in line:
                smells.append({
                    "type": "keyword_marker",
                    "detail": f"Found '{kw}' on line {i}",
                    "line": i,
                })

    # 3. Bare except
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped == "except:" or stripped.startswith("except: "):
            smells.append({
                "type": "bare_except",
                "detail": f"Bare except on line {i}",
                "line": i,
            })

    # 4. Large file
    if len(lines) > large_file_lines:
        smells.append({
            "type": "large_file",
            "detail": f"File has {len(lines)} lines (threshold: {large_file_lines})",
            "line": None,
        })

    # 5. Very long lines
    for i, line in enumerate(lines, 1):
        if len(line) > long_line_length:
            smells.append({
                "type": "long_line",
                "detail": f"Line {i} has {len(line)} chars (threshold: {long_line_length})",
                "line": i,
            })

    return smells


# ── High-level: analyse a single file ─────────────────────────────────────

def analyze_file(source: str) -> StaticMetrics:
    """Run all static analyses on a single Python source file.

    Returns a StaticMetrics model instance. Never raises — errors in
    one metric do not prevent the others from being computed.
    """
    avg_cc, max_cc = compute_complexity(source)
    mi = compute_maintainability(source)
    dup = compute_duplication_proxy(source)
    smells = detect_code_smells(source)

    return StaticMetrics(
        complexity_avg=avg_cc,
        complexity_max=max_cc,
        maintainability_index=mi,
        duplication_proxy=dup,
        code_smell_count=len(smells),
    )


def analyze_repository(
    repo_root: str,
    file_paths: list[str],
) -> dict[str, dict[str, Any]]:
    """Analyse all given files in a repository.

    Returns a dict mapping file_path → {
        "metrics": StaticMetrics,
        "smells": list[dict],
        "error": str | None,
    }.

    Errors in one file do NOT crash analysis of the entire repository.
    """
    results: dict[str, dict[str, Any]] = {}

    for fp in file_paths:
        full_path = os.path.join(repo_root, fp)
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                source = f.read()
        except (OSError, IOError) as exc:
            results[fp] = {
                "metrics": StaticMetrics(),
                "smells": [],
                "error": f"Could not read file: {exc}",
            }
            logger.warning("Skipping %s: %s", fp, exc)
            continue

        try:
            metrics = analyze_file(source)
            smells = detect_code_smells(source)
            results[fp] = {
                "metrics": metrics,
                "smells": smells,
                "error": None,
            }
        except Exception as exc:
            results[fp] = {
                "metrics": StaticMetrics(),
                "smells": [],
                "error": f"Analysis error: {exc}",
            }
            logger.warning("Error analyzing %s: %s", fp, exc)

    return results
