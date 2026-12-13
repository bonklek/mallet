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
from mallet_cli.verifier_guard import compare_benchmarks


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

    def test_hw_fingerprint_emitted_and_drift_detected_in_compare_benchmarks(self) -> None:
        b_out = self.repo / "hw_base.json"
        c_out = self.repo / "hw_cand.json"
        noop = f"{sys.executable} -c 'pass'"
        res = run_interleaved_bench(
            baseline_cmd=noop,
            candidate_cmd=noop,
            runs=5,
            baseline_out=b_out,
            candidate_out=c_out,
            repo=self.repo,
        )
        self.assertIn("hw_fingerprint", res)
        self.assertEqual(len(res["hw_fingerprint"]["fingerprint_sha256"]), 64)
        self.assertEqual(json.loads(b_out.read_text(encoding="utf-8"))["hw_fingerprint"], res["hw_fingerprint"])
        self.assertEqual(json.loads(c_out.read_text(encoding="utf-8"))["hw_fingerprint"], res["hw_fingerprint"])
        self.assertTrue(res["comparison"]["hw_compatibility"]["compatible"])
        self.assertEqual(res["comparison"]["hw_compatibility"]["severity"], "none")
        self.assertNotIn("warnings", res["comparison"])

        # Soft drift (cpu_model / python_patch) emits warn + warnings[]
        base_fp = {
            "os": "linux",
            "arch": "x86_64",
            "cpu_count": 8,
            "cpu_model": "AMD EPYC 7763",
            "python_version": "3.12.1",
            "python_major_minor": "3.12",
            "python_patch": "1",
            "fingerprint_sha256": "a" * 64,
        }
        soft_fp = dict(base_fp, cpu_model="AMD EPYC 9654", python_patch="4", python_version="3.12.4")
        hard_fp = dict(base_fp, os="darwin", arch="arm64")

        b_file = self.repo / "cmp_b.json"
        c_soft = self.repo / "cmp_soft.json"
        c_hard = self.repo / "cmp_hard.json"
        b_file.write_text(json.dumps({"samples": [100.0, 100.1, 100.2, 99.9, 100.0], "hw_fingerprint": base_fp}), encoding="utf-8")
        c_soft.write_text(json.dumps({"samples": [80.0, 80.1, 80.2, 79.9, 80.0], "hw_fingerprint": soft_fp}), encoding="utf-8")
        c_hard.write_text(json.dumps({"samples": [80.0, 80.1, 80.2, 79.9, 80.0], "hw_fingerprint": hard_fp}), encoding="utf-8")

        cmp_soft = compare_benchmarks(b_file, c_soft, min_runs=5, min_effect_pct=2.0, direction="minimize")
        self.assertTrue(cmp_soft["hw_compatibility"]["compatible"])
        self.assertEqual(cmp_soft["hw_compatibility"]["severity"], "warn")
        self.assertTrue(cmp_soft.get("warnings"))

        cmp_hard = compare_benchmarks(b_file, c_hard, min_runs=5, min_effect_pct=2.0, direction="minimize")
        self.assertFalse(cmp_hard["hw_compatibility"]["compatible"])
        self.assertEqual(cmp_hard["hw_compatibility"]["severity"], "mismatch")
        self.assertTrue(any("mismatch" in w for w in cmp_hard.get("warnings", [])))

        # Legacy payloads without hw_fingerprint remain unaffected
        b_legacy = self.repo / "legacy_b.json"
        c_legacy = self.repo / "legacy_c.json"
        b_legacy.write_text(json.dumps([100.0, 100.1, 100.2, 99.9, 100.0]), encoding="utf-8")
        c_legacy.write_text(json.dumps([80.0, 80.1, 80.2, 79.9, 80.0]), encoding="utf-8")
        cmp_legacy = compare_benchmarks(b_legacy, c_legacy, min_runs=5, min_effect_pct=2.0, direction="minimize")
        self.assertNotIn("hw_compatibility", cmp_legacy)

    def test_bug_audit_bounds_bool_guards_and_non_finite_stdout(self) -> None:
        # 1. Bool, float, and <= 0 bounds rejected in run_interleaved_bench
        noop = f"{sys.executable} -c 'pass'"
        for bad_kwargs in (
            {"runs": 0},
            {"runs": -3},
            {"runs": True},
            {"runs": 5.5},
            {"timeout": 0},
            {"timeout": True},
            {"warmup": -1},
            {"warmup": False},
            {"min_effect_pct": -1.0},
            {"min_effect_pct": float("inf")},
            {"min_effect_pct": True},
        ):
            with self.subTest(bad_kwargs=bad_kwargs):
                with self.assertRaises(ValueError):
                    run_interleaved_bench(noop, noop, repo=self.repo, **bad_kwargs)  # type: ignore[arg-type]

        # None command must raise ValueError (not stringify to "None")
        with self.assertRaises(ValueError):
            run_interleaved_bench(None, noop, runs=5, repo=self.repo)  # type: ignore[arg-type]

        # Non-finite stdout (NaN / inf) rejected cleanly
        for bad_val in ("nan", "inf", "-inf"):
            with self.subTest(bad_stdout=bad_val):
                with self.assertRaises(ValueError):
                    run_interleaved_bench(
                        f'{sys.executable} -c "print({bad_val!r})"',
                        f'{sys.executable} -c "print(1.0)"',
                        runs=1,
                        parse_stdout=True,
                        repo=self.repo,
                    )

    def test_bug_audit_stats_compare_bounds_nan_empty_and_zero_variance(self) -> None:
        b_file = self.repo / "b.json"
        c_file = self.repo / "c.json"

        # 1. Empty arrays with min_runs <= 0 / bool / non-finite min_effect_pct raise ValueError (no StatisticsError!)
        b_file.write_text("[]", encoding="utf-8")
        c_file.write_text("[]", encoding="utf-8")
        for bad_kwargs in (
            {"min_runs": 0},
            {"min_runs": -1},
            {"min_runs": True},
            {"min_effect_pct": float("nan")},
            {"min_effect_pct": float("inf")},
            {"min_effect_pct": -2.0},
            {"min_effect_pct": False},
        ):
            with self.subTest(bad_kwargs=bad_kwargs):
                with self.assertRaises(ValueError):
                    compare_benchmarks(b_file, c_file, **bad_kwargs)  # type: ignore[arg-type]

        # Valid min_runs=5 on empty arrays returns INCONCLUSIVE_NOISE cleanly
        empty_res = compare_benchmarks(b_file, c_file, min_runs=5, min_effect_pct=2.0)
        self.assertFalse(empty_res["ok"])
        self.assertEqual(empty_res["verdict"], "INCONCLUSIVE_NOISE")

        # 2. Non-finite JSON sample values (NaN / Infinity) rejected by _load_samples
        b_file.write_text("[1.0, 2.0, NaN, 4.0, 5.0]", encoding="utf-8")
        c_file.write_text("[1.0, 1.0, 1.0, 1.0, 1.0]", encoding="utf-8")
        with self.assertRaises(ValueError):
            compare_benchmarks(b_file, c_file)

        # 3. Zero-variance constant samples (both unpaired and paired interleaved, plus zero baseline median)
        for interleaved in (False, True):
            # Constant identical -> INCONCLUSIVE_NOISE (no ZeroDivisionError or NaN)
            b_file.write_text(json.dumps({"interleaved": interleaved, "samples": [100.0] * 5}), encoding="utf-8")
            c_file.write_text(json.dumps({"interleaved": interleaved, "samples": [100.0] * 5}), encoding="utf-8")
            same = compare_benchmarks(b_file, c_file, min_runs=5, min_effect_pct=2.0, direction="minimize")
            self.assertFalse(same["ok"])
            self.assertEqual(same["verdict"], "INCONCLUSIVE_NOISE")

            # Constant improved -> IMPROVED
            c_file.write_text(json.dumps({"interleaved": interleaved, "samples": [80.0] * 5}), encoding="utf-8")
            imp = compare_benchmarks(b_file, c_file, min_runs=5, min_effect_pct=2.0, direction="minimize")
            self.assertTrue(imp["ok"])
            self.assertEqual(imp["verdict"], "IMPROVED")

            # Constant regressed -> REGRESSED
            c_file.write_text(json.dumps({"interleaved": interleaved, "samples": [120.0] * 5}), encoding="utf-8")
            reg = compare_benchmarks(b_file, c_file, min_runs=5, min_effect_pct=2.0, direction="minimize")
            self.assertFalse(reg["ok"])
            self.assertEqual(reg["verdict"], "REGRESSED")

        # Zero baseline median with noise_floor consistent with denom=1.0
        b_file.write_text(json.dumps({"interleaved": True, "samples": [0.0] * 5}), encoding="utf-8")
        c_file.write_text(json.dumps({"interleaved": True, "samples": [0.01] * 5}), encoding="utf-8")
        zero_base = compare_benchmarks(b_file, c_file, min_runs=5, min_effect_pct=5.0, direction="maximize")
        self.assertFalse(zero_base["ok"])
        self.assertEqual(zero_base["verdict"], "INCONCLUSIVE_NOISE")
        self.assertAlmostEqual(zero_base["noise_floor"], 0.05, places=6)


if __name__ == "__main__":
    unittest.main()
