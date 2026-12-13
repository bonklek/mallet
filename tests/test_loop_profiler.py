"""Unit and dogfood benchmark tests for inner-loop profiling and graph-impact verification."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.loop_profiler import profile_loop, verify_changed
from mallet_cli.playbooks import add_playbook


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


class TestLoopProfiler(unittest.TestCase):
    def test_profile_loop_computes_p50_p95_and_bottleneck(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            fast_cmd = f"{sys.executable} -c \"print('fast')\""
            slow_cmd = f"{sys.executable} -c \"import time; time.sleep(0.08)\""

            res = profile_loop(repo, commands=[fast_cmd, slow_cmd], runs=3, timeout=30)
            self.assertEqual(res["command_count"], 2)
            self.assertEqual(res["runs"], 3)
            self.assertEqual(res["bottleneck_command"], slow_cmd)
            self.assertGreater(res["bottleneck_share_pct"], 50.0)
            self.assertGreater(res["total_p50_sec"], 0.05)

            for item in res["commands"]:
                self.assertEqual(item["ok_rate"], 1.0)
                self.assertLessEqual(item["min_sec"], item["p50_sec"])
                self.assertLessEqual(item["p50_sec"], item["p95_sec"])
                self.assertLessEqual(item["p95_sec"], item["max_sec"])

            with self.assertRaises(ValueError):
                profile_loop(repo, commands=[fast_cmd], runs=0)
            with self.assertRaises(ValueError):
                profile_loop(repo, commands=[fast_cmd], timeout=0)

    def test_verify_changed_dry_run_and_catches_injected_regression(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            repo.mkdir()
            _git(repo, "init")
            _git(repo, "config", "user.email", "test@example.com")
            _git(repo, "config", "user.name", "Test User")

            (repo / "src").mkdir()
            (repo / "tests").mkdir()
            (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
            (repo / "src" / "math_ops.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
            (repo / "tests" / "test_math_ops.py").write_text(
                "import unittest\n"
                "from src.math_ops import double\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_double(self):\n"
                "        self.assertEqual(double(3), 6)\n",
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "initial")

            add_playbook(
                repo,
                playbook_id="py-lint-stub",
                title="Python stub check",
                command=f"{sys.executable} -c \"print('pb-ok')\"",
                applies_to=["src/**/*.py"],
                state_dir=state_dir,
            )

            # Edit src/math_ops.py cleanly (still passes)
            (repo / "src" / "math_ops.py").write_text("def double(x):\n    return x + x\n", encoding="utf-8")

            dry = verify_changed(repo, dry_run=True, state_dir=state_dir)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["changed_files"], ["src/math_ops.py"])
            self.assertEqual(dry["selected_tests"], ["tests/test_math_ops.py"])
            self.assertEqual(dry["selected_playbooks"], ["py-lint-stub"])
            self.assertEqual(dry["steps"], [])

            passing = verify_changed(repo, dry_run=False, state_dir=state_dir)
            self.assertTrue(passing["ok"], f"Unexpected failure: {passing}")
            step_names = [s["name"] for s in passing["steps"]]
            self.assertIn("playbook:py-lint-stub", step_names)
            self.assertIn("unittest", step_names)

            # Inject regression into src/math_ops.py -> verify_changed catches it!
            (repo / "src" / "math_ops.py").write_text("def double(x):\n    return x * 3\n", encoding="utf-8")
            failing = verify_changed(repo, dry_run=False, state_dir=state_dir)
            self.assertFalse(failing["ok"])
            unittest_step = next(s for s in failing["steps"] if s["name"] == "unittest")
            self.assertFalse(unittest_step["ok"])
            self.assertNotEqual(unittest_step["returncode"], 0)

    def test_dogfood_mallet_redact_verify_changed_is_fast(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "dogfood-state"
            res = verify_changed(
                REPO_ROOT,
                files=["tools/mallet_cli/redact.py"],
                run_playbooks=False,
                check_locks=False,
                dry_run=False,
                state_dir=state_dir,
            )
            self.assertTrue(res["ok"], f"Dogfood verify_changed failed: {res}")
            self.assertIn("tests/test_redact.py", res["selected_tests"])
            self.assertLessEqual(len(res["selected_tests"]), 12)
            self.assertLessEqual(res["duration_sec"], 20.0)


if __name__ == "__main__":
    unittest.main()
