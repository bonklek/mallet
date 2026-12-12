#!/usr/bin/env python3
"""Mallet Stage 4 Lean 4 `#print axioms` Kernel Soundness Gate.

Parses Lean 4 `#print axioms <theorem>` output from stdin or a file, allows
ONLY standard Lean 4 axioms (`propext`, `Classical.choice`, `Quot.sound`),
and fails non-zero (fail-closed) on `sorryAx`, `Lean.ofReduceBool`,
`Lean.trustCompiler`, any custom `axiom`, or missing `#print axioms` output.

Usage:
  lake env lean -DwarningAsError=true Proof.lean | python3 axiom_check.py
  python3 axiom_check.py axioms_output.txt --theorem MalletMathProof.main_theorem

Exit codes:
  0 -> At least one theorem checked, and all axioms are standard (or none).
  1 -> Forbidden axiom found, requested theorem missing, or no output parsed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})

# Matches: `'Foo.bar' depends on axioms: [propext, Classical.choice, Quot.sound]`
_DEPENDS_RE = re.compile(
    r"^'(?P<name>[^']+)'\s+depends on axioms:\s*\[(?P<axioms>[^\]]*)\]\s*$"
)
# Matches: `'Foo.bar' does not depend on any axioms`
_NO_AXIOMS_RE = re.compile(
    r"^'(?P<name>[^']+)'\s+does not depend on any axioms\s*$"
)


def parse_print_axioms(text: str) -> list[dict[str, Any]]:
    """Extract all `#print axioms` theorem reports from Lean output."""
    reports: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_dep = _DEPENDS_RE.match(line)
        if m_dep:
            raw_axioms = m_dep.group("axioms").strip()
            axioms = [a.strip() for a in raw_axioms.split(",") if a.strip()] if raw_axioms else []
            reports.append({"theorem": m_dep.group("name"), "axioms": axioms})
            continue
        m_none = _NO_AXIOMS_RE.match(line)
        if m_none:
            reports.append({"theorem": m_none.group("name"), "axioms": []})
    return reports


def evaluate_axioms(
    text: str,
    required_theorems: list[str] | None = None,
    allowed: frozenset[str] = STANDARD_AXIOMS,
) -> dict[str, Any]:
    reports = parse_print_axioms(text)
    errors: list[str] = []
    forbidden_found: set[str] = set()
    evaluated: list[dict[str, Any]] = []

    if not reports:
        errors.append("no `#print axioms` output found (fail-closed)")

    seen_names: set[str] = set()
    for item in reports:
        name = item["theorem"]
        axioms = item["axioms"]
        seen_names.add(name)
        bad = [a for a in axioms if a not in allowed]
        forbidden_found.update(bad)
        evaluated.append(
            {
                "theorem": name,
                "axioms": axioms,
                "forbidden_axioms": bad,
                "ok": len(bad) == 0,
            }
        )
        if bad:
            errors.append(f"theorem '{name}' uses forbidden axiom(s): {', '.join(bad)}")

    for req in required_theorems or []:
        if req not in seen_names:
            errors.append(f"required theorem '{req}' not found in `#print axioms` output")

    return {
        "ok": len(errors) == 0,
        "allowed_axioms": sorted(allowed),
        "forbidden_axioms": sorted(forbidden_found),
        "theorems_checked": len(evaluated),
        "theorems": evaluated,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify Lean 4 `#print axioms` output uses only standard axioms."
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Optional file containing Lean `#print axioms` output (reads stdin if omitted).",
    )
    parser.add_argument(
        "--theorem",
        action="append",
        default=[],
        help="Require this exact theorem name to appear in `#print axioms` output (repeatable).",
    )
    args = parser.parse_args()

    if args.file:
        path = Path(args.file)
        if not path.exists():
            print(json.dumps({"ok": False, "errors": [f"file not found: {args.file}"]}, indent=2))
            return 1
        text = path.read_text(encoding="utf-8")
    else:
        text = sys.stdin.read()

    result = evaluate_axioms(text, required_theorems=args.theorem)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
