"""Tests for zero-dependency secret, token, PII, and local home-path redactor (`redact.py`)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.redact import redact_obj, redact_text


class TestRedact(unittest.TestCase):
    def test_redacts_all_secret_and_token_classes(self) -> None:
        gh_tok = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        gh_pat = "github_pat_" + "11ABCDEFG0123456789_xyz9876543210"
        slack_tok = "xoxb-1234567890-1234567890-abcdef123456"
        aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
        ant_key = "sk-ant-" + "api03-abcdefghijklmnopqrstuvwxyz123456"
        oai_key = "sk-proj-" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        bearer_tok = "Bearer " + "eyJhbGciOiJIUzI1NiJ9.payload123456.signature7890"
        pem_block = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAQEA1234567890abcdef\n"
            "-----END RSA PRIVATE KEY-----"
        )

        sample = "\n".join(
            [
                f"gh={gh_tok}",
                f"pat={gh_pat}",
                f"slack={slack_tok}",
                f"aws={aws_key}",
                f"ant={ant_key}",
                f"oai={oai_key}",
                f"auth={bearer_tok}",
                pem_block,
            ]
        )

        redacted, findings = redact_text(sample)
        by_kind = {f["kind"]: f["count"] for f in findings}

        self.assertEqual(by_kind["github_token"], 2)
        self.assertEqual(by_kind["slack_token"], 1)
        self.assertEqual(by_kind["aws_access_key"], 1)
        self.assertEqual(by_kind["anthropic_key"], 1)
        self.assertEqual(by_kind["openai_key"], 1)
        self.assertEqual(by_kind["bearer_token"], 1)
        self.assertEqual(by_kind["private_key"], 1)

        for secret in (gh_tok, gh_pat, slack_tok, aws_key, ant_key, oai_key, "MIIEowIBAAKCAQEA"):
            self.assertNotIn(secret, redacted)
        self.assertIn("auth=Bearer [REDACTED:bearer_token]", redacted)
        self.assertIn("[REDACTED:private_key]", redacted)

        # Idempotent: re-redacting already-redacted text yields 0 findings
        redacted_again, second_findings = redact_text(redacted)
        self.assertEqual(redacted_again, redacted)
        self.assertEqual(second_findings, [])

    def test_redacts_emails_and_local_home_paths_without_corrupting_normal_text(self) -> None:
        sample = (
            "Contact alice.smith@example.com or @org/auth-team.\n"
            "mac: /Users/alice/Developer/mallet/tools/mallet.py\n"
            "linux: /home/bob_dev/work/app.ts\n"
            "win: C:\\Users\\charlie\\repos\\service\\main.py\n"
            "safe: src/users/profile.py state://audits/run-1.json\n"
        )
        redacted, findings = redact_text(sample)
        by_kind = {f["kind"]: f["count"] for f in findings}

        self.assertEqual(by_kind, {"email": 1, "home_path": 3})
        self.assertNotIn("alice.smith@example.com", redacted)
        self.assertNotIn("/Users/alice", redacted)
        self.assertNotIn("/home/bob_dev", redacted)
        self.assertNotIn("C:\\Users\\charlie", redacted)

        # Preserves team handles, repo-relative suffixes, and state:// URIs
        self.assertIn("@org/auth-team", redacted)
        self.assertIn("[REDACTED:home_path]/Developer/mallet/tools/mallet.py", redacted)
        self.assertIn("[REDACTED:home_path]/work/app.ts", redacted)
        self.assertIn("[REDACTED:home_path]\\repos\\service\\main.py", redacted)
        self.assertIn("src/users/profile.py", redacted)
        self.assertIn("state://audits/run-1.json", redacted)

    def test_redact_obj_nested_structures_and_primitives(self) -> None:
        payload = {
            "count": 42,
            "ok": True,
            "none_val": None,
            "nested": {
                "owner_email": "dev@corp.io",
                "logs": [
                    "Token ghp_0123456789abcdefghij123456",
                    "Path /Users/jdoe/project/src/a.py",
                ],
                "tuple_vals": ("safe", "xoxp-9999999999-abcdef123456"),
            },
            "/Users/jdoe/key.py": "clean",
        }

        redacted, findings = redact_obj(payload)
        by_kind = {f["kind"]: f["count"] for f in findings}

        self.assertEqual(redacted["count"], 42)
        self.assertIs(redacted["ok"], True)
        self.assertIsNone(redacted["none_val"])
        self.assertEqual(redacted["nested"]["owner_email"], "[REDACTED:email]")
        self.assertEqual(redacted["nested"]["logs"][0], "Token [REDACTED:github_token]")
        self.assertEqual(redacted["nested"]["logs"][1], "Path [REDACTED:home_path]/project/src/a.py")
        self.assertEqual(redacted["nested"]["tuple_vals"], ("safe", "[REDACTED:slack_token]"))
        self.assertIn("[REDACTED:home_path]/key.py", redacted)
        self.assertEqual(
            by_kind,
            {
                "email": 1,
                "github_token": 1,
                "home_path": 2,
                "slack_token": 1,
            },
        )

    def test_redact_obj_preserves_colliding_dict_keys(self) -> None:
        # Multiple distinct emails collapsing to [REDACTED:email] must not drop entries
        payload1 = {
            "one@example.test": "first",
            "two@example.test": "second",
            "three@example.test": "third",
        }
        red1, findings1 = redact_obj(payload1)
        self.assertEqual(len(red1), 3)
        self.assertEqual(red1["[REDACTED:email]"], "first")
        self.assertEqual(red1["[REDACTED:email#2]"], "second")
        self.assertEqual(red1["[REDACTED:email#3]"], "third")
        self.assertEqual({f["kind"]: f["count"] for f in findings1}, {"email": 3})

        # Pre-existing [REDACTED:email] key (whether before or after) must never be overwritten
        payload2 = {
            "one@example.test": "from-email",
            "[REDACTED:email]": "preexisting",
            "[REDACTED:email#2]": "preexisting-2",
            "two@example.test": "from-email-2",
        }
        red2, _ = redact_obj(payload2)
        self.assertEqual(len(red2), 4)
        self.assertEqual(red2["[REDACTED:email]"], "preexisting")
        self.assertEqual(red2["[REDACTED:email#2]"], "preexisting-2")
        self.assertEqual(set(red2.values()), {"from-email", "preexisting", "preexisting-2", "from-email-2"})

        # Idempotent on already-disambiguated dict
        red2_again, findings2_again = redact_obj(red2)
        self.assertEqual(red2_again, red2)
        self.assertEqual(findings2_again, [])

    def test_redacts_quoted_and_spaced_windows_and_unix_home_paths(self) -> None:
        sample = (
            'win="C:\\Users\\Example Person\\Documents\\file.txt"\n'
            'mac="/Users/Example Person/docs/file.txt"\n'
            "linux=/home/Jane Doe/projects/app.py\n"
            "prose: See /Users/alice and /home/bob/app.py for details.\n"
        )
        redacted, findings = redact_text(sample)
        by_kind = {f["kind"]: f["count"] for f in findings}

        self.assertEqual(by_kind, {"home_path": 5})
        for leaked in ("Example Person", "Jane Doe", "/Users/alice", "/home/bob"):
            self.assertNotIn(leaked, redacted)

        self.assertIn('win="[REDACTED:home_path]\\Documents\\file.txt"', redacted)
        self.assertIn('mac="[REDACTED:home_path]/docs/file.txt"', redacted)
        self.assertIn("linux=[REDACTED:home_path]/projects/app.py", redacted)
        self.assertIn("prose: See [REDACTED:home_path] and [REDACTED:home_path]/app.py for details.", redacted)


if __name__ == "__main__":
    unittest.main()
