"""Automated gate verifying every top-level CLI subcommand and ambition subcommand is documented in README.md."""

from __future__ import annotations

import argparse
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


class TestCliReadmeParity(unittest.TestCase):
    def test_all_top_level_and_ambition_subcommands_documented_in_readme(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        parser = build_parser()
        top_level = _subcommand_names(parser)
        self.assertGreaterEqual(len(top_level), 10)

        missing: list[str] = []
        for cmd in sorted(top_level):
            if f"mallet.py {cmd}" not in readme and f"mallet {cmd}" not in readme:
                missing.append(cmd)
        self.assertEqual(missing, [], f"Top-level CLI subcommands missing from README.md: {missing}")

        amb_parser = top_level["ambition"]
        amb_sub = _subcommand_names(amb_parser)
        missing_amb = [
            sub
            for sub in sorted(amb_sub)
            if f"ambition {sub}" not in readme
        ]
        self.assertEqual(missing_amb, [], f"`mallet ambition` subcommands missing from README.md: {missing_amb}")


if __name__ == "__main__":
    unittest.main()
