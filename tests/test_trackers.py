"""Unit tests for pluggable issue-tracker adapters (`mallet_cli.trackers`)."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.trackers import (  # noqa: E402
    SUPPORTED_TRACKERS,
    detect_repo_trackers,
    format_ticket_for_tracker,
    publish_ticket,
)

_SAMPLE_TICKET = {
    "ticket_id": "tkt-001",
    "fingerprint": "fp-abc12345",
    "title": "Eliminate N+1 query in search handler",
    "lens": "efficiency",
    "priority": "P1",
    "impact_tier": "major",
    "blast_radius": "subsystem",
    "affected_paths": ["src/search.py"],
    "problem_statement": "Search issues one DB call per row.",
    "acceptance_criteria": ["Batch query executes in 1 round trip."],
    "verification_command": "python3 -m unittest tests/test_search.py",
    "non_goals": ["Schema migration"],
    "labels": ["perf"],
}


class TestTrackers(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-trackers-test-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        self.repo.mkdir()
        self.state.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_auto_detection_precedence_and_zero_home_path_leak(self) -> None:
        self.assertEqual(
            SUPPORTED_TRACKERS,
            ("auto", "github", "linear", "papertiger", "jira", "local-json", "custom"),
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LINEAR_API_KEY", None)
            # Empty repo -> local-json fallback
            res0 = detect_repo_trackers(self.repo, config={})
            self.assertEqual(res0["repo"], ".")
            self.assertEqual(res0["recommended"], "local-json")
            self.assertNotIn("/Users/", json.dumps(res0))
            self.assertNotIn("/home/", json.dumps(res0))

            # .github -> github
            (self.repo / ".github").mkdir()
            self.assertEqual(detect_repo_trackers(self.repo, config={})["recommended"], "github")

            # .jira -> jira beats github
            (self.repo / ".jira").mkdir()
            self.assertEqual(detect_repo_trackers(self.repo, config={})["recommended"], "jira")

            # .linear -> linear beats jira
            (self.repo / ".linear").mkdir()
            self.assertEqual(detect_repo_trackers(self.repo, config={})["recommended"], "linear")

            # .papertiger -> papertiger beats linear
            (self.repo / ".papertiger").mkdir()
            self.assertEqual(detect_repo_trackers(self.repo, config={})["recommended"], "papertiger")

            # custom create_cmd beats papertiger
            cfg_custom = {"tracker": {"create_cmd": [sys.executable, "-c", "print('ok')"]}}
            self.assertEqual(detect_repo_trackers(self.repo, config=cfg_custom)["recommended"], "custom")

            # explicit configured adapter overrides detection
            cfg_explicit = {"tracker": {"adapter": "linear"}}
            res_exp = detect_repo_trackers(self.repo, config=cfg_explicit)
            self.assertEqual(res_exp["configured"], "linear")
            self.assertEqual(res_exp["recommended"], "linear")

    def test_format_all_six_concrete_adapters(self) -> None:
        cfg = {
            "tracker": {
                "default_labels": ["mallet"],
                "linear_team": "ENG",
                "jira_project": "CORE",
                "create_cmd": [sys.executable, "script.py", "--file", "{ticket_json}", "--title", "{title}"],
            }
        }
        gh = format_ticket_for_tracker(_SAMPLE_TICKET, "github", cfg)
        self.assertEqual(gh["command"][:3], ["gh", "issue", "create"])
        self.assertIn("mallet:efficiency", gh["payload"]["labels"])

        lin = format_ticket_for_tracker(_SAMPLE_TICKET, "linear", cfg)
        self.assertEqual(lin["payload"]["priority"], 2)  # P1 -> 2
        self.assertEqual(lin["payload"]["team"], "ENG")
        self.assertIsNone(lin["command"])

        pt = format_ticket_for_tracker(_SAMPLE_TICKET, "papertiger", cfg)
        self.assertEqual(pt["command"][:2], ["pt", "add"])
        self.assertEqual(pt["payload"]["priority"], "P1")

        jira = format_ticket_for_tracker(_SAMPLE_TICKET, "jira", cfg)
        self.assertEqual(jira["payload"]["priority"], "High")
        self.assertEqual(jira["payload"]["project"], "CORE")

        loc = format_ticket_for_tracker(_SAMPLE_TICKET, "local-json", cfg)
        self.assertEqual(loc["payload"]["repo"], ".")
        self.assertEqual(loc["payload"]["fingerprint"], "fp-abc12345")

        cust = format_ticket_for_tracker(_SAMPLE_TICKET, "custom", cfg)
        self.assertIn("{ticket_json}", cust["command"])
        self.assertIn(_SAMPLE_TICKET["title"], cust["command"])

        with self.assertRaises(ValueError):
            format_ticket_for_tracker(_SAMPLE_TICKET, "auto", cfg)
        with self.assertRaises(ValueError):
            format_ticket_for_tracker(_SAMPLE_TICKET, "unknown", cfg)

    def test_publish_dry_run_local_json_mcp_and_custom_cli(self) -> None:
        # 1. dry_run=True has zero side effects
        dry = publish_ticket(self.repo, _SAMPLE_TICKET, "local-json", config={}, dry_run=True, state_dir=self.state)
        self.assertEqual(dry["status"], "dry_run")
        self.assertFalse((self.state / "issues").exists())

        # 2. local-json atomic write + zero home-path leak
        pub_loc = publish_ticket(self.repo, _SAMPLE_TICKET, "local-json", config={}, dry_run=False, state_dir=self.state)
        self.assertEqual(pub_loc["status"], "published")
        self.assertEqual(pub_loc["external_ref"], "issues/tkt-001.json")
        raw = (self.state / "issues" / "tkt-001.json").read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw)["repo"], ".")
        self.assertNotIn("/Users/", raw)
        self.assertNotIn("/home/", raw)

        # 3. linear -> ready_for_mcp with save_issue
        pub_lin = publish_ticket(self.repo, _SAMPLE_TICKET, "linear", config={"tracker": {"linear_team": "ENG"}}, dry_run=False, state_dir=self.state)
        self.assertEqual(pub_lin["status"], "ready_for_mcp")
        self.assertEqual(pub_lin["mcp_tool"], "save_issue")
        self.assertEqual(pub_lin["payload"]["priority"], 2)

        # 4. jira -> ready_for_mcp
        pub_jira = publish_ticket(self.repo, _SAMPLE_TICKET, "jira", config={"tracker": {"jira_project": "CORE"}}, dry_run=False, state_dir=self.state)
        self.assertEqual(pub_jira["status"], "ready_for_mcp")
        self.assertIsNone(pub_jira["mcp_tool"])

        # 5. custom CLI script receiving {ticket_json} via shell=False
        helper = self.state / "fake_tracker.py"
        out_capture = self.state / "captured.json"
        helper.write_text(
            "import json, pathlib, sys\n"
            "data = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))\n"
            f"pathlib.Path({str(out_capture)!r}).write_text(json.dumps(data), encoding='utf-8')\n"
            "print('EXT-42')\n",
            encoding="utf-8",
        )
        helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
        cfg_custom = {"tracker": {"create_cmd": [sys.executable, str(helper), "{ticket_json}"]}}
        pub_cust = publish_ticket(self.repo, _SAMPLE_TICKET, "custom", config=cfg_custom, dry_run=False, state_dir=self.state)
        self.assertEqual(pub_cust["status"], "published")
        self.assertEqual(pub_cust["external_ref"], "EXT-42")
        self.assertEqual(pub_cust["returncode"], 0)
        captured = json.loads(out_capture.read_text(encoding="utf-8"))
        self.assertEqual(captured["ticket_id"], "tkt-001")


if __name__ == "__main__":
    unittest.main()
