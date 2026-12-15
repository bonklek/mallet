"""Fast static hygiene & portability regression tests for all examples/*/run_demo.sh scripts."""

from __future__ import annotations

import os
import re
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"

_HOME_PATH_RE = re.compile(r"(/Users/|/home/|C:\\Users\\)[A-Za-z0-9._-]+")
_STRICT_MODE_RE = re.compile(
    r"set\s+-[a-z]*e[a-z]*u[a-z]*o\s+pipefail|set\s+-[a-z]*e[a-z]*u[a-z]*\s+-o\s+pipefail"
)
_BSD_BAD_MKTEMP_RE = re.compile(r"mktemp\b[^\n]*XXXXXX\.[A-Za-z0-9]+")
_TRAP_EXIT_RE = re.compile(r"trap\s+[^\n]*EXIT")
_SED_INPLACE_RE = re.compile(r"\bsed\s+-i\b")


class TestExamplesHygiene(unittest.TestCase):
    def test_all_example_demos_meet_security_and_portability_hygiene(self) -> None:
        demos = sorted(EXAMPLES_DIR.glob("*/run_demo.sh"))
        self.assertGreaterEqual(len(demos), 17, f"Expected >= 17 demos, found {len(demos)}")

        for demo in demos:
            rel = demo.relative_to(REPO_ROOT).as_posix()
            text = demo.read_text(encoding="utf-8")

            # 1. Executable bit
            self.assertTrue(os.access(demo, os.X_OK), f"{rel} is missing executable (+x) permission")

            # 2. Valid bash syntax
            proc = subprocess.run(["bash", "-n", str(demo)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"bash -n failed for {rel}: {proc.stderr}")

            # 3. Strict shell mode
            has_strict = bool(_STRICT_MODE_RE.search(text)) or (
                "set -e" in text and "set -u" in text and "pipefail" in text
            )
            self.assertTrue(has_strict, f"{rel} must enable strict mode (set -euo pipefail)")

            # 4. Zero-pollution bytecode guard
            self.assertIn("PYTHONDONTWRITEBYTECODE=1", text, f"{rel} should set PYTHONDONTWRITEBYTECODE=1")

            # 5. Temp-dir cleanup & BSD mktemp portability
            if "mktemp" in text:
                self.assertRegex(text, _TRAP_EXIT_RE, f"{rel} uses mktemp without 'trap ... EXIT' cleanup")
                self.assertNotRegex(
                    text,
                    _BSD_BAD_MKTEMP_RE,
                    f"{rel} uses GNU-only mktemp suffix after XXXXXX (breaks macOS BSD mktemp)",
                )

            # 6. No non-portable sed -i
            self.assertNotRegex(text, _SED_INPLACE_RE, f"{rel} uses non-portable 'sed -i'")

            # 7. Zero hardcoded local home paths
            self.assertNotRegex(text, _HOME_PATH_RE, f"{rel} contains a hardcoded local home path")


if __name__ == "__main__":
    unittest.main()
