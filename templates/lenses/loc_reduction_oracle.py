#!/usr/bin/env python3
"""Zero-dependency LOC-reduction & test-preservation oracle (`loc-reduction` lens).

Tracks unweighted source LOC, max file LOC, duplicate 4-line block counts, and
test-case counts; fails closed (`TEST_COUNT_DROPPED`) if test count decreases.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

_SOURCE_EXTENSIONS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".go", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".rb", ".sh", ".swift", ".cs",
})
_HASH_COMMENT_EXTS = frozenset({".py", ".sh", ".rb"})
_PRUNE_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    "target", "dist", "build", "vendor", ".mallet",
})
_DUP_WINDOW = 4

_TEST_PATTERNS = (
    re.compile(r"^\s*(?:async\s+)?def\s+test_[A-Za-z0-9_]*\s*\("),
    re.compile(r"^\s*(?:it|test)\s*\("),
    re.compile(r"^\s*#\[(?:[A-Za-z0-9_:]+::)?test\]"),
    re.compile(r"^\s*func\s+Test[A-Za-z0-9_]*\s*\("),
)


def _iter_source_files(paths: list[Path]) -> list[Path]:
    discovered: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        if raw.is_symlink():
            continue
        p = raw.resolve()
        if p.is_file():
            if p not in seen:
                seen.add(p)
                discovered.append(p)
        elif p.is_dir():
            for dirpath, dirnames, filenames in os.walk(p, followlinks=False):
                dp = Path(dirpath)
                dirnames[:] = sorted(
                    d for d in dirnames if d not in _PRUNE_DIRS and not (dp / d).is_symlink()
                )
                for fname in sorted(filenames):
                    raw_fp = dp / fname
                    if raw_fp.is_symlink():
                        continue
                    fp = raw_fp.resolve()
                    if fp.is_file() and fp.suffix.lower() in _SOURCE_EXTENSIONS and fp not in seen:
                        seen.add(fp)
                        discovered.append(fp)
    return discovered


def _extract_code_lines(text: str, ext: str) -> list[str]:
    """Return normalized non-blank, non-comment source lines."""
    use_hash = ext in _HASH_COMMENT_EXTS
    code_lines: list[str] = []
    in_block_comment = False

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if use_hash:
            if stripped.startswith("#"):
                continue
            code_lines.append(" ".join(stripped.split()))
            continue

        # C-family / JS / TS / Rust / Go block comment handling
        if in_block_comment:
            if "*/" in stripped:
                after = stripped.split("*/", 1)[1].strip()
                in_block_comment = False
                if after and not after.startswith("//"):
                    code_lines.append(" ".join(after.split()))
            continue

        if stripped.startswith("//"):
            continue
        if stripped.startswith("/*"):
            if "*/" in stripped[2:]:
                after = stripped[2:].split("*/", 1)[1].strip()
                if after and not after.startswith("//"):
                    code_lines.append(" ".join(after.split()))
            else:
                in_block_comment = True
            continue

        code_lines.append(" ".join(stripped.split()))

    return code_lines


def _count_test_cases(text: str) -> int:
    count = 0
    for line in text.splitlines():
        if any(pat.match(line) for pat in _TEST_PATTERNS):
            count += 1
    return count


def analyze_loc(paths: list[Path]) -> dict[str, Any]:
    """Scan source files/directories and return unweighted LOC, duplicate, and test-count metrics."""
    files = _iter_source_files(paths)
    file_entries: list[dict[str, Any]] = []
    all_file_lines: list[list[str]] = []
    window_counts: dict[tuple[str, ...], int] = {}

    total_loc = 0
    max_file_loc = 0
    total_tests = 0

    for fp in files:
        try:
            raw_bytes = fp.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw_bytes[:1024]:
            continue
        text = raw_bytes.decode("utf-8", errors="replace")
        code_lines = _extract_code_lines(text, fp.suffix.lower())
        loc = len(code_lines)
        tests = _count_test_cases(text)
        total_loc += loc
        if loc > max_file_loc:
            max_file_loc = loc
        total_tests += tests
        all_file_lines.append(code_lines)
        file_entries.append(
            {
                "path": str(fp),
                "source_loc": loc,
                "test_case_count": tests,
            }
        )
        if loc >= _DUP_WINDOW:
            for idx in range(loc - _DUP_WINDOW + 1):
                win = tuple(code_lines[idx : idx + _DUP_WINDOW])
                window_counts[win] = window_counts.get(win, 0) + 1

    # Count lines belonging to repeated 4-line windows (excluding the first occurrence of each window)
    seen_first: set[tuple[str, ...]] = set()
    duplicate_block_lines = 0
    for code_lines in all_file_lines:
        dup_indices: set[int] = set()
        if len(code_lines) >= _DUP_WINDOW:
            for idx in range(len(code_lines) - _DUP_WINDOW + 1):
                win = tuple(code_lines[idx : idx + _DUP_WINDOW])
                if window_counts.get(win, 0) >= 2:
                    if win not in seen_first:
                        seen_first.add(win)
                    else:
                        for offset in range(_DUP_WINDOW):
                            dup_indices.add(idx + offset)
        duplicate_block_lines += len(dup_indices)

    return {
        "file_count": len(file_entries),
        "source_loc": total_loc,
        "max_file_loc": max_file_loc,
        "duplicate_block_lines": duplicate_block_lines,
        "test_case_count": total_tests,
        "files": file_entries,
    }


def compare_loc_snapshots(
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """Compare before/after LOC snapshots; fail closed if test_case_count drops."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        raise ValueError("before and after snapshots must be JSON objects (dicts).")
    b_loc = int(before.get("source_loc", 0))
    a_loc = int(after.get("source_loc", 0))
    b_max = int(before.get("max_file_loc", 0))
    a_max = int(after.get("max_file_loc", 0))
    b_dup = int(before.get("duplicate_block_lines", 0))
    a_dup = int(after.get("duplicate_block_lines", 0))
    b_tests = int(before.get("test_case_count", 0))
    a_tests = int(after.get("test_case_count", 0))

    loc_delta = a_loc - b_loc
    max_delta = a_max - b_max
    dup_delta = a_dup - b_dup
    test_delta = a_tests - b_tests

    if a_tests < b_tests:
        return {
            "ok": False,
            "verdict": "TEST_COUNT_DROPPED",
            "reason": (
                f"Test case count dropped from {b_tests} to {a_tests}; "
                "deleting tests to reduce LOC is forbidden."
            ),
            "source_loc_delta": loc_delta,
            "max_file_loc_delta": max_delta,
            "duplicate_block_lines_delta": dup_delta,
            "test_case_delta": test_delta,
            "before": {
                "source_loc": b_loc,
                "max_file_loc": b_max,
                "duplicate_block_lines": b_dup,
                "test_case_count": b_tests,
            },
            "after": {
                "source_loc": a_loc,
                "max_file_loc": a_max,
                "duplicate_block_lines": a_dup,
                "test_case_count": a_tests,
            },
        }

    if loc_delta < 0:
        verdict = "LOC_REDUCED"
    elif loc_delta == 0:
        verdict = "LOC_UNCHANGED"
    else:
        verdict = "LOC_INCREASED"

    return {
        "ok": True,
        "verdict": verdict,
        "reason": f"Net source LOC delta: {loc_delta:+d}; test_case_count preserved ({b_tests} -> {a_tests}).",
        "source_loc_delta": loc_delta,
        "max_file_loc_delta": max_delta,
        "duplicate_block_lines_delta": dup_delta,
        "test_case_delta": test_delta,
        "before": {
            "source_loc": b_loc,
            "max_file_loc": b_max,
            "duplicate_block_lines": b_dup,
            "test_case_count": b_tests,
        },
        "after": {
            "source_loc": a_loc,
            "max_file_loc": a_max,
            "duplicate_block_lines": a_dup,
            "test_case_count": a_tests,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic unweighted LOC-reduction & test-preservation oracle."
    )
    parser.add_argument("paths", nargs="+", help="Source file(s) or directory(ies) to scan.")
    parser.add_argument(
        "--before-json",
        type=Path,
        default=None,
        help="Optional baseline snapshot JSON emitted by a prior --json run.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    args = parser.parse_args(argv)

    target_paths: list[Path] = []
    for raw in args.paths:
        p = Path(raw)
        if not p.exists():
            print(f"Error: path not found: {raw}", file=sys.stderr)
            return 2
        target_paths.append(p)

    snapshot = analyze_loc(target_paths)
    comparison: dict[str, Any] | None = None
    if args.before_json is not None:
        if not args.before_json.is_file():
            print(f"Error: --before-json not found: {args.before_json}", file=sys.stderr)
            return 2
        try:
            before_data = json.loads(args.before_json.read_text(encoding="utf-8"))
            if not isinstance(before_data, dict):
                raise ValueError("--before-json must contain a JSON object.")
            comparison = compare_loc_snapshots(before_data, snapshot)
        except (json.JSONDecodeError, ValueError, OSError) as exc:
            print(f"Error: invalid --before-json ({args.before_json}): {exc}", file=sys.stderr)
            return 2

    payload: dict[str, Any] = dict(snapshot)
    if comparison is not None:
        payload["comparison"] = comparison

    if args.as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"files={snapshot['file_count']} source_loc={snapshot['source_loc']} "
            f"max_file_loc={snapshot['max_file_loc']} duplicate_block_lines={snapshot['duplicate_block_lines']} "
            f"test_case_count={snapshot['test_case_count']}"
        )
        if comparison is not None:
            print(
                f"comparison: ok={comparison['ok']} verdict={comparison['verdict']} "
                f"loc_delta={comparison['source_loc_delta']:+d} test_delta={comparison['test_case_delta']:+d}"
            )

    if comparison is not None and not comparison["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
