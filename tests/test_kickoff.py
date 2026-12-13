"""Unit and dogfood tests for one-command repository kickoff (`mallet kickoff`)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.kickoff import run_kickoff


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc


def _make_git_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "README.md").write_text("# Demo CLI\n\nQuickstart with argparse.\n", encoding="utf-8")
    (repo / "src" / "cli.py").write_text("import argparse\ndef main():\n    return 0\n", encoding="utf-8")
    (repo / "tests" / "test_cli.py").write_text("from src.cli import main\nassert main() == 0\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo


class TestKickoff(unittest.TestCase):
    def test_fresh_repo_zero_pollution_and_second_run_already_initialized(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "ext-state"

            # First kickoff auto-initializes external state_dir and leaves repo git status 100% clean
            res1 = run_kickoff(repo, ambition="high", state_dir=state_dir)
            self.assertTrue(res1["initialized"])
            self.assertTrue((state_dir / "config.json").is_file())
            self.assertTrue((state_dir / "graph" / "index.json").is_file())
            self.assertTrue(res1["doctor"]["ok"])
            self.assertEqual(res1["doctor"]["failed_checks"], [])
            self.assertGreaterEqual(res1["repo_graph"]["file_count"], 2)
            self.assertGreaterEqual(len(res1["top_resources"]), 1)
            self.assertLessEqual(len(res1["top_resources"]), 3)
            self.assertLessEqual(len(res1["top_areas"]), 3)
            self.assertIn("allocation", res1["portfolio"])
            self.assertIn("action", res1["next_action"])

            # Target repo working tree must remain completely clean
            status = _git(repo, "status", "--porcelain").stdout.strip()
            self.assertEqual(status, "")

            # Second kickoff on already-initialized state_dir sets initialized=False
            res2 = run_kickoff(repo, ambition="high", state_dir=state_dir)
            self.assertFalse(res2["initialized"])
            self.assertTrue(res2["doctor"]["ok"])

    def test_minimal_non_git_directory_does_not_crash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "plain-dir"
            state_dir = Path(td) / "state"
            repo.mkdir()
            (repo / "README.md").write_text("# Plain\n", encoding="utf-8")
            (repo / "main.py").write_text("print('hi')\n", encoding="utf-8")

            res = run_kickoff(repo, state_dir=state_dir)
            self.assertTrue(res["initialized"])
            self.assertIn("action", res["next_action"])
            self.assertEqual(res["repo_graph"]["file_count"], 1)

    def test_dogfood_mallet_repo_with_temp_state_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "mallet-kickoff-state"
            res = run_kickoff(REPO_ROOT, state_dir=state_dir)
            self.assertTrue(res["initialized"])
            self.assertTrue(res["doctor"]["ok"])
            self.assertGreater(res["repo_graph"]["file_count"], 30)
            self.assertEqual(len(res["top_resources"]), 3)
            self.assertGreaterEqual(len(res["top_areas"]), 1)
            alloc = res["portfolio"]["allocation"]
            self.assertAlmostEqual(
                alloc["exploit_pct"] + alloc["explore_pct"] + alloc["compound_pct"],
                100.0,
                places=2,
            )

    def test_kickoff_with_goal_template_initializes_goal_contract(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "ext-state"

            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "tools" / "mallet.py"),
                    "kickoff",
                    "--goal-template",
                    "sub-700-loc",
                    "--repo",
                    str(repo),
                    "--state-dir",
                    str(state_dir),
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            data = json.loads(proc.stdout)
            self.assertIn("goal", data)
            self.assertEqual(data["goal"]["goal_id"], "goal-sub-700-loc")
            self.assertEqual(data["goal"]["template_id"], "sub-700-loc")
            self.assertEqual(data["goal"]["status"], "active")
            self.assertEqual(data["goal"]["criteria_count"], 2)
            self.assertTrue((state_dir / "orchestrator" / "goal.json").is_file())


if __name__ == "__main__":
    unittest.main()
