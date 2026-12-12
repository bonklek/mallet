"""Tests for high-ambition `mallet campaign` and `mallet next --ambition high` routing."""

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


class TestCampaignAndHighAmbition(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "core.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)
        self.common = ["--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"]
        run_mallet("init", *self.common)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_campaign_lifecycle_and_high_ambition_next_routing(self) -> None:
        self.assertTrue((self.state / "campaigns").is_dir())

        # 1. With NO active campaign and NO P0/major issue, --ambition high routes to run_autocritique!
        nxt0 = json.loads(run_mallet("next", "--ambition", "high", *self.common).stdout)
        self.assertEqual(nxt0["action"], "run_autocritique")
        self.assertEqual(nxt0["lens"], "autocritique")

        # Standard ambition still routes to audit_files (backwards compatible)
        nxt_std = json.loads(run_mallet("next", "--ambition", "standard", *self.common).stdout)
        self.assertEqual(nxt_std["action"], "audit_files")

        # 2. Initialize a high-ambition campaign + 2 milestones
        c_init = json.loads(
            run_mallet(
                "campaign", "init",
                "--campaign-id", "camp-perf-10x",
                "--title", "10x Startup Latency Reduction",
                "--area", "Cold-start module import graph",
                "--north-star", "Cold start < 50ms (from 500ms)",
                "--impact-tier", "breakthrough",
                "--blast-radius", "repo",
                "--lenses", "efficiency", "architecture",
                "--target-paths", "src/",
                *self.common,
            ).stdout
        )
        self.assertTrue(c_init["ok"])

        m0 = json.loads(
            run_mallet(
                "campaign", "add-milestone",
                "--campaign-id", "camp-perf-10x",
                "--title", "Profile and lazy-load heavy imports",
                "--lens", "efficiency",
                "--verify-cmd", "python3 bench/startup.py",
                *self.common,
            ).stdout
        )
        self.assertEqual(m0["milestone"]["index"], 0)
        run_mallet(
            "campaign", "add-milestone",
            "--campaign-id", "camp-perf-10x",
            "--title", "Eliminate cyclic module graph",
            "--lens", "architecture",
            *self.common,
        )

        # 3. --ambition high now prioritizes advance_campaign on milestone #0!
        nxt1 = json.loads(run_mallet("next", "--ambition", "high", *self.common).stdout)
        self.assertEqual(nxt1["action"], "advance_campaign")
        self.assertEqual(nxt1["lens"], "efficiency")
        self.assertEqual(nxt1["targets"], ["camp-perf-10x"])
        self.assertEqual(nxt1["details"]["milestone"]["index"], 0)

        # 4. Complete milestone #0 -> progress 50%, next milestone becomes #1
        u0 = json.loads(
            run_mallet(
                "campaign", "update-milestone",
                "--campaign-id", "camp-perf-10x",
                "--index", "0",
                "--status", "done",
                "--pr-url", "https://github.com/org/repo/pull/201",
                "--outcome", "Cut startup 500ms -> 140ms",
                *self.common,
            ).stdout
        )
        self.assertEqual(u0["summary"]["progress_pct"], 50.0)
        self.assertEqual(u0["summary"]["next_milestone"]["index"], 1)

        # 5. Surface in mallet status and campaign list
        st = json.loads(run_mallet("status", *self.common).stdout)
        self.assertEqual(st["campaigns"]["active_count"], 1)
        ls = json.loads(run_mallet("campaign", "list", "--status", "active", *self.common).stdout)
        self.assertEqual(ls["count"], 1)

        # 6. Close campaign -> rejects new milestones and status active_count drops to 0
        cl = json.loads(
            run_mallet(
                "campaign", "close", "--campaign-id", "camp-perf-10x",
                "--status", "completed", "--reason", "North star achieved (38ms)",
                *self.common,
            ).stdout
        )
        self.assertTrue(cl["ok"])
        self.assertEqual(cl["status"], "completed")

        bad_add = run_mallet(
            "campaign", "add-milestone", "--campaign-id", "camp-perf-10x",
            "--title", "After close", "--lens", "efficiency", *self.common, check=False,
        )
        self.assertNotEqual(bad_add.returncode, 0)

        # Path traversal campaign_id rejected
        bad_id = run_mallet(
            "campaign", "init", "--campaign-id", "../escape",
            "--title", "Bad", "--area", "Bad", "--north-star", "Bad", *self.common, check=False,
        )
        self.assertNotEqual(bad_id.returncode, 0)


if __name__ == "__main__":
    unittest.main()
