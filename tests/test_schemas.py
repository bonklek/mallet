"""Runtime-to-schema contract tests with a zero-dependency JSON Schema validator."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from mallet_cli.campaign import add_milestone, close_campaign, init_campaign, update_milestone
from mallet_cli.experiment_ledger import init_experiment, record_experiment
from mallet_cli.git_audit import record_audit
from mallet_cli.issue_validator import claim_issue, release_issue
from mallet_cli.research_dedup import add_research_entry, update_dead_end
from mallet_cli.verifier_guard import create_lock

SCHEMAS_DIR = REPO_ROOT / "schemas"
EXPECTED_SCHEMAS = (
    "audit-manifest.schema.json",
    "research-claim.schema.json",
    "hillclimb-task.schema.json",
    "verifier-contract.schema.json",
    "experiment-ledger.schema.json",
    "campaign.schema.json",
)


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def validate_against_schema(instance: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Zero-dependency recursive JSON Schema validator covering type, required, enum, additionalProperties, properties, items, oneOf."""
    errors: list[str] = []

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value {instance!r} not in enum {schema['enum']}")

    if "type" in schema:
        allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_matches_type(instance, t) for t in allowed):
            errors.append(f"{path}: expected type {allowed}, got {type(instance).__name__} ({instance!r})")
            return errors

    if "oneOf" in schema:
        matches = [validate_against_schema(instance, sub, path) for sub in schema["oneOf"]]
        if not any(len(m) == 0 for m in matches):
            errors.append(f"{path}: did not satisfy any branch of oneOf")
            return errors

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: string length {len(instance)} < minLength {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: string {instance!r} does not match pattern {schema['pattern']!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: value {instance} < minimum {schema['minimum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: array length {len(instance)} < minItems {schema['minItems']}")
        if "items" in schema and isinstance(schema["items"], dict):
            for idx, item in enumerate(instance):
                errors.extend(validate_against_schema(item, schema["items"], f"{path}[{idx}]"))

    if isinstance(instance, dict):
        if "minProperties" in schema and len(instance) < schema["minProperties"]:
            errors.append(f"{path}: object has {len(instance)} properties < minProperties {schema['minProperties']}")
        for req in schema.get("required", []):
            if req not in instance:
                errors.append(f"{path}: missing required key '{req}'")

        props = schema.get("properties", {})
        addl = schema.get("additionalProperties", True)
        for key, val in instance.items():
            if key in props:
                errors.extend(validate_against_schema(val, props[key], f"{path}.{key}"))
            elif addl is False:
                errors.append(f"{path}: unexpected additional property '{key}'")
            elif isinstance(addl, dict):
                errors.extend(validate_against_schema(val, addl, f"{path}.{key}"))

    return errors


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

    def test_validator_catches_missing_required_and_additional_properties(self) -> None:
        audit_schema = json.loads((SCHEMAS_DIR / "audit-manifest.schema.json").read_text(encoding="utf-8"))
        errs = validate_against_schema({"version": 1, "undeclared_field": True}, audit_schema)
        self.assertTrue(any("missing required key 'run_id'" in e for e in errs))
        self.assertTrue(any("unexpected additional property 'undeclared_field'" in e for e in errs))

    def test_live_cli_outputs_strictly_conform_to_all_five_schemas(self) -> None:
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
            self.assertEqual(validate_against_schema(manifest, audit_schema), [])

            # 2. research-claim (including update_dead_end)
            res_add = add_research_entry(
                entry_id="perf/bloom-filter",
                repo=repo,
                title="Bloom filter pre-check",
                summary="Avoids disk lookups on misses.",
                tags=["perf", "indexing"],
                aliases=["indexing/bloom"],
                evidence="Benchmarked 3x speedup",
                dead_end="Linear scan",
                dead_end_reason="Too slow at 1M keys",
                watch_files=["app.py"],
            )
            update_dead_end("perf/bloom-filter", index=0, status="revisited", note="Re-checked after refactor", repo=repo)
            claim = json.loads((repo / res_add["path"]).read_text(encoding="utf-8"))
            claim_schema = json.loads((SCHEMAS_DIR / "research-claim.schema.json").read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(claim, claim_schema), [])

            # 3. verifier-contract
            lock_res = create_lock(
                run_id="lock-schema-1",
                files=["app.py"],
                repo=repo,
                command="pytest",
                metric_direction="minimize",
                allow_mutable=["src/*.py"],
                lock_env=["PATH"],
                min_runs=5,
                min_effect_pct=2.0,
            )
            lock_doc = json.loads(Path(lock_res["lockfile_abs"]).read_text(encoding="utf-8"))
            lock_schema = json.loads((SCHEMAS_DIR / "verifier-contract.schema.json").read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(lock_doc, lock_schema), [])

            # 4. experiment-ledger
            init_experiment(run_id="exp-schema-1", metric="latency_ms", direction="minimize", repo=repo)
            record_experiment(run_id="exp-schema-1", score=12.5, status="keep", hypothesis="cache", repo=repo)
            exp_doc = json.loads((repo / ".mallet" / "experiments" / "exp-schema-1.json").read_text(encoding="utf-8"))
            exp_schema = json.loads((SCHEMAS_DIR / "experiment-ledger.schema.json").read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(exp_doc, exp_schema), [])

            # 5. hillclimb-task (after claim_issue + release_issue)
            issue_file = repo / ".mallet" / "issues" / "issue-1.json"
            issue_file.parent.mkdir(parents=True, exist_ok=True)
            issue_file.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "title": "Fix bug in app.py",
                        "lens": "bug-audit",
                        "scope": ["app.py"],
                        "evidence": "Crash on empty input",
                        "evidence_type": "repro_test",
                        "acceptance_criteria": ["Handles empty input"],
                        "verification_command": "pytest",
                        "fingerprint": "bug-audit:app.py:empty-input-1",
                    }
                ),
                encoding="utf-8",
            )
            claim_issue(issue_file, worker="worker-1", repo=repo)
            task_schema = json.loads((SCHEMAS_DIR / "hillclimb-task.schema.json").read_text(encoding="utf-8"))
            claimed_doc = json.loads(issue_file.read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(claimed_doc, task_schema), [])

            release_issue(issue_file, worker="worker-1", pr_url="https://github.com/org/repo/pull/1", repo=repo)
            released_doc = json.loads(issue_file.read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(released_doc, task_schema), [])

            # 6. campaign
            init_campaign(
                campaign_id="camp-schema-1",
                title="Schema test campaign",
                area="Core latency",
                north_star="p99 < 20ms",
                lenses=["efficiency"],
                target_paths=["app.py"],
                repo=repo,
            )
            add_milestone("camp-schema-1", title="Profile hot path", lens="efficiency", verify_cmd="pytest", repo=repo)
            update_milestone("camp-schema-1", index=0, status="done", pr_url="https://github.com/org/repo/pull/2", outcome="2x win", repo=repo)
            close_campaign("camp-schema-1", status="completed", reason="Target met", repo=repo)
            camp_doc = json.loads((repo / ".mallet" / "campaigns" / "camp-schema-1.json").read_text(encoding="utf-8"))
            camp_schema = json.loads((SCHEMAS_DIR / "campaign.schema.json").read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(camp_doc, camp_schema), [])


if __name__ == "__main__":
    unittest.main()
