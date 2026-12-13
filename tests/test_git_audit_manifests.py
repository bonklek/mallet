"""Tests for batched manifest loading, audit-compact, and lens-version tie-breaking."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.test_git_audit import init_sample_repo, run_git, run_mallet


class TestGitAuditManifests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        init_sample_repo(self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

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

    def test_audit_compact_preserves_contract_blobs_and_is_idempotent(self) -> None:
        run_mallet("init", "--repo", str(self.repo))
        cfg_path = self.repo / ".mallet" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["contract_dependencies"] = [
            {
                "name": "utils-to-auth",
                "contracts": ["src/utils.py"],
                "dependents": ["src/auth.py", "src/billing.py"],
                "lenses": ["bug-audit"],
            }
        ]
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        # Record 2 v1 manifests and 1 v2 manifest with contract_blobs
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--lens-version", "1",
            "--files", "src/auth.py", "--run-id", "c-v1-a", "--repo", str(self.repo),
        )
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--lens-version", "1",
            "--files", "src/utils.py", "--run-id", "c-v1-b", "--repo", str(self.repo),
        )
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--lens-version", "2",
            "--files", "src/billing.py", "--run-id", "c-v2-a", "--repo", str(self.repo),
        )

        # First compaction collapses 3 manifests into 2 (v2 + v1) and MUST preserve contract_blobs
        comp1 = json.loads(
            run_mallet("audit-compact", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertTrue(comp1["compacted"])
        self.assertEqual(len(comp1["output_manifests"]), 2)

        # Zero stale_dependency false positives after compaction
        scan_after = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--history-depth", "0", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(scan_after["summary"]["stale_dependency"], 0)
        self.assertEqual(scan_after["summary"]["up_to_date"], 3)

        # Second compaction MUST be a no-op (idempotent across multi-version buckets) with zero .tmp files
        before_files = sorted(p.name for p in (self.repo / ".mallet" / "audits").iterdir())
        comp2 = json.loads(
            run_mallet("audit-compact", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertFalse(comp2["compacted"])
        after_files = sorted(p.name for p in (self.repo / ".mallet" / "audits").iterdir())
        self.assertEqual(before_files, after_files)
        self.assertFalse(any(name.endswith(".tmp") for name in after_files))

    def test_load_manifest_blocks_traversal_and_external_state_dir_compacts_cleanly(self) -> None:
        import sys
        repo_root = Path(__file__).resolve().parent.parent
        sys.path.insert(0, str(repo_root / "tools"))
        from mallet_cli.audit_manifests import load_manifest

        with tempfile.TemporaryDirectory() as ext_tmp:
            ext_state = Path(ext_tmp) / "mallet-state"
            outside_secret = Path(ext_tmp) / "outside_secret.json"
            outside_secret.write_text(json.dumps({"lens": "bug-audit", "files": {"src/auth.py": "deadbeef"}}), encoding="utf-8")

            run_mallet("init", "--repo", str(self.repo), "--state-dir", str(ext_state))
            rec1 = json.loads(
                run_mallet(
                    "record-audit", "--lens", "bug-audit", "--files", "src/auth.py",
                    "--run-id", "ext-1", "--repo", str(self.repo), "--state-dir", str(ext_state), "--format", "json",
                ).stdout
            )
            run_mallet(
                "record-audit", "--lens", "bug-audit", "--files", "src/billing.py",
                "--run-id", "ext-2", "--repo", str(self.repo), "--state-dir", str(ext_state), "--format", "json",
            )

            # Valid state:// URI resolves inside external state_dir
            loaded = load_manifest(self.repo, rec1["manifest_path"], state_dir=ext_state)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded["run_id"], "ext-1")

            # Traversal via state://, relative .., and out-of-repo absolute paths MUST be blocked
            self.assertIsNone(load_manifest(self.repo, "state://../outside_secret.json", state_dir=ext_state))
            self.assertIsNone(load_manifest(self.repo, "state://..\\outside_secret.json", state_dir=ext_state))
            self.assertIsNone(load_manifest(self.repo, str(outside_secret), state_dir=ext_state))
            self.assertIsNone(load_manifest(self.repo, "../../etc/passwd", state_dir=ext_state))

            # Compacting external state_dir works cleanly and leaves target repo git status clean
            comp = json.loads(
                run_mallet(
                    "audit-compact", "--lens", "bug-audit",
                    "--repo", str(self.repo), "--state-dir", str(ext_state), "--format", "json",
                ).stdout
            )
            self.assertTrue(comp["compacted"])
            self.assertEqual(comp["files_count"], 2)
            self.assertEqual(run_git(self.repo, "status", "--porcelain"), "")
            scan_ext = json.loads(
                run_mallet(
                    "scan", "--lens", "bug-audit", "--history-depth", "0",
                    "--repo", str(self.repo), "--state-dir", str(ext_state), "--format", "json",
                ).stdout
            )
            self.assertEqual(scan_ext["summary"]["up_to_date"], 2)


if __name__ == "__main__":
    unittest.main()
