"""Unit and subprocess stdio integration tests for the Mallet MCP JSON-RPC 2.0 server."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
MCP_SCRIPT = TOOLS_DIR / "mallet_mcp.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli import __version__
from mallet_cli.campaign import add_milestone, init_campaign
from mallet_cli.git_audit import init_repo
from mallet_cli.mcp_server import (
    MCP_PROTOCOL_VERSION,
    TOOL_DEFINITIONS,
    call_tool,
    handle_jsonrpc_message,
    handle_message,
    handle_raw_line,
)
from mallet_cli.research_dedup import add_research_entry

EXPECTED_TOOL_NAMES = {
    "mallet_next",
    "mallet_autocritique",
    "mallet_greenfield_scan",
    "mallet_status",
    "mallet_doctor",
    "mallet_scan",
    "mallet_research_lookup",
    "mallet_verify_lock_check_all",
    "mallet_record_audit",
    "mallet_campaign_status",
    "mallet_campaign_update_milestone",
    "mallet_greenfield_propose",
    "mallet_meta_measure",
    "mallet_meta_compare",
    "mallet_graph_impact",
    "mallet_graph_context",
    "mallet_playbook_verify",
    "mallet_verify_changed",
    "mallet_evolve_frontier",
    "mallet_meta_allocate",
    "mallet_resources_match",
    "mallet_kickoff",
    "mallet_pulse",
    "mallet_roster_manage",
    "mallet_goal_manage",
}


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


def _make_git_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
    (repo / "README.md").write_text("# Sample\n\nMinimal sample repo.\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo


class TestMcpServerUnit(unittest.TestCase):
    def test_protocol_methods_and_error_codes(self) -> None:
        init_res = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init_res)
        assert init_res is not None
        self.assertEqual(init_res["id"], 1)
        self.assertEqual(init_res["result"]["protocolVersion"], MCP_PROTOCOL_VERSION)
        self.assertEqual(init_res["result"]["capabilities"], {"tools": {}})
        self.assertEqual(init_res["result"]["serverInfo"], {"name": "mallet", "version": __version__})

        # notifications/initialized returns no response
        self.assertIsNone(handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        # ping
        ping_res = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        self.assertEqual(ping_res, {"jsonrpc": "2.0", "id": 2, "result": {}})

        # tools/list exposes all 25 tools with valid object schemas
        self.assertIs(handle_message, handle_jsonrpc_message)
        list_res = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert list_res is not None
        tools = list_res["result"]["tools"]
        self.assertEqual(len(tools), 25)
        self.assertEqual({t["name"] for t in tools}, EXPECTED_TOOL_NAMES)
        for td in tools:
            self.assertEqual(td["inputSchema"]["type"], "object")
            self.assertIn("description", td)

        # unknown method -> -32601
        unk = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
        assert unk is not None
        self.assertEqual(unk["error"]["code"], -32601)

        # JSON-RPC requests must declare the supported protocol version.
        bad_version = handle_jsonrpc_message({"jsonrpc": "1.0", "id": 5, "method": "ping"})
        assert bad_version is not None
        self.assertEqual(bad_version["error"]["code"], -32600)

        missing_version = handle_jsonrpc_message({"id": 6, "method": "ping"})
        assert missing_version is not None
        self.assertEqual(missing_version["error"]["code"], -32600)

        # malformed JSON -> -32700
        parse_err = handle_raw_line("{not valid json")
        assert parse_err is not None
        self.assertEqual(parse_err["error"]["code"], -32700)

        # blank line ignored
        self.assertIsNone(handle_raw_line("   \n"))

    def test_all_twelve_tools_dispatch_and_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)
            from mallet_cli.evolve import init_evolve_archive

            init_evolve_archive(repo=repo, run_id="ev-stdio", target_artifact="src/app.py")
            add_research_entry(
                entry_id="perf/cache-test",
                repo=repo,
                title="Cache test",
                summary="Evaluated simple dict cache.",
                dead_end="LRU cache on tiny inputs",
                dead_end_reason="Overhead exceeded savings",
            )
            init_campaign(
                campaign_id="camp-mcp-unit",
                title="MCP unit campaign",
                area="architecture/mcp",
                north_star="Cover 100% of MCP tools",
                impact_tier="major",
                blast_radius="subsystem",
                lenses=["architecture"],
                repo=repo,
            )
            add_milestone(
                campaign_id="camp-mcp-unit",
                title="Wire full-loop MCP tools",
                lens="architecture",
                repo=repo,
            )
            from mallet_cli.evolve import init_evolve_archive

            init_evolve_archive(
                repo=repo,
                run_id="ev-mcp-unit",
                target_artifact="src/app.py",
            )

            cases = [
                ("mallet_next", {"repo": str(repo), "ambition": "standard"}),
                ("mallet_autocritique", {"repo": str(repo), "snapshot": "head", "separate_test_coupling": True}),
                ("mallet_greenfield_scan", {"repo": str(repo), "snapshot": "head"}),
                ("mallet_status", {"repo": str(repo), "snapshot": "head"}),
                ("mallet_doctor", {"repo": str(repo), "strict_locks": False}),
                ("mallet_scan", {"repo": str(repo), "lens": "bug-audit", "limit": 5}),
                ("mallet_research_lookup", {"repo": str(repo), "query": "cache", "dead_ends_only": True}),
                ("mallet_verify_lock_check_all", {"repo": str(repo), "strict": False}),
                (
                    "mallet_record_audit",
                    {
                        "repo": str(repo),
                        "lens": "bug-audit",
                        "files": ["src/app.py"],
                        "snapshot": "head",
                        "summary": "Clean unit audit",
                        "mode": "pr",
                    },
                ),
                ("mallet_campaign_status", {"repo": str(repo), "campaign_id": "camp-mcp-unit"}),
                (
                    "mallet_campaign_update_milestone",
                    {
                        "repo": str(repo),
                        "campaign_id": "camp-mcp-unit",
                        "index": 0,
                        "status": "done",
                        "outcome": "All 12 tools verified",
                        "pr_url": "https://example.local/pr/1",
                    },
                ),
                (
                    "mallet_greenfield_propose",
                    {
                        "repo": str(repo),
                        "opportunity_id": "gf-mcp-unit-prop",
                        "title": "Add replay harness",
                        "archetype": "adversarial-simulation",
                        "why_absent": "No adversarial harness exists.",
                        "orthogonal_to": "Static file-level bug scans.",
                        "user_value_hypothesis": "Catch >= 80% of crash regressions pre-merge.",
                        "validation_spike": "1-PR seeded replay runner.",
                        "kill_criteria": "Discard if runtime > 10s.",
                        "target_lenses": ["fuzz-pbt"],
                    },
                ),
                (
                    "mallet_meta_measure",
                    {"repo": str(repo), "window_commits": 5, "rework_window_hours": 24},
                ),
                (
                    "mallet_meta_compare",
                    {"repo": str(repo), "before_ref": "HEAD", "after_ref": "HEAD", "window_commits": 5},
                ),
                (
                    "mallet_graph_impact",
                    {"repo": str(repo), "files": ["src/app.py"], "max_depth": 2},
                ),
                (
                    "mallet_graph_context",
                    {"repo": str(repo), "target": "src/app.py", "budget_lines": 100},
                ),
                (
                    "mallet_playbook_verify",
                    {"repo": str(repo)},
                ),
                (
                    "mallet_verify_changed",
                    {"repo": str(repo), "files": ["src/app.py"], "dry_run": True},
                ),
                (
                    "mallet_evolve_frontier",
                    {"repo": str(repo), "run_id": "ev-mcp-unit"},
                ),
                (
                    "mallet_meta_allocate",
                    {"repo": str(repo), "ambition": "high"},
                ),
                (
                    "mallet_resources_match",
                    {"repo": str(repo)},
                ),
                (
                    "mallet_kickoff",
                    {"repo": str(repo), "ambition": "standard"},
                ),
                (
                    "mallet_pulse",
                    {"repo": str(repo), "ambition": "standard", "max_active_workers": 4},
                ),
                (
                    "mallet_roster_manage",
                    {"repo": str(repo), "action": "list"},
                ),
                (
                    "mallet_goal_manage",
                    {"repo": str(repo), "action": "status"},
                ),
            ]
            self.assertEqual({name for name, _ in cases}, EXPECTED_TOOL_NAMES)

            parsed_by_tool: dict[str, dict] = {}
            for name, args in cases:
                res = call_tool(name, args)
                self.assertFalse(res["isError"], f"Tool {name} unexpectedly errored: {res}")
                self.assertEqual(len(res["content"]), 1)
                self.assertEqual(res["content"][0]["type"], "text")
                parsed = json.loads(res["content"][0]["text"])
                self.assertIsInstance(parsed, dict)
                parsed_by_tool[name] = parsed

            self.assertEqual(parsed_by_tool["mallet_record_audit"]["trailers"]["Mallet-Lens"], "bug-audit")
            self.assertEqual(parsed_by_tool["mallet_campaign_status"]["campaign_id"], "camp-mcp-unit")
            self.assertEqual(parsed_by_tool["mallet_campaign_update_milestone"]["milestone"]["status"], "done")
            self.assertEqual(parsed_by_tool["mallet_greenfield_propose"]["opportunity_id"], "gf-mcp-unit-prop")
            self.assertIn("test_cochange_pairs", parsed_by_tool["mallet_autocritique"])
            self.assertIn("acceleration", parsed_by_tool["mallet_meta_measure"])
            self.assertIn("knowledge_substrate", parsed_by_tool["mallet_meta_measure"])
            self.assertIn("deltas", parsed_by_tool["mallet_meta_compare"])
            self.assertEqual(parsed_by_tool["mallet_meta_compare"]["before_ref"], "HEAD")
            self.assertIn("impacted_files", parsed_by_tool["mallet_graph_impact"])
            self.assertEqual(parsed_by_tool["mallet_graph_context"]["target"], "src/app.py")
            self.assertTrue(parsed_by_tool["mallet_playbook_verify"]["ok"])
            self.assertTrue(parsed_by_tool["mallet_verify_changed"]["ok"])
            self.assertTrue(parsed_by_tool["mallet_verify_changed"]["dry_run"])
            self.assertEqual(parsed_by_tool["mallet_evolve_frontier"]["run_id"], "ev-mcp-unit")
            alloc = parsed_by_tool["mallet_meta_allocate"]["allocation"]
            self.assertAlmostEqual(
                alloc["exploit_pct"] + alloc["explore_pct"] + alloc["compound_pct"],
                100.0,
                places=2,
            )
            self.assertIn("matched_packs", parsed_by_tool["mallet_resources_match"])
            self.assertIn("doctor", parsed_by_tool["mallet_kickoff"])
            self.assertIn("next_action", parsed_by_tool["mallet_kickoff"])
            self.assertIsInstance(parsed_by_tool["mallet_pulse"], dict)
            self.assertIn("workers", parsed_by_tool["mallet_roster_manage"])
            self.assertEqual(parsed_by_tool["mallet_goal_manage"]["status"], "none")

            # Unknown tool returns structured isError=True
            unk = call_tool("mallet_does_not_exist", {})
            self.assertTrue(unk["isError"])
            self.assertIn("Unknown tool", unk["content"][0]["text"])

            # Missing required param (mallet_scan without lens) returns structured isError=True
            missing = call_tool("mallet_scan", {"repo": str(repo)})
            self.assertTrue(missing["isError"])
            self.assertIn("lens", missing["content"][0]["text"])

            # Unknown parameter rejected cleanly
            bad_param = call_tool("mallet_status", {"repo": str(repo), "bogus_flag": True})
            self.assertTrue(bad_param["isError"])
            self.assertIn("bogus_flag", bad_param["content"][0]["text"])


class TestMcpServerSubprocessStdio(unittest.TestCase):
    def test_real_stdio_rejects_non_jsonrpc_2_version(self) -> None:
        request = json.dumps({"jsonrpc": "1.0", "id": 1, "method": "ping"}) + "\n"
        proc = subprocess.run(
            [sys.executable, str(MCP_SCRIPT)],
            input=request,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        response = json.loads(proc.stdout)
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["error"]["code"], -32600)

    def test_real_stdio_handshake_calls_and_malformed_json_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)
            from mallet_cli.evolve import init_evolve_archive

            init_evolve_archive(repo=repo, run_id="ev-stdio", target_artifact="src/app.py")

            requests = [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "mallet_status", "arguments": {"repo": str(repo)}},
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": "mallet_greenfield_scan", "arguments": {"repo": str(repo)}},
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {"name": "mallet_doctor", "arguments": {"repo": str(repo)}},
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_record_audit",
                            "arguments": {
                                "repo": str(repo),
                                "lens": "bug-audit",
                                "files": ["src/app.py"],
                                "summary": "Stdio round-trip audit",
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_greenfield_propose",
                            "arguments": {
                                "repo": str(repo),
                                "opportunity_id": "gf-stdio-bridge",
                                "title": "Stdio round-trip greenfield proposal",
                                "archetype": "ecosystem-bridge",
                                "why_absent": "No bridge exists yet.",
                                "orthogonal_to": "Core app module.",
                                "user_value_hypothesis": "Cut integration setup time by 50%.",
                                "validation_spike": "1-PR bridge adapter.",
                                "kill_criteria": "Stop if latency > 100ms.",
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 8,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_meta_measure",
                            "arguments": {"repo": str(repo), "window_commits": 5},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 81,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_meta_compare",
                            "arguments": {"repo": str(repo), "before_ref": "HEAD", "after_ref": "HEAD", "window_commits": 5},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 82,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_graph_impact",
                            "arguments": {"repo": str(repo), "files": ["src/app.py"], "max_depth": 2},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 83,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_graph_context",
                            "arguments": {"repo": str(repo), "target": "src/app.py", "budget_lines": 100},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 84,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_playbook_verify",
                            "arguments": {"repo": str(repo)},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 85,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_verify_changed",
                            "arguments": {"repo": str(repo), "files": ["src/app.py"], "dry_run": True},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 86,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_evolve_frontier",
                            "arguments": {"repo": str(repo), "run_id": "ev-stdio"},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 87,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_meta_allocate",
                            "arguments": {"repo": str(repo), "ambition": "high"},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 88,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_resources_match",
                            "arguments": {"repo": str(repo)},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 89,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_kickoff",
                            "arguments": {"repo": str(repo), "ambition": "standard"},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 90,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_pulse",
                            "arguments": {"repo": str(repo), "ambition": "standard", "max_active_workers": 4},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 91,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_roster_manage",
                            "arguments": {"repo": str(repo), "action": "list"},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 92,
                        "method": "tools/call",
                        "params": {
                            "name": "mallet_goal_manage",
                            "arguments": {"repo": str(repo), "action": "status"},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 9,
                        "method": "tools/call",
                        "params": {"name": "mallet_unknown_tool", "arguments": {}},
                    }
                ),
                "{malformed json line",
                json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping"}),
            ]

            proc = subprocess.run(
                [sys.executable, str(MCP_SCRIPT)],
                input="\n".join(requests) + "\n",
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")

            # notifications/initialized emits no line -> 23 responses total
            lines = [line for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(lines), 23, f"Unexpected stdout lines: {lines}")
            responses = [json.loads(line) for line in lines]

            # 1: initialize
            self.assertEqual(responses[0]["id"], 1)
            self.assertEqual(responses[0]["result"]["protocolVersion"], MCP_PROTOCOL_VERSION)

            # 2: tools/list
            self.assertEqual(responses[1]["id"], 2)
            self.assertEqual(len(responses[1]["result"]["tools"]), len(TOOL_DEFINITIONS))
            self.assertEqual(len(responses[1]["result"]["tools"]), 25)

            # 3: mallet_status
            self.assertEqual(responses[2]["id"], 3)
            self.assertFalse(responses[2]["result"]["isError"])
            status_payload = json.loads(responses[2]["result"]["content"][0]["text"])
            self.assertTrue(status_payload["initialized"])
            self.assertEqual(status_payload["audits"]["total_tracked_files"], 2)

            # 4: mallet_greenfield_scan
            self.assertEqual(responses[3]["id"], 4)
            self.assertFalse(responses[3]["result"]["isError"])
            gf_payload = json.loads(responses[3]["result"]["content"][0]["text"])
            self.assertIn("absent_archetypes", gf_payload)

            # 5: mallet_doctor
            self.assertEqual(responses[4]["id"], 5)
            self.assertFalse(responses[4]["result"]["isError"])
            doc_payload = json.loads(responses[4]["result"]["content"][0]["text"])
            self.assertTrue(doc_payload["ok"])

            # 6: mallet_record_audit round-trip over stdio
            self.assertEqual(responses[5]["id"], 6)
            self.assertFalse(responses[5]["result"]["isError"])
            rec_payload = json.loads(responses[5]["result"]["content"][0]["text"])
            self.assertEqual(rec_payload["trailers"]["Mallet-Lens"], "bug-audit")
            self.assertTrue((repo / rec_payload["manifest_path"]).is_file())

            # 7: mallet_greenfield_propose round-trip over stdio
            self.assertEqual(responses[6]["id"], 7)
            self.assertFalse(responses[6]["result"]["isError"])
            prop_payload = json.loads(responses[6]["result"]["content"][0]["text"])
            self.assertEqual(prop_payload["opportunity_id"], "gf-stdio-bridge")
            self.assertTrue((repo / ".mallet" / "greenfield" / "gf-stdio-bridge.json").is_file())

            # 8: mallet_meta_measure round-trip over stdio
            self.assertEqual(responses[7]["id"], 8)
            self.assertFalse(responses[7]["result"]["isError"])
            meta_payload = json.loads(responses[7]["result"]["content"][0]["text"])
            self.assertIn("acceleration", meta_payload)
            self.assertIn("meta_leverage_opportunities", meta_payload)

            # 8b: mallet_meta_compare round-trip over stdio
            self.assertEqual(responses[8]["id"], 81)
            self.assertFalse(responses[8]["result"]["isError"])
            cmp_payload = json.loads(responses[8]["result"]["content"][0]["text"])
            self.assertIn("deltas", cmp_payload)
            self.assertEqual(cmp_payload["before_ref"], "HEAD")

            # 8c: mallet_graph_impact round-trip over stdio
            self.assertEqual(responses[9]["id"], 82)
            self.assertFalse(responses[9]["result"]["isError"])
            imp_payload = json.loads(responses[9]["result"]["content"][0]["text"])
            self.assertIn("impacted_files", imp_payload)

            # 8d: mallet_graph_context round-trip over stdio
            self.assertEqual(responses[10]["id"], 83)
            self.assertFalse(responses[10]["result"]["isError"])
            ctx_payload = json.loads(responses[10]["result"]["content"][0]["text"])
            self.assertEqual(ctx_payload["target"], "src/app.py")

            # 8e: mallet_playbook_verify round-trip over stdio
            self.assertEqual(responses[11]["id"], 84)
            self.assertFalse(responses[11]["result"]["isError"])
            pb_payload = json.loads(responses[11]["result"]["content"][0]["text"])
            self.assertTrue(pb_payload["ok"])

            # 8f: mallet_verify_changed round-trip over stdio
            self.assertEqual(responses[12]["id"], 85)
            self.assertFalse(responses[12]["result"]["isError"])
            vc_payload = json.loads(responses[12]["result"]["content"][0]["text"])
            self.assertTrue(vc_payload["ok"])
            self.assertTrue(vc_payload["dry_run"])

            # 8g: mallet_evolve_frontier round-trip over stdio
            self.assertEqual(responses[13]["id"], 86)
            self.assertFalse(responses[13]["result"]["isError"])
            ev_payload = json.loads(responses[13]["result"]["content"][0]["text"])
            self.assertEqual(ev_payload["run_id"], "ev-stdio")

            # 8h: mallet_meta_allocate round-trip over stdio
            self.assertEqual(responses[14]["id"], 87)
            self.assertFalse(responses[14]["result"]["isError"])
            alloc_payload = json.loads(responses[14]["result"]["content"][0]["text"])
            self.assertIn("allocation", alloc_payload)

            # 8i: mallet_resources_match round-trip over stdio
            self.assertEqual(responses[15]["id"], 88)
            self.assertFalse(responses[15]["result"]["isError"])
            rsc_payload = json.loads(responses[15]["result"]["content"][0]["text"])
            self.assertIn("matched_packs", rsc_payload)

            # 8j: mallet_kickoff round-trip over stdio
            self.assertEqual(responses[16]["id"], 89)
            self.assertFalse(responses[16]["result"]["isError"])
            kick_payload = json.loads(responses[16]["result"]["content"][0]["text"])
            self.assertIn("doctor", kick_payload)
            self.assertIn("next_action", kick_payload)

            # 8k: mallet_pulse round-trip over stdio
            self.assertEqual(responses[17]["id"], 90)
            self.assertFalse(responses[17]["result"]["isError"])
            pulse_payload = json.loads(responses[17]["result"]["content"][0]["text"])
            self.assertIsInstance(pulse_payload, dict)

            # 8l: mallet_roster_manage round-trip over stdio
            self.assertEqual(responses[18]["id"], 91)
            self.assertFalse(responses[18]["result"]["isError"])
            roster_payload = json.loads(responses[18]["result"]["content"][0]["text"])
            self.assertIn("workers", roster_payload)

            # 8m: mallet_goal_manage round-trip over stdio
            self.assertEqual(responses[19]["id"], 92)
            self.assertFalse(responses[19]["result"]["isError"])
            goal_payload = json.loads(responses[19]["result"]["content"][0]["text"])
            self.assertEqual(goal_payload["status"], "none")

            # 9: unknown tool -> structured isError=True (no crash)
            self.assertEqual(responses[20]["id"], 9)
            self.assertTrue(responses[20]["result"]["isError"])

            # 10: malformed JSON -> -32700 parse error (server keeps running)
            self.assertEqual(responses[21]["error"]["code"], -32700)

            # 11: server recovered and answered ping!
            self.assertEqual(responses[22], {"jsonrpc": "2.0", "id": 10, "result": {}})


if __name__ == "__main__":
    unittest.main()
