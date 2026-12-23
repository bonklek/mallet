"""Tests for persistent Ralph-mode experiment and island ledger (`mallet experiment`)."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"


def run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_BIN), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestExperimentLedger(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "kernel.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "kernel.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)
        run_mallet("init", "--repo", str(self.repo))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_maximize_minimize_plateau_escalation_and_islands(self) -> None:
        self.assertTrue((self.repo / ".mallet" / "experiments").is_dir())

        # 1. Maximize run with plateau_threshold=2
        init_res = json.loads(
            run_mallet(
                "experiment", "init",
                "--run-id", "grind-max",
                "--metric", "throughput_rps",
                "--direction", "maximize",
                "--plateau-threshold", "2",
                "--repo", str(self.repo),
                "--format", "json",
            ).stdout
        )
        self.assertTrue(init_res["ok"])
        self.assertEqual(init_res["path"], ".mallet/experiments/grind-max.json")

        r1 = json.loads(
            run_mallet(
                "experiment", "record", "--run-id", "grind-max",
                "--score", "100.0", "--status", "keep", "--hypothesis", "baseline",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(r1["best_score"], 100.0)
        self.assertEqual(r1["consecutive_non_improving"], 0)
        self.assertEqual(r1["recommended_escalation"], "continue")

        # 2 non-improving -> plateau_triggered + tier1_prior_art
        run_mallet(
            "experiment", "record", "--run-id", "grind-max",
            "--score", "98.0", "--status", "revert", "--repo", str(self.repo),
        )
        r3 = json.loads(
            run_mallet(
                "experiment", "record", "--run-id", "grind-max",
                "--score", "99.0", "--status", "revert", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertTrue(r3["plateau_triggered"])
        self.assertEqual(r3["consecutive_non_improving"], 2)
        self.assertEqual(r3["recommended_escalation"], "tier1_prior_art")

        # 2 more non-improving -> tier2_island_branch
        run_mallet(
            "experiment", "record", "--run-id", "grind-max",
            "--score", "99.5", "--status", "revert", "--repo", str(self.repo),
        )
        r5 = json.loads(
            run_mallet(
                "experiment", "record", "--run-id", "grind-max",
                "--score", "95.0", "--status", "crash", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(r5["recommended_escalation"], "tier2_island_branch")

        # Branch to island 'simd' and achieve new best -> resets streak and tracks per-island best
        r6 = json.loads(
            run_mallet(
                "experiment", "record", "--run-id", "grind-max",
                "--score", "125.0", "--status", "keep",
                "--island", "simd", "--parent-iteration", "1", "--hypothesis", "vectorize inner loop",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(r6["best_score"], 125.0)
        self.assertEqual(r6["consecutive_non_improving"], 0)
        self.assertFalse(r6["plateau_triggered"])
        self.assertEqual(r6["islands"]["main"]["best_score"], 100.0)
        self.assertEqual(r6["islands"]["simd"]["best_score"], 125.0)

        # 2. Minimize run (e.g. remaining_sorry_count)
        run_mallet(
            "experiment", "init",
            "--run-id", "proof-min",
            "--metric", "remaining_sorry_count",
            "--direction", "minimize",
            "--plateau-threshold", "1",
            "--repo", str(self.repo),
        )
        run_mallet(
            "experiment", "record", "--run-id", "proof-min",
            "--score", "5", "--status", "keep", "--repo", str(self.repo),
        )
        m2 = json.loads(
            run_mallet(
                "experiment", "record", "--run-id", "proof-min",
                "--score", "2", "--status", "keep", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(m2["best_score"], 2.0)

        st = json.loads(
            run_mallet("experiment", "status", "--run-id", "grind-max", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(st["total_iterations"], 6)
        self.assertEqual(st["best_score"], 125.0)

    def test_island_local_progress_not_conflated_with_global_and_nan_inf_and_run_id_rejected(self) -> None:
        # Path traversal and slash run_id rejected
        for bad_id in ("../escape", "feat/perf"):
            bad = run_mallet(
                "experiment", "init", "--run-id", bad_id, "--metric", "m", "--direction", "maximize",
                "--repo", str(self.repo), check=False,
            )
            self.assertNotEqual(bad.returncode, 0)

        run_mallet(
            "experiment", "init", "--run-id", "island-iso", "--metric", "score",
            "--direction", "maximize", "--plateau-threshold", "2", "--repo", str(self.repo),
        )
        # Global best on main = 10.0
        run_mallet(
            "experiment", "record", "--run-id", "island-iso",
            "--score", "10.0", "--status", "keep", "--repo", str(self.repo),
        )
        # Non-finite NaN / Inf scores rejected
        for bad_score in ("nan", "inf", "-inf"):
            p = run_mallet(
                "experiment", "record", "--run-id", "island-iso",
                "--score", bad_score, "--status", "keep", "--repo", str(self.repo), check=False,
            )
            self.assertNotEqual(p.returncode, 0)

        # Fork new island improving 1.0 -> 2.0 -> 3.0 (below global 10.0) MUST stay 'continue'!
        for sc in ("1.0", "2.0", "3.0"):
            res = json.loads(
                run_mallet(
                    "experiment", "record", "--run-id", "island-iso",
                    "--score", sc, "--status", "keep", "--island", "alt-arch",
                    "--repo", str(self.repo), "--format", "json",
                ).stdout
            )
            self.assertFalse(res["plateau_triggered"])
            self.assertEqual(res["recommended_escalation"], "continue")
            self.assertEqual(res["best_score"], 10.0)
            self.assertEqual(res["islands"]["alt-arch"]["best_score"], float(sc))

        # No internal *.lock files left inside .mallet/
        lock_files = [p for p in (self.repo / ".mallet").rglob("*.lock")]
        self.assertEqual(lock_files, [])

    def test_multi_island_per_island_plateau_and_experiment_close_lifecycle(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        tests_dir = REPO_ROOT / "tests"
        for p in (str(tools_dir), str(tests_dir)):
            if p not in sys.path:
                sys.path.insert(0, p)

        from mallet_cli.experiment_ledger import (
            close_experiment,
            get_experiment_status,
            init_experiment,
            list_experiments,
            record_experiment,
        )
        from test_schemas import validate_against_schema

        init_res = init_experiment(
            run_id="multi-isl",
            metric="throughput",
            direction="maximize",
            plateau_threshold=2,
            island="island-a",
            repo=self.repo,
        )
        self.assertEqual(init_res["ledger"]["status"], "active")
        self.assertIsNone(init_res["ledger"]["closed_at"])
        self.assertEqual(init_res["ledger"]["stalled_islands"], [])

        # Baseline + 2 non-improving iterations on island-a -> island-a plateaus
        record_experiment("multi-isl", score=10.0, status="keep", island="island-a", repo=self.repo)
        record_experiment("multi-isl", score=9.0, status="revert", island="island-a", repo=self.repo)
        r_a_stall = record_experiment("multi-isl", score=9.5, status="revert", island="island-a", repo=self.repo)
        self.assertTrue(r_a_stall["islands"]["island-a"]["plateau_triggered"])
        self.assertEqual(r_a_stall["islands"]["island-a"]["recommended_escalation"], "tier1_prior_art")
        self.assertTrue(r_a_stall["plateau_triggered"])
        self.assertEqual(r_a_stall["stalled_islands"], ["island-a"])

        # Improve on island-b (5.0 -> 8.0, still below global 10.0) ->
        # island-a MUST stay plateaued, top-level stays 'continue', and improved_island=True while improved=False
        record_experiment("multi-isl", score=5.0, status="keep", island="island-b", repo=self.repo)
        r_b_imp = record_experiment("multi-isl", score=8.0, status="keep", island="island-b", repo=self.repo)
        self.assertFalse(r_b_imp["iteration"]["improved"])
        self.assertTrue(r_b_imp["iteration"]["improved_island"])
        self.assertTrue(r_b_imp["islands"]["island-a"]["plateau_triggered"])
        self.assertEqual(r_b_imp["islands"]["island-a"]["recommended_escalation"], "tier1_prior_art")
        self.assertFalse(r_b_imp["islands"]["island-b"]["plateau_triggered"])
        self.assertEqual(r_b_imp["islands"]["island-b"]["recommended_escalation"], "continue")
        self.assertFalse(r_b_imp["plateau_triggered"])
        self.assertEqual(r_b_imp["recommended_escalation"], "continue")
        self.assertEqual(r_b_imp["stalled_islands"], ["island-a"])

        # Stall island-b as well -> all islands plateaued -> top-level plateau_triggered=True
        record_experiment("multi-isl", score=7.0, status="revert", island="island-b", repo=self.repo)
        r_all_stall = record_experiment("multi-isl", score=7.5, status="revert", island="island-b", repo=self.repo)
        self.assertTrue(r_all_stall["islands"]["island-b"]["plateau_triggered"])
        self.assertTrue(r_all_stall["plateau_triggered"])
        self.assertEqual(r_all_stall["recommended_escalation"], "tier1_prior_art")
        self.assertEqual(r_all_stall["stalled_islands"], ["island-a", "island-b"])

        # Close experiment -> transitions to completed, schema-valid, blocks further records
        closed = close_experiment(
            "multi-isl",
            status="completed",
            reason="Reached target throughput",
            repo=self.repo,
        )
        self.assertTrue(closed["ok"])
        self.assertEqual(closed["status"], "completed")
        self.assertIsNotNone(closed["closed_at"])
        self.assertEqual(closed["close_reason"], "Reached target throughput")

        schema = json.loads((REPO_ROOT / "schemas" / "experiment-ledger.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_against_schema(closed["ledger"], schema), [])

        st = get_experiment_status("multi-isl", repo=self.repo)
        self.assertEqual(st["status"], "completed")
        self.assertEqual(st["stalled_islands"], ["island-a", "island-b"])
        listed = {e["run_id"]: e for e in list_experiments(repo=self.repo)}
        self.assertEqual(listed["multi-isl"]["status"], "completed")

        # status_filter on list_experiments separates active vs completed runs
        init_experiment(run_id="still-active", metric="m", direction="maximize", repo=self.repo)
        active_ids = [e["run_id"] for e in list_experiments(repo=self.repo, status_filter="active")]
        completed_ids = [e["run_id"] for e in list_experiments(repo=self.repo, status_filter="completed")]
        self.assertEqual(active_ids, ["still-active"])
        self.assertEqual(completed_ids, ["multi-isl"])
        with self.assertRaises(ValueError):
            list_experiments(repo=self.repo, status_filter="bogus")

        with self.assertRaises(ValueError):
            record_experiment("multi-isl", score=99.0, status="keep", island="island-b", repo=self.repo)

    def test_summarize_experiment_leaderboard_and_markdown(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import (
            init_experiment,
            record_experiment,
            summarize_experiment,
        )

        init_experiment(
            run_id="summary-run",
            metric="latency_ms",
            direction="minimize",
            plateau_threshold=2,
            island="main",
            repo=self.repo,
        )
        record_experiment(
            "summary-run", score=50.0, status="keep", island="main",
            hypothesis="baseline", repo=self.repo,
        )
        record_experiment(
            "summary-run", score=52.0, status="revert", island="main",
            hypothesis="bad cache", repo=self.repo,
        )
        record_experiment(
            "summary-run", score=40.0, status="keep", island="simd",
            hypothesis="vectorize inner loop", repo=self.repo,
        )
        record_experiment(
            "summary-run", score=32.0, status="keep", island="simd",
            hypothesis="fuse passes", repo=self.repo,
        )

        summary = summarize_experiment("summary-run", repo=self.repo)
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["run_id"], "summary-run")
        self.assertEqual(summary["total_iterations"], 4)
        self.assertEqual(summary["kept_iterations"], 3)
        self.assertEqual(summary["reverted_iterations"], 1)
        self.assertEqual(summary["best_score"], 32.0)

        # Minimize direction -> simd (32.0) ranked ahead of main (50.0)
        self.assertEqual([row["island"] for row in summary["islands_leaderboard"]], ["simd", "main"])
        self.assertEqual(summary["islands_leaderboard"][0]["best_score"], 32.0)
        self.assertEqual(len(summary["winning_iterations"]), 3)

        md = summary["markdown"]
        self.assertIn("### Mallet Experiment Summary: `summary-run`", md)
        self.assertIn("| Island | Iterations | Best Score | Best Commit | Plateau | Escalation |", md)
        self.assertIn("| `simd` | 2 | 32.0 |", md)
        self.assertIn("| `main` | 2 | 50.0 |", md)
        self.assertIn("vectorize inner loop", md)
        self.assertIn("fuse passes", md)

    def test_compare_islands_maximize_and_minimize(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import (
            compare_islands,
            init_experiment,
            record_experiment,
        )

        # Minimize experiment: lower score wins
        init_experiment("diff-min", metric="latency_ms", direction="minimize", island="main", repo=self.repo)
        record_experiment("diff-min", score=50.0, status="keep", island="main", hypothesis="base", repo=self.repo)
        record_experiment("diff-min", score=30.0, status="keep", island="simd", hypothesis="avx2", repo=self.repo)

        d_min = compare_islands("diff-min", "main", "simd", repo=self.repo)
        self.assertTrue(d_min["ok"])
        self.assertEqual(d_min["winner"], "simd")
        self.assertEqual(d_min["delta"], -20.0)
        self.assertEqual(d_min["winning_hypotheses"]["main"], "base")
        self.assertEqual(d_min["winning_hypotheses"]["simd"], "avx2")
        self.assertIn("main", d_min["winning_commits"])
        self.assertIn("simd", d_min["winning_commits"])

        # Maximize experiment: higher score wins
        init_experiment("diff-max", metric="rps", direction="maximize", island="main", repo=self.repo)
        record_experiment("diff-max", score=200.0, status="keep", island="main", hypothesis="pool", repo=self.repo)
        record_experiment("diff-max", score=150.0, status="keep", island="alt", hypothesis="async", repo=self.repo)

        d_max = compare_islands("diff-max", "main", "alt", repo=self.repo)
        self.assertEqual(d_max["winner"], "main")
        self.assertEqual(d_max["delta"], -50.0)

        # Missing island raises ValueError
        with self.assertRaises(ValueError):
            compare_islands("diff-max", "main", "nonexistent", repo=self.repo)

    def test_bug_audit_repros_bool_score_and_whitespace_island(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import init_experiment, record_experiment

        init_experiment("repro-exp", metric="score", direction="maximize", island="main", repo=self.repo)

        # Repro 1: bool score must be rejected (in Python isinstance(True, int) is True!)
        with self.assertRaises(ValueError):
            record_experiment("repro-exp", score=True, status="keep", repo=self.repo)  # type: ignore[arg-type]

        # Repro 2: whitespace-only island="   " must fall back to default_island ("main"), NOT create "" island
        res = record_experiment("repro-exp", score=12.0, status="keep", island="   ", repo=self.repo)
        self.assertEqual(res["iteration"]["island"], "main")
        self.assertNotIn("", res["islands"])
        self.assertIn("main", res["islands"])

    def test_plateau_ties_revert_better_score_and_win_reset(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import init_experiment, record_experiment

        # Maximize: tie and revert-with-higher-score must NOT improve; strict win resets streak
        init_experiment("tie-max", metric="rps", direction="maximize", plateau_threshold=2, repo=self.repo)
        r1 = record_experiment("tie-max", score=100.0, status="keep", repo=self.repo)
        self.assertEqual(r1["best_score"], 100.0)
        self.assertEqual(r1["consecutive_non_improving"], 0)

        # Equal-value tie increments plateau streak
        r2 = record_experiment("tie-max", score=100.0, status="keep", repo=self.repo)
        self.assertFalse(r2["iteration"]["improved"])
        self.assertEqual(r2["consecutive_non_improving"], 1)
        self.assertFalse(r2["plateau_triggered"])

        # Revert with strictly higher numeric score must NOT update best_score and triggers tier1 plateau
        r3 = record_experiment("tie-max", score=999.0, status="revert", repo=self.repo)
        self.assertEqual(r3["best_score"], 100.0)
        self.assertEqual(r3["consecutive_non_improving"], 2)
        self.assertTrue(r3["plateau_triggered"])
        self.assertEqual(r3["recommended_escalation"], "tier1_prior_art")

        # Strict win resets streak, plateau flag, and escalation
        r4 = record_experiment("tie-max", score=101.0, status="keep", repo=self.repo)
        self.assertTrue(r4["iteration"]["improved"])
        self.assertEqual(r4["best_score"], 101.0)
        self.assertEqual(r4["consecutive_non_improving"], 0)
        self.assertFalse(r4["plateau_triggered"])
        self.assertEqual(r4["recommended_escalation"], "continue")

        # Minimize: equal-value tie and crash-with-lower-score do NOT improve; reaches tier3_stop_and_log
        init_experiment("tie-min", metric="latency_ms", direction="minimize", plateau_threshold=1, repo=self.repo)
        record_experiment("tie-min", score=50.0, status="keep", repo=self.repo)
        m2 = record_experiment("tie-min", score=50.0, status="keep", repo=self.repo)
        self.assertEqual(m2["best_score"], 50.0)
        self.assertEqual(m2["recommended_escalation"], "tier1_prior_art")
        m3 = record_experiment("tie-min", score=10.0, status="crash", repo=self.repo)
        self.assertEqual(m3["best_score"], 50.0)
        self.assertEqual(m3["recommended_escalation"], "tier2_island_branch")
        m4 = record_experiment("tie-min", score=50.0, status="keep", repo=self.repo)
        self.assertEqual(m4["recommended_escalation"], "tier3_stop_and_log")

    def test_non_finite_corrupted_ledger_bool_threshold_and_parent_iteration_guards(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import (
            _write_ledger,
            compare_islands,
            get_experiment_status,
            init_experiment,
            record_experiment,
            summarize_experiment,
        )

        # Reject bool, float, zero, and negative plateau_threshold
        for bad_thresh in (True, False, 0, -3, 2.5):
            with self.assertRaises(ValueError):
                init_experiment(
                    "bad-thresh",
                    metric="score",
                    direction="maximize",
                    plateau_threshold=bad_thresh,  # type: ignore[arg-type]
                    repo=self.repo,
                )

        init_experiment("guard-run", metric="score", direction="maximize", plateau_threshold=2, repo=self.repo)
        record_experiment("guard-run", score=10.0, status="keep", island="main", repo=self.repo)
        record_experiment("guard-run", score=12.0, status="keep", island="alt", repo=self.repo)

        # Reject invalid parent_iteration (bool, <= 0, or >= current iteration)
        for bad_parent in (True, 0, -1, 3, 99):
            with self.assertRaises(ValueError):
                record_experiment(
                    "guard-run",
                    score=15.0,
                    status="keep",
                    parent_iteration=bad_parent,  # type: ignore[arg-type]
                    repo=self.repo,
                )

        # _write_ledger must strictly forbid NaN / Infinity (allow_nan=False)
        ledger_path = self.repo / ".mallet" / "experiments" / "guard-run.json"
        with self.assertRaises(ValueError):
            _write_ledger(ledger_path, {"best_score": float("nan")})
        with self.assertRaises(ValueError):
            _write_ledger(ledger_path, {"best_score": math.inf})

        # Corrupted ledger with NaN best_score on disk must fail loudly across read/write APIs
        corrupt = json.loads(ledger_path.read_text(encoding="utf-8"))
        corrupt["islands"]["main"]["best_score"] = float("nan")
        ledger_path.write_text(json.dumps(corrupt, allow_nan=True), encoding="utf-8")

        with self.assertRaises(ValueError):
            record_experiment("guard-run", score=20.0, status="keep", repo=self.repo)
        with self.assertRaises(ValueError):
            get_experiment_status("guard-run", repo=self.repo)
        with self.assertRaises(ValueError):
            summarize_experiment("guard-run", repo=self.repo)
        with self.assertRaises(ValueError):
            compare_islands("guard-run", "main", "alt", repo=self.repo)

    def test_run_id_path_traversal_and_normalization_across_all_ops(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import (
            close_experiment,
            compare_islands,
            get_experiment_status,
            init_experiment,
            record_experiment,
            summarize_experiment,
        )

        for bad_id in ("../../evil", "../escape", "/tmp/evil", "a/b", ".", "..", "", "  padded-run  "):
            with self.assertRaises(ValueError):
                init_experiment(bad_id, metric="m", direction="maximize", repo=self.repo)
            with self.assertRaises(ValueError):
                record_experiment(bad_id, score=1.0, status="keep", repo=self.repo)
            with self.assertRaises(ValueError):
                close_experiment(bad_id, repo=self.repo)
            with self.assertRaises(ValueError):
                get_experiment_status(bad_id, repo=self.repo)
            with self.assertRaises(ValueError):
                summarize_experiment(bad_id, repo=self.repo)
            with self.assertRaises(ValueError):
                compare_islands(bad_id, "main", "alt", repo=self.repo)

        # Valid run_id succeeds and round-trips consistently
        init_res = init_experiment("clean-run", metric="m", direction="maximize", repo=self.repo)
        self.assertEqual(init_res["run_id"], "clean-run")
        self.assertEqual(init_res["ledger"]["run_id"], "clean-run")
        rec_res = record_experiment("clean-run", score=42.0, status="keep", repo=self.repo)
        self.assertEqual(rec_res["run_id"], "clean-run")

    def test_concurrent_record_experiment_write_safety(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import (
            get_experiment_status,
            init_experiment,
            record_experiment,
        )

        init_experiment("concurrent-run", metric="rps", direction="maximize", plateau_threshold=10, repo=self.repo)
        scores = [10.0 * i for i in range(1, 9)]

        def _worker(sc: float) -> dict[str, object]:
            return record_experiment(
                "concurrent-run",
                score=sc,
                status="keep",
                commit_sha="deadbeef",
                hypothesis=f"score-{sc}",
                repo=self.repo,
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_worker, scores))

        self.assertEqual(len(results), 8)
        st = get_experiment_status("concurrent-run", repo=self.repo)
        self.assertEqual(st["total_iterations"], 8)
        self.assertEqual(st["best_score"], 80.0)

        ledger_path = self.repo / ".mallet" / "experiments" / "concurrent-run.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual([it["iteration"] for it in ledger["iterations"]], list(range(1, 9)))
        self.assertEqual(sorted(it["score"] for it in ledger["iterations"]), scores)
        self.assertEqual(list((self.repo / ".mallet").rglob("*.lock")), [])

    def test_failed_gates_and_closest_rejected_separate_from_incumbent(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.experiment_ledger import (
            init_experiment,
            record_experiment,
            summarize_experiment,
        )

        init_experiment("gate-sep", metric="val_shortfall", direction="minimize", repo=self.repo)

        # Control: non-empty failed_gates cannot promote a candidate via status="keep"
        with self.assertRaises(ValueError):
            record_experiment(
                "gate-sep",
                score=0.0,
                status="keep",
                commit_sha="bad00000",
                failed_gates=["test_accuracy"],
                repo=self.repo,
            )

        # Control: invalid failed_gates types/entries are rejected
        with self.assertRaises(ValueError):
            record_experiment("gate-sep", score=0.0, status="revert", failed_gates="test_accuracy", repo=self.repo)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            record_experiment("gate-sep", score=0.0, status="revert", failed_gates=["   "], repo=self.repo)

        # Four-row synthetic parser case: all tie at validation shortfall 0, only Streaming qualifies
        record_experiment(
            "gate-sep",
            score=0.0,
            status="revert",
            commit_sha="fast1111",
            hypothesis="Fast parser",
            failed_gates=["test_accuracy"],
            repo=self.repo,
        )
        record_experiment(
            "gate-sep",
            score=0.0,
            status="revert",
            commit_sha="comp2222",
            hypothesis="Compact parser",
            failed_gates=["format", "format"],
            repo=self.repo,
        )
        record_experiment(
            "gate-sep",
            score=0.0,
            status="revert",
            commit_sha="cach3333",
            hypothesis="Cached parser",
            failed_gates=["package_size_lt_64kib"],
            repo=self.repo,
        )

        before_keep = summarize_experiment("gate-sep", repo=self.repo)
        self.assertIsNone(before_keep["best_score"])
        self.assertIsNone(before_keep["last_verified_incumbent"])
        self.assertIsNotNone(before_keep["closest_rejected_candidate"])
        self.assertEqual(before_keep["closest_rejected_candidate"]["commit"], "fast1111")
        self.assertEqual(before_keep["closest_rejected_candidate"]["failed_gates"], ["test_accuracy"])
        self.assertIn("Closest rejected candidate", before_keep["markdown"])
        self.assertIn("`test_accuracy`", before_keep["markdown"])

        # Promote only the qualifying candidate after all gates pass
        record_experiment(
            "gate-sep",
            score=0.0,
            status="keep",
            commit_sha="strm4444",
            hypothesis="Streaming parser",
            failed_gates=[],
            repo=self.repo,
        )
        after_keep = summarize_experiment("gate-sep", repo=self.repo)
        self.assertEqual(after_keep["best_score"], 0.0)
        self.assertEqual(after_keep["last_verified_incumbent"]["commit"], "strm4444")
        self.assertEqual(after_keep["last_verified_incumbent"]["hypothesis"], "Streaming parser")
        self.assertEqual(after_keep["closest_rejected_candidate"]["commit"], "fast1111")
        self.assertEqual(after_keep["closest_rejected_candidate"]["failed_gates"], ["test_accuracy"])


if __name__ == "__main__":
    unittest.main()
