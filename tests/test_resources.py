"""Unit, schema contract, and dogfood tests for the cross-domain exemplar resource toolkit."""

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

from mallet_cli.resources import (
    DEFAULT_CATALOG_PATH,
    get_resource_pack,
    list_resource_packs,
    match_repo_resources,
)
from test_schemas import validate_against_schema

RESOURCE_SCHEMA_PATH = REPO_ROOT / "schemas" / "resource-pack.schema.json"

EXPECTED_PACK_IDS = {
    "readme-and-docs",
    "math-and-algorithms",
    "cli-tools",
    "api-and-sdk",
    "web-ui-and-dashboards",
    "architecture-and-services",
    "security-and-auth",
    "compilers-and-parsers",
}


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


class TestResourceToolkit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = json.loads(RESOURCE_SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_catalog_all_eight_packs_conform_to_schema(self) -> None:
        self.assertEqual(self.schema.get("$schema"), "https://json-schema.org/draft/2020-12/schema")
        self.assertTrue(DEFAULT_CATALOG_PATH.is_file())

        packs = list_resource_packs()
        self.assertEqual(len(packs), 8)
        self.assertEqual({p["pack_id"] for p in packs}, EXPECTED_PACK_IDS)
        for pack in packs:
            errors = validate_against_schema(pack, self.schema)
            self.assertEqual(errors, [], f"Pack {pack['pack_id']} failed schema: {errors}")

        # Domain filter & get_resource_pack
        algo_packs = list_resource_packs(domain="algorithms")
        self.assertEqual([p["pack_id"] for p in algo_packs], ["math-and-algorithms"])
        math_pack = get_resource_pack("math-and-algorithms")
        self.assertEqual(math_pack["domain"], "algorithms")

        with self.assertRaises(FileNotFoundError):
            get_resource_pack("nonexistent-pack")
        with self.assertRaises(ValueError):
            get_resource_pack("   ")

    def test_match_synthetic_math_compression_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "codec-repo"
            repo.mkdir()
            _git(repo, "init")
            _git(repo, "config", "user.email", "test@example.com")
            _git(repo, "config", "user.name", "Test")
            (repo / "README.md").write_text(
                "# Entropy Codec\n\nArithmetic coding and quantization for neural compression.\n",
                encoding="utf-8",
            )
            (repo / "compression").mkdir()
            (repo / "compression" / "huffman.py").write_text("def encode(data): return data\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "init")

            res = match_repo_resources(repo)
            self.assertEqual(res["total_catalog_packs"], 8)
            ids = [p["pack_id"] for p in res["matched_packs"]]
            self.assertIn("math-and-algorithms", ids)
            self.assertIn("readme-and-docs", ids)
            # Math pack should rank high with both path and keyword matches
            math_match = next(p for p in res["matched_packs"] if p["pack_id"] == "math-and-algorithms")
            self.assertGreaterEqual(math_match["score"], 4)

    def test_match_synthetic_web_ui_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "web-repo"
            repo.mkdir()
            (repo / "README.md").write_text("# Analytics Dashboard\n\nAccessible WCAG dashboard.\n", encoding="utf-8")
            (repo / "frontend").mkdir()
            (repo / "frontend" / "App.tsx").write_text("export function App() { return null; }\n", encoding="utf-8")

            res = match_repo_resources(repo)
            ids = [p["pack_id"] for p in res["matched_packs"]]
            self.assertIn("web-ui-and-dashboards", ids)
            self.assertIn("readme-and-docs", ids)

    def test_dogfood_mallet_repo_matches_cli_docs_security_and_parsers(self) -> None:
        res = match_repo_resources(REPO_ROOT)
        self.assertEqual(res["total_catalog_packs"], 8)
        ids = {p["pack_id"] for p in res["matched_packs"]}
        self.assertIn("readme-and-docs", ids)
        self.assertIn("cli-tools", ids)
        self.assertIn("security-and-auth", ids)
        self.assertIn("compilers-and-parsers", ids)

    def test_all_recommended_skills_resolve_to_existing_skill_files(self) -> None:
        packs = list_resource_packs()
        self.assertEqual(len(packs), 8)
        by_id = {p["pack_id"]: p for p in packs}
        self.assertIn("mallet-readme-explainer", by_id["readme-and-docs"]["recommended_skills"])
        for pid in ("math-and-algorithms", "architecture-and-services", "compilers-and-parsers"):
            self.assertIn("mallet-visual-explainer", by_id[pid]["recommended_skills"])

        for pack in packs:
            for skill in pack["recommended_skills"]:
                skill_path = REPO_ROOT / "skills" / skill / "SKILL.md"
                self.assertTrue(
                    skill_path.is_file(),
                    f"Pack '{pack['pack_id']}' references missing skill file: {skill_path}",
                )


if __name__ == "__main__":
    unittest.main()
