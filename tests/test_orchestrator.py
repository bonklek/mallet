"""Unit, schema contract, and dogfood tests for thin-orchestrator pulse & elastic worker roster."""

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

from mallet_cli.campaign import add_milestone, init_campaign
from mallet_cli.git_audit import init_repo
from mallet_cli.orchestrator import (
    compute_pulse,
    heartbeat_worker,
    list_workers,
    register_worker,
    retire_worker,
)
from test_schemas import validate_against_schema

ROSTER_SCHEMA_PATH = REPO_ROOT / "schemas" / "orchestrator-roster.schema.json"


class TestOrchestratorEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(ROSTER_SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_register_heartbeat_hysteresis_retire_and_schema_conformance(self) -> None:
        self.assertEqual(self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            repo.mkdir()
            init_repo(repo, state_dir=state_dir)

            w = register_worker(
                repo,
                worker_id="impl-core",
                role="implementer",
                objective_area="Core parser hardening",
                assigned_paths=["tools/mallet_cli/foo.py"],
                metric_watch="verified_wins",
                retirement_threshold=3,
                state_dir=state_dir,
            )
            self.assertEqual(w["status"], "active")
            self.assertEqual(w["cycles_without_progress"], 0)
            self.assertFalse(w["retirement_recommended"])

            roster_file = state_dir / "orchestrator" / "roster.json"
            self.assertTrue(roster_file.is_file())
            raw_text = roster_file.read_text(encoding="utf-8")
            persisted = json.loads(raw_text)
            self.assertEqual(persisted["repo"], ".")
            self.assertNotIn("/Users/", raw_text)
            self.assertNotIn("/home/", raw_text)
            self.assertEqual(validate_against_schema(persisted, self.schema), [])

            # Hysteresis: 1 and 2 stalled cycles do NOT recommend retirement
            hb1 = heartbeat_worker(repo, worker_id="impl-core", made_progress=False, summary="blocked 1", state_dir=state_dir)
            self.assertEqual(hb1["cycles_without_progress"], 1)
            self.assertFalse(hb1["retirement_recommended"])

            hb2 = heartbeat_worker(repo, worker_id="impl-core", made_progress=False, summary="blocked 2", state_dir=state_dir)
            self.assertEqual(hb2["cycles_without_progress"], 2)
            self.assertFalse(hb2["retirement_recommended"])

            # 3rd stalled cycle hits threshold -> retirement_recommended=True
            hb3 = heartbeat_worker(repo, worker_id="impl-core", made_progress=False, summary="blocked 3", state_dir=state_dir)
            self.assertEqual(hb3["cycles_without_progress"], 3)
            self.assertTrue(hb3["retirement_recommended"])

            # Progress resets stalled counter and clears recommendation
            hb_ok = heartbeat_worker(
                repo,
                worker_id="impl-core",
                made_progress=True,
                metric_delta=1.0,
                summary="shipped fix",
                state_dir=state_dir,
            )
            self.assertEqual(hb_ok["cycles_without_progress"], 0)
            self.assertEqual(hb_ok["progress_events"], 1)
            self.assertFalse(hb_ok["retirement_recommended"])

            # Retire worker
            ret = retire_worker(repo, worker_id="impl-core", reason="milestone complete", state_dir=state_dir)
            self.assertEqual(ret["status"], "retired")
            self.assertEqual(ret["retire_reason"], "milestone complete")
            self.assertEqual(len(list_workers(repo, status="active", state_dir=state_dir)), 0)
            self.assertEqual(len(list_workers(repo, status="retired", state_dir=state_dir)), 1)

            # Heartbeat on retired worker rejected
            with self.assertRaises(ValueError):
                heartbeat_worker(repo, worker_id="impl-core", made_progress=True, state_dir=state_dir)

            persisted_after = json.loads(roster_file.read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(persisted_after, self.schema), [])

    def test_validation_rejects_bad_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            repo.mkdir()
            for bad_id in ("../escape", "BadUpper", "a", "a/b"):
                with self.assertRaises(ValueError):
                    register_worker(
                        repo,
                        worker_id=bad_id,
                        role="implementer",
                        objective_area="area",
                        state_dir=state_dir,
                    )
            with self.assertRaises(ValueError):
                register_worker(
                    repo,
                    worker_id="w-bad-role",
                    role="supervisor-boss",
                    objective_area="area",
                    state_dir=state_dir,
                )
            with self.assertRaises(ValueError):
                register_worker(
                    repo,
                    worker_id="w-bad-thresh",
                    role="implementer",
                    objective_area="area",
                    retirement_threshold=0,
                    state_dir=state_dir,
                )

    def test_compute_pulse_compact_size_and_action_prioritization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            repo.mkdir()
            init_repo(repo, state_dir=state_dir)

            init_campaign(
                campaign_id="camp-pulse-1",
                title="Pulse test campaign",
                area="architecture/core",
                north_star="Ship >= 2 verified wins",
                repo=repo,
                state_dir=state_dir,
            )
            add_milestone(
                campaign_id="camp-pulse-1",
                title="Build module",
                lens="architecture",
                repo=repo,
                state_dir=state_dir,
            )

            # Register one stalled worker (threshold=2) and one progressing implementer
            register_worker(
                repo,
                worker_id="scout-stalled",
                role="autocritique-scout",
                objective_area="discovery",
                retirement_threshold=2,
                state_dir=state_dir,
            )
            heartbeat_worker(repo, worker_id="scout-stalled", made_progress=False, state_dir=state_dir)
            heartbeat_worker(repo, worker_id="scout-stalled", made_progress=False, state_dir=state_dir)

            register_worker(
                repo,
                worker_id="impl-active",
                role="implementer",
                objective_area="core",
                state_dir=state_dir,
            )
            heartbeat_worker(repo, worker_id="impl-active", made_progress=True, metric_delta=1.0, state_dir=state_dir)

            pulse = compute_pulse(repo, max_active_workers=4, state_dir=state_dir)
            serialized = json.dumps(pulse)
            self.assertLessEqual(len(serialized), 2500)
            self.assertEqual(pulse["repo"], ".")
            self.assertEqual(pulse["roster_summary"]["active_count"], 2)
            self.assertEqual(pulse["roster_summary"]["retire_candidates"], ["scout-stalled"])
            self.assertLessEqual(len(pulse["orchestrator_actions"]), 5)

            action_types = [a["action"] for a in pulse["orchestrator_actions"]]
            self.assertEqual(action_types[0], "retire_worker")
            self.assertIn("delegate_review", action_types)
            self.assertIn("route_campaign", action_types)

    def test_dogfood_mallet_repo_pulse_is_compact(self) -> None:
        pulse = compute_pulse(REPO_ROOT)
        serialized = json.dumps(pulse)
        self.assertLessEqual(len(serialized), 2500)
        self.assertIn("s_curve_phase", pulse)
        self.assertIn("portfolio", pulse)
        self.assertIn("orchestrator_actions", pulse)


if __name__ == "__main__":
    unittest.main()
