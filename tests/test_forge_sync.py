"""Tests for multi-tracker forge_sync (GitHub, GitLab, Linear, Jira) and issue_validator integration."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.forge_sync import (
    detect_issue_tracker,
    normalize_forge_issue,
    normalize_forge_issues,
    normalize_open_pr,
    normalize_open_prs,
)
from mallet_cli.issue_validator import (
    check_issue_budget,
    claim_issue,
    create_issue,
    list_issues,
    validate_issue,
)


class TestForgeSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        (self.repo / ".mallet" / "issues").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_github_issue_and_pr_normalization(self) -> None:
        gh_issue = {
            "number": 42,
            "title": "Fix race in cache",
            "body": "Lens: bug-audit\nScope: src/cache.py\nFingerprint: bug-audit-gh000042",
            "url": "https://github.com/org/repo/issues/42",
            "state": "OPEN",
            "labels": [{"name": "mallet:bug-audit"}],
        }
        self.assertEqual(detect_issue_tracker(gh_issue), "github")
        norm = normalize_forge_issue(gh_issue)
        self.assertEqual(norm["tracker"], "github")
        self.assertEqual(norm["number"], 42)
        self.assertEqual(norm["state"], "OPEN")
        self.assertEqual(norm["labels"], ["mallet:bug-audit"])

        gh_pr = {
            "number": 99,
            "title": "Fix cache race",
            "headRefName": "fix/cache-race",
            "url": "https://github.com/org/repo/pull/99",
            "files": [{"path": "src/cache.py"}],
        }
        norm_pr = normalize_open_pr(gh_pr)
        self.assertEqual(norm_pr["tracker"], "github")
        self.assertEqual(norm_pr["headRefName"], "fix/cache-race")
        self.assertEqual(norm_pr["files"], ["src/cache.py"])

    def test_gitlab_issue_and_mr_normalization(self) -> None:
        gl_issues = [
            {
                "iid": 17,
                "title": "Harden SQL query builder",
                "description": "Lens: security\nScope: src/db/query.py\nFingerprint: security-gl000017",
                "web_url": "https://gitlab.example.com/org/repo/-/issues/17",
                "state": "opened",
                "labels": ["mallet:security", "P0"],
            },
            {
                "iid": 18,
                "title": "Already closed GL issue",
                "description": "Scope: src/old.py",
                "web_url": "https://gitlab.example.com/org/repo/-/issues/18",
                "state": "closed",
                "labels": [],
            },
        ]
        self.assertEqual(detect_issue_tracker(gl_issues[0]), "gitlab")
        norm = normalize_forge_issues(gl_issues)
        self.assertEqual(len(norm), 2)
        self.assertEqual(norm[0]["tracker"], "gitlab")
        self.assertEqual(norm[0]["number"], 17)
        self.assertEqual(norm[0]["url"], "https://gitlab.example.com/org/repo/-/issues/17")
        self.assertEqual(norm[0]["state"], "OPEN")
        self.assertEqual(norm[1]["state"], "CLOSED")

        gl_mr = {
            "merge_requests": [
                {
                    "iid": 51,
                    "title": "WIP query builder fix",
                    "source_branch": "sec/query-builder",
                    "web_url": "https://gitlab.example.com/org/repo/-/merge_requests/51",
                    "state": "opened",
                    "changes": [
                        {"old_path": "src/db/query.py", "new_path": "src/db/query.py"},
                        {"old_path": "src/db/old.py", "new_path": "src/db/new.py"},
                    ],
                }
            ]
        }
        prs = normalize_open_prs(gl_mr)
        self.assertEqual(len(prs), 1)
        self.assertEqual(prs[0]["tracker"], "gitlab")
        self.assertEqual(prs[0]["number"], 51)
        self.assertEqual(prs[0]["headRefName"], "sec/query-builder")
        self.assertEqual(prs[0]["files"], ["src/db/query.py", "src/db/new.py", "src/db/old.py"])

    def test_linear_graphql_envelope_and_states(self) -> None:
        linear_payload = {
            "data": {
                "issues": {
                    "nodes": [
                        {
                            "identifier": "ENG-123",
                            "title": "Eliminate N+1 query in billing",
                            "description": "Lens: efficiency\nScope: services/billing/ledger.py\nFingerprint: efficiency-eng12345",
                            "state": {"name": "In Progress", "type": "started"},
                            "priority": 1,
                            "url": "https://linear.app/acme/issue/ENG-123",
                            "labels": {"nodes": [{"name": "mallet:efficiency"}]},
                        },
                        {
                            "identifier": "ENG-124",
                            "title": "Completed Linear ticket",
                            "description": "Scope: services/billing/done.py",
                            "state": {"name": "Done", "type": "completed"},
                            "priority": 2,
                            "url": "https://linear.app/acme/issue/ENG-124",
                        },
                    ]
                }
            }
        }
        norm = normalize_forge_issues(linear_payload)
        self.assertEqual(len(norm), 2)
        self.assertEqual(norm[0]["tracker"], "linear")
        self.assertEqual(norm[0]["number"], "ENG-123")
        self.assertEqual(norm[0]["state"], "OPEN")
        self.assertEqual(norm[0]["priority"], "P0")
        self.assertEqual(norm[0]["labels"], ["mallet:efficiency"])
        self.assertEqual(norm[1]["state"], "CLOSED")
        self.assertEqual(norm[1]["priority"], "P1")

    def test_jira_rest_envelope_and_adf_description(self) -> None:
        jira_payload = {
            "issues": [
                {
                    "key": "SEC-456",
                    "self": "https://acme.atlassian.net/rest/api/3/issue/SEC-456",
                    "fields": {
                        "summary": "Fix SSRF in webhook fetcher",
                        "description": {
                            "type": "doc",
                            "version": 1,
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "Lens: security"}],
                                },
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "Scope: src/webhooks/fetch.py"}],
                                },
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "Fingerprint: security-sec45678"}],
                                },
                            ],
                        },
                        "status": {"name": "Open", "statusCategory": {"key": "new"}},
                        "priority": {"name": "Highest"},
                        "labels": ["mallet:security"],
                    },
                },
                {
                    "key": "SEC-457",
                    "self": "https://acme.atlassian.net/rest/api/3/issue/SEC-457",
                    "fields": {
                        "summary": "Resolved Jira ticket",
                        "description": "Scope: src/webhooks/old.py",
                        "status": {"name": "Resolved", "statusCategory": {"key": "done"}},
                        "priority": {"name": "Low"},
                        "labels": [],
                    },
                },
            ]
        }
        norm = normalize_forge_issues(jira_payload)
        self.assertEqual(len(norm), 2)
        self.assertEqual(norm[0]["tracker"], "jira")
        self.assertEqual(norm[0]["number"], "SEC-456")
        self.assertEqual(norm[0]["title"], "Fix SSRF in webhook fetcher")
        self.assertIn("Scope: src/webhooks/fetch.py", norm[0]["body"])
        self.assertEqual(norm[0]["state"], "OPEN")
        self.assertEqual(norm[0]["priority"], "P0")
        self.assertEqual(norm[1]["state"], "CLOSED")
        self.assertEqual(norm[1]["priority"], "P3")

    def test_end_to_end_issue_validator_with_gitlab_linear_and_jira_snapshots(self) -> None:
        # Write a Jira snapshot with 1 open P0 (src/webhooks/fetch.py) and 1 resolved issue
        jira_file = self.repo / "jira.json"
        jira_file.write_text(
            json.dumps(
                {
                    "issues": [
                        {
                            "key": "SEC-10",
                            "fields": {
                                "summary": "SSRF guard",
                                "description": "Lens: security\nScope: src/webhooks/fetch.py\nFingerprint: security-jira0010",
                                "status": {"name": "To Do", "statusCategory": {"key": "new"}},
                                "priority": {"name": "Highest"},
                                "labels": ["mallet:security"],
                            },
                        },
                        {
                            "key": "SEC-11",
                            "fields": {
                                "summary": "Closed SSRF",
                                "description": "Lens: security\nScope: src/webhooks/done.py",
                                "status": {"name": "Done", "statusCategory": {"key": "done"}},
                                "priority": {"name": "Medium"},
                            },
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )

        # Write a GitLab MR snapshot touching src/webhooks/fetch.py
        gl_mrs_file = self.repo / "gitlab_mrs.json"
        gl_mrs_file.write_text(
            json.dumps(
                [
                    {
                        "iid": 88,
                        "title": "Fix SSRF in fetcher",
                        "source_branch": "sec/ssrf",
                        "web_url": "https://gitlab.example.com/org/repo/-/merge_requests/88",
                        "state": "opened",
                        "changes": [{"old_path": "src/webhooks/fetch.py", "new_path": "src/webhooks/fetch.py"}],
                    }
                ]
            ),
            encoding="utf-8",
        )

        # 1. budget-check counts only the 1 open Jira issue (excludes Done SEC-11)
        budget = check_issue_budget(repo=self.repo, max_open=2, forge_json=jira_file)
        self.assertTrue(budget["ok"])
        self.assertEqual(budget["open_count"], 1)
        self.assertEqual(budget["excluded_count"], 1)

        # 2. list_issues classifies Jira issues & flags open_pr_collision from GitLab MR
        listed = list_issues(repo=self.repo, forge_json=jira_file, prs_json=gl_mrs_file)
        self.assertEqual(listed["total_count"], 2)
        self.assertEqual(listed["counts"]["unclaimed"], 1)
        self.assertEqual(listed["counts"]["closed"], 1)
        self.assertEqual(listed["claimable_count"], 0)  # Blocked by GitLab MR collision!
        by_num = {it["number"]: it for it in listed["issues"]}
        self.assertEqual(by_num["SEC-10"]["tracker"], "jira")
        self.assertEqual(by_num["SEC-10"]["priority"], "P0")
        self.assertTrue(by_num["SEC-10"]["open_pr_collision"])

        # 3. Local issue touching src/webhooks/fetch.py detects semantic overlap with Jira SEC-10
        #    AND OPEN_PR_COLLISION with GitLab MR !88!
        local_iss = create_issue(
            lens="security",
            title="Local SSRF check",
            scope=["src/webhooks/fetch.py"],
            evidence="Repro",
            acceptance_criteria="Blocked",
            verification_command="pytest",
            repo=self.repo,
        )
        self.assertTrue(local_iss["ok"])
        val = validate_issue(
            Path(local_iss["abs_path"]),
            repo=self.repo,
            forge_json=jira_file,
            prs_json=gl_mrs_file,
        )
        self.assertFalse(val["valid"])
        self.assertEqual(len(val["semantic_overlaps"]), 1)
        self.assertEqual(len(val["pr_collisions"]), 1)

        # 4. claim_issue rejects local issue with OPEN_PR_COLLISION against GitLab MR !88
        claimed = claim_issue(
            Path(local_iss["abs_path"]),
            worker="worker-1",
            prs_json=gl_mrs_file,
            repo=self.repo,
        )
        self.assertFalse(claimed["ok"])
        self.assertEqual(claimed["status"], "OPEN_PR_COLLISION")

    def test_normalize_open_prs_excludes_closed_and_merged_prs(self) -> None:
        mixed_prs = [
            {
                "number": 10,
                "title": "Already merged PR",
                "headRefName": "feat/old",
                "url": "https://github.com/org/repo/pull/10",
                "state": "MERGED",
                "files": [{"path": "src/shared.py"}],
            },
            {
                "iid": 11,
                "title": "Closed GitLab MR",
                "source_branch": "feat/abandoned",
                "web_url": "https://gitlab.example.com/org/repo/-/merge_requests/11",
                "state": "closed",
                "changes": [{"new_path": "src/shared.py", "old_path": "src/shared.py"}],
            },
            {
                "number": 12,
                "title": "Active open PR",
                "headRefName": "feat/live",
                "url": "https://github.com/org/repo/pull/12",
                "state": "OPEN",
                "files": [{"path": "src/other.py"}],
            },
        ]
        open_prs = normalize_open_prs(mixed_prs)
        self.assertEqual(len(open_prs), 1)
        self.assertEqual(open_prs[0]["number"], 12)

    def test_malformed_and_partial_issue_payloads_do_not_crash(self) -> None:
        # 1. Jira with priority.name=None, labels=None, deeply nested ADF, and whitespace pr_url
        deep_adf: dict[str, object] = {"type": "text", "text": "leaf"}
        for _ in range(120):
            deep_adf = {"type": "paragraph", "content": [deep_adf]}
        jira_malformed = {
            "issues": [
                None,
                "not-a-dict",
                42,
                {
                    "key": "BAD-1",
                    "pr_url": "   ",
                    "fields": {
                        "summary": None,
                        "description": deep_adf,
                        "status": {"name": None, "statusCategory": None},
                        "priority": {"name": None},
                        "labels": None,
                    },
                },
            ]
        }
        norm_jira = normalize_forge_issues(jira_malformed)
        self.assertEqual(len(norm_jira), 1)
        self.assertEqual(norm_jira[0]["number"], "BAD-1")
        self.assertEqual(norm_jira[0]["title"], "BAD-1")
        self.assertIsNone(norm_jira[0]["priority"])
        self.assertIsNone(norm_jira[0]["pr_url"])
        self.assertEqual(norm_jira[0]["labels"], [])
        self.assertEqual(norm_jira[0]["state"], "OPEN")

        # 2. Linear with bool priority (True must NOT map to P0!) and non-string body
        linear_bool = {
            "identifier": "ENG-99",
            "title": None,
            "description": {"unexpected": "dict"},
            "priority": True,
            "labels": {"nodes": [None, 123, {"name": None}, {"name": "valid-tag"}]},
            "pr_url": 12345,
        }
        norm_lin = normalize_forge_issue(linear_bool)
        self.assertIsNone(norm_lin["priority"])
        self.assertEqual(norm_lin["body"], "")
        self.assertEqual(norm_lin["labels"], ["valid-tag"])
        self.assertIsNone(norm_lin["pr_url"])

        # 3. Non-dict item / non-list top-level raise clean ValueError
        self.assertEqual(detect_issue_tracker("bad"), "unknown")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            normalize_forge_issue("bad")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            normalize_forge_issues("not-a-list-or-envelope")

    def test_pr_path_sanitization_drops_traversal_and_absolute_paths(self) -> None:
        raw_prs = [
            None,
            "not-a-dict",
            {
                "number": 77,
                "title": None,
                "state": None,
                "files": [
                    {"path": "../../etc/passwd"},
                    {"path": "/etc/shadow"},
                    {"path": "src/a\x00b.py"},
                    {"path": "./src\\api\\handler.py"},
                    {"path": None},
                    42,
                ],
                "changes": [
                    {"old_path": "../escape.py", "new_path": "pkg/safe.py"},
                ],
            },
        ]
        prs = normalize_open_prs(raw_prs)
        self.assertEqual(len(prs), 1)
        self.assertEqual(prs[0]["files"], ["src/api/handler.py", "pkg/safe.py"])
        with self.assertRaises(ValueError):
            normalize_open_pr(123)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            normalize_open_prs({"unexpected": 1})


if __name__ == "__main__":
    unittest.main()
