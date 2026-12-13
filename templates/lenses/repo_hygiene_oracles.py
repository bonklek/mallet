#!/usr/bin/env python3
"""Zero-dependency repository hygiene oracles (`reliability` lens).

Catches three recurring cross-platform and privacy regressions deterministically:
1. `py311-fstring`: backslashes inside f-string `{...}` expressions (SyntaxError on Python 3.11).
2. `bsd-mktemp`: `mktemp` templates with trailing suffixes after `XXXXXX` (fails on macOS BSD mktemp).
3. `home-path-leak`: hardcoded local home directory paths (`/Users/<name>/` or `/home/<name>/`)
   leaked into tracked non-test source, documentation, or config files.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

IGNORE_MARKER = "mallet-ignore-hygiene"

_SKIP_DIRS = frozenset({".git", "__pycache__", ".venv", "venv", "node_modules", "build", "dist", ".mypy_cache", ".pytest_cache"})

# Match `mktemp` followed on the same command by a template where 3+ X's have a trailing non-X suffix
# (e.g. `/tmp/foo.XXXXXX.json` or `bar.XXXXXX-tmp`), while allowing BSD-safe trailing `XXXXXX`.
_BSD_MKTEMP_RE = re.compile(r"""\bmktemp\b[^\n]*?(X{3,}(?=[^X\s"'`);&|/$])[^\s"'`);&|/$]+)""")

# Match `/Users/<name>/` or `/home/<name>/` with a concrete username token (not `<placeholder>`).
_HOME_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:Users|home)/([A-Za-z0-9._-]+)/")


def _strip_shell_comment(line: str) -> str:
    """Return the portion of a shell line before an unquoted `#` comment."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and not in_single:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def list_repo_files(repo: Path) -> list[str]:
    """Return repo-relative POSIX paths via `git ls-files -z`, falling back to `os.walk`."""
    repo = repo.resolve()
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-z"],
            capture_output=True,
            check=True,
        )
        raw = proc.stdout.decode("utf-8", errors="replace")
        return sorted(p for p in raw.split("\0") if p and (repo / p).is_file())
    except (OSError, subprocess.CalledProcessError):
        results: list[str] = []
        for dirpath, dirnames, filenames in os.walk(repo):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
            for fn in sorted(filenames):
                full = Path(dirpath) / fn
                if full.is_file():
                    results.append(full.relative_to(repo).as_posix())
        return results


def _slice_node_source(lines: list[str], node: ast.AST) -> str:
    """Fallback source slicer when `ast.get_source_segment` returns None."""
    lineno = getattr(node, "lineno", None)
    col = getattr(node, "col_offset", None)
    end_lineno = getattr(node, "end_lineno", None)
    end_col = getattr(node, "end_col_offset", None)
    if lineno is None or col is None or end_lineno is None or end_col is None:
        return ""
    if lineno == end_lineno:
        return lines[lineno - 1][col:end_col]
    parts = [lines[lineno - 1][col:]]
    for mid in range(lineno, end_lineno - 1):
        parts.append(lines[mid])
    parts.append(lines[end_lineno - 1][:end_col])
    return "\n".join(parts)


def check_py311_fstring(repo: Path, files: list[str] | None = None) -> list[dict[str, Any]]:
    """Flag Python f-string `{...}` expressions containing a backslash (Python 3.11 SyntaxError)."""
    repo = repo.resolve()
    rel_files = files if files is not None else list_repo_files(repo)
    findings: list[dict[str, Any]] = []
    backslash = "\\"

    for rel in rel_files:
        if not rel.endswith(".py"):
            continue
        path = repo / rel
        if not path.is_file():
            continue
        try:
            src = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines = src.splitlines()
        try:
            tree = ast.parse(src, filename=rel)
        except SyntaxError as exc:
            msg = str(exc.msg or "")
            if "f-string" in msg.lower() and "backslash" in msg.lower():
                lineno = exc.lineno or 1
                line_text = lines[lineno - 1] if 1 <= lineno <= len(lines) else ""
                if IGNORE_MARKER not in line_text:
                    findings.append(
                        {
                            "check": "py311-fstring",
                            "path": rel,
                            "line": lineno,
                            "detail": "f-string expression contains a backslash (SyntaxError on Python 3.11)",
                            "snippet": line_text.strip()[:120],
                        }
                    )
            continue

        seen_locations: set[tuple[int, int]] = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.FormattedValue):
                continue
            seg = ast.get_source_segment(src, node.value)
            if seg is None:
                seg = _slice_node_source(lines, node.value)
            if backslash not in seg:
                continue
            lineno = getattr(node.value, "lineno", getattr(node, "lineno", 1))
            col = getattr(node.value, "col_offset", getattr(node, "col_offset", 0))
            if (lineno, col) in seen_locations:
                continue
            seen_locations.add((lineno, col))
            line_text = lines[lineno - 1] if 1 <= lineno <= len(lines) else ""
            if IGNORE_MARKER in line_text:
                continue
            findings.append(
                {
                    "check": "py311-fstring",
                    "path": rel,
                    "line": lineno,
                    "detail": "f-string expression contains a backslash (fails on Python 3.11)",
                    "snippet": seg.strip().splitlines()[0][:120],
                }
            )
    return findings


def check_bsd_mktemp(repo: Path, files: list[str] | None = None) -> list[dict[str, Any]]:
    """Flag shell `mktemp` templates where `XXXXXX` is followed by a suffix (breaks macOS BSD mktemp)."""
    repo = repo.resolve()
    rel_files = files if files is not None else list_repo_files(repo)
    findings: list[dict[str, Any]] = []

    for rel in rel_files:
        if not rel.endswith(".sh"):
            continue
        path = repo / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if IGNORE_MARKER in line:
                continue
            code = _strip_shell_comment(line)
            if "mktemp" not in code:
                continue
            match = _BSD_MKTEMP_RE.search(code)
            if match:
                findings.append(
                    {
                        "check": "bsd-mktemp",
                        "path": rel,
                        "line": lineno,
                        "detail": "mktemp template has a suffix after XXXXXX (unsupported by BSD/macOS mktemp)",
                        "snippet": match.group(1)[:120],
                    }
                )
    return findings


def _is_excluded_from_home_path_check(rel: str) -> bool:
    """Return True if path is under `tests/`."""
    parts = Path(rel).parts
    return "tests" in parts


def check_home_path_leak(repo: Path, files: list[str] | None = None) -> list[dict[str, Any]]:
    """Flag `/Users/<name>/` or `/home/<name>/` leaks in tracked non-test source/doc/config files."""
    repo = repo.resolve()
    rel_files = files if files is not None else list_repo_files(repo)
    findings: list[dict[str, Any]] = []

    for rel in rel_files:
        if _is_excluded_from_home_path_check(rel):
            continue
        path = repo / rel
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        text = raw.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if IGNORE_MARKER in line:
                continue
            match = _HOME_PATH_RE.search(line)
            if match:
                findings.append(
                    {
                        "check": "home-path-leak",
                        "path": rel,
                        "line": lineno,
                        "detail": "Hardcoded local home directory path leaked into tracked file",
                        "snippet": match.group(0)[:120],
                    }
                )
    return findings


def check_cli_loc_cap(
    repo: Path,
    files: list[str] | None = None,
    max_loc: int = 700,
) -> list[dict[str, Any]]:
    """Flag any Python module under `tools/mallet_cli/*.py` exceeding `max_loc` lines."""
    repo = repo.resolve()
    rel_files = files if files is not None else list_repo_files(repo)
    findings: list[dict[str, Any]] = []

    for rel in rel_files:
        parts = Path(rel).parts
        if len(parts) != 3 or parts[0] != "tools" or parts[1] != "mallet_cli" or not rel.endswith(".py"):
            continue
        path = repo / rel
        if not path.is_file():
            continue
        try:
            loc = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            continue
        if loc > max_loc:
            findings.append(
                {
                    "check": "cli-loc-cap",
                    "path": rel,
                    "line": loc,
                    "detail": f"Module exceeds {max_loc} LOC cap ({loc} LOC > {max_loc})",
                    "snippet": f"{loc} LOC",
                }
            )
    return findings


def run_checks(repo: Path, check: str = "all", max_loc: int = 700) -> dict[str, Any]:
    """Execute one or all hygiene checks against `repo` and return structured JSON payload."""
    repo = repo.resolve()
    files = list_repo_files(repo)
    findings: list[dict[str, Any]] = []
    if check in ("py311-fstring", "all"):
        findings.extend(check_py311_fstring(repo, files))
    if check in ("bsd-mktemp", "all"):
        findings.extend(check_bsd_mktemp(repo, files))
    if check in ("home-path-leak", "all"):
        findings.extend(check_home_path_leak(repo, files))
    if check in ("cli-loc-cap", "all"):
        findings.extend(check_cli_loc_cap(repo, files, max_loc=max_loc))
    findings.sort(key=lambda item: (item["check"], item["path"], item["line"]))
    return {
        "ok": len(findings) == 0,
        "repo": str(repo),
        "check": check,
        "files_scanned": len(files),
        "finding_count": len(findings),
        "findings": findings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo_hygiene_oracles",
        description="Deterministic repository hygiene checks (py311-fstring, bsd-mktemp, home-path-leak, cli-loc-cap).",
    )
    parser.add_argument("--repo", default=".", help="Target repository directory (default: .).")
    parser.add_argument(
        "--check",
        default="all",
        choices=("py311-fstring", "bsd-mktemp", "home-path-leak", "cli-loc-cap", "all"),
        help="Hygiene oracle check to run (default: all).",
    )
    parser.add_argument(
        "--max-loc",
        type=int,
        default=700,
        help="Maximum allowed LOC per tools/mallet_cli/*.py module for cli-loc-cap (default: 700).",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = run_checks(Path(args.repo), check=args.check, max_loc=args.max_loc)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        status = "OK" if result["ok"] else "FAIL"
        print(
            f"Repo hygiene ({args.check}): {status} "
            f"({result['finding_count']} finding(s) across {result['files_scanned']} file(s))"
        )
        for item in result["findings"]:
            print(f"  [{item['check']}] {item['path']}:{item['line']} - {item['detail']} ({item['snippet']})")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
