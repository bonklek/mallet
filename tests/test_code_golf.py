"""Unit tests for the zero-dep Code Golf engine (`mallet_cli.code_golf`)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.code_golf import (  # noqa: E402
    compare_golf_files,
    get_golf_idioms,
    minify_golf_file,
    minify_python_source,
    score_golf_file,
)


_VERBOSE_SOLUTION = '''"""Verbose readable baseline solution."""


def solve(input_value: int, multiplier: int = 2) -> int:
    """Compute scaled value plus seconds in a day."""
    seconds_per_day: int = 60 * 60 * 24
    scaled_result: int = input_value * multiplier
    return scaled_result + seconds_per_day
'''

_REPETITIVE_TABLE_SCRIPT = (
    'TABLE = [\n'
    + "".join(f'    "alpha_beta_gamma_delta_epsilon_zeta_eta_{i % 3}",\n' for i in range(40))
    + ']\n'
    'def lookup(idx):\n'
    '    return TABLE[idx]\n'
)


class TestCodeGolf(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-golf-test-")
        self.repo = Path(self._tmp.name) / "repo"
        self.repo.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_score_exact_bytes_and_correctness_before_bytes_disqualification(self) -> None:
        p = self.repo / "sol.py"
        p.write_text("x=1\n", encoding="utf-8")

        res_ok = score_golf_file(
            p,
            test_cmd=f"{sys.executable} -c 'import sys; sys.exit(0)'",
            max_bytes=10,
            repo=self.repo,
        )
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["bytes"], 4)
        self.assertEqual(res_ok["file"], "sol.py")
        self.assertNotIn("/Users/", json.dumps(res_ok))
        self.assertNotIn("/home/", json.dumps(res_ok))

        # Failing test disqualifies even when bytes <= max_bytes
        res_fail_test = score_golf_file(
            p,
            test_cmd=f"{sys.executable} -c 'import sys; sys.exit(1)'",
            max_bytes=100,
            repo=self.repo,
        )
        self.assertFalse(res_fail_test["ok"])
        self.assertEqual(res_fail_test["disqualified_reason"], "test_failed")

        # Exceeding max_bytes disqualifies
        res_over = score_golf_file(p, max_bytes=2, repo=self.repo)
        self.assertFalse(res_over["ok"])
        self.assertEqual(res_over["disqualified_reason"], "exceeds_max_bytes")

    def test_ast_minify_strips_docstrings_annotations_folds_constants_and_execs_identically(self) -> None:
        res = minify_python_source(_VERBOSE_SOLUTION, mangle=False, try_zlib=False)
        text = res["source_bytes"].decode("utf-8")
        self.assertGreater(res["saved_bytes"], 50)
        self.assertEqual(res["strategy"], "ast_minified")
        self.assertIn("86400", text)
        self.assertNotIn("Verbose readable", text)
        self.assertNotIn(": int", text)

        ns_orig: dict[str, object] = {}
        ns_min: dict[str, object] = {}
        exec(_VERBOSE_SOLUTION, ns_orig)
        exec(text, ns_min)
        self.assertEqual(ns_min["solve"](5), ns_orig["solve"](5))  # type: ignore[operator]
        self.assertEqual(ns_min["solve"](5, multiplier=3), ns_orig["solve"](5, multiplier=3))  # type: ignore[operator]

    def test_scope_aware_mangle_preserves_keep_names_and_kwargs(self) -> None:
        src = (
            "def solve(first_val, second_val):\n"
            "    total_sum = first_val + second_val\n"
            "    return dict(answer=total_sum)\n"
        )
        res = minify_python_source(src, mangle=True, keep_names={"solve", "first_val"})
        text = res["source_bytes"].decode("utf-8")
        self.assertIn("def solve(first_val,", text)
        self.assertIn("answer=", text)
        self.assertNotIn("total_sum", text)

        ns: dict[str, object] = {}
        exec(text, ns)
        self.assertEqual(ns["solve"](3, 4), {"answer": 7})  # type: ignore[operator]

    def test_try_zlib_beats_raw_on_repetitive_script_and_executes_identically(self) -> None:
        # Repetitive script -> zlib_raw_deflate wins and executes identically
        res_big = minify_python_source(_REPETITIVE_TABLE_SCRIPT, try_zlib=True)
        self.assertEqual(res_big["strategy"], "zlib_raw_deflate")
        self.assertLess(res_big["minified_bytes"], res_big["original_bytes"])

        ns: dict[str, object] = {}
        exec(compile(res_big["source_bytes"], "<zlib_golf>", "exec"), ns)
        self.assertEqual(ns["lookup"](0), "alpha_beta_gamma_delta_epsilon_zeta_eta_0")  # type: ignore[operator]
        self.assertEqual(ns["lookup"](5), "alpha_beta_gamma_delta_epsilon_zeta_eta_2")  # type: ignore[operator]

        # Short script -> stays ast_minified
        res_short = minify_python_source("def f(x):\n    return x + 1\n", try_zlib=True)
        self.assertEqual(res_short["strategy"], "ast_minified")

    def test_minify_file_in_place_restores_on_test_failure_compare_and_idioms(self) -> None:
        base_p = self.repo / "base.py"
        cand_p = self.repo / "cand.py"
        base_p.write_text(_VERBOSE_SOLUTION, encoding="utf-8")
        orig_bytes = base_p.read_bytes()

        # Failing test_cmd must restore original file untouched
        fail_res = minify_golf_file(
            base_p,
            in_place=True,
            mangle=True,
            test_cmd=f"{sys.executable} -c 'import sys; sys.exit(1)'",
            repo=self.repo,
        )
        self.assertFalse(fail_res["ok"])
        self.assertFalse(fail_res["written"])
        self.assertEqual(base_p.read_bytes(), orig_bytes)

        # Passing test_cmd writes output file cleanly
        ok_res = minify_golf_file(
            base_p,
            output_path=cand_p,
            mangle=True,
            keep_names=["solve"],
            test_cmd=f"{sys.executable} -c 'import cand; assert cand.solve(5)==86410'",
            repo=self.repo,
        )
        self.assertTrue(ok_res["ok"])
        self.assertTrue(ok_res["written"])
        self.assertGreater(ok_res["saved_bytes"], 0)

        cmp_res = compare_golf_files(base_p, cand_p, repo=self.repo)
        self.assertTrue(cmp_res["improved"])
        self.assertGreater(cmp_res["saved_bytes"], 0)

        idioms = get_golf_idioms("python")
        self.assertIn("python", idioms["idioms"])
        self.assertGreaterEqual(len(idioms["idioms"]["python"]), 4)
        self.assertIn("rust", get_golf_idioms("all")["idioms"])


if __name__ == "__main__":
    unittest.main()
