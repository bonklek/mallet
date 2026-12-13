"""Tests for `mallet autocritique` strategic repo profiler and high-ambition dossier integration."""

from __future__ import annotations

import json
import shlex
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


class TestAutocritiqueDossier(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        self.state = Path(self._tmp.name) / "state"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)

        # Synthetic monorepo with a monolith, co-changing pair, tests, and CI
        (self.repo / "packages" / "auth").mkdir(parents=True)
        (self.repo / "packages" / "billing").mkdir(parents=True)
        (self.repo / ".github" / "workflows").mkdir(parents=True)

        big_ts = "\n".join(f"export const line{i} = {i};" for i in range(560)) + "\n"
        (self.repo / "packages" / "auth" / "engine.ts").write_text(big_ts, encoding="utf-8")
        (self.repo / "packages" / "auth" / "types.ts").write_text("export type User = { id: string };\n", encoding="utf-8")
        (self.repo / "packages" / "billing" / "invoice.ts").write_text("export const fee = 1;\n", encoding="utf-8")
        (self.repo / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "init"], check=True)

        # Create 2 co-change commits touching engine.ts + types.ts together
        for step in (1, 2):
            (self.repo / "packages" / "auth" / "engine.ts").write_text(
                big_ts + f"// rev {step}\n", encoding="utf-8"
            )
            (self.repo / "packages" / "auth" / "types.ts").write_text(
                f"export type User = {{ id: string; rev: {step} }};\n", encoding="utf-8"
            )
            subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", f"cochange {step}"], check=True)

        self.common = ["--repo", str(self.repo), "--state-dir", str(self.state), "--format", "json"]
        run_mallet("init", *self.common)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_autocritique_detects_stack_monoliths_cochange_and_areas(self) -> None:
        res = json.loads(run_mallet("autocritique", *self.common).stdout)
        self.assertIn("typescript", res["stack"]["languages"])
        self.assertTrue(res["stack"]["monorepo"])
        self.assertTrue(res["stack"]["has_ci"])
        self.assertEqual(res["summary"]["monolith_file_count"], 1)
        self.assertEqual(res["top_monoliths"][0]["path"], "packages/auth/engine.ts")
        self.assertGreaterEqual(res["summary"]["coupled_pair_count"], 1)
        top_pair = res["cochange_clusters"][0]
        self.assertEqual(
            {top_pair["file_a"], top_pair["file_b"]},
            {"packages/auth/engine.ts", "packages/auth/types.ts"},
        )
        self.assertGreaterEqual(top_pair["shared_commits"], 2)
        self.assertGreaterEqual(len(res["candidate_areas"]), 3)
        for area in res["candidate_areas"]:
            self.assertIn("mallet campaign init", area["suggested_campaign_cmd"])
            self.assertIn(area["blast_radius"], ("repo", "subsystem"))
            self.assertIn(area["impact_tier"], ("breakthrough", "major"))

        # Text rendering also succeeds cleanly
        txt = run_mallet("autocritique", "--repo", str(self.repo), "--state-dir", str(self.state)).stdout
        self.assertIn("Mallet Strategic Autocritique Dossier", txt)
        self.assertIn("Candidate Strategic AREAS", txt)

    def test_next_high_ambition_embeds_dossier_and_respects_campaign_path_scope(self) -> None:
        # 1. No active campaign -> run_autocritique embeds strategic_dossier
        nxt = json.loads(run_mallet("next", "--ambition", "high", *self.common).stdout)
        self.assertEqual(nxt["action"], "run_autocritique")
        dossier = nxt["details"]["strategic_dossier"]
        self.assertIn("typescript", dossier["stack"]["languages"])
        self.assertGreaterEqual(len(dossier["candidate_areas"]), 1)

        # 2. Initialize a campaign scoped strictly to packages/billing
        run_mallet(
            "campaign", "init",
            "--campaign-id", "camp-billing",
            "--title", "Billing Overhaul",
            "--area", "Billing subsystem",
            "--north-star", "Zero rounding bugs",
            "--target-paths", "packages/billing",
            *self.common,
        )
        run_mallet(
            "campaign", "add-milestone",
            "--campaign-id", "camp-billing",
            "--title", "Add decimal ledger",
            "--lens", "bug-audit",
            *self.common,
        )

        # Calling next --ambition high scoped to packages/billing advances camp-billing
        nxt_billing = json.loads(
            run_mallet("next", "--ambition", "high", "--path", "packages/billing", *self.common).stdout
        )
        self.assertEqual(nxt_billing["action"], "advance_campaign")
        self.assertEqual(nxt_billing["targets"], ["camp-billing"])

        # Calling next --ambition high scoped to packages/auth does NOT get hijacked by camp-billing!
        nxt_auth = json.loads(
            run_mallet("next", "--ambition", "high", "--path", "packages/auth", *self.common).stdout
        )
        self.assertEqual(nxt_auth["action"], "run_autocritique")
        self.assertEqual(nxt_auth["details"]["scoped_paths"], ["packages/auth"])
        self.assertEqual(nxt_auth["details"]["strategic_dossier"]["top_subsystems"][0]["subsystem"], "packages/auth")

    def test_scoped_autocritique_excludes_unrelated_tracked_files_in_head_and_worktree(self) -> None:
        # Synthetic repo: small tracked src/a.ts + large unrelated monolith lib/b.ts
        tmp = tempfile.TemporaryDirectory()
        try:
            repo = Path(tmp.name) / "repo"
            state = Path(tmp.name) / "state"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "src").mkdir()
            (repo / "lib").mkdir()
            (repo / "src" / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
            big_lib = "\n".join(f"export const libLine{i} = {i};" for i in range(600)) + "\n"
            (repo / "lib" / "b.ts").write_text(big_lib, encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            for snap in ("head", "worktree"):
                dossier = json.loads(
                    run_mallet("autocritique", "--snapshot", snap, "--path", "src", *common).stdout
                )
                self.assertEqual(dossier["summary"]["total_files"], 1)
                self.assertEqual(dossier["summary"]["monolith_file_count"], 0)
                self.assertEqual([s["subsystem"] for s in dossier["top_subsystems"]], ["src"])
                self.assertNotIn("lib/b.ts", json.dumps(dossier))

                nxt = json.loads(
                    run_mallet("next", "--ambition", "high", "--snapshot", snap, "--path", "src", *common).stdout
                )
                self.assertEqual(nxt["action"], "run_autocritique")
                embedded = nxt["details"]["strategic_dossier"]
                self.assertEqual(embedded["summary"]["total_files"], 1)
                self.assertEqual(embedded["summary"]["monolith_file_count"], 0)
                self.assertNotIn("lib/b.ts", json.dumps(embedded))
        finally:
            tmp.cleanup()

    def test_narrow_third_level_and_single_file_selectors_never_expand_target_paths(self) -> None:
        # Synthetic repo: tools/checks/test/a.ts + sibling tools/checks/other.ts
        tmp = tempfile.TemporaryDirectory()
        try:
            repo = Path(tmp.name) / "repo"
            state = Path(tmp.name) / "state"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "tools" / "checks" / "test").mkdir(parents=True)
            (repo / "tools" / "checks" / "test" / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
            (repo / "tools" / "checks" / "other.ts").write_text("export const other = 2;\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            for selector in ("tools/checks/test", "tools/checks/test/a.ts"):
                dossier = json.loads(
                    run_mallet("autocritique", "--snapshot", "worktree", "--path", selector, *common).stdout
                )
                self.assertEqual(dossier["summary"]["total_files"], 1)
                self.assertGreaterEqual(len(dossier["candidate_areas"]), 1)
                for area in dossier["candidate_areas"]:
                    self.assertEqual(area["target_paths"], [selector])
                    self.assertIn(f"--target-paths {selector}", area["suggested_campaign_cmd"])
                    self.assertNotIn("--target-paths tools/checks ", area["suggested_campaign_cmd"])
                    self.assertFalse(area["suggested_campaign_cmd"].endswith("--target-paths tools/checks"))
                    self.assertNotIn("other.ts", area["suggested_campaign_cmd"])
        finally:
            tmp.cleanup()

    def test_init_detect_configures_stack_lenses_and_preserves_custom_config(self) -> None:
        # Fresh init --detect --ambition high on synthetic TS+CI monorepo
        state2 = Path(self._tmp.name) / "state_detect"
        res = json.loads(
            run_mallet(
                "init",
                "--detect",
                "--ambition", "high",
                "--repo", str(self.repo),
                "--state-dir", str(state2),
                "--format", "json",
            ).stdout
        )
        self.assertTrue(res["config_created"])
        self.assertIn("typescript", res["detected_stack"]["languages"])
        self.assertTrue(res["detected_stack"]["monorepo"])
        self.assertIn("ci-perf", res["recommended_lenses"])
        self.assertIn("size-mem-grind", res["recommended_lenses"])

        cfg = json.loads((state2 / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["default_ambition"], "high")
        self.assertEqual(cfg["default_lenses"], res["recommended_lenses"])

        # Plain `mallet next` honors saved default_ambition=high, matching explicit `--ambition high`,
        # while explicit `--ambition standard` overrides it back to audit_files.
        nxt_plain = json.loads(
            run_mallet("next", "--repo", str(self.repo), "--state-dir", str(state2), "--format", "json").stdout
        )
        nxt_high = json.loads(
            run_mallet(
                "next", "--ambition", "high", "--repo", str(self.repo), "--state-dir", str(state2), "--format", "json"
            ).stdout
        )
        nxt_std = json.loads(
            run_mallet(
                "next", "--ambition", "standard", "--repo", str(self.repo), "--state-dir", str(state2), "--format", "json"
            ).stdout
        )
        self.assertEqual(nxt_plain["action"], "run_autocritique")
        self.assertEqual(nxt_plain["ambition"], "high")
        self.assertEqual(nxt_plain["action"], nxt_high["action"])
        self.assertEqual(nxt_std["action"], "audit_files")

        # Legacy config containing only `"ambition": "high"` (without `default_ambition`) is also honored
        legacy_cfg = {k: v for k, v in cfg.items() if k != "default_ambition"}
        legacy_cfg["ambition"] = "high"
        (state2 / "config.json").write_text(json.dumps(legacy_cfg, indent=2), encoding="utf-8")
        nxt_legacy = json.loads(
            run_mallet("next", "--repo", str(self.repo), "--state-dir", str(state2), "--format", "json").stdout
        )
        self.assertEqual(nxt_legacy["action"], "run_autocritique")
        self.assertEqual(nxt_legacy["ambition"], "high")

        # Add a custom user key and re-run init --detect -> preserves custom key & marks config_updated
        cfg["min_lens_version"] = 3
        (state2 / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        res2 = json.loads(
            run_mallet(
                "init",
                "--detect",
                "--repo", str(self.repo),
                "--state-dir", str(state2),
                "--format", "json",
            ).stdout
        )
        self.assertFalse(res2["config_created"])
        self.assertTrue(res2["config_updated"])
        cfg2 = json.loads((state2 / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg2["min_lens_version"], 3)
        self.assertEqual(cfg2["default_lenses"], res["recommended_lenses"])

    def test_autocritique_suggested_campaign_commands_round_trip_under_high_and_moonshot(self) -> None:
        # Synthetic repo: 4 commits co-changing two TS files under packages/demo/src + a monolith
        tmp = tempfile.TemporaryDirectory()
        try:
            repo = Path(tmp.name) / "repo"
            state = Path(tmp.name) / "state"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            src = repo / "packages" / "demo" / "src"
            src.mkdir(parents=True)
            big = "\n".join(f"export const v{i} = {i};" for i in range(520)) + "\n"
            for step in range(4):
                (src / "a.ts").write_text(big + f"// rev {step}\n", encoding="utf-8")
                (src / "b.ts").write_text(f"export const b = {step};\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", f"rev {step}"], check=True)

            for tier in ("high", "moonshot"):
                st = state / tier
                run_mallet(
                    "init", "--ambition", tier, "--repo", str(repo), "--state-dir", str(st), "--format", "json"
                )
                dossier = json.loads(
                    run_mallet(
                        "autocritique",
                        "--snapshot", "worktree",
                        "--path", "packages/demo/src",
                        "--repo", str(repo),
                        "--state-dir", str(st),
                        "--format", "json",
                    ).stdout
                )
                self.assertGreaterEqual(len(dossier["candidate_areas"]), 1)
                for area in dossier["candidate_areas"]:
                    tokens = shlex.split(area["suggested_campaign_cmd"])
                    self.assertEqual(tokens[:3], ["mallet", "campaign", "init"])
                    res = run_mallet(
                        *tokens[1:],
                        "--repo", str(repo),
                        "--state-dir", str(st),
                        "--format", "json",
                    )
                    payload = json.loads(res.stdout)
                    self.assertTrue(payload["ok"], f"Suggested cmd failed under {tier}: {area['suggested_campaign_cmd']}")
        finally:
            tmp.cleanup()

    def test_monorepo_workspace_manifest_detection_and_path_policies(self) -> None:
        # 1. package.json workspaces (list form + negation) + executable recommended_path_policies
        with tempfile.TemporaryDirectory() as tmp1:
            repo = Path(tmp1) / "repo_npm"
            state = Path(tmp1) / "state_npm"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "package.json").write_text(
                json.dumps(
                    {
                        "name": "mono",
                        "workspaces": ["apps/*", "libs/*", "!libs/deprecated"],
                        "scripts": {"check": "python3 tools/ci/check.py"},
                    }
                ),
                encoding="utf-8",
            )
            for rel in (
                "apps/web/index.ts",
                "apps/admin/index.ts",
                "libs/core/util.ts",
                "libs/deprecated/old.ts",
                "tools/ci/check.py",
            ):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("export const x = 1;\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)
            dossier = json.loads(run_mallet("autocritique", *common).stdout)
            self.assertTrue(dossier["stack"]["monorepo"])
            self.assertIn("package.json", dossier["stack"]["workspace_manifests"])
            self.assertEqual(
                dossier["stack"]["workspace_packages"],
                ["apps/admin", "apps/web", "libs/core"],
            )
            policies = dossier["recommended_path_policies"]
            self.assertEqual(len(policies), 3)
            for item in policies:
                tokens = shlex.split(item["command"])
                self.assertEqual(tokens[:3], ["mallet", "ambition", "set-path"])
                res = json.loads(run_mallet(*tokens[1:], *common).stdout)
                self.assertTrue(res["ok"])

            # Verify --format text renders workspace packages, local CI entrypoints, and path policy commands
            txt = run_mallet(
                "autocritique", "--repo", str(repo), "--state-dir", str(state), "--format", "text"
            ).stdout
            self.assertIn("Workspace packages (3): apps/admin, apps/web, libs/core", txt)
            self.assertIn("Local CI entrypoints: tools/ci/check.py", txt)
            self.assertIn("Recommended Path Policies (3):", txt)
            self.assertIn("mallet ambition set-path", txt)

        # 2. pnpm-workspace.yaml
        with tempfile.TemporaryDirectory() as tmp2:
            repo = Path(tmp2) / "repo_pnpm"
            state = Path(tmp2) / "state_pnpm"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "pnpm-workspace.yaml").write_text(
                "packages:\n  - 'modules/*'\n  - '!modules/legacy'\n",
                encoding="utf-8",
            )
            for rel in ("modules/api/server.ts", "modules/ui/app.ts", "modules/legacy/old.ts"):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("export const ok = true;\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)
            dossier = json.loads(run_mallet("autocritique", *common).stdout)
            self.assertTrue(dossier["stack"]["monorepo"])
            self.assertIn("pnpm-workspace.yaml", dossier["stack"]["workspace_manifests"])
            self.assertEqual(dossier["stack"]["workspace_packages"], ["modules/api", "modules/ui"])
            self.assertEqual(len(dossier["recommended_path_policies"]), 2)

        # 3. Cargo.toml [workspace] members + exclude
        with tempfile.TemporaryDirectory() as tmp3:
            repo = Path(tmp3) / "repo_cargo"
            state = Path(tmp3) / "state_cargo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "Cargo.toml").write_text(
                '[workspace]\nmembers = ["crates/*"]\nexclude = ["crates/scratch"]\n',
                encoding="utf-8",
            )
            for rel in ("crates/engine/src/lib.rs", "crates/cli/src/main.rs", "crates/scratch/src/lib.rs"):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("pub fn ok() {}\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)
            dossier = json.loads(run_mallet("autocritique", *common).stdout)
            self.assertTrue(dossier["stack"]["monorepo"])
            self.assertIn("Cargo.toml", dossier["stack"]["workspace_manifests"])
            self.assertEqual(dossier["stack"]["workspace_packages"], ["crates/cli", "crates/engine"])
            self.assertEqual(len(dossier["recommended_path_policies"]), 2)

        # 4. go.work use (...) block
        with tempfile.TemporaryDirectory() as tmp4:
            repo = Path(tmp4) / "repo_go"
            state = Path(tmp4) / "state_go"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "go.work").write_text(
                "go 1.22\n\nuse (\n\t./svc/orders\n\t./svc/users\n)\n",
                encoding="utf-8",
            )
            for rel in ("svc/orders/main.go", "svc/users/main.go"):
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("package main\nfunc main() {}\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)
            dossier = json.loads(run_mallet("autocritique", *common).stdout)
            self.assertTrue(dossier["stack"]["monorepo"])
            self.assertIn("go.work", dossier["stack"]["workspace_manifests"])
            self.assertEqual(dossier["stack"]["workspace_packages"], ["svc/orders", "svc/users"])
            self.assertEqual(len(dossier["recommended_path_policies"]), 2)

    def test_strategy_lens_priority_and_local_ci_entrypoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo_strat"
            state = Path(tmp) / "state_strat"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)

            (repo / "packages" / "app" / "src").mkdir(parents=True)
            (repo / "tools" / "ci").mkdir(parents=True)
            (repo / "packages" / "app" / "src" / "main.py").write_text(
                "\n".join(f"def fn_{i}(): return {i}" for i in range(120)) + "\n",
                encoding="utf-8",
            )
            (repo / "tools" / "ci" / "check.py").write_text("print('ok')\n", encoding="utf-8")
            (repo / "package.json").write_text(
                json.dumps({"name": "demo", "scripts": {"check": "python3 tools/ci/check.py"}}),
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            # 1. --strategy hardening puts security & reliability first in blindspot area & detects local CI entrypoint
            dossier_hard = json.loads(
                run_mallet("autocritique", "--strategy", "hardening", *common).stdout
            )
            self.assertEqual(dossier_hard["stack"]["local_ci_entrypoints"], ["tools/ci/check.py"])
            self.assertEqual(dossier_hard["stack"]["recommended_lenses"][:2], ["security", "reliability"])

            areas_hard = {a["area_id"]: a for a in dossier_hard["candidate_areas"]}
            blindspot_hard = areas_hard["area-cross-lens-blindspots"]
            self.assertEqual(blindspot_hard["candidate_lenses"][:2], ["security", "reliability"])
            self.assertIn("--lenses security reliability", blindspot_hard["suggested_campaign_cmd"])

            ci_area = areas_hard["area-verification-and-ci-oracles"]
            self.assertIn("tools/ci/check.py", ci_area["target_paths"])
            self.assertIn("tools/ci/check.py", ci_area["suggested_campaign_cmd"])

            # 2. --strategy speed prioritizes efficiency & ci-perf first in blindspot area
            dossier_speed = json.loads(
                run_mallet("autocritique", "--strategy", "speed", *common).stdout
            )
            areas_speed = {a["area_id"]: a for a in dossier_speed["candidate_areas"]}
            blindspot_speed = areas_speed["area-cross-lens-blindspots"]
            self.assertEqual(blindspot_speed["candidate_lenses"][:2], ["efficiency", "ci-perf"])

            # 3. Scoped --path packages/app never leaks tools/ci/check.py into target_paths
            dossier_scoped = json.loads(
                run_mallet("autocritique", "--path", "packages/app", *common).stdout
            )
            for area in dossier_scoped["candidate_areas"]:
                self.assertNotIn("tools/ci/check.py", area["target_paths"])

    def test_autocritique_manifest_reads_respect_head_vs_worktree_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo_snap"
            state = Path(tmp) / "state_snap"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)

            (repo / "tools" / "ci").mkdir(parents=True)
            (repo / "tools" / "ci" / "one.py").write_text("print('one')\n", encoding="utf-8")
            (repo / "tools" / "ci" / "two.py").write_text("print('two')\n", encoding="utf-8")
            (repo / "package.json").write_text(
                json.dumps({"name": "snap", "scripts": {"check": "python3 tools/ci/one.py"}}),
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            # Unstaged edit points package.json scripts.check to tools/ci/two.py
            (repo / "package.json").write_text(
                json.dumps({"name": "snap", "scripts": {"check": "python3 tools/ci/two.py"}}),
                encoding="utf-8",
            )
            head_dossier = json.loads(run_mallet("autocritique", "--snapshot", "head", *common).stdout)
            wt_dossier = json.loads(run_mallet("autocritique", "--snapshot", "worktree", *common).stdout)
            self.assertEqual(head_dossier["stack"]["local_ci_entrypoints"], ["tools/ci/one.py"])
            self.assertEqual(wt_dossier["stack"]["local_ci_entrypoints"], ["tools/ci/two.py"])
            head_ci = {a["area_id"]: a for a in head_dossier["candidate_areas"]}["area-verification-and-ci-oracles"]
            wt_ci = {a["area_id"]: a for a in wt_dossier["candidate_areas"]}["area-verification-and-ci-oracles"]
            self.assertIn("tools/ci/one.py", head_ci["target_paths"])
            self.assertNotIn("tools/ci/two.py", head_ci["target_paths"])
            self.assertIn("tools/ci/two.py", wt_ci["target_paths"])
            self.assertNotIn("tools/ci/one.py", wt_ci["target_paths"])

            # Unstaged removal of scripts.check leaves HEAD intact while worktree drops it
            (repo / "package.json").write_text(json.dumps({"name": "snap", "scripts": {}}), encoding="utf-8")
            head_dossier2 = json.loads(run_mallet("autocritique", "--snapshot", "head", *common).stdout)
            wt_dossier2 = json.loads(run_mallet("autocritique", "--snapshot", "worktree", *common).stdout)
            self.assertEqual(head_dossier2["stack"]["local_ci_entrypoints"], ["tools/ci/one.py"])
            self.assertEqual(wt_dossier2["stack"]["local_ci_entrypoints"], [])


if __name__ == "__main__":
    unittest.main()
