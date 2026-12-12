#!/usr/bin/env python3
"""Mallet Stage 3 Lean 4 `sorry` Lemma DAG Scheduler (Zero-Dep CLI + Module).

Scans one or more `.lean` files (or directories recursively) for `theorem`,
`lemma`, and `def` declarations containing `sorry` or `admit`, builds the
intra-project dependency DAG by finding references to other incomplete
declarations inside each proof body, detects cycles cleanly, and emits
topological wave ordering (`ready_leaves[]`, `blocked[]`, `waves[]`, and
`critical_path[]`).

Usage:
  python3 lemma_dag_scheduler.py --json path/to/Proof.lean
  python3 lemma_dag_scheduler.py --json path/to/lean_project/

Exit codes:
  0 -> Schedule generated cleanly (no cycles, or `--fail-on-cycles` not set).
  1 -> Invalid path or cycles detected with `--fail-on-cycles`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

_SORRY_RE = re.compile(r"(?<![\w.'])\bsorry\b(?!')")
_ADMIT_RE = re.compile(r"(?<![\w.'])\badmit\b(?!')")

# Matches top-level or indented Lean 4 declarations with optional attributes/modifiers.
_DECL_RE = re.compile(
    r"^[ \t]*(?:@\[[^\]]*\]\s*)*"
    r"(?:(?:private|protected|noncomputable|unsafe|partial|local|scoped)\s+)*"
    r"(?P<kind>theorem|lemma|def)\s+"
    r"(?P<name>[A-Za-z_][\w'.]*)",
    re.MULTILINE,
)

# Structural boundaries that terminate a declaration's body (other than another decl).
_BOUNDARY_RE = re.compile(
    r"^[ \t]*(?:(?:private|protected|noncomputable|unsafe|partial|local|scoped)\s+)*"
    r"(?:theorem|lemma|def|structure|inductive|class|instance|axiom|abbrev|opaque|"
    r"namespace|section|end|#print|#check|#eval)\b",
    re.MULTILINE,
)

_NAMESPACE_RE = re.compile(r"^[ \t]*namespace\s+([A-Za-z_][\w'.]*)\b", re.MULTILINE)
_END_RE = re.compile(r"^[ \t]*end(?:\s+([A-Za-z_][\w'.]*))?\b", re.MULTILINE)


def strip_lean_comments_and_strings(source: str) -> str:
    """Remove `--` line comments, nested `/- ... -/` block comments, char/string literals.

    Preserves newline positions so 1-indexed line numbers stay exact.
    """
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

        if ch == "/" and nxt == "-":
            block_depth = 1
            i += 2
            continue

        if ch == "-" and nxt == "-":
            while i < n and source[i] != "\n":
                i += 1
            continue

        if ch == "'" and (i == 0 or not (source[i - 1].isalnum() or source[i - 1] in "_'")):
            if i + 2 < n and source[i + 1] != "\\" and source[i + 1] != "\n" and source[i + 2] == "'":
                out.append("''")
                i += 3
                continue
            if i + 3 < n and source[i + 1] == "\\" and source[i + 3] == "'":
                out.append("''")
                i += 4
                continue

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


def collect_lean_files(targets: list[str | Path]) -> list[Path]:
    files: list[Path] = []
    for raw in targets:
        p = Path(raw)
        if not p.exists():
            raise FileNotFoundError(f"Path not found: {raw}")
        if p.is_dir():
            files.extend(sorted(p.rglob("*.lean")))
        else:
            files.append(p)
    seen: set[Path] = set()
    unique: list[Path] = []
    for f in files:
        resolved = f.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(f)
    return unique


def _active_namespace_at(cleaned: str, offset: int) -> str:
    """Compute the active `namespace` prefix at byte/char `offset`."""
    events: list[tuple[int, str, str | None]] = []
    for m in _NAMESPACE_RE.finditer(cleaned):
        if m.start() < offset:
            events.append((m.start(), "open", m.group(1)))
    for m in _END_RE.finditer(cleaned):
        if m.start() < offset:
            events.append((m.start(), "end", m.group(1)))
    events.sort(key=lambda e: e[0])

    stack: list[str] = []
    for _, kind, name in events:
        if kind == "open" and name:
            stack.append(name)
        elif kind == "end" and stack:
            if name is None or stack[-1] == name:
                stack.pop()
            elif name in stack:
                while stack and stack[-1] != name:
                    stack.pop()
                if stack:
                    stack.pop()
    return ".".join(stack)


def extract_declarations(source: str, file_path: str = "<memory>") -> list[dict[str, Any]]:
    """Extract `theorem`, `lemma`, and `def` declarations with `sorry`/`admit` counts."""
    cleaned = strip_lean_comments_and_strings(source)
    decl_matches = list(_DECL_RE.finditer(cleaned))
    boundary_starts = sorted(m.start() for m in _BOUNDARY_RE.finditer(cleaned))

    decls: list[dict[str, Any]] = []
    for m in decl_matches:
        start = m.start()
        header_end = m.end()
        # Find the first structural boundary strictly after this declaration's header
        end = len(cleaned)
        for b_pos in boundary_starts:
            if b_pos > start:
                end = b_pos
                break

        body = cleaned[header_end:end]
        sorry_count = len(_SORRY_RE.findall(body))
        admit_count = len(_ADMIT_RE.findall(body))
        line_no = cleaned.count("\n", 0, start) + 1
        short_name = m.group("name")
        ns = _active_namespace_at(cleaned, start)
        qualified_name = f"{ns}.{short_name}" if ns and "." not in short_name else short_name

        decls.append(
            {
                "name": short_name,
                "qualified_name": qualified_name,
                "kind": m.group("kind"),
                "file": file_path,
                "line": line_no,
                "sorry_count": sorry_count,
                "admit_count": admit_count,
                "incomplete": (sorry_count + admit_count) > 0,
                "body": body,
            }
        )
    return decls


def _find_cycles(nodes: list[str], deps: dict[str, set[str]]) -> list[list[str]]:
    """Find elementary-style dependency cycles among remaining cyclic nodes."""
    visited: set[str] = set()
    in_stack: list[str] = []
    in_stack_set: set[str] = set()
    cycles: list[list[str]] = []
    seen_canonical: set[tuple[str, ...]] = set()

    def dfs(u: str) -> None:
        visited.add(u)
        in_stack.append(u)
        in_stack_set.add(u)
        for v in sorted(deps.get(u, ())):
            if v not in in_stack_set:
                if v not in visited:
                    dfs(v)
            else:
                idx = in_stack.index(v)
                cyc = in_stack[idx:] + [v]
                # Canonicalize rotation for deterministic deduplication
                ring = cyc[:-1]
                min_i = min(range(len(ring)), key=lambda k: ring[k])
                canon = tuple(ring[min_i:] + ring[:min_i])
                if canon not in seen_canonical:
                    seen_canonical.add(canon)
                    cycles.append(list(canon) + [canon[0]])
        in_stack.pop()
        in_stack_set.remove(u)

    for node in sorted(nodes):
        if node not in visited:
            dfs(node)
    return cycles


def _compute_critical_path(
    acyclic_nodes: set[str],
    deps: dict[str, set[str]],
) -> list[str]:
    """Compute the longest dependency chain (leaf -> ... -> root) in the acyclic subgraph."""
    if not acyclic_nodes:
        return []

    memo: dict[str, list[str]] = {}

    def longest_to(node: str) -> list[str]:
        if node in memo:
            return memo[node]
        valid_deps = sorted(d for d in deps.get(node, ()) if d in acyclic_nodes)
        if not valid_deps:
            memo[node] = [node]
            return memo[node]
        best_prefix: list[str] = []
        for dep in valid_deps:
            cand = longest_to(dep)
            if len(cand) > len(best_prefix) or (len(cand) == len(best_prefix) and cand < best_prefix):
                best_prefix = cand
        memo[node] = best_prefix + [node]
        return memo[node]

    best: list[str] = []
    for node in sorted(acyclic_nodes):
        cand = longest_to(node)
        if len(cand) > len(best) or (len(cand) == len(best) and cand < best):
            best = cand
    return best


def build_lemma_dag(paths: list[str | Path]) -> dict[str, Any]:
    """Scan Lean files, build the incomplete-lemma dependency DAG, and schedule waves."""
    lean_files = collect_lean_files(paths)
    all_decls: list[dict[str, Any]] = []
    for f in lean_files:
        src = f.read_text(encoding="utf-8")
        all_decls.extend(extract_declarations(src, file_path=str(f)))

    incomplete_decls = [d for d in all_decls if d["incomplete"]]
    complete_decls = [d for d in all_decls if not d["incomplete"]]

    # Assign unique node IDs (prefer short name when unique; fall back to qualified_name)
    short_counts: dict[str, int] = defaultdict(int)
    for d in incomplete_decls:
        short_counts[d["name"]] += 1

    id_to_decl: dict[str, dict[str, Any]] = {}
    name_lookup: dict[str, set[str]] = defaultdict(set)
    for d in incomplete_decls:
        node_id = d["name"] if short_counts[d["name"]] == 1 else d["qualified_name"]
        if node_id in id_to_decl:
            node_id = f"{d['file']}:{d['line']}:{node_id}"
        d["id"] = node_id
        id_to_decl[node_id] = d
        name_lookup[d["name"]].add(node_id)
        name_lookup[d["qualified_name"]].add(node_id)

    # Precompile identifier matchers for every incomplete declaration token
    token_patterns: dict[str, re.Pattern[str]] = {
        tok: re.compile(rf"(?<![\w'.]){re.escape(tok)}(?![\w'])")
        for tok in name_lookup
    }

    # deps[A] = set of incomplete declarations B that A's proof body references
    deps: dict[str, set[str]] = {nid: set() for nid in id_to_decl}
    dependents: dict[str, set[str]] = {nid: set() for nid in id_to_decl}

    for nid, decl in id_to_decl.items():
        body = decl["body"]
        for tok, pattern in token_patterns.items():
            if pattern.search(body):
                for target_id in name_lookup[tok]:
                    if target_id != nid:
                        deps[nid].add(target_id)
                        dependents[target_id].add(nid)

    # Kahn's topological wave scheduling (wave 0 = ready leaves with 0 unmet deps)
    in_degree = {nid: len(deps[nid]) for nid in id_to_decl}
    current_wave = sorted(nid for nid, deg in in_degree.items() if deg == 0)
    waves: list[dict[str, Any]] = []
    node_wave: dict[str, int] = {}
    scheduled: set[str] = set()

    wave_idx = 0
    while current_wave:
        waves.append({"wave": wave_idx, "declarations": list(current_wave)})
        next_wave_set: set[str] = set()
        for nid in current_wave:
            node_wave[nid] = wave_idx
            scheduled.add(nid)
            for dep_of in dependents[nid]:
                in_degree[dep_of] -= 1
                if in_degree[dep_of] == 0:
                    next_wave_set.add(dep_of)
        current_wave = sorted(next_wave_set)
        wave_idx += 1

    unscheduled = sorted(nid for nid in id_to_decl if nid not in scheduled)
    cycles = _find_cycles(unscheduled, deps) if unscheduled else []
    has_cycles = len(cycles) > 0
    critical_path = _compute_critical_path(scheduled, deps)

    def _public_entry(nid: str) -> dict[str, Any]:
        d = id_to_decl[nid]
        return {
            "id": nid,
            "name": d["name"],
            "qualified_name": d["qualified_name"],
            "kind": d["kind"],
            "file": d["file"],
            "line": d["line"],
            "sorry_count": d["sorry_count"],
            "admit_count": d["admit_count"],
            "wave": node_wave.get(nid),
            "unmet_dependencies": sorted(deps[nid]),
            "blocks": sorted(dependents[nid]),
        }

    ready_leaves = [_public_entry(nid) for nid in (waves[0]["declarations"] if waves else [])]
    blocked = [
        _public_entry(nid)
        for nid in sorted(id_to_decl)
        if node_wave.get(nid) != 0
    ]

    return {
        "files_scanned": len(lean_files),
        "total_declarations": len(all_decls),
        "completed_declarations": len(complete_decls),
        "incomplete_declarations": len(incomplete_decls),
        "has_cycles": has_cycles,
        "cycles": cycles,
        "ready_leaves": ready_leaves,
        "blocked": blocked,
        "waves": waves,
        "critical_path": critical_path,
    }


def _format_text(report: dict[str, Any]) -> str:
    lines = [
        f"Files scanned: {report['files_scanned']}",
        f"Declarations: {report['total_declarations']} total "
        f"({report['completed_declarations']} complete, {report['incomplete_declarations']} incomplete)",
        f"Cycles detected: {'YES' if report['has_cycles'] else 'no'}",
    ]
    if report["ready_leaves"]:
        lines.append("\nReady leaves (wave 0 — dispatch in parallel):")
        for item in report["ready_leaves"]:
            lines.append(
                f"  - {item['id']} ({item['kind']} at {item['file']}:{item['line']}, "
                f"sorry={item['sorry_count']}, admit={item['admit_count']})"
            )
    else:
        lines.append("\nReady leaves: (none)")

    if report["blocked"]:
        lines.append("\nBlocked declarations:")
        for item in report["blocked"]:
            wave_lbl = f"wave {item['wave']}" if item["wave"] is not None else "cycle-blocked"
            lines.append(
                f"  - {item['id']} [{wave_lbl}] waits on: {', '.join(item['unmet_dependencies'])}"
            )

    if report["critical_path"]:
        lines.append("\nCritical path (leaf -> root): " + " -> ".join(report["critical_path"]))

    if report["cycles"]:
        lines.append("\nCycles:")
        for cyc in report["cycles"]:
            lines.append("  - " + " -> ".join(cyc))

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a Lean 4 `sorry` lemma dependency DAG and emit topological wave ordering."
    )
    parser.add_argument("paths", nargs="+", help="Lean file(s) or directories to scan.")
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit structured JSON schedule (ready_leaves, blocked, waves, critical_path, cycles).",
    )
    parser.add_argument(
        "--fail-on-cycles",
        action="store_true",
        help="Exit with code 1 if any dependency cycle is detected.",
    )
    args = parser.parse_args()

    try:
        report = build_lemma_dag(args.paths)
    except FileNotFoundError as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2), file=sys.stderr)
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(_format_text(report))

    if args.fail_on_cycles and report["has_cycles"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
