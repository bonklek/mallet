"""Native regression tests for eval suite verifier-lock enforcement."""
from __future__ import annotations

import shlex
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.eval_registry import register_eval_suite
from mallet_cli.eval_runner import run_eval_suites
from mallet_cli.verifier_guard import create_lock


class TestEvalRunLocks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.state = Path(self.tmp.name) / "state"
        self.repo.mkdir()
        self.state.mkdir()
        self.oracle = self.repo / "oracle.py"
        self.oracle.write_text("from pathlib import Path; Path('executed').touch()\n")

    def register(self, eval_id, command, lock_id="suite-lock"):
        register_eval_suite(
            self.repo, eval_id=eval_id, kind="deterministic-code", category="correctness",
            primary_metric="pass_rate", command=command, lock_id=lock_id, state_dir=self.state,
        )

    def run_suite(self, eval_id):
        return run_eval_suites(self.repo, self.state, suite_ids=[eval_id], record=True)

    def test_missing_or_modified_lock_blocks_execution(self):
        self.register("suite-locked", "python3 oracle.py")
        self.assertFalse(self.run_suite("suite-locked")["passed"], "missing lock must fail closed")
        self.assertFalse((self.repo / "executed").exists())
        create_lock("suite-lock", ["oracle.py"], repo=self.repo, state_dir=self.state)
        self.assertTrue(self.run_suite("suite-locked")["passed"])
        (self.repo / "executed").unlink()
        self.oracle.write_text("from pathlib import Path; Path('executed').touch() # changed\n")
        changed = self.run_suite("suite-locked")
        self.assertFalse(changed["passed"])
        self.assertFalse((self.repo / "executed").exists())
        self.assertIn("lock", changed["results"][0]["stderr_tail"].lower())

    def test_postflight_detects_mutation_with_zero_exit(self):
        create_lock("suite-lock", ["oracle.py"], repo=self.repo, state_dir=self.state)
        self.register("suite-mutates", "python3 -c 'from pathlib import Path; Path(\"oracle.py\").write_text(\"changed\")'")
        result = self.run_suite("suite-mutates")
        self.assertFalse(result["passed"])
        self.assertEqual(self.oracle.read_text(), "changed")
        self.assertIn("lock", result["results"][0]["stderr_tail"].lower())

    def test_postflight_detects_lock_rewrite(self):
        create_lock("suite-lock", ["oracle.py"], repo=self.repo, state_dir=self.state)
        lockfile = self.state / "locks" / "suite-lock.lock.json"
        # Rewrite a synthetic lock with equivalent JSON, so file checks still succeed.
        command = "python3 -c " + shlex.quote(
            f"from pathlib import Path; p = Path({str(lockfile)!r}); p.write_text(p.read_text() + '\\n')"
        )
        self.register("suite-rewrites-lock", command)
        result = self.run_suite("suite-rewrites-lock")
        self.assertFalse(result["passed"])
        self.assertIn("lock", result["results"][0]["stderr_tail"].lower())

    def test_unlocked_suite_retains_behavior(self):
        self.register("suite-unlocked", "python3 oracle.py", lock_id="")
        self.assertTrue(self.run_suite("suite-unlocked")["passed"])
        self.assertTrue((self.repo / "executed").exists())


if __name__ == "__main__":
    unittest.main()
