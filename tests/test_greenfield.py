"""Unit and schema contract tests for the greenfield negative-space discovery engine."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
TESTS_DIR = REPO_ROOT / "tests"
for _p in (TOOLS_DIR, TESTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from mallet_cli.ambition_policy import set_ambition_policy
from mallet_cli.campaign import get_campaign_status
from mallet_cli.git_audit import init_repo
from mallet_cli.greenfield import (
    GREENFIELD_ARCHETYPES,
    list_greenfield_proposals,
    promote_greenfield_proposal,
    propose_greenfield,
    reject_greenfield_proposal,
    scan_greenfield,
)
from mallet_cli.research_dedup import lookup_research
from test_schemas import validate_against_schema

SCHEMA_PATH = REPO_ROOT / "schemas" / "greenfield-proposal.schema.json"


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
    (repo / "src" / "core.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo App\n\nSimple arithmetic library.\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial commit")
    return repo


class TestGreenfieldEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_schema_file_is_valid_draft_2020_12(self) -> None:
        self.assertEqual(self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(self.schema.get("type"), "object")
        self.assertIn("opportunity_id", self.schema.get("required", []))
        self.assertEqual(
            tuple(self.schema["properties"]["archetype"]["enum"]),
            GREENFIELD_ARCHETYPES,
        )

    def test_scan_greenfield_detects_absent_archetypes_and_respects_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)

            res_head = scan_greenfield(repo=repo, snapshot="head")
            self.assertEqual(res_head["snapshot"], "head")
            self.assertTrue(res_head["readme_present"])
            self.assertEqual(res_head["existing_proposals_count"], 0)
            self.assertEqual(res_head["avoid_dead_ends"], [])
            # Minimal repo should have most archetypes absent
            self.assertIn("ecosystem-bridge", res_head["absent_archetypes"])
            self.assertIn("adversarial-simulation", res_head["absent_archetypes"])
            self.assertGreaterEqual(len(res_head["negative_space_opportunities"]), 5)
            first_opp = res_head["negative_space_opportunities"][0]
            for key in ("archetype", "why_absent", "suggested_probe", "example_spike_cmd"):
                self.assertIn(key, first_opp)
                self.assertTrue(first_opp[key])

            # Add uncommitted ecosystem-bridge + fuzz files in worktree only
            (repo / "integrations").mkdir()
            (repo / "integrations" / "mcp_bridge.py").write_text("# bridge\n", encoding="utf-8")
            (repo / "fuzz").mkdir()
            (repo / "fuzz" / "fuzz_core.py").write_text("# fuzz\n", encoding="utf-8")

            # HEAD snapshot must still NOT see uncommitted files
            res_head_2 = scan_greenfield(repo=repo, snapshot="head")
            self.assertIn("ecosystem-bridge", res_head_2["absent_archetypes"])
            self.assertIn("adversarial-simulation", res_head_2["absent_archetypes"])

            # Worktree snapshot MUST see uncommitted files
            res_wt = scan_greenfield(repo=repo, snapshot="worktree")
            self.assertEqual(res_wt["snapshot"], "worktree")
            self.assertIn("ecosystem-bridge", res_wt["present_archetypes"])
            self.assertIn("adversarial-simulation", res_wt["present_archetypes"])
            self.assertNotIn("ecosystem-bridge", res_wt["absent_archetypes"])
            self.assertNotIn("adversarial-simulation", res_wt["absent_archetypes"])

    def test_propose_greenfield_valid_anti_vibes_and_traversal_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "ext-state"
            init_repo(repo, state_dir=state_dir)

            res = propose_greenfield(
                opportunity_id="gf-mcp-bridge",
                title="Bidirectional MCP bridge for editor diagnostics",
                archetype="ecosystem-bridge",
                why_absent="No integrations/ or MCP server exists in tracked files.",
                orthogonal_to="Core arithmetic library functions in src/core.py.",
                user_value_hypothesis="Cut editor-to-CLI round-trip time by 50% for daily workflows.",
                validation_spike="Ship a 1-PR stdlib stdio MCP server exposing 2 read-only tools.",
                kill_criteria="Discard if handshake latency > 200ms or < 2 workflows benefit.",
                target_lenses=["architecture", "security"],
                repo=repo,
                state_dir=state_dir,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["opportunity_id"], "gf-mcp-bridge")
            proposal_file = state_dir / "greenfield" / "gf-mcp-bridge.json"
            self.assertTrue(proposal_file.is_file())
            persisted = json.loads(proposal_file.read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(persisted, self.schema), [])

            # Duplicate ID rejected
            with self.assertRaises(ValueError):
                propose_greenfield(
                    opportunity_id="gf-mcp-bridge",
                    title="Duplicate",
                    archetype="ecosystem-bridge",
                    why_absent="gap",
                    orthogonal_to="core",
                    user_value_hypothesis="2x faster",
                    validation_spike="1-PR spike",
                    kill_criteria="revert if slow",
                    repo=repo,
                    state_dir=state_dir,
                )

            # Invalid archetype rejected
            with self.assertRaises(ValueError):
                propose_greenfield(
                    opportunity_id="gf-bad-arch",
                    title="Bad archetype",
                    archetype="vibes-only",
                    why_absent="gap",
                    orthogonal_to="core",
                    user_value_hypothesis="2x faster",
                    validation_spike="1-PR spike",
                    kill_criteria="revert if slow",
                    repo=repo,
                    state_dir=state_dir,
                )

            # Empty required anti-vibes fields rejected
            for bad_field in (
                "title",
                "why_absent",
                "orthogonal_to",
                "user_value_hypothesis",
                "validation_spike",
                "kill_criteria",
            ):
                kwargs = {
                    "opportunity_id": f"gf-empty-{bad_field}",
                    "title": "Title",
                    "archetype": "new-workflow",
                    "why_absent": "Missing workflow",
                    "orthogonal_to": "Core",
                    "user_value_hypothesis": "2x faster",
                    "validation_spike": "1-PR spike",
                    "kill_criteria": "Stop if unused",
                    "repo": repo,
                    "state_dir": state_dir,
                }
                kwargs[bad_field] = "   "
                with self.assertRaises(ValueError, msg=f"Expected ValueError for empty {bad_field}"):
                    propose_greenfield(**kwargs)

            # Path traversal / bad opportunity_id rejected
            for bad_id in ("../escape", "sub/dir", "a\\b", "bad\x00id", ""):
                with self.assertRaises(ValueError, msg=f"Expected ValueError for bad id {bad_id!r}"):
                    propose_greenfield(
                        opportunity_id=bad_id,
                        title="Traversal attempt",
                        archetype="new-workflow",
                        why_absent="gap",
                        orthogonal_to="core",
                        user_value_hypothesis="2x faster",
                        validation_spike="1-PR spike",
                        kill_criteria="stop",
                        repo=repo,
                        state_dir=state_dir,
                    )

    def test_list_and_promote_greenfield_proposal_end_to_end_under_moonshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)
            # Moonshot enforces require_quantified_north_star=True, breakthrough impact, repo blast radius
            set_ambition_policy(tier="moonshot", repo=repo)

            propose_greenfield(
                opportunity_id="gf-tui-inspector",
                title="Zero-dep interactive state inspector",
                archetype="interactive-surface",
                why_absent="No interactive TUI/web surface exists.",
                orthogonal_to="Batch CLI subcommands.",
                user_value_hypothesis="Let operators inspect audit state interactively without writing jq pipelines.",
                validation_spike="Single-file curses inspector showing campaigns and audit status.",
                kill_criteria="Discard if startup exceeds 100ms or breaks non-TTY pipes.",
                target_lenses=["a11y-ux"],
                repo=repo,
            )

            listed_before = list_greenfield_proposals(repo=repo, status="proposed")
            self.assertEqual(listed_before["count"], 1)
            self.assertEqual(listed_before["proposals"][0]["opportunity_id"], "gf-tui-inspector")

            with self.assertRaises(ValueError):
                list_greenfield_proposals(repo=repo, status="invalid_status")

            promoted = promote_greenfield_proposal(
                opportunity_id="gf-tui-inspector",
                campaign_id="camp-gf-tui-inspector",
                repo=repo,
            )
            self.assertTrue(promoted["ok"])
            self.assertEqual(promoted["campaign_id"], "camp-gf-tui-inspector")
            self.assertEqual(promoted["proposal"]["status"], "promoted_to_campaign")
            self.assertEqual(promoted["proposal"]["promoted_campaign_id"], "camp-gf-tui-inspector")
            self.assertEqual(validate_against_schema(promoted["proposal"], self.schema), [])

            # Verify campaign persisted with breakthrough/repo and initial spike milestone
            camp = get_campaign_status("camp-gf-tui-inspector", repo=repo)
            self.assertEqual(camp["impact_tier"], "breakthrough")
            self.assertEqual(camp["blast_radius"], "repo")
            self.assertEqual(camp["area"], "greenfield/interactive-surface")
            self.assertEqual(camp["total_milestones"], 1)
            self.assertIn("Validation spike:", camp["milestones"][0]["title"])
            self.assertEqual(camp["milestones"][0]["lens"], "a11y-ux")

            # Listing by status reflects promotion
            self.assertEqual(list_greenfield_proposals(repo=repo, status="proposed")["count"], 0)
            self.assertEqual(list_greenfield_proposals(repo=repo, status="promoted_to_campaign")["count"], 1)

            # Double promotion rejected
            with self.assertRaises(ValueError):
                promote_greenfield_proposal(opportunity_id="gf-tui-inspector", repo=repo)

    def test_reject_greenfield_proposal_logs_research_dead_end_and_surfaces_in_scan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)

            propose_greenfield(
                opportunity_id="gf.chaos_proxy",
                title="Local HTTP chaos fault-injection proxy",
                archetype="adversarial-simulation",
                why_absent="No fault-injection harness exists.",
                orthogonal_to="Unit tests.",
                user_value_hypothesis="Catch 100% of retry bugs before merge.",
                validation_spike="1-PR stdlib proxy injecting 503s.",
                kill_criteria="Stop if library has zero HTTP clients.",
                repo=repo,
            )

            with self.assertRaises(ValueError):
                reject_greenfield_proposal(opportunity_id="gf.chaos_proxy", reason="  ", repo=repo)

            rej = reject_greenfield_proposal(
                opportunity_id="gf.chaos_proxy",
                reason="Library is purely offline arithmetic with zero HTTP client code.",
                repo=repo,
            )
            self.assertTrue(rej["ok"])
            self.assertEqual(rej["proposal"]["status"], "rejected_dead_end")
            self.assertEqual(rej["research_entry_id"], "greenfield/gf-chaos-proxy")
            self.assertEqual(rej["proposal"]["dead_end_research_id"], "greenfield/gf-chaos-proxy")
            self.assertEqual(validate_against_schema(rej["proposal"], self.schema), [])

            # Dead end is queryable via mallet research lookup
            research = lookup_research(query="chaos", repo=repo, dead_ends_only=True)
            self.assertEqual(research["match_count"], 1)
            self.assertEqual(research["matches"][0]["id"], "greenfield/gf-chaos-proxy")

            # Dead end also surfaces in subsequent scan_greenfield()
            scan = scan_greenfield(repo=repo)
            self.assertEqual(scan["existing_proposals_count"], 1)
            self.assertEqual(len(scan["avoid_dead_ends"]), 1)
            self.assertEqual(scan["avoid_dead_ends"][0]["entry_id"], "greenfield/gf-chaos-proxy")
            self.assertIn("zero HTTP client", scan["avoid_dead_ends"][0]["reason"])

            # Cannot promote or re-reject a rejected proposal
            with self.assertRaises(ValueError) as ctx_p:
                promote_greenfield_proposal(opportunity_id="gf.chaos_proxy", repo=repo)
            self.assertIn("INVALID_TRANSITION", str(ctx_p.exception))
            with self.assertRaises(ValueError) as ctx_r:
                reject_greenfield_proposal(opportunity_id="gf.chaos_proxy", reason="again", repo=repo)
            self.assertIn("INVALID_TRANSITION", str(ctx_r.exception))

    def test_corrupted_non_utf8_and_non_dict_proposals_skipped_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)

            propose_greenfield(
                opportunity_id="gf-valid-1",
                title="Valid proposal",
                archetype="new-workflow",
                why_absent="gap",
                orthogonal_to="core",
                user_value_hypothesis="2x faster",
                validation_spike="1-PR spike",
                kill_criteria="stop if unused",
                repo=repo,
                state_dir=state_dir,
            )

            gdir = state_dir / "greenfield"
            (gdir / "bad-utf8.json").write_bytes(b"\xff\xfe\x00\x80not-utf8")
            (gdir / "truncated.json").write_text("{broken json", encoding="utf-8")
            (gdir / "not-a-dict.json").write_text('["list", "payload"]', encoding="utf-8")
            (gdir / "bad-id-type.json").write_text(json.dumps({"opportunity_id": 12345}), encoding="utf-8")

            listed = list_greenfield_proposals(repo=repo, state_dir=state_dir)
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["proposals"][0]["opportunity_id"], "gf-valid-1")

            scanned = scan_greenfield(repo=repo, state_dir=state_dir)
            self.assertEqual(scanned["existing_proposals_count"], 1)

            # Direct load of corrupted proposal raises ValueError cleanly
            with self.assertRaises(ValueError):
                promote_greenfield_proposal(opportunity_id="bad-utf8", repo=repo, state_dir=state_dir)
            with self.assertRaises(ValueError):
                promote_greenfield_proposal(opportunity_id="not-a-dict", repo=repo, state_dir=state_dir)

    def test_invalid_lifecycle_transitions_raise_invalid_transition(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            init_repo(repo)

            propose_greenfield(
                opportunity_id="gf-promoted",
                title="Promoted proposal",
                archetype="compounding-primitive",
                why_absent="gap",
                orthogonal_to="core",
                user_value_hypothesis="Cut boilerplate by 50%",
                validation_spike="1-PR schema primitive",
                kill_criteria="stop if unused",
                repo=repo,
            )
            promote_greenfield_proposal(opportunity_id="gf-promoted", repo=repo)

            # Promoted proposal cannot be promoted again or rejected
            with self.assertRaises(ValueError) as ctx_pp:
                promote_greenfield_proposal(opportunity_id="gf-promoted", repo=repo)
            self.assertIn("INVALID_TRANSITION", str(ctx_pp.exception))
            with self.assertRaises(ValueError) as ctx_pr:
                reject_greenfield_proposal(opportunity_id="gf-promoted", reason="too late", repo=repo)
            self.assertIn("INVALID_TRANSITION", str(ctx_pr.exception))

    def test_concurrent_propose_greenfield_race_with_barrier(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_git_repo(Path(td))
            state_dir = Path(td) / "state"
            init_repo(repo, state_dir=state_dir)

            workers = 8
            barrier = threading.Barrier(workers)

            def _racer(idx: int) -> str:
                barrier.wait(timeout=5.0)
                try:
                    propose_greenfield(
                        opportunity_id="gf-race-same-id",
                        title=f"Worker {idx} proposal",
                        archetype="ecosystem-bridge",
                        why_absent="gap",
                        orthogonal_to="core",
                        user_value_hypothesis="2x faster",
                        validation_spike="1-PR spike",
                        kill_criteria="stop if slow",
                        repo=repo,
                        state_dir=state_dir,
                    )
                    return "ok"
                except ValueError as exc:
                    if "already exists" in str(exc):
                        return "duplicate"
                    raise

            with ThreadPoolExecutor(max_workers=workers) as pool:
                outcomes = list(pool.map(_racer, range(workers)))

            self.assertEqual(outcomes.count("ok"), 1, f"Expected exactly 1 winner, got {outcomes}")
            self.assertEqual(outcomes.count("duplicate"), workers - 1, f"Expected 7 duplicates, got {outcomes}")
            listed = list_greenfield_proposals(repo=repo, state_dir=state_dir)
            self.assertEqual(listed["count"], 1)
            self.assertEqual(list(state_dir.rglob("*.lock")), [])


if __name__ == "__main__":
    unittest.main()
