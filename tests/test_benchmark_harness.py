"""Tests for zero-dependency interleaved ABBA / randomized benchmark harness."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.benchmark_harness import run_interleaved_bench


class TestBenchmarkHarness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_abba_execution_order_paired_json_outputs_and_real_speedup(self) -> None:
        trace_log = self.repo / "order.log"
        # Baseline sleeps 45ms; candidate sleeps 5ms -> clear wall-clock speedup
        base_script = self.repo / "base.py"
        cand_script = self.repo / "cand.py"
        base_script.write_text(
            f"import pathlib\n"
            f"with pathlib.Path({str(trace_log)!r}).open('a', encoding='utf-8') as f: f.write('A\\n')\n"
            f"print(100.0)\n",
            encoding="utf-8",
        )
        cand_script.write_text(
            f"import pathlib\n"
            f"with pathlib.Path({str(trace_log)!r}).open('a', encoding='utf-8') as f: f.write('B\\n')\n"
            f"print(40.0)\n",
            encoding="utf-8",
        )

        b_out = self.repo / "out" / "baseline.json"
        c_out = self.repo / "out" / "candidate.json"
        res = run_interleaved_bench(
            baseline_cmd=f"{sys.executable} {base_script}",
            candidate_cmd=f"{sys.executable} {cand_script}",
            runs=6,
            order="abba",
            baseline_out=b_out,
            candidate_out=c_out,
            min_effect_pct=10.0,
            direction="minimize",
            repo=self.repo,
            parse_stdout=True,
        )

        self.assertTrue(res["ok"], f"Expected IMPROVED, got: {res}")
        self.assertEqual(res["verdict"], "IMPROVED")
        self.assertEqual(res["comparison"]["method"], "paired_median_mad")
        self.assertEqual(len(res["baseline_samples"]), 6)
        self.assertEqual(len(res["candidate_samples"]), 6)

        # Verify true ABBA order actually ran on disk
        recorded = trace_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(recorded, ["A", "B", "B", "A", "A", "B", "B", "A", "A", "B", "B", "A"])
        self.assertEqual(
            res["execution_order"],
            [
                "baseline", "candidate",
                "candidate", "baseline",
                "baseline", "candidate",
                "candidate", "baseline",
                "baseline", "candidate",
                "candidate", "baseline",
            ],
        )

        # Verify paired JSON files written with interleaved=true
        b_doc = json.loads(b_out.read_text(encoding="utf-8"))
        c_doc = json.loads(c_out.read_text(encoding="utf-8"))
        self.assertTrue(b_doc["interleaved"])
        self.assertTrue(c_doc["interleaved"])
        self.assertEqual(b_doc["order"], "abba")
        self.assertEqual(len(b_doc["samples"]), 6)
        self.assertEqual(len(c_doc["samples"]), 6)

    def test_identical_commands_rejected_as_inconclusive_noise(self) -> None:
        # Use deterministic parse-stdout identical metric so parallel CPU contention never causes wall-clock flakes
        same_metric = f"{sys.executable} -c 'print(100.0)'"
        res = run_interleaved_bench(
            baseline_cmd=same_metric,
            candidate_cmd=same_metric,
            runs=5,
            order="random",
            parse_stdout=True,
            min_effect_pct=5.0,
            direction="minimize",
            repo=self.repo,
            seed=42,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["verdict"], "INCONCLUSIVE_NOISE")
        self.assertEqual(res["comparison"]["method"], "paired_median_mad")

    def test_parse_stdout_paired_drift_and_maximize_direction(self) -> None:
        # Simulate +50% upward drift in stdout throughput with consistent +10% candidate gain
        counter_b = self.repo / "b_idx.txt"
        counter_c = self.repo / "c_idx.txt"
        counter_b.write_text("0", encoding="utf-8")
        counter_c.write_text("0", encoding="utf-8")

        b_cmd = (
            f"{sys.executable} -c \""
            f"from pathlib import Path; p=Path({str(counter_b)!r}); "
            f"i=int(p.read_text()); p.write_text(str(i+1)); print(100.0 + 10.0*i)\""
        )
        c_cmd = (
            f"{sys.executable} -c \""
            f"from pathlib import Path; p=Path({str(counter_c)!r}); "
            f"i=int(p.read_text()); p.write_text(str(i+1)); print((100.0 + 10.0*i)*1.10)\""
        )
        res = run_interleaved_bench(
            baseline_cmd=b_cmd,
            candidate_cmd=c_cmd,
            runs=6,
            order="abba",
            min_effect_pct=2.0,
            direction="maximize",
            repo=self.repo,
            parse_stdout=True,
        )
        self.assertTrue(res["ok"], f"Expected IMPROVED, got: {res}")
        self.assertEqual(res["verdict"], "IMPROVED")
        self.assertEqual(res["metric"], "stdout_value")
        self.assertAlmostEqual(res["comparison"]["effect_pct"], 10.0, places=2)

    def test_validation_and_nonzero_exit_errors(self) -> None:
        with self.assertRaises(ValueError):
            run_interleaved_bench("", "echo 1", runs=5, repo=self.repo)
        with self.assertRaises(ValueError):
            run_interleaved_bench("echo 1", "echo 1", runs=5, order="bogus", repo=self.repo)
        with self.assertRaises(RuntimeError):
            run_interleaved_bench(
                f"{sys.executable} -c 'import sys; sys.exit(1)'",
                f"{sys.executable} -c 'pass'",
                runs=5,
                repo=self.repo,
            )

    def test_bug_audit_repros_same_output_path_and_nan_effect(self) -> None:
        # Repro 1: baseline_out and candidate_out pointing to the same file must raise ValueError
        same_out = self.repo / "same.json"
        with self.assertRaises(ValueError):
            run_interleaved_bench(
                f"{sys.executable} -c 'pass'",
                f"{sys.executable} -c 'pass'",
                runs=5,
                baseline_out=same_out,
                candidate_out=same_out,
                repo=self.repo,
            )

        # Repro 2: non-finite min_effect_pct (NaN/Inf) must raise ValueError
        with self.assertRaises(ValueError):
            run_interleaved_bench(
                f"{sys.executable} -c 'pass'",
                f"{sys.executable} -c 'pass'",
                runs=5,
                min_effect_pct=float("nan"),
                repo=self.repo,
            )


if __name__ == "__main__":
    unittest.main()
