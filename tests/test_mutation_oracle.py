"""Unit tests for the zero-dep stdlib AST mutation-testing oracle (`templates/lenses/mutation_oracle.py`)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ORACLE_SCRIPT = REPO_ROOT / "templates" / "lenses" / "mutation_oracle.py"

_SAMPLE_MODULE = '''"""Sample business logic with comparison, boolean, unary not, and arithmetic ops."""


def classify_score(score: int, bonus: int, strict: bool) -> bool:
    total = score + bonus
    if not strict:
        return total >= 10
    return total > 10 and score == bonus
'''

_STRONG_TEST = '''import unittest
from pkg.logic import classify_score


class StrongLogicTests(unittest.TestCase):
    def test_arithmetic_and_boundaries(self) -> None:
        self.assertTrue(classify_score(6, 4, False))
        self.assertFalse(classify_score(5, 4, False))
        self.assertTrue(classify_score(6, 6, True))
        self.assertFalse(classify_score(5, 5, True))
        self.assertFalse(classify_score(7, 5, True))


if __name__ == "__main__":
    unittest.main()
'''

_WEAK_TEST = '''import unittest
from pkg.logic import classify_score


class WeakLogicTests(unittest.TestCase):
    def test_smoke_only(self) -> None:
        # Only checks that the function returns a bool; misses boundary/op mutations
        self.assertIsInstance(classify_score(10, 10, True), bool)


if __name__ == "__main__":
    unittest.main()
'''


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestMutationOracle(unittest.TestCase):
    def _make_project(self, test_src: str) -> tuple[tempfile.TemporaryDirectory[str], Path, Path]:
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name) / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "tests").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        target = root / "pkg" / "logic.py"
        target.write_text(_SAMPLE_MODULE, encoding="utf-8")
        (root / "tests" / "test_logic.py").write_text(test_src, encoding="utf-8")
        return tmp, root, target

    def test_strong_suite_kills_mutants_and_keeps_working_tree_immutable(self) -> None:
        tmp, root, target = self._make_project(_STRONG_TEST)
        try:
            before_sha = _sha256(target)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ORACLE_SCRIPT),
                    "--repo",
                    str(root),
                    "--target",
                    "pkg/logic.py",
                    "--test-cmd",
                    f"{sys.executable} -m unittest tests/test_logic.py",
                    "--max-mutants",
                    "25",
                    "--timeout",
                    "10",
                    "--fail-below",
                    "0.80",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
            data = json.loads(proc.stdout)
            self.assertTrue(data["baseline_ok"])
            self.assertGreaterEqual(data["total_mutants"], 5)
            self.assertGreaterEqual(data["mutation_score"], 0.80)
            self.assertEqual(data["repo"], ".")
            self.assertEqual(data["target"], "pkg/logic.py")
            # Working tree immutability guarantee
            self.assertEqual(_sha256(target), before_sha)
            # Zero home-path leakage
            self.assertNotIn("/Users/", proc.stdout)
            self.assertNotIn("/home/", proc.stdout)
            self.assertNotIn(str(root), proc.stdout)
        finally:
            tmp.cleanup()

    def test_weak_suite_detects_survivors_and_fail_below_exits_nonzero(self) -> None:
        tmp, root, target = self._make_project(_WEAK_TEST)
        try:
            before_sha = _sha256(target)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ORACLE_SCRIPT),
                    "--repo",
                    str(root),
                    "--target",
                    "pkg/logic.py",
                    "--test-cmd",
                    f"{sys.executable} -m unittest tests/test_logic.py",
                    "--fail-below",
                    "0.70",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 1, f"Expected exit 1 on low score, got {proc.returncode}: {proc.stdout}")
            data = json.loads(proc.stdout)
            self.assertTrue(data["baseline_ok"])
            self.assertGreater(data["survived"], 0)
            self.assertLess(data["mutation_score"], 0.70)
            self.assertTrue(data["survivors"])
            first = data["survivors"][0]
            self.assertIn("line", first)
            self.assertIn("operator", first)
            self.assertIn("description", first)
            self.assertEqual(_sha256(target), before_sha)
            self.assertNotIn("/Users/", proc.stdout)
            self.assertNotIn("/home/", proc.stdout)
        finally:
            tmp.cleanup()

    def test_baseline_failure_exits_nonzero_without_mutating(self) -> None:
        tmp, root, target = self._make_project(_STRONG_TEST)
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ORACLE_SCRIPT),
                    "--repo",
                    str(root),
                    "--target",
                    "pkg/logic.py",
                    "--test-cmd",
                    f"{sys.executable} -c 'import sys; sys.exit(1)'",
                    "--format",
                    "text",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("BASELINE FAILED", proc.stdout)
            self.assertNotIn("/Users/", proc.stdout)
            self.assertNotIn("/home/", proc.stdout)
        finally:
            tmp.cleanup()

    def test_resolve_parents_sys_path_insert_still_loads_mutated_module(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name) / "repo"
            (root / "pkg_root" / "subpkg").mkdir(parents=True)
            (root / "tests").mkdir(parents=True)
            (root / "pkg_root" / "subpkg" / "__init__.py").write_text("", encoding="utf-8")
            target = root / "pkg_root" / "subpkg" / "calc.py"
            target.write_text(
                "def in_range(x: int) -> bool:\n    return x > 0 and x < 10\n",
                encoding="utf-8",
            )
            test_file = root / "tests" / "test_calc.py"
            test_file.write_text(
                "import sys, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg_root'))\n"
                "from subpkg.calc import in_range\n"
                "class CalcTests(unittest.TestCase):\n"
                "    def test_bounds(self) -> None:\n"
                "        self.assertTrue(in_range(5))\n"
                "        self.assertFalse(in_range(0))\n"
                "        self.assertFalse(in_range(10))\n"
                "        self.assertFalse(in_range(-1))\n",
                encoding="utf-8",
            )
            before_sha = _sha256(target)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ORACLE_SCRIPT),
                    "--repo",
                    str(root),
                    "--target",
                    "pkg_root/subpkg/calc.py",
                    "--test-cmd",
                    f"{sys.executable} -m unittest tests/test_calc.py",
                    "--fail-below",
                    "0.99",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
            data = json.loads(proc.stdout)
            self.assertEqual(data["killed"], data["total_mutants"])
            self.assertEqual(data["mutation_score"], 1.0)
            self.assertEqual(_sha256(target), before_sha)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
