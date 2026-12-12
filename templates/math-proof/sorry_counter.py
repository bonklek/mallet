#!/usr/bin/env python3
"""Mallet Stage 3/4 Lean 4 `sorry` & custom `axiom` counter.

Scans one or more `.lean` files (or directories recursively), strips Lean 4
line comments (`-- ...`), nested block comments (`/- ... -/`), and string
literals, then counts remaining `sorry`, `admit`, and `axiom` declarations.

Emits a clean JSON summary directly consumable by `mallet experiment record`,
or a single integer with `--score-only`:

  SCORE=$(python3 sorry_counter.py --score-only Proof.lean)
  mallet experiment record --run-id <id> --score "$SCORE" --status keep --repo .

Exit codes:
  0 -> Scan succeeded (use `--fail-on-nonzero` in Stage 4 to exit 1 if any
       `sorry`, `admit`, or `axiom` remains).
  1 -> Only when `--fail-on-nonzero` is set and count > 0, or invalid input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

_SORRY_RE = re.compile(r"(?<![\w.'])\bsorry\b(?!')")
_ADMIT_RE = re.compile(r"(?<![\w.'])\badmit\b(?!')")
_AXIOM_RE = re.compile(
    r"^\s*(?:@\[[^\]]*\]\s*)*(?:(?:private|protected|noncomputable|unsafe|local|scoped)\s+)*axiom\b",
    re.MULTILINE,
)


def strip_lean_comments_and_strings(source: str) -> str:
    """Remove `--` line comments, nested `/- ... -/` block comments, and `"..."` strings."""
    out: list[str] = []
    i = 0
    n = len(source)
    block_depth = 0

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if block_depth > 0:
            if ch == "/" and nxt == "-":
                block_depth += 1
                i += 2
            elif ch == "-" and nxt == "/":
                block_depth -= 1
                i += 2
                out.append(" ")
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
            continue

        # Start of block comment `/-`
        if ch == "/" and nxt == "-":
            block_depth = 1
            i += 2
            continue

        # Start of line comment `--`
        if ch == "-" and nxt == "-":
            while i < n and source[i] != "\n":
                i += 1
            continue

        # Character literal `'c'` or `'\''` or `'\"'` (only when not a prime on an identifier)
        if ch == "'" and (i == 0 or not (source[i - 1].isalnum() or source[i - 1] in "_'")):
            if i + 2 < n and source[i + 1] != "\\" and source[i + 1] != "\n" and source[i + 2] == "'":
                out.append("''")
                i += 3
                continue
            if i + 3 < n and source[i + 1] == "\\" and source[i + 3] == "'":
                out.append("''")
                i += 4
                continue

        # String literal `"..."`
        if ch == '"':
            i += 1
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    i += 2
                elif source[i] == '"':
                    i += 1
                    break
                else:
                    if source[i] == "\n":
                        out.append("\n")
                    i += 1
            out.append('""')
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def collect_lean_files(targets: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in targets:
        p = Path(raw)
        if not p.exists():
            raise FileNotFoundError(f"Path not found: {raw}")
        if p.is_dir():
            files.extend(sorted(p.rglob("*.lean")))
        else:
            files.append(p)
    # Deduplicate while preserving deterministic order
    seen: set[Path] = set()
    unique: list[Path] = []
    for f in files:
        resolved = f.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(f)
    return unique


def scan_file(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    cleaned = strip_lean_comments_and_strings(raw)
    sorry_count = len(_SORRY_RE.findall(cleaned))
    admit_count = len(_ADMIT_RE.findall(cleaned))
    axiom_count = len(_AXIOM_RE.findall(cleaned))
    return {
        "path": str(path),
        "sorry_count": sorry_count,
        "admit_count": admit_count,
        "axiom_count": axiom_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Count remaining `sorry`, `admit`, and `axiom` declarations in Lean 4 files."
    )
    parser.add_argument("paths", nargs="+", help="Lean file(s) or directories to scan.")
    parser.add_argument(
        "--score-only",
        action="store_true",
        help="Print only the integer `total_sorry` (plus `total_admit`) for `mallet experiment record --score`.",
    )
    parser.add_argument(
        "--fail-on-nonzero",
        action="store_true",
        help="Exit with code 1 if any `sorry`, `admit`, or custom `axiom` is found (Stage 4 gate).",
    )
    args = parser.parse_args()

    try:
        lean_files = collect_lean_files(args.paths)
    except FileNotFoundError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1

    per_file = [scan_file(f) for f in lean_files]
    total_sorry = sum(item["sorry_count"] for item in per_file)
    total_admit = sum(item["admit_count"] for item in per_file)
    total_axioms = sum(item["axiom_count"] for item in per_file)
    remaining = total_sorry + total_admit

    if args.score_only:
        print(remaining)
    else:
        report = {
            "files_scanned": len(per_file),
            "total_sorry": total_sorry,
            "total_admit": total_admit,
            "total_axioms": total_axioms,
            "remaining_obligations": remaining,
            "clean": (remaining == 0 and total_axioms == 0),
            "files": per_file,
        }
        print(json.dumps(report, indent=2, sort_keys=True))

    if args.fail_on_nonzero and (remaining > 0 or total_axioms > 0):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
