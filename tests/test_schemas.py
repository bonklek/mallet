"""Tests validating schemas/ JSON files and their alignment with mallet CLI outputs."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.experiment_ledger import init_experiment, record_experiment
from mallet_cli.git_audit import record_audit
from mallet_cli.research_dedup import add_research_entry
from mallet_cli.verifier_guard import create_lock

SCHEMAS_DIR = REPO_ROOT / "schemas"
EXPECTED_SCHEMAS = (
    "audit-manifest.schema.json",
    "research-claim.schema.json",
    "hillclimb-task.schema.json",
    "verifier-contract.schema.json",
    "experiment-ledger.schema.json",
)


class TestSchemas(unittest.TestCase):
    def test_all_schemas_are_valid_json_schema_documents(self) -> None:
        for name in EXPECTED_SCHEMAS:
            path = SCHEMAS_DIR / name
            self.assertTrue(path.is_file(), f"Missing schema: {path}")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)
            self.assertIn("$schema", data)
            self.assertIn("title", data)
            self.assertEqual(data.get("type"), "object")
            self.assertIsInstance(data.get("required"), list)
            self.assertIsInstance(data.get("properties"), dict)
            for req in data["required"]:
                self.assertIn(req, data["properties"], f"{name} missing property def for required key {req}")

    def test_cli_outputs_satisfy_schema_required_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
            (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            # 1. audit-manifest
            audit_res = record_audit(repo=repo, lens="bug-audit", files=["app.py"], run_id="run-schema-1")
            manifest = json.loads((repo / audit_res["manifest_path"]).read_text(encoding="utf-8"))
            audit_schema = json.loads((SCHEMAS_DIR / "audit-manifest.schema.json").read_text(encoding="utf-8"))
            for key in audit_schema["required"]:
                self.assertIn(key, manifest)
            for key in manifest:
                self.assertIn(key, audit_schema["properties"])

            # 2. research-claim
            res_add = add_research_entry(
                entry_id="perf/bloom-filter",
                repo=repo,
                title="Bloom filter pre-check",
                summary="Avoids disk lookups on misses.",
                tags=["perf", "indexing"],
                evidence="Benchmarked 3x speedup",
            )
            claim = json.loads((repo / res_add["path"]).read_text(encoding="utf-8"))
            claim_schema = json.loads((SCHEMAS_DIR / "research-claim.schema.json").read_text(encoding="utf-8"))
            for key in claim_schema["required"]:
                self.assertIn(key, claim)
            for key in claim:
                self.assertIn(key, claim_schema["properties"])

            # 3. verifier-contract
            lock_res = create_lock(run_id="lock-schema-1", files=["app.py"], repo=repo, command="pytest", metric_direction="minimize")
            lock_doc = json.loads(Path(lock_res["lockfile_abs"]).read_text(encoding="utf-8"))
            lock_schema = json.loads((SCHEMAS_DIR / "verifier-contract.schema.json").read_text(encoding="utf-8"))
            for key in lock_schema["required"]:
                self.assertIn(key, lock_doc)
            for key in lock_doc:
                self.assertIn(key, lock_schema["properties"])

            # 4. experiment-ledger
            init_experiment(run_id="exp-schema-1", metric="latency_ms", direction="minimize", repo=repo)
            record_experiment(run_id="exp-schema-1", score=12.5, status="keep", repo=repo)
            exp_doc = json.loads((repo / ".mallet" / "experiments" / "exp-schema-1.json").read_text(encoding="utf-8"))
            exp_schema = json.loads((SCHEMAS_DIR / "experiment-ledger.schema.json").read_text(encoding="utf-8"))
            for key in exp_schema["required"]:
                self.assertIn(key, exp_doc)
            for key in exp_doc:
                self.assertIn(key, exp_schema["properties"])


if __name__ == "__main__":
    unittest.main()
