"""Tests for deterministic `mallet next` action router."""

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


class TestNextActionRouter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)
        run_mallet("init", "--repo", str(self.repo))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_next_routes_scan_issue_cap_and_stale_dead_ends(self) -> None:
        # 1. Default scan route returns audit_files with targets
        n1 = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n1["action"], "audit_files")
        self.assertEqual(n1["lens"], "bug-audit")
        self.assertIn("src/a.py", n1["targets"])

        # 2. Issue cap reached in issue-only mode returns issue_cap_reached
        forge_file = self.repo / "forge.json"
        forge_file.write_text(json.dumps([{"number": i} for i in range(20)]), encoding="utf-8")
        n_cap = json.loads(
            run_mallet(
                "next", "--lens", "bug-audit", "--mode", "issue-only",
                "--forge-json", str(forge_file), "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_cap["action"], "issue_cap_reached")

        # 3. Stale dead_end takes priority and routes to revisit_dead_ends
        run_mallet(
            "research", "add", "--id", "perf/cache-test", "--title", "Cache test",
            "--dead-end", "Static dict", "--reason", "OOM", "--watch-files", "src/a.py",
            "--repo", str(self.repo),
        )
        (self.repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/a.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "edit a"], check=True)

        n_stale = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n_stale["action"], "revisit_dead_ends")
        self.assertIn("update-dead-end", n_stale["recommended_command"])

    def test_next_dual_mode_claim_issue_priority_and_lens_rotation(self) -> None:
        # 1. Create an open unclaimed local issue -> hybrid/pr mode MUST return claim_issue BEFORE scanning
        issue_path = self.repo / ".mallet" / "issues" / "open-1.json"
        issue_path.write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "scope": ["src/a.py"],
                    "evidence": "Bug in a.py",
                    "acceptance_criteria": ["Fix a.py"],
                    "verification_command": "pytest",
                    "fingerprint": "bug-audit:a.py:open-001",
                }
            ),
            encoding="utf-8",
        )
        n_claim = json.loads(
            run_mallet("next", "--mode", "hybrid", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n_claim["action"], "claim_issue")
        self.assertIn(".mallet/issues/open-1.json", n_claim["targets"])
        self.assertIn("mallet issue claim", n_claim["recommended_command"])

        # Remove issue so we can test lens rotation
        issue_path.unlink()

        # 2. Audit all files under bug-audit so bug-audit is 100% covered
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--files", "src/a.py", "src/b.py",
            "--run-id", "rot-1", "--repo", str(self.repo),
        )
        # --lenses bug-audit,security rotates cleanly to security instead of stopping!
        n_rot = json.loads(
            run_mallet(
                "next", "--lenses", "bug-audit,security", "--mode", "hybrid",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_rot["action"], "audit_files")
        self.assertEqual(n_rot["lens"], "security")
        self.assertEqual(n_rot["details"]["checked_lenses"], ["bug-audit", "security"])

    def test_next_path_scoped_issues_priority_order_and_soft_warning_non_hijack(self) -> None:
        # Create two open issues: P2 in services/billing/ and P0 in services/auth/
        (self.repo / ".mallet" / "issues" / "a-billing.json").write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "priority": "P2",
                    "scope": ["services/billing/pay.py"],
                    "evidence": "Billing edge case",
                    "acceptance_criteria": ["Fix billing"],
                    "verification_command": "pytest",
                    "fingerprint": "bug-audit:billing:p2-0001",
                }
            ),
            encoding="utf-8",
        )
        (self.repo / ".mallet" / "issues" / "z-auth.json").write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "priority": "P0",
                    "scope": ["services/auth/login.py"],
                    "evidence": "Auth bypass",
                    "acceptance_criteria": ["Fix auth"],
                    "verification_command": "pytest",
                    "fingerprint": "bug-audit:auth:p0-0001",
                }
            ),
            encoding="utf-8",
        )

        # Add a soft-warning dead_end (unreachable commit on shallow clone)
        run_mallet(
            "research", "add", "--id", "perf/shallow-warn", "--title", "Shallow warn",
            "--dead-end", "Old approach", "--reason", "Slow",
            "--watch-files", "src/a.py", "--commit", "deadbeef" * 5,
            "--repo", str(self.repo),
        )
        # Strip watched_file_hashes if present so it exercises commit_unreachable soft warning
        res_file = self.repo / ".mallet" / "research" / "perf" / "shallow-warn.json"
        rdoc = json.loads(res_file.read_text(encoding="utf-8"))
        rdoc["dead_ends"][0].pop("watched_file_hashes", None)
        res_file.write_text(json.dumps(rdoc, indent=2), encoding="utf-8")

        # 1. Soft warning MUST NOT hijack next ahead of claim_issue, and P0 MUST rank ahead of P2!
        n_pri = json.loads(
            run_mallet("next", "--mode", "hybrid", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n_pri["action"], "claim_issue")
        self.assertEqual(n_pri["targets"][0], ".mallet/issues/z-auth.json")
        self.assertTrue(len(n_pri["warnings"]) >= 1)

        # 2. --path services/billing/ filters out services/auth/ issue
        n_bill = json.loads(
            run_mallet(
                "next", "--mode", "hybrid", "--path", "services/billing/",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_bill["action"], "claim_issue")
        self.assertEqual(n_bill["targets"], [".mallet/issues/a-billing.json"])

        # 3. --path src/ has no matching claimable issues -> falls through cleanly to audit_files
        n_src = json.loads(
            run_mallet(
                "next", "--mode", "hybrid", "--path", "src/",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_src["action"], "audit_files")

        # 4. experiment close --run-id and experiment list CLI parity
        run_mallet(
            "experiment", "init", "--run-id", "cli-par-1", "--metric", "ms", "--direction", "minimize",
            "--repo", str(self.repo),
        )
        run_mallet(
            "experiment", "close", "--run-id", "cli-par-1", "--status", "completed",
            "--reason", "target met", "--repo", str(self.repo),
        )
        listed_all = json.loads(
            run_mallet("experiment", "list", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(listed_all["count"], 1)
        listed_act = json.loads(
            run_mallet("experiment", "list", "--status", "active", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(listed_act["count"], 0)

    def test_next_min_lens_version_routes_stale_files(self) -> None:
        # Audit all files at lens_version 1
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--lens-version", "1",
            "--files", "src/a.py", "src/b.py", "--run-id", "next-lv1", "--repo", str(self.repo),
        )
        # At default min_lens_version=1, next stops
        n1 = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n1["action"], "stop")

        # At --min-lens-version 2, next routes stale files to audit_files
        n2 = json.loads(
            run_mallet(
                "next", "--lens", "bug-audit", "--min-lens-version", "2",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n2["action"], "audit_files")
        self.assertIn("src/a.py", n2["targets"])
        self.assertIn("--min-lens-version 2", n2["recommended_command"])


if __name__ == "__main__":
    unittest.main()
