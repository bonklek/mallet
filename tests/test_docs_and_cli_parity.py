"""Permanent automated gate verifying zero broken relative Markdown links and valid skill YAML frontmatter."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DOC_ROOTS = (
    REPO_ROOT / "README.md",
    REPO_ROOT / "AGENTS.md",
    REPO_ROOT / "docs",
    REPO_ROOT / "skills",
    REPO_ROOT / "templates",
    REPO_ROOT / "examples",
    REPO_ROOT / "integrations",
)

_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def _iter_markdown_files() -> list[Path]:
    files: list[Path] = []
    for root in DOC_ROOTS:
        if root.is_file() and root.suffix.lower() == ".md":
            files.append(root)
        elif root.is_dir():
            files.extend(sorted(root.rglob("*.md")))
    return files


def _strip_fenced_code_blocks(text: str) -> str:
    kept: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        m = _FENCE_RE.match(line)
        if m:
            token = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = token[0]
                fence_len = len(token)
                continue
            if token[0] == fence_char and len(token) >= fence_len:
                in_fence = False
                continue
        if not in_fence:
            kept.append(line)
    return "\n".join(kept)


class TestDocsAndFrontmatterParity(unittest.TestCase):
    def test_zero_broken_relative_markdown_links(self) -> None:
        md_files = _iter_markdown_files()
        self.assertGreater(len(md_files), 10)
        broken: list[str] = []

        for md in md_files:
            body = _strip_fenced_code_blocks(md.read_text(encoding="utf-8"))
            for match in _LINK_RE.finditer(body):
                raw_target = match.group(1).strip()
                if not raw_target:
                    continue
                # Strip optional title (`path "title"`)
                target = raw_target.split()[0].strip("<>")
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel_part = target.split("#", 1)[0]
                if not rel_part:
                    continue
                resolved = (md.parent / rel_part).resolve()
                if not resolved.exists():
                    broken.append(f"{md.relative_to(REPO_ROOT).as_posix()} -> {raw_target}")

        self.assertEqual(broken, [], f"Broken relative Markdown links:\n" + "\n".join(broken))

    def test_all_skills_have_valid_yaml_frontmatter(self) -> None:
        skills_dir = REPO_ROOT / "skills"
        skill_files = sorted(skills_dir.glob("*/SKILL.md"))
        self.assertGreaterEqual(len(skill_files), 13)

        for sf in skill_files:
            lines = sf.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(lines), 4, f"{sf} too short for frontmatter")
            self.assertEqual(lines[0].strip(), "---", f"{sf} missing opening frontmatter ---")
            closing_idx = None
            for idx in range(1, len(lines)):
                if lines[idx].strip() == "---":
                    closing_idx = idx
                    break
            self.assertIsNotNone(closing_idx, f"{sf} missing closing frontmatter ---")
            fm_lines = lines[1:closing_idx]
            keys: dict[str, str] = {}
            for fl in fm_lines:
                if ":" in fl:
                    k, v = fl.split(":", 1)
                    keys[k.strip()] = v.strip()
            self.assertTrue(keys.get("name"), f"{sf} frontmatter missing non-empty 'name'")
            self.assertTrue(keys.get("description"), f"{sf} frontmatter missing non-empty 'description'")


if __name__ == "__main__":
    unittest.main()
