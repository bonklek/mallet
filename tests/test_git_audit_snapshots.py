"""Tests for shallow clones, renames, churn/priority ranking, path scoping, and UTF-8/space paths."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_git_audit import init_sample_repo, run_git, run_mallet


class TestGitAuditSnapshots(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        init_sample_repo(self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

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


if __name__ == "__main__":
    unittest.main()
