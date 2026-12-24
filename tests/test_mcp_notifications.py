"""Regression coverage for JSON-RPC notification response behavior."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.mcp_server import handle_jsonrpc_message


class TestMcpNotificationResponses(unittest.TestCase):
    def test_invalid_tools_call_notification_has_no_response(self) -> None:
        self.assertIsNone(
            handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {"name": "ping", "arguments": []},
                }
            )
        )

    def test_same_invalid_arguments_with_id_keeps_error_response(self) -> None:
        response = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "ping", "arguments": []},
            }
        )
        self.assertIsNotNone(response)
        assert response is not None
        self.assertEqual(response["id"], 1)
        self.assertTrue(response["result"]["isError"])
