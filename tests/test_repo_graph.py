"""Unit, schema contract, and dogfood tests for the Codebase Knowledge Graph (`mallet graph`)."""

from __future__ import annotations

import json
import subprocess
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

from mallet_cli.repo_graph import build_repo_graph, compute_graph_impact, pack_graph_context
from test_schemas import validate_against_schema

GRAPH_SCHEMA_PATH = REPO_ROOT / "schemas" / "repo-graph.schema.json"


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


def _make_synthetic_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")

    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "web").mkdir()

    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "pkg" / "core.py").write_text(
        "class Engine:\n    pass\n\ndef compute(x):\n    return x + 1\n",
        encoding="utf-8",
    )
    (repo / "src" / "pkg" / "service.py").write_text(
        "from .core import Engine, compute\n\ndef run_service(x):\n    return compute(x)\n",
        encoding="utf-8",
    )
    (repo / "src" / "pkg" / "cli.py").write_text(
        "from pkg.core import compute\nfrom pkg.service import run_service\n\ndef main():\n    return run_service(1)\n",
        encoding="utf-8",
    )
    (repo / "src" / "pkg" / "broken.py").write_text("def oops(:\n    pass\n", encoding="utf-8")
    (repo / "tests" / "test_core.py").write_text(
        "from pkg.core import compute\n\ndef test_compute():\n    assert compute(1) == 2\n",
        encoding="utf-8",
    )
    (repo / "web" / "util.ts").write_text("export function fmt(v: number) { return String(v); }\n", encoding="utf-8")
    (repo / "web" / "app.ts").write_text(
        "import { fmt } from './util';\nexport class App { render() { return fmt(1); } }\n",
        encoding="utf-8",
    )
    (repo / "web" / "util.test.ts").write_text(
        "import { fmt } from './util';\nconsole.assert(fmt(2) === '2');\n",
        encoding="utf-8",
    )

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial synthetic repo")
    return repo


class TestRepoGraph(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(GRAPH_SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_build_repo_graph_conforms_to_schema_and_resolves_edges(self) -> None:
        self.assertEqual(self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        with tempfile.TemporaryDirectory() as td:
            repo = _make_synthetic_repo(Path(td))
            state_dir = Path(td) / "state"

            graph = build_repo_graph(repo, state_dir=state_dir, write=True)
            idx_path = state_dir / "graph" / "index.json"
            self.assertTrue(idx_path.is_file())
            persisted = json.loads(idx_path.read_text(encoding="utf-8"))
            self.assertEqual(validate_against_schema(persisted, self.schema), [])

            nodes = graph["nodes"]
            core = nodes["src/pkg/core.py"]
            self.assertEqual(core["language"], "python")
            self.assertFalse(core["is_test"])
            self.assertEqual(core["classes"], ["Engine"])
            self.assertEqual(core["functions"], ["compute"])
            self.assertIn("src/pkg/service.py", core["imported_by"])
            self.assertIn("src/pkg/cli.py", core["imported_by"])
            self.assertIn("tests/test_core.py", core["imported_by"])
            self.assertIn("tests/test_core.py", core["related_tests"])

            # TS relative import resolution
            util_ts = nodes["web/util.ts"]
            self.assertEqual(util_ts["language"], "typescript")
            self.assertIn("web/app.ts", util_ts["imported_by"])
            self.assertIn("web/util.test.ts", util_ts["related_tests"])

            # Broken python file indexed gracefully without crashing
            self.assertIn("src/pkg/broken.py", nodes)

    def test_compute_graph_impact_and_contract_rule_suggestions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_synthetic_repo(Path(td))
            state_dir = Path(td) / "state"
            build_repo_graph(repo, state_dir=state_dir, write=True)

            impact = compute_graph_impact(
                repo, files=["src/pkg/core.py"], max_depth=3, state_dir=state_dir
            )
            self.assertEqual(impact["seed_files"], ["src/pkg/core.py"])
            self.assertIn("src/pkg/service.py", impact["impacted_files"])
            self.assertIn("src/pkg/cli.py", impact["impacted_files"])
            self.assertIn("tests/test_core.py", impact["impacted_tests"])
            self.assertGreaterEqual(impact["edge_count"], 3)

            # core.py has >= 2 non-test dependents (service.py, cli.py) -> proposes contract rule
            self.assertEqual(len(impact["suggested_contract_rules"]), 1)
            rule = impact["suggested_contract_rules"][0]
            self.assertEqual(rule["contracts"], ["src/pkg/core.py"])
            self.assertIn("src/pkg/service.py", rule["dependents"])
            self.assertIn("src/pkg/cli.py", rule["dependents"])

            # Validation errors
            with self.assertRaises(ValueError):
                compute_graph_impact(repo, files=[], state_dir=state_dir)
            with self.assertRaises(ValueError):
                compute_graph_impact(repo, files=["src/pkg/core.py"], max_depth=0, state_dir=state_dir)

    def test_pack_graph_context_respects_budget_and_handles_missing_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = _make_synthetic_repo(Path(td))
            state_dir = Path(td) / "state"
            build_repo_graph(repo, state_dir=state_dir, write=True)

            ctx = pack_graph_context(
                repo, target="src/pkg/service.py", budget_lines=15, state_dir=state_dir
            )
            self.assertEqual(ctx["target"], "src/pkg/service.py")
            self.assertLessEqual(ctx["used_lines"], 15)
            self.assertIsInstance(ctx["episodic_warnings"], list)
            roles = {s["role"] for s in ctx["slices"]}
            self.assertIn("target", roles)
            self.assertIn("import", roles)
            self.assertIn("imported_by", roles)

            with self.assertRaises(FileNotFoundError):
                pack_graph_context(repo, target="does/not/exist.py", state_dir=state_dir)
            with self.assertRaises(ValueError):
                pack_graph_context(repo, target="src/pkg/service.py", budget_lines=0, state_dir=state_dir)

    def test_dogfood_mallet_repo_impact_and_context_reduction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "dogfood-state"
            graph = build_repo_graph(REPO_ROOT, state_dir=state_dir, write=True)
            self.assertGreater(graph["file_count"], 20)
            self.assertGreater(graph["edge_count"], 20)

            impact = compute_graph_impact(
                REPO_ROOT,
                files=["tools/mallet_cli/meta_compounding.py"],
                max_depth=3,
                state_dir=state_dir,
            )
            self.assertIn("tests/test_meta_compounding.py", impact["impacted_tests"])

            ctx = pack_graph_context(
                REPO_ROOT,
                target="tools/mallet_cli/meta_compounding.py",
                budget_lines=200,
                state_dir=state_dir,
            )
            self.assertLessEqual(ctx["used_lines"], 200)
            self.assertGreaterEqual(ctx["reduction_pct"], 60.0)

    def test_hub_aware_signature_preservation_under_tight_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            state_dir = Path(td) / "state"
            (repo / "src" / "pkg").mkdir(parents=True)
            _git(repo, "init")
            _git(repo, "config", "user.email", "test@example.com")
            _git(repo, "config", "user.name", "Test User")
            (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")

            # Large 80-line hub module whose key public APIs live at the tail
            body_lines = ['"""Large hub module."""', ""] + [f"CONST_{i} = {i}" for i in range(60)] + [
                "",
                "class TailHubService:",
                "    pass",
                "",
                "def tail_public_api(x: int) -> int:",
                "    return x * 2",
                "",
                '__all__ = ["TailHubService", "tail_public_api"]',
                "",
            ]
            (repo / "src" / "pkg" / "hub.py").write_text("\n".join(body_lines), encoding="utf-8")

            # 5 direct 1-hop importers so hub.py is a high-in-degree hub
            for idx in range(1, 6):
                (repo / "src" / "pkg" / f"consumer_{idx}.py").write_text(
                    f"from .hub import TailHubService, tail_public_api\n\n"
                    f"def handle_{idx}(v):\n    return tail_public_api(v)\n",
                    encoding="utf-8",
                )

            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "synthetic hub repo")
            build_repo_graph(repo, state_dir=state_dir, write=True)

            ctx = pack_graph_context(
                repo, target="src/pkg/hub.py", budget_lines=20, state_dir=state_dir
            )
            self.assertLessEqual(ctx["used_lines"], 20)
            self.assertTrue(ctx["hub_aware"])

            target_slice = next(s for s in ctx["slices"] if s["role"] == "target")
            self.assertIn("# ... [hub signatures preserved]", target_slice["excerpt"])
            self.assertIn("class TailHubService:", target_slice["excerpt"])
            self.assertIn("def tail_public_api(x: int) -> int:", target_slice["excerpt"])
            self.assertIn('__all__ = ["TailHubService", "tail_public_api"]', target_slice["excerpt"])

            # All 5 1-hop importers fit via compact 1-line symbol headers without tail truncation
            importer_slices = [s for s in ctx["slices"] if s["role"] == "imported_by"]
            self.assertEqual(len(importer_slices), 5)
            for idx in range(1, 6):
                expected = f"src/pkg/consumer_{idx}.py"
                s = next(item for item in importer_slices if item["path"] == expected)
                self.assertIn(f"handle_{idx}", s["excerpt"])


if __name__ == "__main__":
    unittest.main()
