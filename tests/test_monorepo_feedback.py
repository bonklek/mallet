"""Regression tests for real-world TypeScript monorepo feedback (#5 snapshot, #1 portable state://, #2 status==scan, #4 contract_dependencies)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"


def run_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_BIN), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def _scaffold_ts_monorepo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    run_git(repo, "init", "-q")
    run_git(repo, "config", "user.email", "mono@example.com")
    run_git(repo, "config", "user.name", "Mono Tester")

    files = {
        "packages/shared/src/types.ts": "export interface User { id: string; }\n",
        "packages/web/src/app.ts": "import { User } from '@mono/shared';\nexport const render = (u: User) => u.id;\n",
        "packages/api/src/handler.ts": "import { User } from '@mono/shared';\nexport const handle = (u: User) => u.id;\n",
        "packages/unrelated/src/util.ts": "export const add = (a: number, b: number) => a + b;\n",
    }
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    run_git(repo, "add", ".")
    run_git(repo, "commit", "-q", "-m", "chore: initial ts monorepo")


class TestMonorepoFeedback(unittest.TestCase):
    def test_snapshot_head_vs_worktree_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            _scaffold_ts_monorepo(repo)
            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            # Modify packages/web/src/app.ts in working tree WITHOUT committing + add untracked file
            (repo / "packages/web/src/app.ts").write_text("export const render = () => 'dirty';\n", encoding="utf-8")
            (repo / "packages/web/src/untracked.ts").write_text("export const x = 1;\n", encoding="utf-8")

            # 1. Under --snapshot head: uncommitted edits are REJECTED (never count as evidence about HEAD!)
            dirty_head_proc = run_mallet(
                "record-audit", "--lens", "bug-audit", "--snapshot", "head",
                "--files", "packages/web/src/app.ts", "--run-id", "snap-head-dirty", *common,
                check=False,
            )
            self.assertNotEqual(dirty_head_proc.returncode, 0)
            self.assertIn("uncommitted edits", dirty_head_proc.stderr)

            # Clean committed file succeeds under --snapshot head and is skipped by HEAD scan
            rec_head = json.loads(
                run_mallet(
                    "record-audit", "--lens", "bug-audit", "--snapshot", "head",
                    "--files", "packages/api/src/handler.ts", "--run-id", "snap-head-1", *common,
                ).stdout
            )
            self.assertEqual(rec_head["snapshot"], "head")
            scan_head = json.loads(run_mallet("scan", "--lens", "bug-audit", "--snapshot", "head", *common).stdout)
            self.assertNotIn("packages/api/src/handler.ts", [f["path"] for f in scan_head["files"]])
            self.assertNotIn("packages/web/src/untracked.ts", [f["path"] for f in scan_head["files"]])

            # Under --snapshot worktree: dirty app.ts and untracked.ts are both never_audited before recording
            scan_wt = json.loads(run_mallet("scan", "--lens", "bug-audit", "--snapshot", "worktree", *common).stdout)
            wt_by_path = {f["path"]: f["status"] for f in scan_wt["files"]}
            self.assertEqual(wt_by_path["packages/web/src/app.ts"], "never_audited")
            self.assertEqual(wt_by_path["packages/web/src/untracked.ts"], "never_audited")

            # Recording with --snapshot worktree hashes on-disk dirty + untracked files -> worktree scan, next & status agree!
            rec_wt = json.loads(
                run_mallet(
                    "record-audit", "--lens", "bug-audit", "--snapshot", "worktree",
                    "--files", "packages/web/src/app.ts", "packages/web/src/untracked.ts",
                    "--run-id", "snap-wt-1", *common,
                ).stdout
            )
            self.assertEqual(rec_wt["snapshot"], "worktree")
            scan_wt2 = json.loads(run_mallet("scan", "--lens", "bug-audit", "--snapshot", "worktree", *common).stdout)
            self.assertNotIn("packages/web/src/app.ts", [f["path"] for f in scan_wt2["files"]])
            self.assertNotIn("packages/web/src/untracked.ts", [f["path"] for f in scan_wt2["files"]])

            st_wt = json.loads(run_mallet("status", "--snapshot", "worktree", *common).stdout)
            self.assertEqual(st_wt["snapshot"], "worktree")
            self.assertEqual(st_wt["audits"]["by_lens"]["bug-audit"]["up_to_date_files"], 3)

            # A second edit in worktree mode immediately reopens the file as modified_since_audit
            (repo / "packages/web/src/app.ts").write_text("export const render = () => 'dirty-v2';\n", encoding="utf-8")
            scan_wt3 = json.loads(run_mallet("scan", "--lens", "bug-audit", "--snapshot", "worktree", *common).stdout)
            wt3_by_path = {f["path"]: f["status"] for f in scan_wt3["files"]}
            self.assertEqual(wt3_by_path["packages/web/src/app.ts"], "modified_since_audit")
            next_wt3 = json.loads(
                run_mallet("next", "--lens", "bug-audit", "--path", "packages/web/src/app.ts", "--snapshot", "worktree", *common).stdout
            )
            self.assertIn("--snapshot worktree", next_wt3["recommended_command"])

    def test_portable_state_uri_across_two_checkouts_with_zero_home_path_in_trailers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home_a = Path(tmp) / "home_alice"
            home_b = Path(tmp) / "home_bob"
            repo_a = home_a / "repo"
            state_a = home_a / "mallet-state"
            _scaffold_ts_monorepo(repo_a)

            run_mallet("init", "--repo", str(repo_a), "--state-dir", str(state_a))
            rec = json.loads(
                run_mallet(
                    "record-audit", "--lens", "bug-audit",
                    "--files", "packages/shared/src/types.ts", "packages/web/src/app.ts",
                    "--run-id", "portable-1",
                    "--repo", str(repo_a), "--state-dir", str(state_a), "--format", "json",
                ).stdout
            )
            # Trailer MUST use portable state://audits/... and NEVER contain home_alice!
            self.assertEqual(rec["manifest_path"], "state://audits/portable-1.json")
            self.assertIn("Mallet-Audited-Manifest: state://audits/portable-1.json", rec["trailers_text"])
            self.assertNotIn("home_alice", rec["trailers_text"])
            self.assertNotIn(str(tmp), rec["trailers_text"])

            # Commit trailer on repo_a (zero-pollution: no .mallet/ committed in repo!)
            run_git(repo_a, "commit", "--allow-empty", "-q", "-m", f"audit: portable\n\n{rec['trailers_text']}\n")
            self.assertNotIn("home_alice", run_git(repo_a, "log", "-1", "--format=%B"))

            # Clone repo_a to home_b/repo and copy state_a to home_b/bob-state (completely different path)
            repo_b = home_b / "repo"
            state_b = home_b / "bob-state"
            subprocess.run(["git", "clone", "-q", f"file://{repo_a}", str(repo_b)], check=True)
            shutil.copytree(state_a, state_b)

            # Remove state_a so recovery CANNOT accidentally read Alice's directory
            shutil.rmtree(state_a)

            # Scanning in Bob's checkout with Bob's state_dir recovers Alice's audit cleanly via state://!
            scan_b = json.loads(
                run_mallet(
                    "scan", "--lens", "bug-audit",
                    "--repo", str(repo_b), "--state-dir", str(state_b), "--format", "json",
                ).stdout
            )
            self.assertEqual(scan_b["summary"]["up_to_date"], 2)
            self.assertNotIn("packages/shared/src/types.ts", [f["path"] for f in scan_b["files"]])
            self.assertNotIn("packages/web/src/app.ts", [f["path"] for f in scan_b["files"]])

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
        from unittest import mock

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

    def test_symlink_and_dangling_symlink_blob_parity_and_no_follow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            state = Path(tmp) / "state"
            outside = Path(tmp) / "outside_monolith.py"
            outside.write_text("\n".join(f"x_{i} = {i}" for i in range(600)) + "\n", encoding="utf-8")

            repo.mkdir()
            run_git(repo, "init", "-q")
            run_git(repo, "config", "user.email", "t@example.com")
            run_git(repo, "config", "user.name", "T")

            (repo / "source.txt").write_text("hello symlink world\n", encoding="utf-8")
            (repo / "alias.txt").symlink_to("source.txt")
            (repo / "pending.txt").symlink_to("nonexistent.txt")
            (repo / "escape.py").symlink_to(outside)

            run_git(repo, "add", "source.txt", "alias.txt", "pending.txt", "escape.py")
            run_git(repo, "commit", "-q", "-m", "add regular file, valid symlink, dangling symlink, and out-of-repo symlink")

            sys.path.insert(0, str(REPO_ROOT / "tools"))
            from mallet_cli import git_audit

            head_blobs = git_audit.list_snapshot_blobs(repo, snapshot="head")
            wt_blobs = git_audit.list_snapshot_blobs(repo, snapshot="worktree")
            self.assertEqual(
                set(head_blobs.keys()),
                {"source.txt", "alias.txt", "pending.txt", "escape.py"},
            )
            self.assertEqual(head_blobs, wt_blobs)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            scan_head = json.loads(
                run_mallet("scan", "--lens", "bug-audit", "--snapshot", "head", *common).stdout
            )
            scan_wt = json.loads(
                run_mallet("scan", "--lens", "bug-audit", "--snapshot", "worktree", *common).stdout
            )
            self.assertEqual(
                {item["path"]: item["current_blob_sha"] for item in scan_head["files"]},
                {item["path"]: item["current_blob_sha"] for item in scan_wt["files"]},
            )
            self.assertEqual(len(scan_wt["files"]), 4)

            # Autocritique must not follow escape.py -> outside_monolith.py (600 LOC)
            dossier = json.loads(
                run_mallet("autocritique", "--snapshot", "worktree", *common).stdout
            )
            self.assertEqual(dossier["summary"]["total_files"], 4)
            self.assertEqual(dossier["summary"]["total_source_loc"], 0)
            self.assertEqual(dossier["summary"]["monolith_file_count"], 0)

    def test_sha256_repo_symlink_blob_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo_sha256"
            repo.mkdir()
            init_proc = subprocess.run(
                ["git", "-C", str(repo), "init", "-q", "--object-format=sha256"],
                capture_output=True,
                text=True,
                check=False,
            )
            if init_proc.returncode != 0:
                self.skipTest(f"git does not support --object-format=sha256: {init_proc.stderr.strip()}")

            run_git(repo, "config", "user.email", "t@example.com")
            run_git(repo, "config", "user.name", "T")

            (repo / "source.txt").write_text("hello sha256 symlink\n", encoding="utf-8")
            (repo / "alias.txt").symlink_to("source.txt")
            (repo / "pending.txt").symlink_to("nonexistent.txt")

            run_git(repo, "add", "source.txt", "alias.txt", "pending.txt")
            run_git(repo, "commit", "-q", "-m", "add sha256 regular file, valid symlink, and dangling symlink")

            sys.path.insert(0, str(REPO_ROOT / "tools"))
            from mallet_cli import git_audit

            head_blobs = git_audit.list_snapshot_blobs(repo, snapshot="head")
            wt_blobs = git_audit.list_snapshot_blobs(repo, snapshot="worktree")
            self.assertEqual(set(head_blobs.keys()), {"source.txt", "alias.txt", "pending.txt"})
            self.assertEqual(head_blobs, wt_blobs)
            for name, oid in wt_blobs.items():
                self.assertEqual(len(oid), 64, f"Expected 64-char SHA-256 blob ID for {name}, got {oid!r}")


if __name__ == "__main__":
    unittest.main()
