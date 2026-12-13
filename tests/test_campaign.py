"""Tests for high-ambition `mallet campaign` and `mallet next --ambition high` routing."""

from __future__ import annotations

import json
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

    def test_high_ambition_path_selector_diagnostics(self) -> None:
        # 1. All --path selectors unmatched under --ambition high + --snapshot worktree -> stop (not run_autocritique)
        nxt_typo = json.loads(
            run_mallet(
                "next",
                "--ambition", "high",
                "--snapshot", "worktree",
                "--path", "src/typo",
                *self.common,
            ).stdout
        )
        self.assertEqual(nxt_typo["action"], "stop")
        self.assertIn("No files matched", nxt_typo["reason"])
        self.assertEqual(nxt_typo["details"]["unmatched_paths"], ["src/typo"])
        self.assertFalse(nxt_typo["details"]["scope_complete_only"])
        self.assertEqual(nxt_typo["recommended_command"], "mallet status --snapshot worktree")
        self.assertTrue(any("src/typo" in w for w in nxt_typo["warnings"]))

        # 2. Mixed valid + typo paths -> run_autocritique still surfaces unmatched_paths warning & scopes --target-paths
        nxt_mixed = json.loads(
            run_mallet(
                "next",
                "--ambition", "high",
                "--snapshot", "worktree",
                "--path", "src/core.py",
                "--path", "src/typo",
                *self.common,
            ).stdout
        )
        self.assertEqual(nxt_mixed["action"], "run_autocritique")
        self.assertEqual(nxt_mixed["details"]["unmatched_paths"], ["src/typo"])
        self.assertTrue(any("src/typo" in w for w in nxt_mixed["warnings"]))
        self.assertIn("--target-paths src/core.py", nxt_mixed["recommended_command"])
        self.assertNotIn("src/typo", nxt_mixed["recommended_command"])

    def test_campaign_id_path_traversal_and_duplicate_init_rejected(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.campaign import (
            add_milestone,
            close_campaign,
            get_campaign_status,
            init_campaign,
            update_milestone,
        )

        for bad_id in ("../../evil", "../escape", "/tmp/evil", "a/b", ".hidden", ".", "..", "", "  spaced  "):
            with self.assertRaises(ValueError):
                init_campaign(
                    bad_id,
                    title="T",
                    area="A",
                    north_star="Cut latency by 50%",
                    repo=self.repo,
                    state_dir=self.state,
                )
            with self.assertRaises(ValueError):
                add_milestone(bad_id, title="M", lens="bug-audit", repo=self.repo, state_dir=self.state)
            with self.assertRaises(ValueError):
                update_milestone(bad_id, index=0, status="done", repo=self.repo, state_dir=self.state)
            with self.assertRaises(ValueError):
                get_campaign_status(bad_id, repo=self.repo, state_dir=self.state)
            with self.assertRaises(ValueError):
                close_campaign(bad_id, repo=self.repo, state_dir=self.state)

        # Duplicate init_campaign must fail without overwriting existing campaign
        init_campaign(
            "camp-dup",
            title="Original Title",
            area="Core",
            north_star="Zero crashes across 100 runs",
            lenses=["bug-audit", "bug-audit"],
            repo=self.repo,
            state_dir=self.state,
        )
        with self.assertRaises(ValueError):
            init_campaign(
                "camp-dup",
                title="Overwritten Title",
                area="Core",
                north_star="Zero crashes across 100 runs",
                repo=self.repo,
                state_dir=self.state,
            )
        st = get_campaign_status("camp-dup", repo=self.repo, state_dir=self.state)
        self.assertEqual(st["title"], "Original Title")
        self.assertEqual(st["lenses"], ["bug-audit"])

    def test_milestone_index_bounds_bool_closed_campaign_and_corrupted_docs(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.campaign import (
            add_milestone,
            close_campaign,
            get_campaign_status,
            init_campaign,
            list_campaigns,
            update_milestone,
        )

        init_campaign(
            "camp-bounds",
            title="Bounds Audit",
            area="Campaign Manager",
            north_star="Zero invalid milestone mutations",
            repo=self.repo,
            state_dir=self.state,
        )
        add_milestone("camp-bounds", title="First", lens="bug-audit", repo=self.repo, state_dir=self.state)
        add_milestone("camp-bounds", title="Second", lens="bug-audit", repo=self.repo, state_dir=self.state)

        # Negative, out-of-bounds, bool, and float indices must all be rejected cleanly
        for bad_idx in (-1, -2, 2, 99, True, False, 0.5):
            with self.assertRaises(ValueError):
                update_milestone(
                    "camp-bounds",
                    index=bad_idx,  # type: ignore[arg-type]
                    status="done",
                    repo=self.repo,
                    state_dir=self.state,
                )

        # Verify neither milestone was mutated by the rejected calls
        st = get_campaign_status("camp-bounds", repo=self.repo, state_dir=self.state)
        self.assertEqual([m["status"] for m in st["milestones"]], ["pending", "pending"])

        # Closing campaign must block update_milestone as well as add_milestone
        close_campaign("camp-bounds", status="completed", reason="Done", repo=self.repo, state_dir=self.state)
        with self.assertRaises(ValueError):
            update_milestone("camp-bounds", index=0, status="done", repo=self.repo, state_dir=self.state)
        st_after = get_campaign_status("camp-bounds", repo=self.repo, state_dir=self.state)
        self.assertEqual(st_after["milestones"][0]["status"], "pending")

        # Corrupted non-dict and partial campaign JSON files: direct load raises ValueError, list_campaigns skips them
        (self.state / "campaigns" / "corrupt-list.json").write_text("[]", encoding="utf-8")
        (self.state / "campaigns" / "corrupt-partial.json").write_text(
            json.dumps({"campaign_id": "corrupt-partial"}), encoding="utf-8"
        )
        with self.assertRaises(ValueError):
            get_campaign_status("corrupt-list", repo=self.repo, state_dir=self.state)
        listed_ids = [c["campaign_id"] for c in list_campaigns(repo=self.repo, state_dir=self.state)]
        self.assertEqual(listed_ids, ["camp-bounds"])

    def test_concurrent_add_and_update_milestone_write_safety(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.campaign import (
            add_milestone,
            get_campaign_status,
            init_campaign,
            update_milestone,
        )

        init_campaign(
            "camp-concurrent",
            title="Concurrent Workers",
            area="Locking",
            north_star="0 lost milestone writes across 8 parallel workers",
            repo=self.repo,
            state_dir=self.state,
        )

        def _add_worker(i: int) -> dict[str, object]:
            return add_milestone(
                "camp-concurrent",
                title=f"Milestone {i}",
                lens="bug-audit",
                repo=self.repo,
                state_dir=self.state,
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            add_results = list(pool.map(_add_worker, range(8)))

        self.assertEqual(len(add_results), 8)
        st_added = get_campaign_status("camp-concurrent", repo=self.repo, state_dir=self.state)
        self.assertEqual(st_added["total_milestones"], 8)
        self.assertEqual([m["index"] for m in st_added["milestones"]], list(range(8)))
        self.assertEqual(
            sorted(m["title"] for m in st_added["milestones"]),
            [f"Milestone {i}" for i in range(8)],
        )

        def _update_worker(idx: int) -> dict[str, object]:
            return update_milestone(
                "camp-concurrent",
                index=idx,
                status="done",
                pr_url=f"https://example.com/pr/{idx}",
                outcome=f"Completed #{idx}",
                repo=self.repo,
                state_dir=self.state,
            )

        with ThreadPoolExecutor(max_workers=8) as pool:
            upd_results = list(pool.map(_update_worker, range(8)))

        self.assertEqual(len(upd_results), 8)
        st_done = get_campaign_status("camp-concurrent", repo=self.repo, state_dir=self.state)
        self.assertEqual(st_done["completed_milestones"], 8)
        self.assertEqual(st_done["progress_pct"], 100.0)
        for idx, m in enumerate(st_done["milestones"]):
            self.assertEqual(m["status"], "done")
            self.assertEqual(m["pr_url"], f"https://example.com/pr/{idx}")
            self.assertEqual(m["outcome"], f"Completed #{idx}")
        self.assertEqual(list(self.state.rglob("*.lock")), [])


if __name__ == "__main__":
    unittest.main()
