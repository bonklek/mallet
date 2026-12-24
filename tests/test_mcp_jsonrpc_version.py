"""Regression coverage for JSON-RPC envelope version validation."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
MCP_SCRIPT = TOOLS_DIR / "mallet_mcp.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.mcp_server import handle_jsonrpc_message


class TestMcpJsonRpcVersion(unittest.TestCase):
    def test_missing_and_non_v2_envelopes_fail_closed(self) -> None:
        for request in (
            {"jsonrpc": "1.0", "id": 5, "method": "ping"},
            {"id": 6, "method": "ping"},
        ):
            response = handle_jsonrpc_message(request)
            self.assertIsNotNone(response)
            assert response is not None
            self.assertEqual(response["id"], request["id"])
            self.assertEqual(response["error"]["code"], -32600)

    def test_shipped_stdio_entrypoint_rejects_non_v2_envelope(self) -> None:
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
