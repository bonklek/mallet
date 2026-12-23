"""Read-only split checks must enforce existing holdout locks."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.eval_splits import check_eval_splits, create_eval_split
from mallet_cli.mcp_server import call_tool


class TestEvalSplitLockCheck(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.state = Path(tmp.name) / "state"
        (self.repo / "data").mkdir(parents=True)
        for i in range(10):
            (self.repo / "data" / f"case-{i}.txt").write_text(f"synthetic item {i}", encoding="utf-8")
        self.split = create_eval_split(self.repo, "holdout", ["data/*.txt"], state_dir=self.state)
        self.lock = self.state / "locks" / "eval-split-holdout-test.lock.json"
        self.manifest = self.state / "evals" / "splits" / "holdout.json"

    def check(self, lock_test: bool = False) -> dict:
        return check_eval_splits(self.repo, "holdout", lock_test=lock_test, state_dir=self.state)

    def cli(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "mallet.py"), "eval", "check-splits",
             "--split-id", "holdout", "--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"],
            capture_output=True, text=True, timeout=20,
        )

    def test_existing_lock_is_checked_without_mutation_on_cli_and_mcp(self) -> None:
        self.assertTrue(self.check(lock_test=True)["ok"])
        locked_bytes = self.lock.read_bytes()
        test_path = self.repo / self.split["splits"]["test"][0]["path"]
        test_path.write_text("a different synthetic item that is not a train duplicate", encoding="utf-8")
        cli = self.cli()
        self.assertEqual(cli.returncode, 1, cli.stdout)
        data = json.loads(cli.stdout)
        self.assertFalse(data["ok"])
        self.assertFalse(data["test_lock_ok"])
        self.assertEqual(data["exact_overlaps"], [])
        self.assertEqual(data["near_duplicate_leaks"], [])
        mcp = call_tool("mallet_eval_check_splits", {
            "repo": str(self.repo), "state_dir": str(self.state), "split_id": "holdout",
        })
        self.assertFalse(mcp["isError"])
        payload = json.loads(mcp["content"][0]["text"])
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["test_lock_ok"])
        self.assertEqual(self.lock.read_bytes(), locked_bytes)

    def test_healthy_locked_split_passes_read_only_check(self) -> None:
        self.assertTrue(self.check(lock_test=True)["ok"])
        before = self.lock.read_bytes()
        res = self.check()
        self.assertTrue(res["ok"])
        self.assertTrue(res["test_lock_ok"])
        self.assertEqual(self.lock.read_bytes(), before)

    def test_missing_expected_lock_is_not_silently_recreated(self) -> None:
        self.assertTrue(self.check(lock_test=True)["ok"])
        manifest_bytes = self.manifest.read_bytes()
        self.lock.unlink()
        for flag in (False, True):
            with self.subTest(lock_test=flag):
                data = self.check(lock_test=flag)
                self.assertFalse(data["ok"])
                self.assertFalse(data["test_lock_ok"])
                self.assertEqual(data["test_lock_id"], "eval-split-holdout-test")
                self.assertFalse(self.lock.exists())
                self.assertEqual(self.manifest.read_bytes(), manifest_bytes)

    def test_unsealed_split_check_does_not_create_lock(self) -> None:
        before = self.manifest.read_bytes()
        data = self.check()
        self.assertTrue(data["ok"])
        self.assertIsNone(data["test_lock_ok"])
        self.assertFalse(self.lock.exists())
        self.assertEqual(self.manifest.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
