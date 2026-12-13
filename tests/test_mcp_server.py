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
from mallet_cli.git_audit import init_repo
from mallet_cli.mcp_server import (
    MCP_PROTOCOL_VERSION,
    TOOL_DEFINITIONS,
    call_tool,
    handle_jsonrpc_message,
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

        # tools/list exposes all 8 tools with valid object schemas
        list_res = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert list_res is not None
        tools = list_res["result"]["tools"]
        self.assertEqual(len(tools), 8)
        self.assertEqual({t["name"] for t in tools}, EXPECTED_TOOL_NAMES)
        for td in tools:
            self.assertEqual(td["inputSchema"]["type"], "object")
            self.assertIn("description", td)

        # unknown method -> -32601
        unk = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
        assert unk is not None
        self.assertEqual(unk["error"]["code"], -32601)

        # malformed JSON -> -32700
        parse_err = handle_raw_line("{not valid json")
        assert parse_err is not None
        self.assertEqual(parse_err["error"]["code"], -32700)

        # blank line ignored
        self.assertIsNone(handle_raw_line("   \n"))

    def test_all_eight_tools_dispatch_and_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)
            add_research_entry(
                entry_id="perf/cache-test",
                repo=repo,
                title="Cache test",
                summary="Evaluated simple dict cache.",
                dead_end="LRU cache on tiny inputs",
                dead_end_reason="Overhead exceeded savings",
            )

            cases = [
                ("mallet_next", {"repo": str(repo), "ambition": "standard"}),
                ("mallet_autocritique", {"repo": str(repo), "snapshot": "head"}),
                ("mallet_greenfield_scan", {"repo": str(repo), "snapshot": "head"}),
                ("mallet_status", {"repo": str(repo), "snapshot": "head"}),
                ("mallet_doctor", {"repo": str(repo), "strict_locks": False}),
                ("mallet_scan", {"repo": str(repo), "lens": "bug-audit", "limit": 5}),
                ("mallet_research_lookup", {"repo": str(repo), "query": "cache", "dead_ends_only": True}),
                ("mallet_verify_lock_check_all", {"repo": str(repo), "strict": False}),
            ]
            self.assertEqual({name for name, _ in cases}, EXPECTED_TOOL_NAMES)

            for name, args in cases:
                res = call_tool(name, args)
                self.assertFalse(res["isError"], f"Tool {name} unexpectedly errored: {res}")
                self.assertEqual(len(res["content"]), 1)
                self.assertEqual(res["content"][0]["type"], "text")
                parsed = json.loads(res["content"][0]["text"])
                self.assertIsInstance(parsed, dict)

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
    def test_real_stdio_handshake_calls_and_malformed_json_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)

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
                        "params": {"name": "mallet_unknown_tool", "arguments": {}},
                    }
                ),
                "{malformed json line",
                json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}),
            ]

            proc = subprocess.run(
                [sys.executable, str(MCP_SCRIPT)],
                input="\n".join(requests) + "\n",
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"stderr: {proc.stderr}")

            # notifications/initialized emits no line -> 8 responses total
            lines = [line for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(lines), 8, f"Unexpected stdout lines: {lines}")
            responses = [json.loads(line) for line in lines]

            # 1: initialize
            self.assertEqual(responses[0]["id"], 1)
            self.assertEqual(responses[0]["result"]["protocolVersion"], MCP_PROTOCOL_VERSION)

            # 2: tools/list
            self.assertEqual(responses[1]["id"], 2)
            self.assertEqual(len(responses[1]["result"]["tools"]), len(TOOL_DEFINITIONS))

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

            # 6: unknown tool -> structured isError=True (no crash)
            self.assertEqual(responses[5]["id"], 6)
            self.assertTrue(responses[5]["result"]["isError"])

            # 7: malformed JSON -> -32700 parse error (server keeps running)
            self.assertEqual(responses[6]["error"]["code"], -32700)

            # 8: server recovered and answered ping!
            self.assertEqual(responses[7], {"jsonrpc": "2.0", "id": 7, "result": {}})


if __name__ == "__main__":
    unittest.main()
