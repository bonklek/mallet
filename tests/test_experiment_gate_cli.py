"""The shipped experiment CLI must preserve structured constraint failures."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestExperimentGateCli(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.state = Path(tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.run_cli("init", "--repo", str(self.repo), "--state-dir", str(self.state))
        self.run_cli("experiment", "init", "--run-id", "synthetic", "--metric", "accuracy", "--direction", "maximize")

    def run_cli(self, *args: str, check: bool = True, format: str = "json") -> subprocess.CompletedProcess[str]:
        common = [] if args[0] == "init" else ["--repo", str(self.repo), "--state-dir", str(self.state)]
        return subprocess.run([sys.executable, str(ROOT / "tools" / "mallet.py"), *args, *common, "--format", format],
                              capture_output=True, text=True, timeout=20, check=check)

    def record(self, status: str, score: str, *extra: str, check: bool = True, format: str = "json"):
        return self.run_cli("experiment", "record", "--run-id", "synthetic", "--score", score, "--status", status,
                            *extra, check=check, format=format)

    def test_rejected_gates_round_trip_to_existing_summary(self) -> None:
        kept = json.loads(self.record("keep", "0.8", "--commit", "synthetic-incumbent").stdout)
        self.assertEqual(kept["best_score"], 0.8)
        rejected = json.loads(self.record("revert", "0.95", "--commit", "synthetic-rejected",
                                          "--failed-gate", "heldout_accuracy",
                                          "--failed-gate", "format",
                                          "--failed-gate", "heldout_accuracy").stdout)
        self.assertEqual(rejected["iteration"]["failed_gates"], ["heldout_accuracy", "format"])
        summary = json.loads(self.run_cli("experiment", "summary", "--run-id", "synthetic").stdout)
        self.assertEqual(summary["last_verified_incumbent"]["commit"], "synthetic-incumbent")
        self.assertEqual(summary["closest_rejected_candidate"]["failed_gates"], ["heldout_accuracy", "format"])
        text = self.record("revert", "0.9", "--failed-gate", "package_size", format="text").stdout
        self.assertIn("failed gates: package_size", text)

    def test_existing_keep_guard_and_blank_validation_apply_to_cli(self) -> None:
        kept = self.record("keep", "0.8")
        self.assertEqual(kept.returncode, 0)
        forbidden = self.record("keep", "1", "--failed-gate", "heldout_accuracy", check=False)
        self.assertNotEqual(forbidden.returncode, 0)
        self.assertIn("Cannot record status='keep' with non-empty failed_gates", forbidden.stderr)
        blank = self.record("revert", "0.9", "--failed-gate", "   ", check=False)
        self.assertNotEqual(blank.returncode, 0)
        self.assertIn("failed_gates entries must be non-empty strings", blank.stderr)
        status = json.loads(self.run_cli("experiment", "status", "--run-id", "synthetic").stdout)
        self.assertEqual(status["best_score"], 0.8)
        self.assertEqual(status["total_iterations"], 1)


if __name__ == "__main__":
    unittest.main()
