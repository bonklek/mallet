"""Regression tests for `mallet next` snapshot mismatch warnings and explicit scope pinning."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
MALLET_CLI = TOOLS_DIR / "mallet.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.git_audit import init_repo, record_audit  # noqa: E402
from mallet_cli.next_action import compute_next_action, determine_next_action  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _run_mallet(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_CLI), *args],
        check=True,
        capture_output=True,
        text=True,
    )


class TestNextScopeAndSnapshot(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-next-scope-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "test@example.com")
        _git(self.repo, "config", "user.name", "Test User")
        (self.repo / ".github" / "workflows").mkdir(parents=True)
        (self.repo / "src").mkdir(parents=True)
        (self.repo / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
        (self.repo / "src" / "search_handler.py").write_text(
            "def search(q: str) -> list[str]:\n    return [q]\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "initial commit")

        # Make ci.yml frequently edited so global churn strongly favors CI
        for idx in range(1, 5):
            (self.repo / ".github" / "workflows" / "ci.yml").write_text(
                f"name: CI v{idx}\n", encoding="utf-8"
            )
            _git(self.repo, "add", ".github/workflows/ci.yml")
            _git(self.repo, "commit", "-m", f"ci tweak {idx}")

        init_repo(self.repo, state_dir=self.state, ambition="high")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_explicit_paths_and_allowed_lenses_bypass_campaign_and_ci(self) -> None:
        # Without scope pinning, high ambition requires a campaign / autocritique
        unpinned = compute_next_action(repo=self.repo, state_dir=self.state, ambition="high")
        self.assertEqual(unpinned["action"], "run_autocritique")
        self.assertIs(determine_next_action, compute_next_action)

        # With --paths + --allowed-lenses via CLI, routes directly to src/search_handler.py
        proc = _run_mallet(
            "next",
            "--repo",
            str(self.repo),
            "--state-dir",
            str(self.state),
            "--ambition",
            "high",
            "--paths",
            "src/search_handler.py",
            "--allowed-lenses",
            "efficiency",
            "a11y-ux",
            "--format",
            "json",
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["action"], "audit_files")
        self.assertEqual(data["lens"], "efficiency")
        self.assertEqual(data["targets"], ["src/search_handler.py"])
        self.assertNotIn(".github/workflows/ci.yml", data["targets"])
        self.assertIn("--lens efficiency", data["recommended_command"])
        self.assertIn("--path src/search_handler.py", data["recommended_command"])
        self.assertEqual(data["details"]["allowed_lenses"], ["efficiency", "a11y-ux"])

    def test_snapshot_mismatch_warning_emitted_and_cleared(self) -> None:
        # Record a worktree audit manifest
        record_audit(
            lens="efficiency",
            files=["src/search_handler.py"],
            mode="pr",
            repo=self.repo,
            state_dir=self.state,
            snapshot="worktree",
        )

        # Running `next` with default `head` snapshot emits snapshot_warning in JSON & text
        proc_json = _run_mallet(
            "next",
            "--repo",
            str(self.repo),
            "--state-dir",
            str(self.state),
            "--paths",
            "src/search_handler.py",
            "--allowed-lenses",
            "efficiency",
            "--format",
            "json",
        )
        data_head = json.loads(proc_json.stdout)
        self.assertEqual(data_head["effective_snapshot"], "head")
        self.assertEqual(data_head["last_audit_snapshot"], "worktree")
        self.assertIn("snapshot_warning", data_head)
        self.assertIn("head", data_head["snapshot_warning"])
        self.assertIn("worktree", data_head["snapshot_warning"])

        proc_text = _run_mallet(
            "next",
            "--repo",
            str(self.repo),
            "--state-dir",
            str(self.state),
            "--paths",
            "src/search_handler.py",
            "--allowed-lenses",
            "efficiency",
            "--format",
            "text",
        )
        self.assertIn("Warning:", proc_text.stdout)
        self.assertIn("worktree", proc_text.stdout)

        # Passing --snapshot worktree clears the mismatch warning
        proc_match = _run_mallet(
            "next",
            "--repo",
            str(self.repo),
            "--state-dir",
            str(self.state),
            "--snapshot",
            "worktree",
            "--paths",
            "src/search_handler.py",
            "--allowed-lenses",
            "efficiency",
            "--format",
            "json",
        )
        data_wt = json.loads(proc_match.stdout)
        self.assertEqual(data_wt["effective_snapshot"], "worktree")
        self.assertEqual(data_wt["last_audit_snapshot"], "worktree")
        self.assertNotIn("snapshot_warning", data_wt)


if __name__ == "__main__":
    unittest.main()
