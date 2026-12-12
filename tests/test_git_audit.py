"""End-to-end tests for mallet init, scan, and record-audit in real temporary git repos."""

from __future__ import annotations

import json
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


class TestGitAuditProvenance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        run_git(self.repo, "init", "-q")
        run_git(self.repo, "config", "user.email", "mallet-test@example.com")
        run_git(self.repo, "config", "user.name", "Mallet Tester")

        # Create sample repo files including ignored ones
        (self.repo / "src").mkdir()
        (self.repo / "src" / "auth.py").write_text("def login(): return True\n", encoding="utf-8")
        (self.repo / "src" / "billing.py").write_text("def charge(x): return x\n", encoding="utf-8")
        (self.repo / "src" / "utils.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
        (self.repo / "package-lock.json").write_text("{}\n", encoding="utf-8")
        (self.repo / "node_modules").mkdir()
        (self.repo / "node_modules" / "dep.js").write_text("module.exports = 1;\n", encoding="utf-8")

        run_git(self.repo, "add", "-f", ".")
        run_git(self.repo, "commit", "-q", "-m", "initial commit")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_init_scaffolds_directories_and_config_idempotently(self) -> None:
        res1 = run_mallet("init", "--repo", str(self.repo), "--format", "json")
        data1 = json.loads(res1.stdout)
        self.assertTrue(data1["config_created"])
        self.assertTrue((self.repo / ".mallet" / "audits").is_dir())
        self.assertTrue((self.repo / ".mallet" / "research").is_dir())
        self.assertTrue((self.repo / ".mallet" / "locks").is_dir())
        self.assertTrue((self.repo / ".mallet" / "issues").is_dir())
        self.assertTrue((self.repo / ".mallet" / "config.json").is_file())

        # Second init preserves existing config
        res2 = run_mallet("init", "--repo", str(self.repo), "--format", "json")
        data2 = json.loads(res2.stdout)
        self.assertFalse(data2["config_created"])

    def test_full_incremental_audit_lifecycle(self) -> None:
        run_mallet("init", "--repo", str(self.repo))

        # 1. Initial scan: all 3 src files should be never_audited; lockfile & node_modules ignored
        scan1 = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        paths1 = [f["path"] for f in scan1["files"]]
        self.assertEqual(paths1, ["src/auth.py", "src/billing.py", "src/utils.py"])
        self.assertTrue(all(f["status"] == "never_audited" for f in scan1["files"]))
        self.assertEqual(scan1["summary"]["ignored"], 2)

        # 2. Record audit for all 3 files and commit with Mallet-* trailers
        rec = json.loads(
            run_mallet(
                "record-audit",
                "--lens",
                "bug-audit",
                "--files",
                "src/auth.py",
                "src/billing.py",
                "src/utils.py",
                "--mode",
                "pr",
                "--run-id",
                "20261211-bug-audit-001",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(rec["manifest_path"], ".mallet/audits/20261211-bug-audit-001.json")
        self.assertIn("Mallet-Version: 1", rec["trailers_text"])
        self.assertIn("Mallet-Lens: bug-audit", rec["trailers_text"])
        self.assertIn("Mallet-Run-Id: 20261211-bug-audit-001", rec["trailers_text"])
        self.assertIn("Mallet-Audited-Manifest: .mallet/audits/20261211-bug-audit-001.json", rec["trailers_text"])
        self.assertIn("Mallet-Mode: pr", rec["trailers_text"])

        run_git(self.repo, "add", ".mallet/audits/20261211-bug-audit-001.json")
        commit_msg = f"audit: bug-audit initial pass\n\n{rec['trailers_text']}\n"
        run_git(self.repo, "commit", "-q", "-m", commit_msg)

        # 3. Re-scan: all 3 files should be up_to_date and skipped!
        scan2 = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(scan2["files"], [])
        self.assertEqual(scan2["summary"]["up_to_date"], 3)
        self.assertEqual(scan2["summary"]["actionable"], 0)

        # 4. Different lens ('security') still sees all 3 files as never_audited
        scan_sec = json.loads(
            run_mallet("scan", "--lens", "security", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual([f["path"] for f in scan_sec["files"]], ["src/auth.py", "src/billing.py", "src/utils.py"])

        # 5. Modify 1 audited file + add 1 brand new file, then commit
        (self.repo / "src" / "billing.py").write_text("def charge(x): return x * 1.05\n", encoding="utf-8")
        (self.repo / "src" / "new_feature.py").write_text("def feat(): return 42\n", encoding="utf-8")
        run_git(self.repo, "add", "src/billing.py", "src/new_feature.py")
        run_git(self.repo, "commit", "-q", "-m", "feat: update billing and add new_feature")

        # 6. Re-scan: ONLY those 2 files appear (modified_since_audit first, then never_audited)
        scan3 = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(
            [(f["path"], f["status"]) for f in scan3["files"]],
            [
                ("src/billing.py", "modified_since_audit"),
                ("src/new_feature.py", "never_audited"),
            ],
        )
        self.assertEqual(scan3["summary"]["up_to_date"], 2)

        # 7. --limit 1 returns only the top prioritized file
        scan_lim = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--limit", "1", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(len(scan_lim["files"]), 1)
        self.assertEqual(scan_lim["files"][0]["path"], "src/billing.py")

    def test_historical_manifest_loaded_via_git_show_even_if_deleted_from_disk(self) -> None:
        rec = json.loads(
            run_mallet(
                "record-audit",
                "--lens",
                "efficiency",
                "--files",
                "src/auth.py",
                "--run-id",
                "eff-001",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        run_git(self.repo, "add", ".mallet/audits/eff-001.json")
        run_git(self.repo, "commit", "-q", "-m", f"audit: eff\n\n{rec['trailers_text']}\n")

        # Delete the manifest in a later commit
        run_git(self.repo, "rm", "-q", ".mallet/audits/eff-001.json")
        run_git(self.repo, "commit", "-q", "-m", "chore: prune old manifest from working tree")

        scan = json.loads(
            run_mallet("scan", "--lens", "efficiency", "--repo", str(self.repo), "--format", "json").stdout
        )
        paths = [f["path"] for f in scan["files"]]
        self.assertNotIn("src/auth.py", paths)
        self.assertEqual(paths, ["src/billing.py", "src/utils.py"])

    def test_git_notes_provenance_support(self) -> None:
        head_sha = run_git(self.repo, "rev-parse", "HEAD")
        auth_blob = run_git(self.repo, "hash-object", "src/auth.py")
        note_payload = json.dumps(
            {
                "version": 1,
                "run_id": "note-run-1",
                "lens": "reliability",
                "files": {"src/auth.py": auth_blob},
            }
        )
        run_git(self.repo, "notes", "--ref=refs/notes/mallet", "add", "-m", note_payload, head_sha)

        scan = json.loads(
            run_mallet("scan", "--lens", "reliability", "--repo", str(self.repo), "--format", "json").stdout
        )
        paths = [f["path"] for f in scan["files"]]
        self.assertNotIn("src/auth.py", paths)
        self.assertEqual(paths, ["src/billing.py", "src/utils.py"])

    def test_shallow_clone_and_squash_merge_keep_audited_files_up_to_date(self) -> None:
        # Record audit and commit WITHOUT Mallet-* trailers (simulating squash-merge)
        rec = json.loads(
            run_mallet(
                "record-audit",
                "--lens",
                "bug-audit",
                "--files",
                "src/auth.py",
                "src/billing.py",
                "--run-id",
                "squash-001",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        run_git(self.repo, "add", rec["manifest_path"])
        run_git(self.repo, "commit", "-q", "-m", "squash: merged PR without trailers")

        # Tree-state-first discovery skips audited files even without trailers
        scan_squash = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual([f["path"] for f in scan_squash["files"]], ["src/utils.py"])
        self.assertEqual(scan_squash["summary"]["up_to_date"], 2)

        # Shallow clone (--depth=1) via file:// URL still keeps audited files up_to_date
        with tempfile.TemporaryDirectory() as clone_tmp:
            clone_dir = Path(clone_tmp) / "shallow"
            subprocess.run(
                ["git", "clone", "--depth=1", "-q", f"file://{self.repo}", str(clone_dir)],
                check=True,
            )
            scan_shallow = json.loads(
                run_mallet("scan", "--lens", "bug-audit", "--repo", str(clone_dir), "--format", "json").stdout
            )
            self.assertEqual([f["path"] for f in scan_shallow["files"]], ["src/utils.py"])
            self.assertEqual(scan_shallow["summary"]["up_to_date"], 2)

    def test_git_mv_yields_renamed_since_audit_and_min_lens_version_flags_stale(self) -> None:
        rec = json.loads(
            run_mallet(
                "record-audit",
                "--lens",
                "bug-audit",
                "--lens-version",
                "1",
                "--scope-type",
                "subsystem",
                "--files",
                "src/auth.py",
                "src/billing.py",
                "--run-id",
                "lv1-001",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(rec["lens_version"], 1)
        self.assertEqual(rec["scope_type"], "subsystem")
        run_git(self.repo, "add", rec["manifest_path"])
        run_git(self.repo, "commit", "-q", "-m", f"audit lv1\n\n{rec['trailers_text']}\n")

        # Rename src/auth.py -> src/auth_v2.py without changing content
        run_git(self.repo, "mv", "src/auth.py", "src/auth_v2.py")
        run_git(self.repo, "commit", "-q", "-m", "refactor: rename auth.py")

        scan_mv = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        by_path = {f["path"]: f for f in scan_mv["files"]}
        self.assertIn("src/auth_v2.py", by_path)
        self.assertEqual(by_path["src/auth_v2.py"]["status"], "renamed_since_audit")
        self.assertEqual(by_path["src/auth_v2.py"]["previous_path"], "src/auth.py")
        self.assertEqual(scan_mv["summary"]["renamed_since_audit"], 1)

        # --min-lens-version 2 re-queues lens_version=1 files as stale_lens_version
        scan_v2 = json.loads(
            run_mallet(
                "scan",
                "--lens",
                "bug-audit",
                "--min-lens-version",
                "2",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        by_path_v2 = {f["path"]: f for f in scan_v2["files"]}
        self.assertEqual(by_path_v2["src/billing.py"]["status"], "stale_lens_version")
        self.assertEqual(by_path_v2["src/auth_v2.py"]["status"], "stale_lens_version")

    def test_state_dir_zero_pollution_leaves_target_repo_clean(self) -> None:
        with tempfile.TemporaryDirectory() as ext_state:
            run_mallet("init", "--repo", str(self.repo), "--state-dir", ext_state)
            run_mallet(
                "record-audit",
                "--lens",
                "bug-audit",
                "--files",
                "src/auth.py",
                "--run-id",
                "ext-001",
                "--repo",
                str(self.repo),
                "--state-dir",
                ext_state,
            )
            # Target repo working tree must remain completely clean!
            self.assertEqual(run_git(self.repo, "status", "--porcelain"), "")

            scan_ext = json.loads(
                run_mallet(
                    "scan",
                    "--lens",
                    "bug-audit",
                    "--repo",
                    str(self.repo),
                    "--state-dir",
                    ext_state,
                    "--format",
                    "json",
                ).stdout
            )
            self.assertNotIn("src/auth.py", [f["path"] for f in scan_ext["files"]])
            self.assertEqual(scan_ext["summary"]["up_to_date"], 1)

    def test_churn_and_priority_paths_ranking_and_generated_exclusions(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        # Configure priority_paths for src/auth.py
        cfg_path = self.repo / ".mallet" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["priority_paths"] = ["src/auth.py"]
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        # Add generated files that must be excluded by default
        (self.repo / "src" / "api.pb.go").write_text("package api\n", encoding="utf-8")
        (self.repo / "src" / "schema_generated.py").write_text("X = 1\n", encoding="utf-8")
        run_git(self.repo, "add", "-f", "src/api.pb.go", "src/schema_generated.py")
        run_git(self.repo, "commit", "-q", "-m", "add generated files")

        # Give src/billing.py higher 90-day churn than src/utils.py
        for idx in range(3):
            (self.repo / "src" / "billing.py").write_text(f"def charge(x): return x + {idx}\n", encoding="utf-8")
            run_git(self.repo, "add", "src/billing.py")
            run_git(self.repo, "commit", "-q", "-m", f"churn billing {idx}")

        scan = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        paths = [f["path"] for f in scan["files"]]
        self.assertNotIn("src/api.pb.go", paths)
        self.assertNotIn("src/schema_generated.py", paths)
        # src/auth.py (+50 priority_path) > src/billing.py (higher churn) > src/utils.py
        self.assertEqual(paths, ["src/auth.py", "src/billing.py", "src/utils.py"])
        for item in scan["files"]:
            self.assertIn("priority_score", item)
            self.assertIn("priority_reason", item)
        self.assertGreater(scan["files"][0]["priority_score"], scan["files"][1]["priority_score"])
        self.assertGreater(scan["files"][1]["priority_score"], scan["files"][2]["priority_score"])

    def test_empty_boilerplate_no_rename_collision_and_path_scoping_and_history_depth_0(self) -> None:
        # Create two empty __init__.py files in different packages
        (self.repo / "pkg_a").mkdir()
        (self.repo / "pkg_b").mkdir()
        (self.repo / "pkg_a" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "pkg_b" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "pkg_b" / "mod.py").write_text("X = 1\n", encoding="utf-8")
        run_git(self.repo, "add", "pkg_a/__init__.py", "pkg_b/__init__.py", "pkg_b/mod.py")
        run_git(self.repo, "commit", "-q", "-m", "add packages")

        # Audit ONLY pkg_a/__init__.py and src/auth.py
        rec = json.loads(
            run_mallet(
                "record-audit",
                "--lens",
                "bug-audit",
                "--files",
                "pkg_a/__init__.py",
                "src/auth.py",
                "--run-id",
                "empty-001",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        run_git(self.repo, "add", rec["manifest_path"])
        run_git(self.repo, "commit", "-q", "-m", f"audit\n\n{rec['trailers_text']}\n")

        # pkg_b/__init__.py MUST stay never_audited (NOT renamed_since_audit!)
        scan_all = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        by_path = {f["path"]: f for f in scan_all["files"]}
        self.assertEqual(by_path["pkg_b/__init__.py"]["status"], "never_audited")

        # Path scoping: --path pkg_b/ returns ONLY pkg_b/*
        scan_sub = json.loads(
            run_mallet(
                "scan",
                "--lens",
                "bug-audit",
                "--path",
                "pkg_b/",
                "--history-depth",
                "0",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(sorted(f["path"] for f in scan_sub["files"]), ["pkg_b/__init__.py", "pkg_b/mod.py"])

        # Modify src/auth.py -> clusters should group modified_since_audit under 'src'
        (self.repo / "src" / "auth.py").write_text("def login(): return False\n", encoding="utf-8")
        run_git(self.repo, "add", "src/auth.py")
        run_git(self.repo, "commit", "-q", "-m", "modify auth")
        scan_mod = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--history-depth", "0", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(scan_mod["clusters"], [{"directory": "src", "count": 1, "files": ["src/auth.py"]}])

        # Invalid run_id traversal / slash rejected and no *.lock files left inside .mallet/
        for bad_id in ("../escape", "feat/perf"):
            bad = run_mallet(
                "record-audit", "--lens", "bug-audit", "--files", "src/auth.py",
                "--run-id", bad_id, "--repo", str(self.repo), check=False,
            )
            self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(list((self.repo / ".mallet").rglob("*.lock")), [])

    def test_batch_manifest_loading_and_audit_compact(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        # Create 3 separate v1 manifests for bug-audit and commit them
        for idx, fname in enumerate(("src/auth.py", "src/billing.py", "src/utils.py"), start=1):
            rec = json.loads(
                run_mallet(
                    "record-audit", "--lens", "bug-audit", "--lens-version", "1",
                    "--files", fname, "--run-id", f"batch-run-{idx}",
                    "--repo", str(self.repo), "--format", "json",
                ).stdout
            )
            run_git(self.repo, "add", rec["manifest_path"])
            run_git(self.repo, "commit", "-q", "-m", f"audit {idx}")

        # Verify scan via batched git cat-file --batch sees all 3 as up_to_date
        scan_before = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--history-depth", "0", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(scan_before["summary"]["up_to_date"], 3)
        self.assertEqual(scan_before["files"], [])

        # Dry-run audit-compact previews without removing files
        dry = json.loads(
            run_mallet("audit-compact", "--lens", "bug-audit", "--dry-run", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertTrue(dry["compacted"])
        self.assertEqual(dry["source_manifests"], 3)
        self.assertEqual(len(list((self.repo / ".mallet" / "audits").glob("*.json"))), 3)

        # Actual compaction collapses 3 same-version manifests into 1 while preserving scan up_to_date output
        comp = json.loads(
            run_mallet("audit-compact", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertTrue(comp["compacted"])
        self.assertEqual(comp["files_count"], 3)
        self.assertEqual(comp["max_lens_version"], 1)
        remaining = list((self.repo / ".mallet" / "audits").glob("*.json"))
        self.assertEqual(len(remaining), 1)

        scan_after = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--history-depth", "0", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(scan_after["summary"]["up_to_date"], 3)
        self.assertEqual(scan_after["files"], [])

    def test_audit_compact_preserves_lens_version_and_prunes_deleted_paths(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        # Record v1 on src/auth.py + src/utils.py, and v2 on src/billing.py
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--lens-version", "1",
            "--files", "src/auth.py", "src/utils.py", "--run-id", "lv1-run", "--repo", str(self.repo),
        )
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--lens-version", "2",
            "--files", "src/billing.py", "--run-id", "lv2-run", "--repo", str(self.repo),
        )
        # Delete src/utils.py in HEAD
        run_git(self.repo, "rm", "-q", "src/utils.py")
        run_git(self.repo, "commit", "-q", "-m", "remove utils.py")

        comp = json.loads(
            run_mallet(
                "audit-compact", "--lens", "bug-audit", "--prune-deleted",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertTrue(comp["compacted"])
        self.assertEqual(comp["pruned_deleted_count"], 1)
        self.assertEqual(len(comp["output_manifests"]), 2)

        # src/auth.py MUST still be flagged stale_lens_version under --min-lens-version 2 (NOT inflated to v2!)
        scan_v2 = json.loads(
            run_mallet(
                "scan", "--lens", "bug-audit", "--min-lens-version", "2",
                "--history-depth", "0", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual([(f["path"], f["status"]) for f in scan_v2["files"]], [("src/auth.py", "stale_lens_version")])
        self.assertEqual(scan_v2["summary"]["up_to_date"], 1)

    def test_audit_compact_preserves_newer_lower_version_blob_and_distinct_timestamps(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        # 1. Older v2 audit on src/auth.py (blob A) and src/billing.py
        rec_v2 = json.loads(
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--lens-version", "2",
                "--files", "src/auth.py", "src/billing.py", "--run-id", "older-v2",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        m_v2 = self.repo / rec_v2["manifest_path"]
        d_v2 = json.loads(m_v2.read_text(encoding="utf-8"))
        d_v2["created_at"] = "2026-01-01T00:00:00Z"
        m_v2.write_text(json.dumps(d_v2, indent=2), encoding="utf-8")

        # 2. Modify src/auth.py (blob B) and commit, then record NEWER v1 audit on blob B
        (self.repo / "src" / "auth.py").write_text("def login(): return 'v2_blob'\n", encoding="utf-8")
        run_git(self.repo, "add", "src/auth.py")
        run_git(self.repo, "commit", "-q", "-m", "update auth to blob B")
        blob_b = run_git(self.repo, "hash-object", "src/auth.py")

        rec_v1 = json.loads(
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--lens-version", "1",
                "--files", "src/auth.py", "--run-id", "newer-v1",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        m_v1 = self.repo / rec_v1["manifest_path"]
        d_v1 = json.loads(m_v1.read_text(encoding="utf-8"))
        d_v1["created_at"] = "2026-06-01T00:00:00Z"
        m_v1.write_text(json.dumps(d_v1, indent=2), encoding="utf-8")

        # 3. Compact: newer v1 blob B MUST win over older v2 blob A, and buckets preserve distinct timestamps
        comp = json.loads(
            run_mallet("audit-compact", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertTrue(comp["compacted"])
        self.assertEqual(len(comp["output_manifests"]), 2)

        emitted = [json.loads((self.repo / p).read_text(encoding="utf-8")) for p in comp["output_manifests"]]
        by_lv = {doc["lens_version"]: doc for doc in emitted}
        self.assertEqual(by_lv[1]["files"]["src/auth.py"], blob_b)
        self.assertNotIn("src/auth.py", by_lv[2]["files"])
        self.assertEqual(by_lv[1]["created_at"], "2026-06-01T00:00:00Z")
        self.assertEqual(by_lv[2]["created_at"], "2026-01-01T00:00:00Z")

    def test_utf8_and_space_filename_churn_and_scan(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        utf8_file = self.repo / "src" / "café.py"
        space_file = self.repo / "src" / "my module.py"
        utf8_file.write_text("x = 1\n", encoding="utf-8")
        space_file.write_text("y = 1\n", encoding="utf-8")
        run_git(self.repo, "add", "src/café.py", "src/my module.py")
        run_git(self.repo, "commit", "-q", "-m", "add unicode and space files")

        # Give src/café.py 3 more commits of churn so churn_90d=4 matches unquoted path!
        for i in range(3):
            utf8_file.write_text(f"x = {i + 2}\n", encoding="utf-8")
            run_git(self.repo, "add", "src/café.py")
            run_git(self.repo, "commit", "-q", "-m", f"churn cafe {i}")

        scan = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        by_path = {f["path"]: f for f in scan["files"]}
        self.assertIn("src/café.py", by_path)
        self.assertIn("src/my module.py", by_path)
        self.assertIn("churn_90d=4", by_path["src/café.py"]["priority_reason"])
        self.assertIn("churn_90d=1", by_path["src/my module.py"]["priority_reason"])
        self.assertEqual(scan["files"][0]["path"], "src/café.py")

    def test_batch_record_audit_many_files_matches_head_blobs(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        batch_dir = self.repo / "batch"
        batch_dir.mkdir()
        rel_files: list[str] = []
        for idx in range(25):
            fname = f"batch/mod_{idx:02d}.py"
            (self.repo / fname).write_text(f"VAL = {idx}\n", encoding="utf-8")
            rel_files.append(fname)
        run_git(self.repo, "add", "batch")
        run_git(self.repo, "commit", "-q", "-m", "add 25 batch files")

        rec = json.loads(
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--run-id", "batch-25",
                "--repo", str(self.repo), "--format", "json", "--files", *rel_files,
            ).stdout
        )
        self.assertEqual(rec["files_recorded"], 25)
        scan = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--path", "batch/", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(scan["summary"]["up_to_date"], 25)
        self.assertEqual(scan["files"], [])

    def test_same_second_higher_lens_version_wins_over_alphabetically_later_v1_run_id(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        # Record v2 with run_id 'aaa-v2' and v1 with run_id 'zzz-v1' at the exact same created_at timestamp
        rec_v2 = json.loads(
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--lens-version", "2",
                "--files", "src/auth.py", "--run-id", "aaa-v2", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        rec_v1 = json.loads(
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--lens-version", "1",
                "--files", "src/auth.py", "--run-id", "zzz-v1", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        ts = "2026-07-01T12:00:00Z"
        for p in (self.repo / rec_v2["manifest_path"], self.repo / rec_v1["manifest_path"]):
            doc = json.loads(p.read_text(encoding="utf-8"))
            doc["created_at"] = ts
            p.write_text(json.dumps(doc, indent=2), encoding="utf-8")

        scan = json.loads(
            run_mallet(
                "scan", "--lens", "bug-audit", "--min-lens-version", "2",
                "--history-depth", "0", "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        # src/auth.py was audited at v2 in that same second -> MUST be up_to_date, NOT stale_lens_version!
        self.assertNotIn("src/auth.py", [f["path"] for f in scan["files"]])
        self.assertEqual(scan["summary"]["up_to_date"], 1)


if __name__ == "__main__":
    unittest.main()
