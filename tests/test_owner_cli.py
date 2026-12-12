"""Tests for `--owner` CODEOWNERS scoping across `mallet scan`, `mallet next`, and `mallet autocritique`."""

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


class TestOwnerCliScoping(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)

        # CODEOWNERS with multiple teams, last-match-wins override, and root-level file
        (self.repo / ".github").mkdir(parents=True)
        (self.repo / ".github" / "CODEOWNERS").write_text(
            "\n".join(
                [
                    "/app.py @org/core",
                    "/services/payments/ @org/payments",
                    "/services/payments/ledger.py @org/finance",
                    "/services/auth/ @org/auth",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        (self.repo / "services" / "payments" / "api").mkdir(parents=True)
        (self.repo / "services" / "auth").mkdir(parents=True)

        (self.repo / "app.py").write_text("print('root app')\n", encoding="utf-8")
        (self.repo / "services" / "payments" / "charge.py").write_text("def charge(): return 1\n", encoding="utf-8")
        (self.repo / "services" / "payments" / "api" / "routes.py").write_text("def route(): return 2\n", encoding="utf-8")
        (self.repo / "services" / "payments" / "ledger.py").write_text("def post(): return 3\n", encoding="utf-8")
        (self.repo / "services" / "auth" / "app.py").write_text("print('auth app')\n", encoding="utf-8")
        big_auth = "\n".join(f"def auth_fn_{i}(): return {i}" for i in range(560)) + "\n"
        (self.repo / "services" / "auth" / "monolith.py").write_text(big_auth, encoding="utf-8")

        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        self.common = ["--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"]
        run_mallet("init", *self.common)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scan_owner_repeatable_intersection_and_unmatched(self) -> None:
        # 1. Single owner respects last-match-wins (ledger.py belongs to @org/finance, not @org/payments)
        res = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--owner", "@org/payments", *self.common).stdout
        )
        paths = sorted(item["path"] for item in res["files"])
        self.assertEqual(
            paths,
            ["services/payments/api/routes.py", "services/payments/charge.py"],
        )
        self.assertEqual(res["owners"], ["@org/payments"])
        self.assertEqual(res["unmatched_owners"], [])
        self.assertEqual(res["warnings"], [])

        # 2. Repeatable --owner unions both owners
        res_union = json.loads(
            run_mallet(
                "scan",
                "--lens", "bug-audit",
                "--owner", "@org/payments",
                "--owner", "@org/finance",
                *self.common,
            ).stdout
        )
        union_paths = sorted(item["path"] for item in res_union["files"])
        self.assertEqual(
            union_paths,
            [
                "services/payments/api/routes.py",
                "services/payments/charge.py",
                "services/payments/ledger.py",
            ],
        )

        # 3. Root-level file ownership does not leak same-named file in subdirectory
        res_core = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--owner", "@org/core", *self.common).stdout
        )
        self.assertEqual([item["path"] for item in res_core["files"]], ["app.py"])

        # 4. --owner combined with --path intersects cleanly
        res_inter = json.loads(
            run_mallet(
                "scan",
                "--lens", "bug-audit",
                "--owner", "@org/payments",
                "--path", "services/payments/api",
                *self.common,
            ).stdout
        )
        self.assertEqual([item["path"] for item in res_inter["files"]], ["services/payments/api/routes.py"])

        # 5. Disjoint --owner + --path yields 0 files + warning (never expands to full repo)
        res_disjoint = json.loads(
            run_mallet(
                "scan",
                "--lens", "bug-audit",
                "--owner", "@org/payments",
                "--path", "services/auth",
                *self.common,
            ).stdout
        )
        self.assertEqual(res_disjoint["files"], [])
        self.assertEqual(res_disjoint["summary"]["total_tracked"], 0)
        self.assertTrue(any("intersection" in w.lower() for w in res_disjoint["warnings"]))

        # 6. Unmatched owner yields 0 files + unmatched_owners + warning (never expands to full repo)
        res_unmatched = json.loads(
            run_mallet("scan", "--lens", "bug-audit", "--owner", "@org/ghost", *self.common).stdout
        )
        self.assertEqual(res_unmatched["files"], [])
        self.assertEqual(res_unmatched["summary"]["total_tracked"], 0)
        self.assertEqual(res_unmatched["unmatched_owners"], ["@org/ghost"])
        self.assertTrue(any("@org/ghost" in w for w in res_unmatched["warnings"]))

    def test_next_owner_standard_high_and_unmatched(self) -> None:
        # 1. Standard ambition: next routes only to @org/payments files
        nxt = json.loads(
            run_mallet("next", "--ambition", "standard", "--owner", "@org/payments", *self.common).stdout
        )
        self.assertEqual(nxt["action"], "audit_files")
        self.assertEqual(
            sorted(nxt["targets"]),
            ["services/payments/api/routes.py", "services/payments/charge.py"],
        )
        self.assertIn("--owner @org/payments", nxt["recommended_command"])
        self.assertEqual(nxt["details"]["scoped_owners"], ["@org/payments"])
        self.assertEqual(nxt["details"]["unmatched_owners"], [])

        # 2. --owner + --path intersection in next
        nxt_inter = json.loads(
            run_mallet(
                "next",
                "--ambition", "standard",
                "--owner", "@org/payments",
                "--path", "services/payments/api",
                *self.common,
            ).stdout
        )
        self.assertEqual(nxt_inter["action"], "audit_files")
        self.assertEqual(nxt_inter["targets"], ["services/payments/api/routes.py"])

        # 3. High ambition: autocritique dossier is scoped strictly to @org/payments (excludes auth monolith)
        nxt_high = json.loads(
            run_mallet("next", "--ambition", "high", "--owner", "@org/payments", *self.common).stdout
        )
        self.assertEqual(nxt_high["action"], "run_autocritique")
        embedded = nxt_high["details"]["strategic_dossier"]
        self.assertEqual(embedded["summary"]["total_files"], 2)
        self.assertEqual(embedded["summary"]["monolith_file_count"], 0)
        self.assertNotIn("services/auth/monolith.py", json.dumps(embedded))

        # 4. Unmatched owner in both standard and high ambition stops with warning (never expands to full repo)
        for tier in ("standard", "high"):
            nxt_bad = json.loads(
                run_mallet("next", "--ambition", tier, "--owner", "@org/unknown", *self.common).stdout
            )
            self.assertEqual(nxt_bad["action"], "stop")
            self.assertEqual(nxt_bad["targets"], [])
            self.assertEqual(nxt_bad["details"]["unmatched_owners"], ["@org/unknown"])
            self.assertTrue(any("@org/unknown" in w for w in nxt_bad["warnings"]))

    def test_autocritique_owner_scoping_and_missing_codeowners(self) -> None:
        # 1. Autocritique scoped to @org/payments excludes @org/auth's 560-LOC monolith
        dossier_pay = json.loads(
            run_mallet("autocritique", "--owner", "@org/payments", *self.common).stdout
        )
        self.assertEqual(dossier_pay["summary"]["total_files"], 2)
        self.assertEqual(dossier_pay["summary"]["monolith_file_count"], 0)
        self.assertEqual(dossier_pay["scoped_owners"], ["@org/payments"])
        self.assertEqual(dossier_pay["unmatched_owners"], [])
        self.assertNotIn("services/auth/monolith.py", json.dumps(dossier_pay))

        # 2. Autocritique scoped to @org/auth sees the auth monolith and excludes payments
        dossier_auth = json.loads(
            run_mallet("autocritique", "--owner", "@org/auth", *self.common).stdout
        )
        self.assertEqual(dossier_auth["summary"]["total_files"], 2)
        self.assertEqual(dossier_auth["summary"]["monolith_file_count"], 1)
        self.assertEqual(dossier_auth["top_monoliths"][0]["path"], "services/auth/monolith.py")
        self.assertNotIn("services/payments/charge.py", json.dumps(dossier_auth))

        # 3. Unmatched owner in autocritique returns 0 files, 0 candidate areas, and clear warning
        dossier_bad = json.loads(
            run_mallet("autocritique", "--owner", "@org/nobody", *self.common).stdout
        )
        self.assertEqual(dossier_bad["summary"]["total_files"], 0)
        self.assertEqual(dossier_bad["candidate_areas"], [])
        self.assertEqual(dossier_bad["unmatched_owners"], ["@org/nobody"])
        self.assertTrue(any("@org/nobody" in w for w in dossier_bad["warnings"]))

        # 4. Repo with no CODEOWNERS file warns clearly instead of expanding to full repo
        with tempfile.TemporaryDirectory() as tmp2:
            repo2 = Path(tmp2) / "repo2"
            state2 = Path(tmp2) / "state2"
            repo2.mkdir()
            subprocess.run(["git", "init", "-q", str(repo2)], check=True)
            subprocess.run(["git", "-C", str(repo2), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo2), "config", "user.name", "T"], check=True)
            (repo2 / "main.py").write_text("print('hi')\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo2), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo2), "commit", "-q", "-m", "init"], check=True)
            common2 = ["--repo", str(repo2), "--state-dir", str(state2), "--format", "json"]
            run_mallet("init", *common2)

            scan2 = json.loads(
                run_mallet("scan", "--lens", "bug-audit", "--owner", "@org/any", *common2).stdout
            )
            self.assertEqual(scan2["files"], [])
            self.assertEqual(scan2["unmatched_owners"], ["@org/any"])
            self.assertTrue(any("CODEOWNERS" in w for w in scan2["warnings"]))

            auto2 = json.loads(
                run_mallet("autocritique", "--owner", "@org/any", *common2).stdout
            )
            self.assertEqual(auto2["summary"]["total_files"], 0)
            self.assertEqual(auto2["unmatched_owners"], ["@org/any"])
            self.assertTrue(any("CODEOWNERS" in w for w in auto2["warnings"]))


if __name__ == "__main__":
    unittest.main()
