"""Regression tests for monorepo contract_dependencies, status==scan parity, worktree resilience, and scoped next."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_monorepo_feedback import REPO_ROOT, _scaffold_ts_monorepo, run_git, run_mallet


class TestMonorepoContracts(unittest.TestCase):
    def test_status_matches_scan_on_min_lens_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            _scaffold_ts_monorepo(repo)
            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            # Audit 2 files at v1 and 2 files at v2
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--lens-version", "1",
                "--files", "packages/shared/src/types.ts", "packages/web/src/app.ts",
                "--run-id", "v1-run", *common,
            )
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--lens-version", "2",
                "--files", "packages/api/src/handler.ts", "packages/unrelated/src/util.ts",
                "--run-id", "v2-run", *common,
            )

            scan_v2 = json.loads(run_mallet("scan", "--lens", "bug-audit", "--min-lens-version", "2", *common).stdout)
            status_v2 = json.loads(run_mallet("status", "--min-lens-version", "2", *common).stdout)
            lens_st = status_v2["audits"]["by_lens"]["bug-audit"]

            # status and scan MUST agree identically at min_lens_version=2!
            self.assertEqual(lens_st["up_to_date_files"], scan_v2["summary"]["up_to_date"])
            self.assertEqual(lens_st["up_to_date_files"], 2)
            self.assertEqual(lens_st["stale_lens_version_files"], scan_v2["summary"]["stale_lens_version"])
            self.assertEqual(lens_st["stale_lens_version_files"], 2)
            self.assertEqual(lens_st["needs_repeat_files"], 2)
            self.assertEqual(lens_st["coverage_pct"], 50.0)

    def test_contract_dependencies_reopen_dependents_while_keeping_unrelated_up_to_date(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            _scaffold_ts_monorepo(repo)
            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            # Configure opt-in contract_dependencies: shared/types.ts -> web/** and api/**
            cfg_path = state / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg["contract_dependencies"] = [
                {
                    "name": "shared-types",
                    "contracts": ["packages/shared/src/types.ts"],
                    "dependents": ["packages/web/**", "packages/api/**"],
                    "lenses": ["bug-audit"],
                }
            ]
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

            # Audit all 4 files under bug-audit
            rec = json.loads(
                run_mallet(
                    "record-audit", "--lens", "bug-audit",
                    "--files",
                    "packages/shared/src/types.ts",
                    "packages/web/src/app.ts",
                    "packages/api/src/handler.ts",
                    "packages/unrelated/src/util.ts",
                    "--run-id", "dep-initial", *common,
                ).stdout
            )
            self.assertIn("packages/shared/src/types.ts", rec["contract_blobs"])

            # Initially 100% up_to_date
            scan0 = json.loads(run_mallet("scan", "--lens", "bug-audit", *common).stdout)
            self.assertEqual(scan0["summary"]["up_to_date"], 4)
            self.assertEqual(scan0["files"], [])

            # Change ONLY packages/shared/src/types.ts and commit
            (repo / "packages/shared/src/types.ts").write_text(
                "export interface User { id: string; role: 'admin' | 'member'; }\n", encoding="utf-8"
            )
            run_git(repo, "add", "packages/shared/src/types.ts")
            run_git(repo, "commit", "-q", "-m", "feat: add role to shared User type")

            # scan: types.ts is modified_since_audit; web/app.ts & api/handler.ts are stale_dependency; unrelated/util.ts stays up_to_date!
            scan1 = json.loads(run_mallet("scan", "--lens", "bug-audit", *common).stdout)
            by_path = {f["path"]: f for f in scan1["files"]}
            self.assertEqual(by_path["packages/shared/src/types.ts"]["status"], "modified_since_audit")
            self.assertEqual(by_path["packages/web/src/app.ts"]["status"], "stale_dependency")
            self.assertEqual(by_path["packages/api/src/handler.ts"]["status"], "stale_dependency")
            self.assertEqual(
                by_path["packages/web/src/app.ts"]["stale_contracts"],
                [{"contract": "packages/shared/src/types.ts", "reason": "modified"}],
            )
            self.assertNotIn("packages/unrelated/src/util.ts", by_path)
            self.assertEqual(scan1["summary"]["up_to_date"], 1)
            self.assertEqual(scan1["summary"]["stale_dependency"], 2)

            # status matches scan on stale_dependency_files and coverage_pct (1/4 = 25.0%)
            st1 = json.loads(run_mallet("status", *common).stdout)
            lens_st = st1["audits"]["by_lens"]["bug-audit"]
            self.assertEqual(lens_st["up_to_date_files"], 1)
            self.assertEqual(lens_st["stale_dependency_files"], 2)
            self.assertEqual(lens_st["needs_repeat_files"], 3)
            self.assertEqual(lens_st["coverage_pct"], 25.0)

            # next routes the reopened files
            nxt = json.loads(run_mallet("next", "--lens", "bug-audit", *common).stdout)
            self.assertEqual(nxt["action"], "audit_files")
            self.assertIn("packages/web/src/app.ts", nxt["targets"])

    def test_worktree_snapshot_ignores_transient_out_of_scope_and_retries_vanished_but_surfaces_read_errors(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "tools"))
        from mallet_cli import git_audit

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            _scaffold_ts_monorepo(repo)
            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            # 1. Out-of-scope untracked transient file (tests/tmp/worker.lock) is excluded BEFORE hashing
            transient_out = repo / "tests/tmp/worker.lock"
            transient_out.parent.mkdir(parents=True, exist_ok=True)
            transient_out.write_text("pid=123\n", encoding="utf-8")
            blobs = git_audit.list_snapshot_blobs(
                repo,
                snapshot="worktree",
                paths=["packages/web"],
                contract_patterns=["packages/shared/src/types.ts"],
            )
            self.assertNotIn("tests/tmp/worker.lock", blobs)
            self.assertIn("packages/web/src/app.ts", blobs)
            self.assertIn("packages/shared/src/types.ts", blobs)

            # 2. Disappearing untracked file BETWEEN inventory and git hash-object is retried cleanly
            vanishing = repo / "packages/web/src/vanishing.tmp"
            vanishing.write_text("ephemeral\n", encoding="utf-8")
            real_subproc = git_audit.subprocess.run
            removed_once = {"done": False}

            def flaky_run(cmd, *args, **kwargs):
                if (
                    isinstance(cmd, list)
                    and "hash-object" in cmd
                    and "--stdin-paths" in cmd
                    and not removed_once["done"]
                ):
                    removed_once["done"] = True
                    vanishing.unlink()
                return real_subproc(cmd, *args, **kwargs)

            with mock.patch.object(git_audit.subprocess, "run", side_effect=flaky_run):
                blobs_after = git_audit.list_snapshot_blobs(
                    repo, snapshot="worktree", paths=["packages/web"]
                )
            self.assertTrue(removed_once["done"])
            self.assertNotIn("packages/web/src/vanishing.tmp", blobs_after)
            self.assertIn("packages/web/src/app.ts", blobs_after)

            # 3. Genuine read failure on a still-existing file MUST raise GitError visibly
            unreadable = repo / "packages/web/src/unreadable.ts"
            unreadable.write_text("secret\n", encoding="utf-8")
            unreadable.chmod(0o000)
            try:
                if hasattr(os, "geteuid") and os.geteuid() != 0:
                    with self.assertRaises(git_audit.GitError):
                        git_audit.list_snapshot_blobs(
                            repo, snapshot="worktree", paths=["packages/web"]
                        )
            finally:
                unreadable.chmod(0o644)

    def test_scoped_next_stop_identifies_completed_path_and_keeps_parent_actionable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            repo.mkdir(parents=True, exist_ok=True)
            run_git(repo, "init", "-b", "main")
            run_git(repo, "config", "user.email", "test@example.com")
            run_git(repo, "config", "user.name", "Test")
            (repo / "src").mkdir(parents=True, exist_ok=True)
            (repo / "src/a.ts").write_text("export const a = 1;\n", encoding="utf-8")
            (repo / "src/b.ts").write_text("export const b = 2;\n", encoding="utf-8")
            run_git(repo, "add", ".")
            run_git(repo, "commit", "-q", "-m", "chore: initial")

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)
            run_mallet(
                "record-audit", "--lens", "reliability", "--snapshot", "worktree",
                "--files", "src/a.ts", "--run-id", "rel-a", *common,
            )

            # Scoped next on src/a.ts stops, names src/a.ts, and labels repository-wide status explicitly
            stop_a = json.loads(
                run_mallet(
                    "next", "--lens", "reliability", "--snapshot", "worktree",
                    "--path", "src/a.ts", *common,
                ).stdout
            )
            self.assertEqual(stop_a["action"], "stop")
            self.assertIn("src/a.ts", stop_a["reason"])
            self.assertIn("repository", stop_a["reason"].lower())
            self.assertEqual(stop_a["recommended_command"], "mallet status --snapshot worktree")
            self.assertTrue(stop_a["details"]["scope_complete_only"])
            self.assertEqual(stop_a["details"]["scoped_paths"], ["src/a.ts"])
            self.assertEqual(stop_a["details"]["recommended_command_scope"], "repository")

            # Same command against parent dir `src` still selects src/b.ts
            next_src = json.loads(
                run_mallet(
                    "next", "--lens", "reliability", "--snapshot", "worktree",
                    "--path", "src", *common,
                ).stdout
            )
            self.assertEqual(next_src["action"], "audit_files")
            self.assertEqual(next_src["targets"], ["src/b.ts"])

            # Typo path selector warns explicitly instead of claiming a completed audit
            typo_res = json.loads(
                run_mallet(
                    "next", "--lens", "reliability", "--snapshot", "worktree",
                    "--path", "src/check", *common,
                ).stdout
            )
            self.assertEqual(typo_res["action"], "stop")
            self.assertIn("No files matched", typo_res["reason"])
            self.assertEqual(typo_res["details"]["unmatched_paths"], ["src/check"])
            self.assertFalse(typo_res["details"]["scope_complete_only"])
            self.assertTrue(any("src/check" in w for w in typo_res["warnings"]))

            # Multi-selector where one matches and one misses still surfaces the unmatched path in warnings/details
            mixed_res = json.loads(
                run_mallet(
                    "next", "--lens", "reliability", "--snapshot", "worktree",
                    "--path", "src/b.ts", "--path", "src/missing", *common,
                ).stdout
            )
            self.assertEqual(mixed_res["action"], "audit_files")
            self.assertEqual(mixed_res["targets"], ["src/b.ts"])
            self.assertEqual(mixed_res["details"]["unmatched_paths"], ["src/missing"])
            self.assertTrue(any("src/missing" in w for w in mixed_res["warnings"]))


if __name__ == "__main__":
    unittest.main()
