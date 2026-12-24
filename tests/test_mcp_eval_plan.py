"""Unit and JSON-RPC 2.0 dispatch tests for extended Eval/Plan/Golf MCP tools (`mallet_cli.mcp_eval_tools`)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from mallet_cli.eval_registry import register_eval_suite  # noqa: E402
from mallet_cli.eval_splits import create_eval_split  # noqa: E402
from mallet_cli.mcp_server import (  # noqa: E402
    EXTENDED_TOOL_DEFINITIONS,
    call_tool,
    handle_jsonrpc_message,
)


class TestMcpEvalPlanTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="mallet-mcp-eval-")
        base = Path(self._tmp.name)
        self.repo = base / "repo"
        self.state = base / "state"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / ".github").mkdir()
        self.state.mkdir()
        for i in range(1, 6):
            (self.repo / "src" / f"m{i}.py").write_text(f"def f{i}(x):\n    return x + {i}\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_extended_tools_list_and_strict_parameter_validation(self) -> None:
        res_ext = handle_jsonrpc_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"include_extended": True}}
        )
        assert res_ext is not None
        names = {t["name"] for t in res_ext["result"]["tools"]}
        self.assertEqual(len(EXTENDED_TOOL_DEFINITIONS), 30)
        for expected in ("mallet_eval_matrix", "mallet_eval_check_splits", "mallet_eval_run", "mallet_plan_detect", "mallet_golf_score"):
            self.assertIn(expected, names)

        # Unknown parameter is rejected cleanly
        bad = call_tool("mallet_plan_detect", {"repo": str(self.repo), "bogus": 1})
        self.assertTrue(bad["isError"])
        self.assertIn("Unknown parameter", bad["content"][0]["text"])

    def test_eval_run_over_stdio_executes_named_suites(self) -> None:
        for eval_id, command in [
            ("ev-pass", "python3 -c 'print(42)'"),
            ("ev-fail", "python3 -c 'import sys; sys.exit(3)'"),
            ("ev-unselected", "python3 -c 'from pathlib import Path; Path(\"unselected\").touch()'"),
        ]:
            register_eval_suite(
                self.repo, eval_id=eval_id, kind="deterministic-code", category="correctness",
                primary_metric="pass_rate", command=command, state_dir=self.state,
            )
        common = {"repo": str(self.repo), "state_dir": str(self.state)}
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"include_extended": True}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "mallet_eval_run", "arguments": {
                    **common, "suite_ids": ["ev-pass", "ev-fail"], "record": True,
                },
            }},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "mallet_eval_run", "arguments": common,
            }},
        ]
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "mallet_mcp.py")],
            input="".join(json.dumps(req) + "\n" for req in requests),
            text=True, capture_output=True, check=True,
        )
        replies = [json.loads(line)["result"] for line in proc.stdout.splitlines()]
        self.assertIn("mallet_eval_run", {tool["name"] for tool in replies[0]["tools"]})
        self.assertFalse(replies[1]["isError"])
        payload = json.loads(replies[1]["content"][0]["text"])
        self.assertFalse(payload["passed"])
        self.assertEqual([r["returncode"] for r in payload["results"]], [0, 3])
        self.assertEqual(payload["results"][0]["stdout_tail"], "42")
        self.assertTrue(replies[2]["isError"], "explicit suite selection required")
        self.assertFalse((self.repo / "unselected").exists())
        self.assertEqual(
            json.loads((self.state / "evals" / "runs.jsonl").read_text())["results"],
            payload["results"],
        )

    def test_jsonrpc_dispatch_all_four_eval_plan_golf_tools(self) -> None:
        register_eval_suite(
            self.repo,
            eval_id="ev-core",
            kind="deterministic-code",
            category="correctness",
            primary_metric="pass_rate",
            state_dir=self.state,
        )
        create_eval_split(
            self.repo,
            split_id="demo-split",
            input_paths=["src/*.py"],
            seed=42,
            state_dir=self.state,
        )

        # 1. mallet_eval_matrix
        r_mat = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "mallet_eval_matrix", "arguments": {"repo": str(self.repo), "state_dir": str(self.state)}},
            }
        )
        assert r_mat is not None
        self.assertFalse(r_mat["result"]["isError"])
        mat_data = json.loads(r_mat["result"]["content"][0]["text"])
        self.assertEqual(mat_data["repo"], ".")
        self.assertEqual(mat_data["total_suites"], 1)
        self.assertEqual(mat_data["covered_cells"], 1)

        # 2. mallet_eval_check_splits
        r_chk = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "mallet_eval_check_splits",
                    "arguments": {"repo": str(self.repo), "state_dir": str(self.state), "split_id": "demo-split"},
                },
            }
        )
        assert r_chk is not None
        self.assertFalse(r_chk["result"]["isError"])
        chk_data = json.loads(r_chk["result"]["content"][0]["text"])
        self.assertTrue(chk_data["ok"])
        self.assertEqual(chk_data["split_id"], "demo-split")

        # 3. mallet_plan_detect
        r_det = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 12,
                "method": "tools/call",
                "params": {"name": "mallet_plan_detect", "arguments": {"repo": str(self.repo), "state_dir": str(self.state)}},
            }
        )
        assert r_det is not None
        self.assertFalse(r_det["result"]["isError"])
        det_data = json.loads(r_det["result"]["content"][0]["text"])
        self.assertEqual(det_data["repo"], ".")
        self.assertEqual(det_data["recommended"], "github")

        # 4. mallet_golf_score
        r_golf = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 13,
                "method": "tools/call",
                "params": {
                    "name": "mallet_golf_score",
                    "arguments": {"repo": str(self.repo), "file": "src/m1.py", "max_bytes": 100},
                },
            }
        )
        assert r_golf is not None
        self.assertFalse(r_golf["result"]["isError"])
        golf_data = json.loads(r_golf["result"]["content"][0]["text"])
        self.assertTrue(golf_data["ok"])
        self.assertEqual(golf_data["file"], "src/m1.py")
        self.assertGreater(golf_data["bytes"], 0)
        self.assertNotIn("/Users/", json.dumps(golf_data))


if __name__ == "__main__":
    unittest.main()
