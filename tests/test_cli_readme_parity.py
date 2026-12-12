"""Automated gate verifying every top-level CLI subcommand and ambition subcommand is documented in README.md."""

from __future__ import annotations

import argparse
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

from mallet_cli.cli import build_parser  # noqa: E402


def _subcommand_names(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def _has_command_phrase(text: str, phrase: str) -> bool:
    """Match a complete CLI phrase treating hyphens and underscores as token characters."""
    pattern = r"(?<![A-Za-z0-9_-])" + re.escape(phrase) + r"(?![A-Za-z0-9_-])"
    return bool(re.search(pattern, text))


def _find_missing_readme_commands(readme_text: str, parser: argparse.ArgumentParser) -> tuple[list[str], list[str]]:
    top_level = _subcommand_names(parser)
    missing_top = [
        cmd
        for cmd in sorted(top_level)
        if not (
            _has_command_phrase(readme_text, f"mallet.py {cmd}")
            or _has_command_phrase(readme_text, f"mallet {cmd}")
        )
    ]
    amb_parser = top_level["ambition"]
    amb_sub = _subcommand_names(amb_parser)
    missing_amb = [
        sub
        for sub in sorted(amb_sub)
        if not _has_command_phrase(readme_text, f"ambition {sub}")
    ]
    return missing_top, missing_amb


class TestCliReadmeParity(unittest.TestCase):
    def test_all_top_level_and_ambition_subcommands_documented_in_readme(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        parser = build_parser()
        top_level = _subcommand_names(parser)
        self.assertGreaterEqual(len(top_level), 10)

        missing_top, missing_amb = _find_missing_readme_commands(readme, parser)
        self.assertEqual(missing_top, [], f"Top-level CLI subcommands missing from README.md: {missing_top}")
        self.assertEqual(missing_amb, [], f"`mallet ambition` subcommands missing from README.md: {missing_amb}")

    def test_ambition_set_path_does_not_satisfy_ambition_set(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        parser = build_parser()
        # Strip every standalone `ambition set` occurrence while leaving `ambition set-path` intact
        mutated = re.sub(r"(?<![A-Za-z0-9_-])ambition set(?![A-Za-z0-9_-])", "ambition REMOVED", readme)
        self.assertTrue(_has_command_phrase(mutated, "ambition set-path"))
        _, missing_amb = _find_missing_readme_commands(mutated, parser)
        self.assertIn("set", missing_amb)
        self.assertNotIn("set-path", missing_amb)


if __name__ == "__main__":
    unittest.main()
