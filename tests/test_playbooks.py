"""Unit and schema contract tests for Executable Procedural Playbooks & Oracle Factory (`mallet playbook`)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
TESTS_DIR = REPO_ROOT / "tests"
for _p in (TOOLS_DIR, TESTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mallet_cli.playbooks import (
    add_playbook,
    list_playbooks,
    prune_playbooks,
    run_playbook,
    scaffold_oracle,
    verify_playbooks,
)
from test_schemas import validate_against_schema

PLAYBOOK_SCHEMA_PATH = REPO_ROOT / "schemas" / "playbook.schema.json"


class TestPlaybooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(PLAYBOOK_SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_add_list_run_and_schema_conformance(self) -> None:
        self.assertEqual(self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            repo.mkdir()

            pb = add_playbook(
                repo,
                playbook_id="py-smoke",
                title="Python smoke check",
                command=f"{sys.executable} -c \"print('smoke-ok')\"",
                applies_to=["src/**/*.py"],
                description="Fast smoke test",
                state_dir=state_dir,
            )
            pb_file = state_dir / "playbooks" / "py-smoke.json"
            self.assertTrue(pb_file.is_file())
            self.assertEqual(validate_against_schema(pb, self.schema), [])
            self.assertEqual(pb["status"], "active")
            self.assertEqual(pb["stats"]["uses"], 0)

            # Duplicate & invalid IDs rejected
            with self.assertRaises(ValueError):
                add_playbook(repo, playbook_id="py-smoke", title="dup", command="true", state_dir=state_dir)
            for bad_id in ("../escape", "BadUpper", "a", "a/b"):
                with self.assertRaises(ValueError):
                    add_playbook(repo, playbook_id=bad_id, title="bad", command="true", state_dir=state_dir)

            # Path filtering via applies_to
            self.assertEqual(len(list_playbooks(repo, path="src/pkg/app.py", state_dir=state_dir)), 1)
            self.assertEqual(len(list_playbooks(repo, path="docs/readme.md", state_dir=state_dir)), 0)

            # Run playbook -> increments uses & passes
            res = run_playbook(repo, playbook_id="py-smoke", state_dir=state_dir)
            self.assertTrue(res["ok"])
            self.assertEqual(res["returncode"], 0)
            self.assertIn("smoke-ok", res["stdout"])
            self.assertEqual(res["stats"]["uses"], 1)
            self.assertEqual(res["stats"]["passes"], 1)
            self.assertEqual(res["stats"]["failures"], 0)
            self.assertIsNotNone(res["stats"]["last_used_at"])

            # Updated file still conforms strictly to schema
            persisted = json.loads(pb_file.read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(persisted, self.schema), [])

    def test_verify_playbooks_composes_and_cycle_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            repo.mkdir()

            add_playbook(
                repo,
                playbook_id="step-base",
                title="Base step",
                command=f"{sys.executable} -c \"print('base')\"",
                state_dir=state_dir,
            )
            add_playbook(
                repo,
                playbook_id="step-top",
                title="Top step",
                command=f"{sys.executable} -c \"print('top')\"",
                composes=["step-base"],
                state_dir=state_dir,
            )

            ver = verify_playbooks(repo, playbook_id="step-top", state_dir=state_dir)
            self.assertTrue(ver["ok"])
            self.assertEqual(ver["total"], 2)
            self.assertEqual(ver["passed"], 2)
            self.assertEqual([r["playbook_id"] for r in ver["results"]], ["step-base", "step-top"])

            # Introduce a cycle: step-base composes step-top
            base_path = state_dir / "playbooks" / "step-base.json"
            base_doc = json.loads(base_path.read_text(encoding="utf-8"))
            base_doc["composes"] = ["step-top"]
            base_path.write_text(json.dumps(base_doc), encoding="utf-8")

            cyc = verify_playbooks(repo, playbook_id="step-top", state_dir=state_dir)
            self.assertFalse(cyc["ok"])
            self.assertGreaterEqual(cyc["failed"], 1)
            self.assertTrue(any("PLAYBOOK_CYCLE" in r.get("error", "") for r in cyc["results"]))

    def test_gse_prune_playbooks_dry_run_and_retire(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            repo.mkdir()

            # High-failure playbook (3 failures / 3 uses = 100% failure rate)
            add_playbook(
                repo,
                playbook_id="flaky-check",
                title="Flaky check",
                command=f"{sys.executable} -c \"import sys; sys.exit(1)\"",
                applies_to=["src/**"],
                state_dir=state_dir,
            )
            for _ in range(3):
                run_playbook(repo, playbook_id="flaky-check", state_dir=state_dir)

            # Duplicate pair
            add_playbook(
                repo,
                playbook_id="dup-a",
                title="Dup A",
                command=f"{sys.executable} -c \"print('ok')\"",
                applies_to=["tools/**"],
                state_dir=state_dir,
            )
            add_playbook(
                repo,
                playbook_id="dup-b",
                title="Dup B",
                command=f"{sys.executable} -c \"print('ok')\"",
                applies_to=["tools/**"],
                state_dir=state_dir,
            )

            dry = prune_playbooks(repo, dry_run=True, state_dir=state_dir)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["pruned_count"], 2)
            pruned_ids = {item["playbook_id"] for item in dry["pruned"]}
            self.assertEqual(pruned_ids, {"flaky-check", "dup-b"})
            self.assertEqual(len(list_playbooks(repo, status="active", state_dir=state_dir)), 3)

            applied = prune_playbooks(repo, dry_run=False, state_dir=state_dir)
            self.assertFalse(applied["dry_run"])
            self.assertEqual(applied["pruned_count"], 2)
            self.assertEqual(applied["active_remaining"], 1)
            self.assertEqual(len(list_playbooks(repo, status="retired", state_dir=state_dir)), 2)

    def test_scaffold_oracle_catches_injected_synthetic_regression(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "clean.py").write_text("x = 42\n", encoding="utf-8")

            scaff = scaffold_oracle(
                repo,
                oracle_id="no-debug-pdb",
                title="Forbid pdb.set_trace()",
                pattern=r"pdb\.set_trace\(",
                applies_to=["**/*.py"],
                message="Remove pdb.set_trace() before merge",
                state_dir=state_dir,
            )
            self.assertTrue(Path(scaff["oracle_path"]).is_file())
            self.assertEqual(validate_against_schema(scaff["playbook"], self.schema), [])

            # Clean repo passes
            clean_run = run_playbook(repo, playbook_id="no-debug-pdb", state_dir=state_dir)
            self.assertTrue(clean_run["ok"], f"stderr: {clean_run['stderr']}")

            # Inject synthetic regression -> oracle catches it with exit 1
            (repo / "src" / "bad.py").write_text("import pdb\npdb.set_trace()\n", encoding="utf-8")
            bad_run = run_playbook(repo, playbook_id="no-debug-pdb", state_dir=state_dir)
            self.assertFalse(bad_run["ok"])
            self.assertEqual(bad_run["returncode"], 1)
            self.assertIn("src/bad.py:2:", bad_run["stdout"])
            self.assertIn("Remove pdb.set_trace()", bad_run["stdout"])


if __name__ == "__main__":
    unittest.main()
