"""Automated help-driven parity test verifying documented CLI flags in README.md exist in live --help."""

from __future__ import annotations

import argparse
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

from mallet_cli.cli import build_parser  # noqa: E402

FLAG_RE = re.compile(r"(?<![A-Za-z0-9_-])--[a-z][a-z0-9-]*(?![A-Za-z0-9_-])")
TARGET_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("pulse",),
    ("goal", "step"),
    ("goal", "check"),
    ("roster", "register"),
    ("roster", "heartbeat"),
    ("roster", "list"),
    ("roster", "retire"),
    ("roster", "review-queue"),
    ("roster", "review-claim"),
    ("roster", "review-verdict"),
    ("verify-lock", "create"),
    ("verify-lock", "check"),
    ("verify-lock", "check-all"),
    ("verify-lock", "run"),
    ("verify-lock", "bench"),
    ("verify-lock", "compare"),
    ("eval", "taxonomy"),
    ("eval", "register"),
    ("eval", "list"),
    ("eval", "validate"),
    ("eval", "matrix"),
    ("eval", "split"),
    ("eval", "check-splits"),
    ("eval", "blind-pack"),
    ("eval", "blind-lint"),
    ("eval", "blind-score"),
    ("eval", "goodhart-check"),
    ("eval", "meta-test"),
    ("eval", "bias-check"),
    ("eval", "calibrate"),
)


def _resolve_subparser(root: argparse.ArgumentParser, cmd_path: tuple[str, ...]) -> argparse.ArgumentParser:
    cur = root
    for part in cmd_path:
        sub = None
        for action in cur._actions:
            if isinstance(action, argparse._SubParsersAction):
                sub = action.choices.get(part)
                break
        if sub is None:
            raise KeyError(f"Subcommand not found in parser: {' '.join(cmd_path)}")
        cur = sub
    return cur


def _extract_flags(text: str) -> set[str]:
    return set(FLAG_RE.findall(text))


def _find_readme_command_lines(readme_text: str, cmd_path: tuple[str, ...]) -> list[str]:
    prefix = "tools/mallet.py " + " ".join(cmd_path)
    matched: list[str] = []
    for line in readme_text.splitlines():
        idx = line.find(prefix)
        if idx == -1:
            continue
        after = line[idx + len(prefix) :]
        if after and after[0] not in (" ", "\t"):
            continue
        matched.append(after)
    return matched


def find_flag_drift(readme_text: str, parser: argparse.ArgumentParser) -> dict[str, list[str]]:
    """Return {command: [undocumented_or_invalid_flags]} for TARGET_COMMANDS."""
    drift: dict[str, list[str]] = {}
    for cmd_path in TARGET_COMMANDS:
        subparser = _resolve_subparser(parser, cmd_path)
        live_flags = _extract_flags(subparser.format_help())
        lines = _find_readme_command_lines(readme_text, cmd_path)
        if not lines:
            drift[" ".join(cmd_path)] = ["<missing from README CLI Reference>"]
            continue
        documented_flags: set[str] = set()
        for tail in lines:
            documented_flags.update(_extract_flags(tail))
        unknown = sorted(documented_flags - live_flags)
        if unknown:
            drift[" ".join(cmd_path)] = unknown
    return drift


class TestReadmeFlagParity(unittest.TestCase):
    def test_documented_flags_exist_in_live_cli_help(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        parser = build_parser()
        drift = find_flag_drift(readme, parser)
        self.assertEqual(drift, {}, f"README.md CLI flag drift detected against live --help: {drift}")

    def test_drift_detector_catches_invalid_goal_step_flags(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        parser = build_parser()
        mutated = readme.replace(
            "tools/mallet.py goal step [--check]",
            "tools/mallet.py goal step [--no-progress] [--max-active-workers 4] [--check]",
        )
        drift = find_flag_drift(mutated, parser)
        self.assertIn("goal step", drift)
        self.assertIn("--no-progress", drift["goal step"])
        self.assertIn("--max-active-workers", drift["goal step"])


if __name__ == "__main__":
    unittest.main()
