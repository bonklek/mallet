"""Regression tests for TypeScript monorepo snapshots, portable state:// URIs, and symlink parity."""

from __future__ import annotations

import json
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
