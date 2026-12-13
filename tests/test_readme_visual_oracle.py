"""Regression tests for `templates/lenses/readme_visual_oracle.py`."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ORACLE_SCRIPT = REPO_ROOT / "templates" / "lenses" / "readme_visual_oracle.py"


def _run_oracle(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ORACLE_SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestReadmeVisualOracle(unittest.TestCase):
    def test_catches_missing_visuals_and_broken_links_and_missing_quickstart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-readme-vis-bad-") as tmp:
            root = Path(tmp)
            readme = root / "README.md"
            readme.write_text(
                "# Demo Project\n\n"
                "A plain README with no diagrams and a [broken doc](docs/missing.md#sec).\n\n"
                "Also an external [link](https://example.com) and anchor [top](#demo-project).\n",
                encoding="utf-8",
            )
            proc = _run_oracle(
                str(readme),
                "--repo",
                str(root),
                "--require-quickstart",
                "--fail-on-issues",
                "--json",
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"])
            codes = {issue["code"] for issue in payload["files"][0]["issues"]}
            self.assertIn("MISSING_VISUAL_DIAGRAM", codes)
            self.assertIn("BROKEN_LOCAL_LINK", codes)
            self.assertIn("MISSING_QUICKSTART_ABOVE_FOLD", codes)
            self.assertEqual(len(payload["files"][0]["broken_local_links"]), 1)
            self.assertEqual(payload["files"][0]["broken_local_links"][0]["target"], "docs/missing.md#sec")

    def test_catches_uncollapsed_large_code_block_and_wall_of_text_paragraph(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-readme-vis-wall-") as tmp:
            root = Path(tmp)
            readme = root / "README.md"
            long_code = "\n".join(f"echo line_{i}" for i in range(45))
            long_para = " ".join(["clarity"] * 140) + "."
            readme.write_text(
                "# Demo\n\n"
                "```mermaid\n"
                "flowchart LR\n"
                "  A --> B\n"
                "```\n\n"
                "## Quickstart\n\n"
                "```bash\n"
                f"{long_code}\n"
                "```\n\n"
                f"{long_para}\n",
                encoding="utf-8",
            )
            proc = _run_oracle(
                str(readme),
                "--max-uncollapsed-code-lines",
                "35",
                "--require-quickstart",
                "--fail-on-issues",
                "--json",
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            file_report = payload["files"][0]
            codes = {issue["code"] for issue in file_report["issues"]}
            self.assertIn("UNCOLLAPSED_LARGE_CODE_BLOCK", codes)
            self.assertIn("WALL_OF_TEXT_PARAGRAPH", codes)
            self.assertNotIn("MISSING_VISUAL_DIAGRAM", codes)
            self.assertNotIn("MISSING_QUICKSTART_ABOVE_FOLD", codes)
            self.assertEqual(file_report["uncollapsed_large_code_blocks"][0]["line_count"], 45)
            self.assertEqual(file_report["wall_of_text_paragraphs"][0]["word_count"], 140)

    def test_catches_broken_image_link_and_counts_html_img(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-readme-vis-img-") as tmp:
            root = Path(tmp)
            (root / "assets").mkdir()
            (root / "assets" / "hero.svg").write_text("<svg></svg>\n", encoding="utf-8")
            readme = root / "README.md"
            readme.write_text(
                "# Visual Demo\n\n"
                '<img src="assets/hero.svg?raw=1" alt="Hero" />\n\n'
                "![Broken](assets/missing.png)\n",
                encoding="utf-8",
            )
            proc = _run_oracle(str(readme), "--repo", str(root), "--fail-on-issues", "--json")
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            file_report = json.loads(proc.stdout)["files"][0]
            self.assertEqual(file_report["visual_count"], 2)
            self.assertEqual(len(file_report["broken_local_links"]), 1)
            self.assertEqual(file_report["broken_local_links"][0]["target"], "assets/missing.png")

    def test_passes_cleanly_on_visual_first_readme_with_details(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mallet-readme-vis-ok-") as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
            long_ref_code = "\n".join(f"cmd --flag-{i}" for i in range(50))
            readme = root / "README.md"
            readme.write_text(
                "# Visual First Project\n\n"
                "One-sentence value proposition for immediate clarity.\n\n"
                "```mermaid\n"
                "flowchart LR\n"
                "  Input --> Engine --> Output\n"
                "```\n\n"
                "## Quickstart\n\n"
                "```bash\n"
                "pip install -e .\n"
                "demo --help\n"
                "```\n\n"
                "See [the guide](docs/guide.md#overview) for deeper details.\n\n"
                "<details>\n"
                "<summary>Full CLI reference</summary>\n\n"
                "```bash\n"
                f"{long_ref_code}\n"
                "```\n\n"
                "</details>\n",
                encoding="utf-8",
            )
            proc = _run_oracle(
                str(readme),
                "--repo",
                str(root),
                "--min-visuals",
                "1",
                "--max-uncollapsed-code-lines",
                "35",
                "--require-quickstart",
                "--fail-on-issues",
                "--json",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["total_issues"], 0)
            file_report = payload["files"][0]
            self.assertEqual(file_report["visual_count"], 1)
            self.assertTrue(file_report["has_quickstart_above_fold"])
            self.assertEqual(file_report["uncollapsed_large_code_blocks"], [])
            self.assertEqual(file_report["wall_of_text_paragraphs"], [])


if __name__ == "__main__":
    unittest.main()
