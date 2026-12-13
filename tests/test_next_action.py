"""Tests for deterministic `mallet next` action router."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"


def run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_BIN), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestNextActionRouter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.repo / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)
        run_mallet("init", "--repo", str(self.repo))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_next_routes_scan_issue_cap_and_stale_dead_ends(self) -> None:
        # 1. Default scan route returns audit_files with targets
        n1 = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n1["action"], "audit_files")
        self.assertEqual(n1["lens"], "bug-audit")
        self.assertIn("src/a.py", n1["targets"])

        # 2. Issue cap reached in issue-only mode returns issue_cap_reached
        forge_file = self.repo / "forge.json"
        forge_file.write_text(json.dumps([{"number": i} for i in range(20)]), encoding="utf-8")
        n_cap = json.loads(
            run_mallet(
                "next", "--lens", "bug-audit", "--mode", "issue-only",
                "--forge-json", str(forge_file), "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_cap["action"], "issue_cap_reached")

        # 3. Stale dead_end takes priority and routes to revisit_dead_ends
        run_mallet(
            "research", "add", "--id", "perf/cache-test", "--title", "Cache test",
            "--dead-end", "Static dict", "--reason", "OOM", "--watch-files", "src/a.py",
            "--repo", str(self.repo),
        )
        (self.repo / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "src/a.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "edit a"], check=True)

        n_stale = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n_stale["action"], "revisit_dead_ends")
        self.assertIn("update-dead-end", n_stale["recommended_command"])

    def test_next_dual_mode_claim_issue_priority_and_lens_rotation(self) -> None:
        # 1. Create an open unclaimed local issue -> hybrid/pr mode MUST return claim_issue BEFORE scanning
        issue_path = self.repo / ".mallet" / "issues" / "open-1.json"
        issue_path.write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "scope": ["src/a.py"],
                    "evidence": "Bug in a.py",
                    "acceptance_criteria": ["Fix a.py"],
                    "verification_command": "pytest",
                    "fingerprint": "bug-audit:a.py:open-001",
                }
            ),
            encoding="utf-8",
        )
        n_claim = json.loads(
            run_mallet("next", "--mode", "hybrid", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n_claim["action"], "claim_issue")
        self.assertIn(".mallet/issues/open-1.json", n_claim["targets"])
        self.assertIn("mallet issue claim", n_claim["recommended_command"])

        # Remove issue so we can test lens rotation
        issue_path.unlink()

        # 2. Audit all files under bug-audit so bug-audit is 100% covered
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--files", "src/a.py", "src/b.py",
            "--run-id", "rot-1", "--repo", str(self.repo),
        )
        # --lenses bug-audit,security rotates cleanly to security instead of stopping!
        n_rot = json.loads(
            run_mallet(
                "next", "--lenses", "bug-audit,security", "--mode", "hybrid",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_rot["action"], "audit_files")
        self.assertEqual(n_rot["lens"], "security")
        self.assertEqual(n_rot["details"]["checked_lenses"], ["bug-audit", "security"])

    def test_next_path_scoped_issues_priority_order_and_soft_warning_non_hijack(self) -> None:
        # Create two open issues: P2 in services/billing/ and P0 in services/auth/
        (self.repo / ".mallet" / "issues" / "a-billing.json").write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "priority": "P2",
                    "scope": ["services/billing/pay.py"],
                    "evidence": "Billing edge case",
                    "acceptance_criteria": ["Fix billing"],
                    "verification_command": "pytest",
                    "fingerprint": "bug-audit:billing:p2-0001",
                }
            ),
            encoding="utf-8",
        )
        (self.repo / ".mallet" / "issues" / "z-auth.json").write_text(
            json.dumps(
                {
                    "lens": "bug-audit",
                    "priority": "P0",
                    "scope": ["services/auth/login.py"],
                    "evidence": "Auth bypass",
                    "acceptance_criteria": ["Fix auth"],
                    "verification_command": "pytest",
                    "fingerprint": "bug-audit:auth:p0-0001",
                }
            ),
            encoding="utf-8",
        )

        # Add a soft-warning dead_end (unreachable commit on shallow clone)
        run_mallet(
            "research", "add", "--id", "perf/shallow-warn", "--title", "Shallow warn",
            "--dead-end", "Old approach", "--reason", "Slow",
            "--watch-files", "src/a.py", "--commit", "deadbeef" * 5,
            "--repo", str(self.repo),
        )
        # Strip watched_file_hashes if present so it exercises commit_unreachable soft warning
        res_file = self.repo / ".mallet" / "research" / "perf" / "shallow-warn.json"
        rdoc = json.loads(res_file.read_text(encoding="utf-8"))
        rdoc["dead_ends"][0].pop("watched_file_hashes", None)
        res_file.write_text(json.dumps(rdoc, indent=2), encoding="utf-8")

        # 1. Soft warning MUST NOT hijack next ahead of claim_issue, and P0 MUST rank ahead of P2!
        n_pri = json.loads(
            run_mallet("next", "--mode", "hybrid", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n_pri["action"], "claim_issue")
        self.assertEqual(n_pri["targets"][0], ".mallet/issues/z-auth.json")
        self.assertTrue(len(n_pri["warnings"]) >= 1)

        # 2. --path services/billing/ filters out services/auth/ issue
        n_bill = json.loads(
            run_mallet(
                "next", "--mode", "hybrid", "--path", "services/billing/",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_bill["action"], "claim_issue")
        self.assertEqual(n_bill["targets"], [".mallet/issues/a-billing.json"])

        # 3. --path src/ has no matching claimable issues -> falls through cleanly to audit_files
        n_src = json.loads(
            run_mallet(
                "next", "--mode", "hybrid", "--path", "src/",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n_src["action"], "audit_files")

        # 4. experiment close --run-id and experiment list CLI parity
        run_mallet(
            "experiment", "init", "--run-id", "cli-par-1", "--metric", "ms", "--direction", "minimize",
            "--repo", str(self.repo),
        )
        run_mallet(
            "experiment", "close", "--run-id", "cli-par-1", "--status", "completed",
            "--reason", "target met", "--repo", str(self.repo),
        )
        listed_all = json.loads(
            run_mallet("experiment", "list", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(listed_all["count"], 1)
        listed_act = json.loads(
            run_mallet("experiment", "list", "--status", "active", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(listed_act["count"], 0)

    def test_next_min_lens_version_routes_stale_files(self) -> None:
        # Audit all files at lens_version 1
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--lens-version", "1",
            "--files", "src/a.py", "src/b.py", "--run-id", "next-lv1", "--repo", str(self.repo),
        )
        # At default min_lens_version=1, next stops
        n1 = json.loads(
            run_mallet("next", "--lens", "bug-audit", "--repo", str(self.repo), "--format", "json").stdout
        )
        self.assertEqual(n1["action"], "stop")

        # At --min-lens-version 2, next routes stale files to audit_files
        n2 = json.loads(
            run_mallet(
                "next", "--lens", "bug-audit", "--min-lens-version", "2",
                "--repo", str(self.repo), "--format", "json",
            ).stdout
        )
        self.assertEqual(n2["action"], "audit_files")
        self.assertIn("src/a.py", n2["targets"])
        self.assertIn("--min-lens-version 2", n2["recommended_command"])

    def test_corrupted_config_whitespace_lenses_and_invalid_cli_args(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.next_action import compute_next_action

        cfg_path = self.repo / ".mallet" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["lenses"] = ["   ", None, ""]
        cfg["default_lenses"] = ["   "]
        cfg["ambition_policy"] = "not-a-dict"
        cfg["path_policies"] = ["corrupted"]
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        # Falls back cleanly to bug-audit without crashing on corrupted config or whitespace lenses
        res = compute_next_action(lens="   ", lenses=" , , ", repo=self.repo)
        self.assertEqual(res["action"], "audit_files")
        self.assertEqual(res["lens"], "bug-audit")

        # Whitespace lens with explicit strategy respects strategy lenses
        res_speed = compute_next_action(lens="   ", strategy="speed", repo=self.repo)
        self.assertEqual(res_speed["action"], "audit_files")
        self.assertEqual(res_speed["lens"], "efficiency")

        # Unknown ambition, unknown strategy, and invalid max_age_days raise ValueError
        with self.assertRaises(ValueError):
            compute_next_action(ambition="ultra", repo=self.repo)
        with self.assertRaises(ValueError):
            compute_next_action(strategy="turbo", repo=self.repo)
        for bad_age in (True, False, -1):
            with self.assertRaises(ValueError):
                compute_next_action(max_age_days=bad_age, repo=self.repo)  # type: ignore[arg-type]

    def test_conflicting_path_and_owner_selectors_stop_with_diagnostics(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.next_action import compute_next_action

        (self.repo / "CODEOWNERS").write_text("src/a.py @team-a\nsrc/b.py @team-b\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "CODEOWNERS"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "add codeowners"], check=True)

        # @team-a matches src/a.py, src/b.py matches src/b.py, but their intersection is empty -> stop!
        res = compute_next_action(
            owners=["@team-a"],
            paths=["src/b.py"],
            repo=self.repo,
        )
        self.assertEqual(res["action"], "stop")
        self.assertEqual(res["targets"], [])
        self.assertFalse(res["details"]["scope_complete_only"])
        self.assertEqual(res["details"]["unmatched_paths"], [])
        self.assertEqual(res["details"]["unmatched_owners"], [])
        self.assertIn("intersection", res["reason"])
        self.assertTrue(any("intersection" in w for w in res["warnings"]))

    def test_auto_ratchet_zero_and_bool_max_consecutive_incremental(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.next_action import compute_next_action

        cfg_path = self.repo / ".mallet" / "config.json"

        # 1. max_consecutive_incremental=0 on standard tier immediately triggers auto-ratchet (even with 0 audits!)
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["default_ambition"] = "standard"
        cfg["ambition_policy"] = {"max_consecutive_incremental": 0}
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        r_zero = compute_next_action(repo=self.repo)
        self.assertEqual(r_zero["action"], "run_autocritique")
        self.assertTrue(r_zero["details"]["auto_ratchet_triggered"])

        # 2. Poisoned bool max_consecutive_incremental=True in config must be ignored (not treated as 1)
        run_mallet(
            "record-audit", "--lens", "bug-audit", "--files", "src/a.py",
            "--run-id", "one-audit", "--repo", str(self.repo),
        )
        cfg["ambition_policy"] = {"max_consecutive_incremental": True}
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        r_bool = compute_next_action(repo=self.repo)
        self.assertEqual(r_bool["action"], "audit_files")
        self.assertIn("src/b.py", r_bool["targets"])

    def test_next_routes_greenfield_discovery_via_explicit_lens_and_exploration_dial(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.campaign import close_campaign, init_campaign
        from mallet_cli.next_action import compute_next_action

        # 1. Explicit --lens greenfield routes directly to run_greenfield_discovery
        r_explicit = compute_next_action(lens="greenfield", repo=self.repo)
        self.assertEqual(r_explicit["action"], "run_greenfield_discovery")
        self.assertEqual(r_explicit["lens"], "greenfield")
        self.assertEqual(r_explicit["targets"], ["skills/mallet-greenfield/SKILL.md"])
        self.assertEqual(r_explicit["recommended_command"], "mallet greenfield scan --repo .")
        self.assertEqual(r_explicit["details"]["trigger"], "explicit_lens")

        # 2. Under moonshot (allow_greenfield=True, exploration_ratio=0.35 -> cadence=2):
        #    0 completed campaigns stays on run_autocritique
        r_zero = compute_next_action(ambition="moonshot", repo=self.repo)
        self.assertEqual(r_zero["action"], "run_autocritique")

        # Complete 2 exploitation campaigns -> hits cadence=2 and routes to run_greenfield_discovery
        for idx in (1, 2):
            cid = f"camp-exploit-{idx}"
            init_campaign(
                cid,
                title=f"Exploit {idx}",
                area="Core",
                north_star="Cut latency by 30%",
                impact_tier="breakthrough",
                blast_radius="repo",
                lenses=["efficiency"],
                repo=self.repo,
            )
            close_campaign(cid, status="completed", reason="Done", repo=self.repo)

        r_dial = compute_next_action(ambition="moonshot", repo=self.repo)
        self.assertEqual(r_dial["action"], "run_greenfield_discovery")
        self.assertEqual(r_dial["targets"], ["skills/mallet-greenfield/SKILL.md"])
        self.assertEqual(r_dial["recommended_command"], "mallet greenfield scan --repo .")
        self.assertEqual(r_dial["details"]["trigger"], "exploration_dial")
        self.assertEqual(r_dial["details"]["completed_exploitation_campaigns"], 2)
        self.assertEqual(r_dial["details"]["cadence_threshold"], 2)

        # 3. Completing a greenfield campaign resets the exploitation counter -> back to run_autocritique
        init_campaign(
            "camp-greenfield-reset",
            title="Greenfield Spike",
            area="New workflow",
            north_star="Launch 1 new orthogonal workflow",
            impact_tier="breakthrough",
            blast_radius="repo",
            lenses=["greenfield"],
            repo=self.repo,
        )
        close_campaign("camp-greenfield-reset", status="completed", reason="Shipped", repo=self.repo)
        # Ensure newest closed_at timestamp sorts ahead of prior campaigns (same-second test safety)
        gf_path = self.repo / ".mallet" / "campaigns" / "camp-greenfield-reset.json"
        gf_doc = json.loads(gf_path.read_text(encoding="utf-8"))
        gf_doc["closed_at"] = "2099-01-01T00:00:00Z"
        gf_path.write_text(json.dumps(gf_doc), encoding="utf-8")

        r_after = compute_next_action(ambition="moonshot", repo=self.repo)
        self.assertEqual(r_after["action"], "run_autocritique")

    def test_next_routes_meta_compounding_via_explicit_lenses(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.next_action import compute_next_action

        for lens_name in ("compounding", "meta", "meta-compounding"):
            res = compute_next_action(lens=lens_name, ambition="high", repo=self.repo)
            self.assertEqual(res["action"], "run_meta_compounding")
            self.assertEqual(res["lens"], "compounding")
            self.assertEqual(res["targets"], ["skills/mallet-compounding/SKILL.md"])
            self.assertEqual(res["recommended_command"], "mallet meta measure --repo .")
            self.assertEqual(res["details"]["trigger"], "explicit_lens")
            self.assertEqual(res["details"]["compounding_ratio"], 0.15)

    def test_next_auto_routes_meta_compounding_on_diminishing_returns_and_respects_zero_ratio(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        import mallet_cli.next_action as next_action_mod

        fake_diminishing = {
            "acceleration": {
                "trajectory": "diminishing_returns",
                "throughput_delta_pct": -25.0,
                "rework_delta_pct": 20.0,
            }
        }
        with mock.patch.object(next_action_mod, "measure_compounding", return_value=fake_diminishing):
            # 1. standard tier (compounding_ratio=0.05 > 0) auto-routes to run_meta_compounding
            res_auto = next_action_mod.compute_next_action(ambition="standard", repo=self.repo)
            self.assertEqual(res_auto["action"], "run_meta_compounding")
            self.assertEqual(res_auto["targets"], ["skills/mallet-compounding/SKILL.md"])
            self.assertEqual(res_auto["recommended_command"], "mallet meta measure --repo .")
            self.assertEqual(res_auto["meta_compounding"]["trajectory"], "diminishing_returns")
            self.assertEqual(res_auto["meta_compounding"]["throughput_delta_pct"], -25.0)
            self.assertEqual(res_auto["meta_compounding"]["rework_delta_pct"], 20.0)
            self.assertEqual(res_auto["details"]["trigger"], "diminishing_returns")

            # 2. conservative tier (compounding_ratio=0.0) must NOT auto-route even on diminishing_returns
            res_zero = next_action_mod.compute_next_action(ambition="conservative", repo=self.repo)
            self.assertEqual(res_zero["action"], "audit_files")

    def test_next_attaches_episodic_warnings_for_matching_target_files(self) -> None:
        meta_dir = self.repo / ".mallet" / "meta"
        meta_dir.mkdir(parents=True, exist_ok=True)
        episodes = [
            {
                "id": f"ep-a-{i}",
                "source": "research_dead_end",
                "summary": f"Avoid static cache variant {i} in src/a.py",
                "trigger_paths": ["src/a.py"],
                "recorded_at": "2026-12-12T00:00:00Z",
            }
            for i in range(6)
        ] + [
            {
                "id": "ep-unrelated",
                "source": "git_revert",
                "summary": "Unrelated file revert",
                "trigger_paths": ["other/z.py"],
                "recorded_at": "2026-12-12T00:00:00Z",
            }
        ]
        (meta_dir / "episodic.jsonl").write_text(
            "\n".join(json.dumps(ep) for ep in episodes) + "\n",
            encoding="utf-8",
        )

        res = json.loads(
            run_mallet(
                "next",
                "--lens",
                "bug-audit",
                "--path",
                "src/a.py",
                "--repo",
                str(self.repo),
                "--format",
                "json",
            ).stdout
        )
        self.assertEqual(res["action"], "audit_files")
        self.assertIn("src/a.py", res["targets"])
        self.assertIn("episodic_warnings", res)
        self.assertEqual(len(res["episodic_warnings"]), 5)
        self.assertTrue(all(w["id"].startswith("ep-a-") for w in res["episodic_warnings"]))


if __name__ == "__main__":
    unittest.main()
