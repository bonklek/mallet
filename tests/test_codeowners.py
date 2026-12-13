"""Tests for zero-dependency GitHub/GitLab CODEOWNERS parser and team-scope resolver."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.codeowners import (
    discover_codeowners,
    group_files_by_owner,
    load_codeowners,
    match_codeowners_pattern,
    owners_for_file,
    parse_codeowners,
    resolve_owner_paths,
)


class TestCodeowners(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_discovery_precedence(self) -> None:
        self.assertIsNone(discover_codeowners(self.repo))

        # docs/CODEOWNERS discovered when alone
        docs_co = self.repo / "docs" / "CODEOWNERS"
        docs_co.parent.mkdir(parents=True, exist_ok=True)
        docs_co.write_text("* @docs-fallback\n", encoding="utf-8")
        self.assertEqual(discover_codeowners(self.repo), docs_co.resolve())

        # Root CODEOWNERS takes precedence over docs/CODEOWNERS
        root_co = self.repo / "CODEOWNERS"
        root_co.write_text("* @root-owner\n", encoding="utf-8")
        self.assertEqual(discover_codeowners(self.repo), root_co.resolve())

        # .github/CODEOWNERS takes highest precedence
        gh_co = self.repo / ".github" / "CODEOWNERS"
        gh_co.parent.mkdir(parents=True, exist_ok=True)
        gh_co.write_text("* @github-owner\n", encoding="utf-8")
        self.assertEqual(discover_codeowners(self.repo), gh_co.resolve())

    def test_pattern_matching_rules(self) -> None:
        # Global wildcard
        self.assertTrue(match_codeowners_pattern("*", "README.md"))
        self.assertTrue(match_codeowners_pattern("*", "a/b/c.py"))

        # Extension glob (any depth)
        self.assertTrue(match_codeowners_pattern("*.rs", "main.rs"))
        self.assertTrue(match_codeowners_pattern("*.rs", "crates/core/src/lib.rs"))
        self.assertFalse(match_codeowners_pattern("*.rs", "crates/core/src/lib.rs.bak"))

        # Unanchored directory rule
        self.assertTrue(match_codeowners_pattern("migrations/", "migrations/001.sql"))
        self.assertTrue(match_codeowners_pattern("migrations/", "services/auth/migrations/002.sql"))
        self.assertFalse(match_codeowners_pattern("migrations/", "services/auth/migrations_old/002.sql"))

        # Anchored root file & directory rules
        self.assertTrue(match_codeowners_pattern("/README.md", "README.md"))
        self.assertFalse(match_codeowners_pattern("/README.md", "docs/README.md"))
        self.assertTrue(match_codeowners_pattern("/docs/", "docs/guide.md"))
        self.assertTrue(match_codeowners_pattern("/docs/", "docs/nested/guide.md"))
        self.assertFalse(match_codeowners_pattern("/docs/", "pkg/docs/guide.md"))

        # Single '*' does not cross '/'
        self.assertTrue(match_codeowners_pattern("/docs/*", "docs/guide.md"))
        self.assertFalse(match_codeowners_pattern("/docs/*", "docs/nested/guide.md"))

        # Double-star '**' across zero or more directories
        self.assertTrue(match_codeowners_pattern("a/**/b", "a/b"))
        self.assertTrue(match_codeowners_pattern("a/**/b", "a/x/b"))
        self.assertTrue(match_codeowners_pattern("a/**/b", "a/x/y/b"))
        self.assertFalse(match_codeowners_pattern("a/**/b", "other/a/x/b"))

        self.assertTrue(match_codeowners_pattern("apps/web/**", "apps/web/index.ts"))
        self.assertTrue(match_codeowners_pattern("apps/web/**", "apps/web/src/components/App.tsx"))

    def test_last_match_wins_multi_owner_unowned_and_escaped_spaces(self) -> None:
        text = """
# Global default
* @org/platform

# Language & directory overrides
*.py @org/python-team @alice
/services/auth/ @org/security @bob
services/**/billing.py @org/payments # inline comment
docs/my\\ guide.md @docs-user

# Explicitly unowned generated files
/services/auth/generated/
"""
        rules = parse_codeowners(text)
        self.assertEqual(owners_for_file(rules, "README.md"), ["@org/platform"])
        self.assertEqual(owners_for_file(rules, "tools/run.py"), ["@org/python-team", "@alice"])
        # Last-match-wins: /services/auth/ overrides *.py
        self.assertEqual(owners_for_file(rules, "services/auth/login.py"), ["@org/security", "@bob"])
        # Last-match-wins: services/**/billing.py overrides /services/auth/
        self.assertEqual(owners_for_file(rules, "services/auth/billing.py"), ["@org/payments"])
        # Escaped space in filename
        self.assertEqual(owners_for_file(rules, "docs/my guide.md"), ["@docs-user"])
        # Rule with no owners clears ownership
        self.assertEqual(owners_for_file(rules, "services/auth/generated/schema.py"), [])

    def test_gitlab_section_headers_and_default_owners(self) -> None:
        text = """
[Frontend][2] @org/frontend
apps/web/
apps/mobile/ @org/mobile

^[Documentation]
docs/ @org/docs
"""
        rules = parse_codeowners(text)
        self.assertEqual(owners_for_file(rules, "apps/web/index.tsx"), ["@org/frontend"])
        self.assertEqual(owners_for_file(rules, "apps/mobile/app.tsx"), ["@org/mobile"])
        self.assertEqual(owners_for_file(rules, "docs/api.md"), ["@org/docs"])

    def test_resolve_owner_paths_and_group_files_by_owner(self) -> None:
        co_path = self.repo / ".github" / "CODEOWNERS"
        co_path.parent.mkdir(parents=True, exist_ok=True)
        co_path.write_text(
            "\n".join(
                [
                    "* @org/core",
                    "/services/auth/ @org/security @alice",
                    "*.sql @org/data @org/security",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        tracked = [
            "README.md",
            "services/auth/login.py",
            "services/auth/tokens.py",
            "services/billing/invoice.py",
            "db/migrations/001.sql",
        ]

        # Case-insensitive matching on @org/security
        sec_files = resolve_owner_paths(self.repo, "@ORG/SECURITY", tracked)
        self.assertEqual(
            sec_files,
            ["services/auth/login.py", "services/auth/tokens.py", "db/migrations/001.sql"],
        )

        # @org/core only gets files not overridden by later rules
        core_files = resolve_owner_paths(self.repo, "@org/core", tracked)
        self.assertEqual(core_files, ["README.md", "services/billing/invoice.py"])

        # group_files_by_owner builds deterministic clusters
        _, rules = load_codeowners(self.repo)
        clusters = group_files_by_owner(rules, tracked)
        self.assertEqual(clusters["@alice"], ["services/auth/login.py", "services/auth/tokens.py"])
        self.assertEqual(clusters["@org/data"], ["db/migrations/001.sql"])

    def test_inline_comments_escaped_hash_and_malformed_glob_patterns(self) -> None:
        text = "\n".join(
            [
                "packages/core/ @team-core # backend owners",
                "packages/api/ @team-api#attached-comment",
                r"docs/issue\#1.md @docs-team # escaped hash in filename",
                "weird/[z-a].py @bad-range-team",
            ]
        )
        rules = parse_codeowners(text)
        self.assertEqual(owners_for_file(rules, "packages/core/engine.py"), ["@team-core"])
        self.assertEqual(owners_for_file(rules, "packages/api/routes.py"), ["@team-api"])
        self.assertEqual(owners_for_file(rules, "docs/issue#1.md"), ["@docs-team"])
        # Malformed regex character range [z-a] must not crash
        self.assertEqual(owners_for_file(rules, "weird/x.py"), [])

    def test_non_utf8_bom_and_symlink_escape_codeowners_handling(self) -> None:
        # 1. UTF-8 BOM + invalid non-UTF-8 bytes in comment must load cleanly without UnicodeDecodeError
        gh_co = self.repo / ".github" / "CODEOWNERS"
        gh_co.parent.mkdir(parents=True, exist_ok=True)
        gh_co.write_bytes(b"\xef\xbb\xbf# comment with \xff\xfe bytes\n/src/ @team-src\n")
        found, rules = load_codeowners(self.repo)
        self.assertIsNotNone(found)
        self.assertEqual(owners_for_file(rules, "src/app.py"), ["@team-src"])

        # 2. Symlink pointing outside repo_root must be ignored (never read out-of-repo files)
        gh_co.unlink()
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("* @outside-attacker\n")
            outside = Path(tf.name)
        try:
            gh_co.symlink_to(outside)
            self.assertIsNone(discover_codeowners(self.repo))
            found2, rules2 = load_codeowners(self.repo)
            self.assertIsNone(found2)
            self.assertEqual(rules2, [])
        finally:
            outside.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
