"""Tests for Wave 6 issue budget-check lockout fix, worker normalization, and claimable-queue listing."""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.issue_validator import (
    check_issue_budget,
    claim_issue,
    compute_fingerprint,
    create_issue,
    list_issues,
    release_issue,
    validate_issue,
)


def _make_json_issue(
    path: Path,
    *,
    title: str = "Fix bug",
    lens: str = "bug-audit",
    scope: list[str] | None = None,
    fingerprint: str = "fp-default-12345678",
    priority: str = "P1",
    status: str | None = None,
    claim: dict | None = None,
) -> Path:
    doc: dict = {
        "version": 1,
        "title": title,
        "lens": lens,
        "scope": scope or ["src/app.py"],
        "evidence": "Failing test repro",
        "acceptance_criteria": ["Test passes"],
        "verification_command": "pytest",
        "fingerprint": fingerprint,
        "priority": priority,
    }
    if status is not None:
        doc["status"] = status
    if claim is not None:
        doc["claim"] = claim
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _make_md_issue(
    path: Path,
    *,
    title: str = "Markdown issue",
    lens: str = "security",
    scope: str = "src/auth.py",
    fingerprint: str = "fp-md-12345678",
    status: str | None = None,
) -> Path:
    lines = [
        f"Title: {title}",
        f"Lens: {lens}",
        f"Scope: {scope}",
        f"Fingerprint: {fingerprint}",
    ]
    if status is not None:
        lines.append(f"Status: {status}")
    lines.extend(
        [
            "",
            "## Evidence",
            "Repro details.",
            "",
            "## Acceptance Criteria",
            "- Fixed.",
            "",
            "## Verification Command",
            "pytest",
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class TestIssueCollab(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.issues_dir = self.repo / ".mallet" / "issues"
        self.issues_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_budget_check_excludes_pr_linked_and_closed_issues(self) -> None:
        iss1 = _make_json_issue(self.issues_dir / "iss-1.json", fingerprint="fp-budget-0001")
        iss2 = _make_json_issue(self.issues_dir / "iss-2.json", fingerprint="fp-budget-0002", status="closed")
        iss3 = _make_md_issue(self.issues_dir / "iss-3.md", fingerprint="fp-budget-0003", status="resolved")
        _make_json_issue(self.issues_dir / "iss-4.json", fingerprint="fp-budget-0004", status="done")

        # Initially iss1 is open; iss2, iss3, iss4 are closed/resolved/done
        b1 = check_issue_budget(repo=self.repo, max_open=1)
        self.assertFalse(b1["ok"])
        self.assertEqual(b1["status"], "ISSUE_CAP_REACHED")
        self.assertEqual(b1["open_count"], 1)
        self.assertEqual(b1["excluded_count"], 3)

        # Claim and release iss1 with a pr_url -> open_count drops to 0, unlocking budget!
        claim_issue(iss1, worker="worker-1", repo=self.repo)
        release_issue(iss1, worker="worker-1", pr_url="https://github.com/org/repo/pull/42", repo=self.repo)

        b2 = check_issue_budget(repo=self.repo, max_open=1)
        self.assertTrue(b2["ok"])
        self.assertEqual(b2["status"], "OK")
        self.assertEqual(b2["open_count"], 0)
        self.assertEqual(b2["excluded_count"], 4)
        self.assertEqual(b2["remaining"], 1)

        # Verify Markdown issue released with pr_url is also excluded
        md_open = _make_md_issue(self.issues_dir / "iss-5.md", fingerprint="fp-budget-0005")
        self.assertEqual(check_issue_budget(repo=self.repo, max_open=5)["open_count"], 1)
        claim_issue(md_open, worker="worker-2", repo=self.repo)
        release_issue(md_open, worker="worker-2", pr_url="https://github.com/org/repo/pull/43", repo=self.repo)
        self.assertEqual(check_issue_budget(repo=self.repo, max_open=5)["open_count"], 0)

        # Unused local var check
        self.assertTrue(iss2.is_file() and iss3.is_file())

    def test_budget_check_excludes_closed_forge_issues(self) -> None:
        forge_path = self.repo / "forge.json"
        forge_path.write_text(
            json.dumps(
                [
                    {"number": 1, "title": "Open issue", "state": "OPEN", "body": "Scope: src/a.py"},
                    {"number": 2, "title": "Closed issue", "state": "CLOSED", "body": "Scope: src/b.py"},
                    {
                        "number": 3,
                        "title": "PR linked issue",
                        "state": "OPEN",
                        "pr_url": "https://github.com/org/repo/pull/9",
                        "body": "Scope: src/c.py",
                    },
                ]
            ),
            encoding="utf-8",
        )
        budget = check_issue_budget(repo=self.repo, max_open=2, forge_json=forge_path)
        self.assertTrue(budget["ok"])
        self.assertEqual(budget["open_count"], 1)
        self.assertEqual(budget["excluded_count"], 2)

    def test_worker_whitespace_normalization_in_claim_and_release(self) -> None:
        iss = _make_json_issue(self.issues_dir / "ws.json", fingerprint="fp-ws-12345678")

        c1 = claim_issue(iss, worker="  worker-alpha  ", repo=self.repo)
        self.assertTrue(c1["ok"])
        self.assertEqual(c1["worker"], "worker-alpha")
        self.assertEqual(c1["claim"]["claimed_by"], "worker-alpha")

        # Same worker without spaces can renew lease (must NOT return LEASE_HELD)
        c2 = claim_issue(iss, worker="worker-alpha", repo=self.repo)
        self.assertTrue(c2["ok"])
        self.assertEqual(c2["status"], "CLAIMED")

        # Different worker with spaces is rejected and returns stripped worker
        c3 = claim_issue(iss, worker="  worker-beta ", repo=self.repo)
        self.assertFalse(c3["ok"])
        self.assertEqual(c3["status"], "LEASE_HELD")
        self.assertEqual(c3["worker"], "worker-beta")

        # Release with padded worker succeeds; whitespace-only pr_url normalizes to None
        r1 = release_issue(iss, worker=" worker-alpha\t", pr_url="   ", repo=self.repo)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["worker"], "worker-alpha")
        self.assertIsNone(r1["pr_url"])
        self.assertIsNone(r1["claim"]["pr_url"])

    def test_list_issues_classifies_all_five_queue_states_and_pr_collisions(self) -> None:
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        future_iso = (now + dt.timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        past_iso = (now - dt.timedelta(hours=1)).isoformat().replace("+00:00", "Z")

        # 1. unclaimed (P0)
        _make_json_issue(
            self.issues_dir / "01-unclaimed.json",
            title="Unclaimed P0",
            scope=["src/core.py"],
            fingerprint="fp-q-00000001",
            priority="P0",
        )
        # 2. unclaimed but colliding with an open PR
        _make_json_issue(
            self.issues_dir / "02-pr-collision.json",
            title="Colliding unclaimed",
            scope=["src/busy.py"],
            fingerprint="fp-q-00000002",
            priority="P0",
        )
        # 3. lease_expired
        _make_json_issue(
            self.issues_dir / "03-expired.json",
            title="Expired lease",
            scope=["src/stale.py"],
            fingerprint="fp-q-00000003",
            priority="P1",
            claim={
                "claimed_by": "worker-old",
                "claimed_at": past_iso,
                "lease_expires_at": past_iso,
                "pr_url": None,
            },
        )
        # 4. lease_active
        _make_json_issue(
            self.issues_dir / "04-active.json",
            title="Active lease",
            scope=["src/active.py"],
            fingerprint="fp-q-00000004",
            priority="P1",
            claim={
                "claimed_by": "worker-live",
                "claimed_at": now.isoformat().replace("+00:00", "Z"),
                "lease_expires_at": future_iso,
                "pr_url": None,
            },
        )
        # 5. pr_linked
        _make_json_issue(
            self.issues_dir / "05-pr-linked.json",
            title="Linked to PR",
            scope=["src/done_pr.py"],
            fingerprint="fp-q-00000005",
            claim={
                "claimed_by": None,
                "claimed_at": None,
                "lease_expires_at": None,
                "pr_url": "https://github.com/org/repo/pull/77",
            },
        )
        # 6. closed
        _make_json_issue(
            self.issues_dir / "06-closed.json",
            title="Closed task",
            scope=["src/closed.py"],
            fingerprint="fp-q-00000006",
            status="closed",
        )

        # Also include a forge issue (unclaimed)
        forge_path = self.repo / "forge.json"
        forge_path.write_text(
            json.dumps(
                [
                    {
                        "number": 101,
                        "url": "https://github.com/org/repo/issues/101",
                        "title": "Forge unclaimed",
                        "state": "OPEN",
                        "body": "Lens: security\nScope: src/forge_target.py\nFingerprint: fp-forge-0101",
                    }
                ]
            ),
            encoding="utf-8",
        )

        # Open PR touching src/busy.py
        prs_path = self.repo / "prs.json"
        prs_path.write_text(
            json.dumps(
                [
                    {
                        "number": 55,
                        "title": "WIP busy",
                        "url": "https://github.com/org/repo/pull/55",
                        "files": [{"path": "src/busy.py"}],
                    }
                ]
            ),
            encoding="utf-8",
        )

        res = list_issues(repo=self.repo, forge_json=forge_path, prs_json=prs_path)
        self.assertEqual(res["total_count"], 7)
        self.assertEqual(
            res["counts"],
            {
                "unclaimed": 3,  # 01-unclaimed, 02-pr-collision, forge#101
                "lease_expired": 1,
                "lease_active": 1,
                "pr_linked": 1,
                "closed": 1,
            },
        )
        # Open count excludes pr_linked and closed (7 - 2 = 5)
        self.assertEqual(res["open_count"], 5)
        # Claimable excludes 02-pr-collision (open_pr_collision), lease_active, pr_linked, closed -> 3 claimable
        self.assertEqual(res["claimable_count"], 3)
        claimable_titles = [item["title"] for item in res["claimable"]]
        self.assertEqual(claimable_titles, ["Unclaimed P0", "Forge unclaimed", "Expired lease"])

        by_title = {item["title"]: item for item in res["issues"]}
        self.assertTrue(by_title["Colliding unclaimed"]["open_pr_collision"])
        self.assertFalse(by_title["Colliding unclaimed"]["claimable"])
        self.assertEqual(by_title["Colliding unclaimed"]["queue_state"], "unclaimed")
        self.assertEqual(by_title["Expired lease"]["queue_state"], "lease_expired")
        self.assertTrue(by_title["Expired lease"]["claimable"])
        self.assertEqual(by_title["Active lease"]["queue_state"], "lease_active")
        self.assertFalse(by_title["Active lease"]["claimable"])
        self.assertEqual(by_title["Linked to PR"]["queue_state"], "pr_linked")
        self.assertEqual(by_title["Closed task"]["queue_state"], "closed")

    def test_list_issues_filters_by_paths_prefix(self) -> None:
        _make_json_issue(
            self.issues_dir / "auth-1.json",
            title="Auth bug",
            scope=["services/auth/login.py"],
            fingerprint="fp-path-auth-001",
            priority="P0",
        )
        _make_json_issue(
            self.issues_dir / "billing-1.json",
            title="Billing bug",
            scope=["services/billing/invoice.py"],
            fingerprint="fp-path-bill-001",
            priority="P0",
        )
        _make_json_issue(
            self.issues_dir / "shared-1.json",
            title="Shared multi-scope",
            scope=["services/billing/tax.py", "services/auth/session.py"],
            fingerprint="fp-path-both-001",
            priority="P1",
        )

        res_auth = list_issues(repo=self.repo, paths=["services/auth/"])
        self.assertEqual(res_auth["total_count"], 2)
        self.assertEqual(res_auth["claimable_count"], 2)
        self.assertEqual(
            [item["title"] for item in res_auth["claimable"]],
            ["Auth bug", "Shared multi-scope"],
        )

        res_billing = list_issues(repo=self.repo, paths=["services/billing/invoice.py"])
        self.assertEqual(res_billing["total_count"], 1)
        self.assertEqual(res_billing["claimable"][0]["title"], "Billing bug")

    def test_compute_fingerprint_and_create_issue_scaffolding(self) -> None:
        fp1 = compute_fingerprint("bug-audit", ["./src/b.py", "src/a.py"], "Fix  Null  Crash")
        fp2 = compute_fingerprint("BUG-AUDIT", ["src/a.py", "src/b.py"], "fix null crash")
        self.assertEqual(fp1, fp2)
        self.assertRegex(fp1, r"^bug-audit-[0-9a-f]{12}$")

        # Create JSON issue and verify it passes validate_issue
        created = create_issue(
            lens="bug-audit",
            title="Fix null crash in parser",
            scope=["src/parser.py"],
            evidence="Repro fails with AttributeError on empty string.",
            acceptance_criteria="Parser returns empty AST without crashing.",
            verification_command="pytest tests/test_parser.py",
            priority="P0",
            out_of_scope="Lexer refactoring",
            fmt="json",
            repo=self.repo,
        )
        self.assertTrue(created["ok"])
        self.assertEqual(created["status"], "CREATED")
        self.assertEqual(created["fingerprint"], compute_fingerprint("bug-audit", ["src/parser.py"], "Fix null crash in parser"))
        val = validate_issue(Path(created["abs_path"]), repo=self.repo)
        self.assertTrue(val["valid"], f"Expected valid issue, got errors: {val['errors']}")

        # Duplicate creation is blocked cleanly
        dup = create_issue(
            lens="bug-audit",
            title="Fix null crash in parser",
            scope=["src/parser.py"],
            evidence="Same bug",
            acceptance_criteria="Fixed",
            verification_command="pytest",
            fmt="json",
            repo=self.repo,
        )
        self.assertFalse(dup["ok"])
        self.assertEqual(dup["status"], "DUPLICATE_OR_OVERLAP")
        self.assertTrue(len(dup["errors"]) >= 1)

        # Create Markdown issue on disjoint scope and verify it passes validate_issue
        created_md = create_issue(
            lens="security",
            title="Harden JWT signature check",
            scope=["src/auth/jwt.py"],
            evidence="alg=none accepted in unit test.",
            acceptance_criteria="Reject alg=none tokens with 401.",
            verification_command="pytest tests/test_jwt.py",
            priority="P0",
            fmt="markdown",
            repo=self.repo,
        )
        self.assertTrue(created_md["ok"])
        self.assertTrue(created_md["abs_path"].endswith(".md"))
        val_md = validate_issue(Path(created_md["abs_path"]), repo=self.repo)
        self.assertTrue(val_md["valid"], f"Expected valid markdown issue, got errors: {val_md['errors']}")

    def test_closed_and_pr_linked_issues_do_not_block_new_semantic_overlap(self) -> None:
        # 1. Create open bug-audit issue on src/auth.py
        iss1 = create_issue(
            lens="bug-audit",
            title="Fix empty password bug",
            scope=["src/auth.py"],
            evidence="Empty password accepted",
            acceptance_criteria="Reject empty password",
            verification_command="pytest",
            repo=self.repo,
        )
        self.assertTrue(iss1["ok"])

        # While iss1 is open, a second bug-audit issue on src/auth.py is blocked by semantic overlap
        blocked = create_issue(
            lens="bug-audit",
            title="Fix token expiry rounding",
            scope=["src/auth.py"],
            evidence="Off-by-one second",
            acceptance_criteria="Use >= comparison",
            verification_command="pytest",
            repo=self.repo,
        )
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["status"], "DUPLICATE_OR_OVERLAP")

        # Release iss1 with a pr_url -> now iss2 on src/auth.py is allowed!
        claim_issue(Path(iss1["abs_path"]), worker="worker-1", repo=self.repo)
        release_issue(
            Path(iss1["abs_path"]),
            worker="worker-1",
            pr_url="https://github.com/org/repo/pull/99",
            repo=self.repo,
        )

        iss2 = create_issue(
            lens="bug-audit",
            title="Fix token expiry rounding",
            scope=["src/auth.py"],
            evidence="Off-by-one second",
            acceptance_criteria="Use >= comparison",
            verification_command="pytest",
            repo=self.repo,
        )
        self.assertTrue(iss2["ok"], f"Expected pr_linked issue not to block new issue: {iss2}")
        self.assertTrue(validate_issue(Path(iss2["abs_path"]), repo=self.repo)["valid"])

        # Mark iss2 as closed -> iss3 on src/auth.py is also allowed!
        iss2_path = Path(iss2["abs_path"])
        doc2 = json.loads(iss2_path.read_text(encoding="utf-8"))
        doc2["status"] = "closed"
        iss2_path.write_text(json.dumps(doc2, indent=2), encoding="utf-8")

        iss3 = create_issue(
            lens="bug-audit",
            title="Fix unicode username normalization",
            scope=["src/auth.py"],
            evidence="NFKC mismatch",
            acceptance_criteria="Normalize usernames",
            verification_command="pytest",
            repo=self.repo,
        )
        self.assertTrue(iss3["ok"], f"Expected closed issue not to block new issue: {iss3}")
        self.assertTrue(validate_issue(Path(iss3["abs_path"]), repo=self.repo)["valid"])

    def test_create_issue_enforces_budget_cap_unless_ignored(self) -> None:
        cfg_path = self.repo / ".mallet" / "config.json"
        cfg_path.write_text(json.dumps({"max_open_issues": 1}), encoding="utf-8")

        r1 = create_issue(
            lens="bug-audit",
            title="First issue",
            scope=["src/one.py"],
            evidence="Bug 1",
            acceptance_criteria="Fix 1",
            verification_command="pytest",
            repo=self.repo,
        )
        self.assertTrue(r1["ok"])

        # Second issue hits ISSUE_CAP_REACHED
        r2 = create_issue(
            lens="bug-audit",
            title="Second issue",
            scope=["src/two.py"],
            evidence="Bug 2",
            acceptance_criteria="Fix 2",
            verification_command="pytest",
            repo=self.repo,
        )
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["status"], "ISSUE_CAP_REACHED")

        # Explicit override via ignore_budget=True succeeds
        r3 = create_issue(
            lens="bug-audit",
            title="Second issue",
            scope=["src/two.py"],
            evidence="Bug 2",
            acceptance_criteria="Fix 2",
            verification_command="pytest",
            repo=self.repo,
            ignore_budget=True,
        )
        self.assertTrue(r3["ok"])

    def test_claim_issue_rejects_closed_and_pr_linked_without_wiping_pr_url(self) -> None:
        # 1. Closed issue cannot be claimed
        closed_iss = _make_json_issue(
            self.issues_dir / "closed-claim.json",
            fingerprint="fp-closed-claim-01",
            status="closed",
        )
        res_closed = claim_issue(closed_iss, worker="worker-1", repo=self.repo)
        self.assertFalse(res_closed["ok"])
        self.assertEqual(res_closed["status"], "ISSUE_CLOSED")

        # 2. PR-linked issue cannot be re-claimed and must NOT wipe pr_url
        linked_iss = _make_json_issue(
            self.issues_dir / "linked-claim.json",
            fingerprint="fp-linked-claim-01",
        )
        claim_issue(linked_iss, worker="worker-1", repo=self.repo)
        release_issue(
            linked_iss,
            worker="worker-1",
            pr_url="https://github.com/org/repo/pull/777",
            repo=self.repo,
        )
        res_linked = claim_issue(linked_iss, worker="worker-2", repo=self.repo)
        self.assertFalse(res_linked["ok"])
        self.assertEqual(res_linked["status"], "ALREADY_PR_LINKED")
        persisted = json.loads(linked_iss.read_text(encoding="utf-8"))
        self.assertEqual(persisted["claim"]["pr_url"], "https://github.com/org/repo/pull/777")

    def test_markdown_claim_update_handles_unicode_worker_without_regex_escape_crash(self) -> None:
        md_iss = _make_md_issue(self.issues_dir / "unicode-claim.md", fingerprint="fp-md-unicode-01")
        # First claim writes <!-- mallet-claim: ... -->
        c1 = claim_issue(md_iss, worker="café-worker", repo=self.repo)
        self.assertTrue(c1["ok"])
        # Second claim updates existing block via re.sub (json.dumps emits \u00e9 which crashed re.sub!)
        c2 = claim_issue(md_iss, worker="café-worker", repo=self.repo)
        self.assertTrue(c2["ok"])
        r1 = release_issue(md_iss, worker="café-worker", pr_url="https://example.com/pr/1", repo=self.repo)
        self.assertTrue(r1["ok"])

    def test_impact_tier_floor_blocks_marginal_issues_and_sorts_by_reward(self) -> None:
        # 1. Explicit min_impact_tier="major" blocks incremental issue without writing file
        marginal = create_issue(
            lens="bug-audit",
            title="Rename local variable in helper",
            scope=["src/helper.py"],
            evidence="Minor style nit",
            acceptance_criteria="Renamed",
            verification_command="pytest",
            priority="P2",
            impact_tier="incremental",
            blast_radius="file",
            min_impact_tier="major",
            repo=self.repo,
        )
        self.assertFalse(marginal["ok"])
        self.assertEqual(marginal["status"], "ISSUE_TOO_MARGINAL")
        self.assertFalse(Path(marginal["path"]).exists())

        # 2. Config-driven min_impact_tier="major" enforces floor in create_issue and validate_issue
        (self.repo / ".mallet" / "config.json").write_text(
            json.dumps({"min_impact_tier": "major"}), encoding="utf-8"
        )
        legacy_inc = _make_json_issue(
            self.issues_dir / "legacy-inc.json",
            title="Legacy incremental nit",
            scope=["src/nit.py"],
            fingerprint="fp-legacy-inc-001",
            priority="P0",
        )
        val_inc = validate_issue(legacy_inc, repo=self.repo)
        self.assertFalse(val_inc["valid"])
        self.assertEqual(val_inc["status"], "ISSUE_TOO_MARGINAL")
        self.assertTrue(val_inc["too_marginal"])

        # 3. Major and breakthrough issues with campaign_id/blast_radius/expected_reward succeed
        major_res = create_issue(
            lens="efficiency",
            title="Batch DB reads in checkout pipeline",
            scope=["src/checkout.py"],
            evidence="120 N+1 queries per request",
            acceptance_criteria="Single batched query; p95 < 40ms",
            verification_command="pytest tests/test_checkout.py",
            priority="P0",
            impact_tier="major",
            blast_radius="subsystem",
            expected_reward="6x checkout latency reduction",
            campaign_id="camp-checkout-10x",
            repo=self.repo,
        )
        self.assertTrue(major_res["ok"])
        self.assertEqual(major_res["impact_tier"], "major")
        self.assertEqual(major_res["campaign_id"], "camp-checkout-10x")
        val_major = validate_issue(Path(major_res["abs_path"]), repo=self.repo)
        self.assertTrue(val_major["valid"], f"Unexpected errors: {val_major['errors']}")

        breakthrough_res = create_issue(
            lens="architecture",
            title="Replace polling sync with event-driven stream",
            scope=["src/sync/engine.py"],
            evidence="90% CPU spent in empty polling loops",
            acceptance_criteria="Zero idle polling; 10x throughput",
            verification_command="pytest tests/test_sync.py",
            priority="P1",
            impact_tier="breakthrough",
            blast_radius="repo",
            expected_reward="10x throughput & 80% infra cost drop",
            campaign_id="camp-event-sync",
            fmt="markdown",
            repo=self.repo,
        )
        self.assertTrue(breakthrough_res["ok"])
        val_bt = validate_issue(Path(breakthrough_res["abs_path"]), repo=self.repo)
        self.assertTrue(val_bt["valid"], f"Unexpected errors: {val_bt['errors']}")
        self.assertEqual(val_bt["impact_tier"], "breakthrough")
        self.assertEqual(val_bt["blast_radius"], "repo")
        self.assertEqual(val_bt["campaign_id"], "camp-event-sync")

        # 4. list_issues sorts breakthrough (P1) ahead of major (P0) ahead of legacy/unset (P0)
        listed = list_issues(repo=self.repo)
        titles = [it["title"] for it in listed["claimable"]]
        self.assertEqual(
            titles,
            [
                "Replace polling sync with event-driven stream",
                "Batch DB reads in checkout pipeline",
                "Legacy incremental nit",
            ],
        )

    def test_concurrent_claim_race_exactly_one_winner_and_zero_leftover_locks(self) -> None:
        from mallet_cli.issue_leases import _issue_lock, _issue_lock_path

        for fmt_name, iss_path in (
            (
                "json",
                _make_json_issue(
                    self.issues_dir / "race-target.json",
                    title="Race JSON target",
                    fingerprint="fp-race-json-001",
                ),
            ),
            (
                "markdown",
                _make_md_issue(
                    self.issues_dir / "race-target.md",
                    title="Race Markdown target",
                    fingerprint="fp-race-md-001",
                ),
            ),
        ):
            with self.subTest(fmt=fmt_name):
                n_workers = 8
                barrier = threading.Barrier(n_workers)

                def _race(idx: int) -> dict:
                    barrier.wait()
                    return claim_issue(iss_path, worker=f"worker-{idx}", lease_minutes=30, repo=self.repo)

                with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as pool:
                    results = list(pool.map(_race, range(n_workers)))

                winners = [r for r in results if r["ok"]]
                losers = [r for r in results if not r["ok"]]
                self.assertEqual(len(winners), 1, f"Expected exactly 1 winner, got {winners}")
                self.assertEqual(len(losers), n_workers - 1)
                for loser in losers:
                    self.assertEqual(loser["status"], "LEASE_HELD")
                    self.assertEqual(loser["claim"]["claimed_by"], winners[0]["worker"])

                # Zero leftover .lock files in repo .mallet/ or issue lock path
                self.assertEqual(list((self.repo / ".mallet").rglob("*.lock")), [])
                self.assertFalse(_issue_lock_path(iss_path).exists())

        # Verify stale-lock recovery unlinks expired lockfiles cleanly
        stale_target = self.issues_dir / "race-target.json"
        lock_file = _issue_lock_path(stale_target)
        lock_file.write_text("999999\n", encoding="utf-8")
        old_time = time.time() - 120.0
        os.utime(lock_file, (old_time, old_time))

        with _issue_lock(stale_target, timeout_s=2.0, stale_after_s=30.0):
            self.assertTrue(lock_file.exists())
        self.assertFalse(lock_file.exists())

    def test_concurrent_claim_race_across_separate_tmpdirs_and_state_dirs(self) -> None:
        import subprocess

        mallet_py = Path(__file__).resolve().parents[1] / "tools" / "mallet.py"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tmp_a = root / "tmp_a"
            tmp_b = root / "tmp_b"
            state_a = root / "state_a"
            state_b = root / "state_b"
            for d in (tmp_a, tmp_b, state_a, state_b):
                d.mkdir(parents=True, exist_ok=True)
            prs_file = root / "prs.json"
            prs_file.write_text("[" + " " * 2000000 + "]", encoding="utf-8")
            issue_file = root / "shared-issue.json"
            issue_file.write_text(
                json.dumps({"status": "open", "scope": ["src/a.ts"]}),
                encoding="utf-8",
            )

            def _spawn(worker: str, tmp_dir: Path, st_dir: Path) -> subprocess.Popen:
                env = os.environ.copy()
                env["TMPDIR"] = str(tmp_dir)
                return subprocess.Popen(
                    [
                        sys.executable,
                        str(mallet_py),
                        "issue",
                        "claim",
                        str(issue_file),
                        "--worker",
                        worker,
                        "--repo",
                        str(root),
                        "--state-dir",
                        str(st_dir),
                        "--prs-json",
                        str(prs_file),
                        "--format",
                        "json",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                )

            p_a = _spawn("worker-a", tmp_a, state_a)
            p_b = _spawn("worker-b", tmp_b, state_b)
            out_a, err_a = p_a.communicate(timeout=30)
            out_b, err_b = p_b.communicate(timeout=30)

            res_a = json.loads(out_a)
            res_b = json.loads(out_b)
            statuses = sorted([res_a["status"], res_b["status"]])
            self.assertEqual(
                statuses,
                ["CLAIMED", "LEASE_HELD"],
                f"Expected 1 CLAIMED + 1 LEASE_HELD across separate TMPDIRs, got a={res_a} ({err_a}), b={res_b} ({err_b})",
            )
            persisted = json.loads(issue_file.read_text(encoding="utf-8"))
            winner = res_a["worker"] if res_a["status"] == "CLAIMED" else res_b["worker"]
            self.assertEqual(persisted["claim"]["claimed_by"], winner)
            self.assertFalse((root / ".shared-issue.json.mallet.lock").exists())


if __name__ == "__main__":
    unittest.main()
