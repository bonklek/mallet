"""Tests for `mallet autocritique` monorepo workspaces, strategy lenses, local CI entrypoints, and snapshot parity."""

from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_autocritique import run_mallet


class TestAutocritiqueMonorepo(unittest.TestCase):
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

    def test_separate_test_coupling_splits_source_test_pairs_without_dropping_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo_coupling"
            state = Path(tmp) / "state_coupling"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)

            (repo / "pkg" / "src").mkdir(parents=True)
            (repo / "pkg" / "test").mkdir(parents=True)
            for rev in range(7):
                (repo / "pkg" / "src" / "value.ts").write_text(
                    f"export const value = {rev};\n", encoding="utf-8"
                )
                (repo / "pkg" / "test" / "value.test.ts").write_text(
                    f"import {{ value }} from '../src/value';\nconsole.assert(value === {rev});\n",
                    encoding="utf-8",
                )
                subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", f"rev {rev}"], check=True)

            common = ["--repo", str(repo), "--state-dir", str(state), "--format", "json"]
            run_mallet("init", *common)

            # Default mode preserves existing behavior: pair scored in cochange_pairs & emits area-cochange-coupling
            default_dossier = json.loads(run_mallet("autocritique", *common).stdout)
            self.assertFalse(default_dossier["separate_test_coupling"])
            self.assertEqual(default_dossier["summary"]["total_files"], 2)
            self.assertEqual(default_dossier["test_cochange_pairs"], [])
            self.assertEqual(len(default_dossier["cochange_pairs"]), 1)
            self.assertEqual(
                {default_dossier["cochange_pairs"][0]["file_a"], default_dossier["cochange_pairs"][0]["file_b"]},
                {"pkg/src/value.ts", "pkg/test/value.test.ts"},
            )
            self.assertEqual(default_dossier["cochange_pairs"][0]["shared_commits"], 7)
            default_area_ids = {a["area_id"] for a in default_dossier["candidate_areas"]}
            self.assertIn("area-cochange-coupling", default_area_ids)

            # Opt-in --separate-test-coupling moves pair to test_cochange_pairs and avoids false-positive AREA
            sep_dossier = json.loads(
                run_mallet("autocritique", "--separate-test-coupling", *common).stdout
            )
            self.assertTrue(sep_dossier["separate_test_coupling"])
            self.assertEqual(sep_dossier["summary"]["total_files"], 2)
            self.assertEqual(sep_dossier["summary"]["coupled_pair_count"], 0)
            self.assertEqual(sep_dossier["summary"]["test_coupled_pair_count"], 1)
            self.assertEqual(sep_dossier["cochange_pairs"], [])
            self.assertEqual(sep_dossier["cochange_clusters"], [])
            self.assertEqual(len(sep_dossier["test_cochange_pairs"]), 1)
            self.assertEqual(
                {sep_dossier["test_cochange_pairs"][0]["file_a"], sep_dossier["test_cochange_pairs"][0]["file_b"]},
                {"pkg/src/value.ts", "pkg/test/value.test.ts"},
            )
            sep_area_ids = {a["area_id"] for a in sep_dossier["candidate_areas"]}
            self.assertNotIn("area-cochange-coupling", sep_area_ids)

            # Text renderer displays separated source-test pairs cleanly
            txt = run_mallet(
                "autocritique",
                "--separate-test-coupling",
                "--repo", str(repo),
                "--state-dir", str(state),
                "--format", "text",
            ).stdout
            self.assertIn("Source-Test Co-Change Pairs (separated):", txt)
            self.assertIn("pkg/src/value.ts <-> pkg/test/value.test.ts", txt)


if __name__ == "__main__":
    unittest.main()
