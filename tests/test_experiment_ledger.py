"""Tests for persistent Ralph-mode experiment and island ledger (`mallet experiment`)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
