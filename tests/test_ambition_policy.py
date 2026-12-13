"""Tests for the mechanical 4-tier Ambition Policy control plane (`mallet ambition`)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MALLET_BIN = REPO_ROOT / "tools" / "mallet.py"


def run_mallet(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MALLET_BIN), *args],
        capture_output=True,
        text=True,
        check=check,
    )


class TestAmbitionPolicyControlPlane(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)

        (self.repo / "src").mkdir()
        big_py = "\n".join(f"x_{i} = {i}" for i in range(560)) + "\n"
        (self.repo / "src" / "hot.py").write_text(big_py, encoding="utf-8")
        (self.repo / "src" / "cold.py").write_text("y = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        # Give hot.py 3 commits of churn, keep cold.py at 1 commit
        for step in (1, 2):
            (self.repo / "src" / "hot.py").write_text(big_py + f"# rev {step}\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", f"hot rev {step}"], check=True)

        self.common = ["--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"]
        run_mallet("init", *self.common)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ambition_show_set_and_mechanical_campaign_gates(self) -> None:
        # 1. Switch to high tier via `mallet ambition set --tier high`
        s_high = json.loads(run_mallet("ambition", "set", "--tier", "high", *self.common).stdout)
        self.assertTrue(s_high["ok"])
        self.assertEqual(s_high["effective_policy"]["min_impact_tier"], "major")
        self.assertEqual(s_high["effective_policy"]["min_blast_radius"], "subsystem")
        self.assertTrue(s_high["effective_policy"]["require_quantified_north_star"])

        # 2. Vague non-quantified north star is rejected fail-closed under high tier
        vague = run_mallet(
            "campaign", "init",
            "--campaign-id", "camp-vague",
            "--title", "Clean up code",
            "--area", "General cleanup",
            "--north-star", "Make the codebase cleaner and faster",
            "--impact-tier", "major",
            "--blast-radius", "subsystem",
            *self.common,
            check=False,
        )
        self.assertNotEqual(vague.returncode, 0)
        self.assertIn("NORTH_STAR_NOT_QUANTIFIED", vague.stderr)

        # 3. Impact tier below floor (`incremental`) is rejected fail-closed
        low_imp = run_mallet(
            "campaign", "init",
            "--campaign-id", "camp-low",
            "--title", "Small tweak",
            "--area", "Single file",
            "--north-star", "Cut latency by 20%",
            "--impact-tier", "incremental",
            "--blast-radius", "subsystem",
            *self.common,
            check=False,
        )
        self.assertNotEqual(low_imp.returncode, 0)
        self.assertIn("CAMPAIGN_IMPACT_TOO_LOW", low_imp.stderr)

        # 4. Blast radius below floor (`file`) is rejected fail-closed
        narrow_br = run_mallet(
            "campaign", "init",
            "--campaign-id", "camp-narrow",
            "--title", "Single file perf",
            "--area", "Single file",
            "--north-star", "Cut latency by 20%",
            "--impact-tier", "major",
            "--blast-radius", "file",
            *self.common,
            check=False,
        )
        self.assertNotEqual(narrow_br.returncode, 0)
        self.assertIn("CAMPAIGN_BLAST_RADIUS_TOO_NARROW", narrow_br.stderr)

        # 5. Quantified major/subsystem campaign succeeds under high tier!
        ok_camp = json.loads(
            run_mallet(
                "campaign", "init",
                "--campaign-id", "camp-major-sub",
                "--title", "Subsystem Latency 5x",
                "--area", "Hot core subsystem",
                "--north-star", "Cut p95 latency < 20ms (from 100ms)",
                "--impact-tier", "major",
                "--blast-radius", "subsystem",
                *self.common,
            ).stdout
        )
        self.assertTrue(ok_camp["ok"])
        run_mallet(
            "campaign", "add-milestone",
            "--campaign-id", "camp-major-sub",
            "--title", "Optimize hot path",
            "--lens", "efficiency",
            *self.common,
        )

        # 6. Under `high`, next advances `camp-major-sub`; under `moonshot` (requires breakthrough/repo),
        #    `camp-major-sub` is skipped and next routes to `run_autocritique` with moonshot-filtered AREAS!
        nxt_high = json.loads(run_mallet("next", *self.common).stdout)
        self.assertEqual(nxt_high["action"], "advance_campaign")
        self.assertEqual(nxt_high["targets"], ["camp-major-sub"])

        nxt_moon = json.loads(run_mallet("next", "--ambition", "moonshot", *self.common).stdout)
        self.assertEqual(nxt_moon["action"], "run_autocritique")
        self.assertEqual(nxt_moon["ambition"], "moonshot")
        for area in nxt_moon["details"]["strategic_dossier"]["candidate_areas"]:
            self.assertEqual(area["impact_tier"], "breakthrough")
            self.assertEqual(area["blast_radius"], "repo")

    def test_custom_min_churn_and_conservative_tier_direct_work(self) -> None:
        # 1. Conservative tier disables breaking monolith decomposition in autocritique
        d_cons = json.loads(run_mallet("autocritique", "--ambition", "conservative", *self.common).stdout)
        self.assertFalse(d_cons["ambition_policy"]["allow_breaking_refactor"])
        self.assertNotIn("area-monolith-decomposition", [a["area_id"] for a in d_cons["candidate_areas"]])

        # 2. Custom min_churn_90d=2 on standard tier filters out cold.py (churn=1) while keeping hot.py (churn=3)
        run_mallet("ambition", "set", "--tier", "standard", "--min-churn", "2", *self.common)
        nxt = json.loads(run_mallet("next", *self.common).stdout)
        self.assertEqual(nxt["action"], "audit_files")
        self.assertIn("src/hot.py", nxt["targets"])
        self.assertNotIn("src/cold.py", nxt["targets"])
        self.assertGreaterEqual(nxt["details"]["filtered_by_min_churn"], 1)

        # 3. Reset overrides restores standard min_churn_90d=0
        reset = json.loads(run_mallet("ambition", "set", "--reset-overrides", *self.common).stdout)
        self.assertEqual(reset["overrides"], {})
        self.assertEqual(reset["effective_policy"]["min_churn_90d"], 0)

        # 4. Text rendering of `mallet ambition show` works cleanly
        txt = run_mallet("ambition", "show", "--repo", str(self.repo), "--state-dir", str(self.state)).stdout
        self.assertIn("Mallet Ambition Policy", txt)
        self.assertIn("min_blast_radius", txt)

    def test_bool_as_int_and_invalid_bounds_rejected_in_set_and_explain(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.ambition_policy import explain_ambition_policy, set_ambition_policy

        cfg_path = self.state / "config.json"
        before_cfg = cfg_path.read_text(encoding="utf-8")

        # 1. set_ambition_policy rejects bools, floats, and out-of-range ints without mutating config.json
        invalid_kwargs_cases = [
            {"max_files_per_pr": True},
            {"max_files_per_pr": False},
            {"max_files_per_pr": 0},
            {"max_files_per_pr": -5},
            {"max_files_per_pr": 2.5},
            {"plateau_escalation_after": True},
            {"plateau_escalation_after": 0},
            {"plateau_escalation_after": -1},
            {"min_churn_90d": True},
            {"min_churn_90d": False},
            {"min_churn_90d": -1},
            {"min_file_loc": True},
            {"min_file_loc": -10},
            {"max_consecutive_incremental": True},
            {"max_consecutive_incremental": -1},
            {"require_campaign": "false"},
            {"required_gates": "tests"},
            {"prioritize_lenses": "bug-audit"},
        ]
        for kwargs in invalid_kwargs_cases:
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {kwargs}"):
                set_ambition_policy(repo=self.repo, state_dir=self.state, **kwargs)  # type: ignore[arg-type]

        # Config on disk must remain completely untouched after rejected writes
        self.assertEqual(cfg_path.read_text(encoding="utf-8"), before_cfg)

        # 2. explain_ambition_policy must ignore bool-poisoned numeric overrides in raw config dicts
        poisoned_cfg = {
            "default_ambition": "standard",
            "ambition_policy": {
                "max_files_per_pr": True,
                "min_churn_90d": True,
                "min_file_loc": True,
                "plateau_escalation_after": True,
                "max_consecutive_incremental": False,
            },
        }
        explained = explain_ambition_policy(poisoned_cfg)
        eff = explained["effective_policy"]
        self.assertEqual(eff["max_files_per_pr"], 15)
        self.assertEqual(eff["min_churn_90d"], 0)
        self.assertEqual(eff["min_file_loc"], 0)
        self.assertEqual(eff["plateau_escalation_after"], 3)
        self.assertIsNone(eff["max_consecutive_incremental"])
        self.assertEqual(explained["sources"]["max_files_per_pr"], "preset:standard")

    def test_path_policy_globs_dotfiles_invalid_overlays_and_remove_guards(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.ambition_policy import (
            explain_ambition_policy,
            remove_path_policy,
            set_path_policy,
        )

        # 1. Empty, whitespace, and degenerate patterns rejected in set_path_policy and remove_path_policy
        for bad_pat in ("", "   ", "./", "/", "."):
            with self.assertRaises(ValueError):
                set_path_policy(bad_pat, repo=self.repo, state_dir=self.state, tier="high")
        for bad_rm in ("", "   "):
            with self.assertRaises(ValueError):
                remove_path_policy(bad_rm, repo=self.repo, state_dir=self.state)

        # Invalid tier/strategy/bool-int inside set_path_policy rejected
        with self.assertRaises(ValueError):
            set_path_policy("src/**", repo=self.repo, state_dir=self.state, tier="ultra")
        with self.assertRaises(ValueError):
            set_path_policy("src/**", repo=self.repo, state_dir=self.state, strategy="turbo")
        with self.assertRaises(ValueError):
            set_path_policy("src/**", repo=self.repo, state_dir=self.state, max_files_per_pr=True)

        # 2. Dotfiles must NOT have leading '.' stripped into non-dot paths
        dot_cfg = {
            "default_ambition": "standard",
            "path_policies": {
                "github/**": {"tier": "moonshot"},
                ".github/**": {"tier": "conservative", "max_files_per_pr": 3},
            },
        }
        dot_res = explain_ambition_policy(dot_cfg, paths=[".github/workflows/ci.yml"])
        self.assertEqual(dot_res["matched_path_policy"], ".github/**")
        self.assertEqual(dot_res["effective_policy"]["tier"], "conservative")
        self.assertEqual(dot_res["effective_policy"]["max_files_per_pr"], 3)

        # 3. Invalid tier inside a path_policies overlay must NOT suppress repo_overrides
        mixed_cfg = {
            "default_ambition": "standard",
            "ambition_policy": {"min_churn_90d": 4},
            "path_policies": {
                "src/**": {"tier": "bogus-tier", "strategy": "not-a-strategy", "max_files_per_pr": 7},
                "broken/**": "not-a-dict",
            },
        }
        mixed_res = explain_ambition_policy(mixed_cfg, paths=["src/hot.py"])
        self.assertEqual(mixed_res["effective_policy"]["tier"], "standard")
        self.assertEqual(mixed_res["effective_policy"]["min_churn_90d"], 4)
        self.assertEqual(mixed_res["effective_policy"]["max_files_per_pr"], 7)
        self.assertEqual(mixed_res["sources"]["min_churn_90d"], "repo_override")
        self.assertEqual(mixed_res["sources"]["max_files_per_pr"], "path_overlay:src/**")

        # 4. Corrupted non-dict path_policies on disk does not crash set_path_policy or remove_path_policy
        cfg_path = self.state / "config.json"
        raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        raw_cfg["path_policies"] = ["corrupted"]
        cfg_path.write_text(json.dumps(raw_cfg), encoding="utf-8")

        set_res = set_path_policy("src/**", repo=self.repo, state_dir=self.state, tier="high")
        self.assertTrue(set_res["ok"])
        self.assertIn("src/**", set_res["path_policies"])
        rm_res = remove_path_policy("src/**", repo=self.repo, state_dir=self.state)
        self.assertTrue(rm_res["removed"])
        self.assertEqual(rm_res["path_policies"], {})

    def test_exploration_dial_presets_overrides_and_invalid_bounds(self) -> None:
        tools_dir = REPO_ROOT / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))

        from mallet_cli.ambition_policy import (
            AMBITION_PRESETS,
            explain_ambition_policy,
            set_ambition_policy,
            set_path_policy,
        )

        # 1. Verify preset defaults across all 4 tiers
        expected = {
            "conservative": (False, 0.0, 0.0),
            "standard": (False, 0.05, 0.05),
            "high": (True, 0.15, 0.15),
            "moonshot": (True, 0.35, 0.25),
        }
        for tier, (exp_allow, exp_ratio, exp_comp) in expected.items():
            self.assertIs(AMBITION_PRESETS[tier]["allow_greenfield"], exp_allow)
            self.assertEqual(AMBITION_PRESETS[tier]["exploration_ratio"], exp_ratio)
            self.assertEqual(AMBITION_PRESETS[tier]["compounding_ratio"], exp_comp)

        # 2. Valid set_ambition_policy and set_path_policy overrides persist cleanly
        res_set = set_ambition_policy(
            repo=self.repo,
            state_dir=self.state,
            tier="standard",
            allow_greenfield=True,
            exploration_ratio=0.25,
            compounding_ratio=0.2,
        )
        self.assertTrue(res_set["effective_policy"]["allow_greenfield"])
        self.assertEqual(res_set["effective_policy"]["exploration_ratio"], 0.25)
        self.assertEqual(res_set["effective_policy"]["compounding_ratio"], 0.2)

        res_path = set_path_policy(
            "src/**",
            repo=self.repo,
            state_dir=self.state,
            allow_greenfield=False,
            exploration_ratio=0.0,
            compounding_ratio=0.3,
        )
        self.assertFalse(res_path["effective_policy"]["allow_greenfield"])
        self.assertEqual(res_path["effective_policy"]["exploration_ratio"], 0.0)
        self.assertEqual(res_path["effective_policy"]["compounding_ratio"], 0.3)

        # 3. Invalid bounds (-0.1, 1.5, True, False, NaN, Inf) and non-bool allow_greenfield rejected
        cfg_path = self.state / "config.json"
        before_cfg = cfg_path.read_text(encoding="utf-8")
        for bad_ratio in (-0.1, 1.5, True, False, float("nan"), float("inf"), float("-inf"), "0.2"):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for exploration_ratio={bad_ratio!r}"):
                set_ambition_policy(
                    repo=self.repo,
                    state_dir=self.state,
                    exploration_ratio=bad_ratio,  # type: ignore[arg-type]
                )
            with self.assertRaises(ValueError, msg=f"Expected ValueError for compounding_ratio={bad_ratio!r}"):
                set_ambition_policy(
                    repo=self.repo,
                    state_dir=self.state,
                    compounding_ratio=bad_ratio,  # type: ignore[arg-type]
                )
        for bad_allow in (1, 0, "true"):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for allow_greenfield={bad_allow!r}"):
                set_ambition_policy(
                    repo=self.repo,
                    state_dir=self.state,
                    allow_greenfield=bad_allow,  # type: ignore[arg-type]
                )
        self.assertEqual(cfg_path.read_text(encoding="utf-8"), before_cfg)

        # 4. Poisoned raw config values are ignored by explain_ambition_policy
        poisoned = {
            "default_ambition": "high",
            "ambition_policy": {
                "allow_greenfield": "no",
                "exploration_ratio": True,
                "compounding_ratio": 1.5,
            },
        }
        explained = explain_ambition_policy(poisoned)
        self.assertTrue(explained["effective_policy"]["allow_greenfield"])
        self.assertEqual(explained["effective_policy"]["exploration_ratio"], 0.15)
        self.assertEqual(explained["effective_policy"]["compounding_ratio"], 0.15)
        self.assertEqual(explained["sources"]["exploration_ratio"], "preset:high")
        self.assertEqual(explained["sources"]["compounding_ratio"], "preset:high")


if __name__ == "__main__":
    unittest.main()
