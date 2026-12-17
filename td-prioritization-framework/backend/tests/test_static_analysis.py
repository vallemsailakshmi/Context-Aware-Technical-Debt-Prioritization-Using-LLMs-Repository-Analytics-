"""Unit tests for static code metrics — Stage 3."""

import os
import tempfile

import pytest

from app.services.static_analysis import (
    analyze_file,
    analyze_repository,
    compute_complexity,
    compute_duplication_proxy,
    compute_maintainability,
    detect_code_smells,
)


# ── Cyclomatic complexity ───────────────────────────────────────────────────

class TestComplexity:
    def test_simple_function(self):
        source = "def hello():\n    print('hi')\n"
        avg, mx = compute_complexity(source)
        assert avg >= 1.0
        assert mx >= 1.0

    def test_branching_function(self):
        source = (
            "def foo(x):\n"
            "    if x > 0:\n"
            "        return 1\n"
            "    elif x < 0:\n"
            "        return -1\n"
            "    else:\n"
            "        return 0\n"
        )
        avg, mx = compute_complexity(source)
        assert avg >= 2.0
        assert mx >= 2.0

    def test_empty_source(self):
        avg, mx = compute_complexity("")
        assert avg == 0.0
        assert mx == 0.0

    def test_malformed_python(self):
        avg, mx = compute_complexity("def broken(:\n  pass\n")
        assert avg == 0.0
        assert mx == 0.0

    def test_no_functions(self):
        source = "x = 1\ny = 2\n"
        avg, mx = compute_complexity(source)
        assert avg == 0.0 and mx == 0.0


# ── Maintainability index ──────────────────────────────────────────────────

class TestMaintainability:
    def test_simple_code(self):
        source = "def hello():\n    print('hi')\n"
        mi = compute_maintainability(source)
        assert 0.0 <= mi <= 100.0

    def test_empty_source(self):
        mi = compute_maintainability("")
        assert mi == 100.0

    def test_whitespace_only(self):
        mi = compute_maintainability("   \n\n  ")
        assert mi == 100.0

    def test_complex_code_has_lower_mi(self):
        simple = "def hello():\n    return 1\n"
        complex_code = "\n".join([
            "def complex_func(a, b, c, d, e):",
            "    result = 0",
            "    if a > 0:",
            "        if b > 0:",
            "            if c > 0:",
            "                if d > 0:",
            "                    if e > 0:",
            "                        result = a + b + c + d + e",
            "                    else:",
            "                        result = a + b + c + d",
            "                else:",
            "                    result = a + b + c",
            "            else:",
            "                result = a + b",
            "        else:",
            "            result = a",
            "    return result",
        ])
        mi_simple = compute_maintainability(simple)
        mi_complex = compute_maintainability(complex_code)
        assert mi_simple > mi_complex


# ── Duplication proxy ──────────────────────────────────────────────────────

class TestDuplicationProxy:
    def test_no_duplication(self):
        source = "line_one = 1\nline_two = 2\nline_three = 3\n"
        dup = compute_duplication_proxy(source)
        assert dup == 0.0

    def test_with_duplication(self):
        source = "result = compute(x, y, z)\n" * 5
        dup = compute_duplication_proxy(source)
        assert dup > 0.0

    def test_empty_source(self):
        dup = compute_duplication_proxy("")
        assert dup == 0.0

    def test_short_lines_ignored(self):
        source = "x = 1\n" * 10
        # "x = 1" is only 5 chars — below min_line_length=10
        dup = compute_duplication_proxy(source, min_line_length=10)
        assert dup == 0.0

    def test_all_duplicates(self):
        line = "this_is_a_long_enough_line_to_count = True"
        source = (line + "\n") * 10
        dup = compute_duplication_proxy(source)
        # 10 occurrences, 9 duplicates → 9/10 = 0.9
        assert dup == 0.9


# ── Code smells ────────────────────────────────────────────────────────────

class TestCodeSmells:
    def test_todo_detected(self):
        source = "x = 1  # TODO: refactor this\n"
        smells = detect_code_smells(source)
        types = [s["type"] for s in smells]
        assert "keyword_marker" in types

    def test_fixme_detected(self):
        source = "# FIXME: broken logic\ndef foo(): pass\n"
        smells = detect_code_smells(source)
        types = [s["type"] for s in smells]
        assert "keyword_marker" in types

    def test_bare_except(self):
        source = "try:\n    pass\nexcept:\n    pass\n"
        smells = detect_code_smells(source)
        types = [s["type"] for s in smells]
        assert "bare_except" in types

    def test_large_file(self):
        source = "\n".join([f"x_{i} = {i}" for i in range(600)])
        smells = detect_code_smells(source, large_file_lines=500)
        types = [s["type"] for s in smells]
        assert "large_file" in types

    def test_long_line(self):
        source = "x = " + "a" * 200 + "\n"
        smells = detect_code_smells(source, long_line_length=120)
        types = [s["type"] for s in smells]
        assert "long_line" in types

    def test_high_complexity_smell(self):
        # Build a function with many branches
        branches = "\n".join([f"    if x == {i}: return {i}" for i in range(15)])
        source = f"def many_branches(x):\n{branches}\n"
        smells = detect_code_smells(source, complexity_threshold=10)
        types = [s["type"] for s in smells]
        assert "high_complexity" in types

    def test_clean_code_no_smells(self):
        source = "def clean():\n    return 42\n"
        smells = detect_code_smells(source)
        # May have zero smells (no TODO, no bare except, etc.)
        types = [s["type"] for s in smells]
        assert "bare_except" not in types
        assert "keyword_marker" not in types
        assert "large_file" not in types


# ── analyze_file ────────────────────────────────────────────────────────────

class TestAnalyzeFile:
    def test_returns_static_metrics(self):
        source = "def hello():\n    print('hi')\n"
        metrics = analyze_file(source)
        assert metrics.complexity_avg >= 0
        assert metrics.complexity_max >= 0
        assert 0 <= metrics.maintainability_index <= 100
        assert metrics.duplication_proxy >= 0
        assert metrics.code_smell_count >= 0

    def test_empty_file(self):
        metrics = analyze_file("")
        assert metrics.complexity_avg == 0.0
        assert metrics.maintainability_index == 100.0

    def test_malformed_python(self):
        metrics = analyze_file("def broken(:\n  totally not python\n")
        # Should not raise — returns defaults
        assert metrics.complexity_avg == 0.0


# ── analyze_repository ──────────────────────────────────────────────────────

class TestAnalyzeRepository:
    def test_analyzes_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create test files
            with open(os.path.join(tmpdir, "good.py"), "w") as f:
                f.write("def foo():\n    return 1\n")
            with open(os.path.join(tmpdir, "empty.py"), "w") as f:
                f.write("")

            results = analyze_repository(tmpdir, ["good.py", "empty.py"])

            assert "good.py" in results
            assert "empty.py" in results
            assert results["good.py"]["error"] is None
            assert results["empty.py"]["error"] is None

    def test_missing_file_recorded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            results = analyze_repository(tmpdir, ["nonexistent.py"])
            assert results["nonexistent.py"]["error"] is not None

    def test_errors_dont_crash_other_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "good.py"), "w") as f:
                f.write("x = 1\n")

            results = analyze_repository(tmpdir, ["good.py", "missing.py"])
            assert results["good.py"]["error"] is None
            assert results["missing.py"]["error"] is not None
