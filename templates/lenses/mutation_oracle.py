#!/usr/bin/env python3
"""Zero-dependency Python 3.11+ stdlib AST mutation-testing oracle (`mutation-test` lens).

Safely evaluates test-suite assertion strength without mutating the working tree:
creates a symlink-overlay temp workspace with a single mutable copy of `--target`,
applies one AST mutation at a time, runs `--test-cmd`, and reports kill rate & survivors.
"""

from __future__ import annotations

import argparse
import ast
import copy
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SKIP_OVERLAY_DIRS = frozenset({".git", "__pycache__", ".mypy_cache", ".pytest_cache"})

_CMP_MUTATIONS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str]] = {
    ast.Eq: (ast.NotEq, "== -> !="),
    ast.NotEq: (ast.Eq, "!= -> =="),
    ast.Lt: (ast.LtE, "< -> <="),
    ast.LtE: (ast.Lt, "<= -> <"),
    ast.Gt: (ast.GtE, "> -> >="),
    ast.GtE: (ast.Gt, ">= -> >"),
}

_BOOL_MUTATIONS: dict[type[ast.boolop], tuple[type[ast.boolop], str]] = {
    ast.And: (ast.Or, "and -> or"),
    ast.Or: (ast.And, "or -> and"),
}

_ARITH_MUTATIONS: dict[type[ast.operator], tuple[type[ast.operator], str]] = {
    ast.Add: (ast.Sub, "+ -> -"),
    ast.Sub: (ast.Add, "- -> +"),
}


@dataclass(frozen=True)
class MutantSite:
    site_index: int
    line: int
    col: int
    operator: str
    description: str


def _collect_mutant_sites(tree: ast.AST) -> list[MutantSite]:
    """Collect deterministic AST mutation sites in pre-order traversal."""
    sites: list[MutantSite] = []
    idx = 0

    class _Collector(ast.NodeVisitor):
        def _record(self, node: ast.AST, operator: str, desc: str) -> None:
            nonlocal idx
            sites.append(
                MutantSite(
                    site_index=idx,
                    line=int(getattr(node, "lineno", 0)),
                    col=int(getattr(node, "col_offset", 0)),
                    operator=operator,
                    description=desc,
                )
            )
            idx += 1

        def visit_Compare(self, node: ast.Compare) -> None:
            if len(node.ops) == 1:
                op_type = type(node.ops[0])
                if op_type in _CMP_MUTATIONS:
                    self._record(node, "compare_op", _CMP_MUTATIONS[op_type][1])
            self.generic_visit(node)

        def visit_BoolOp(self, node: ast.BoolOp) -> None:
            op_type = type(node.op)
            if op_type in _BOOL_MUTATIONS:
                self._record(node, "bool_op", _BOOL_MUTATIONS[op_type][1])
            self.generic_visit(node)

        def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
            if isinstance(node.op, ast.Not):
                self._record(node, "unary_not", "remove unary not")
            self.generic_visit(node)

        def visit_Constant(self, node: ast.Constant) -> None:
            if type(node.value) is bool:
                desc = "True -> False" if node.value else "False -> True"
                self._record(node, "bool_const", desc)
            self.generic_visit(node)

        def visit_BinOp(self, node: ast.BinOp) -> None:
            op_type = type(node.op)
            if op_type in _ARITH_MUTATIONS:
                self._record(node, "arith_op", _ARITH_MUTATIONS[op_type][1])
            self.generic_visit(node)

    _Collector().visit(tree)
    return sites


def _apply_mutant(tree: ast.AST, target_site_index: int) -> str:
    """Return unparsed Python source with exactly one mutation applied."""
    cloned = copy.deepcopy(tree)
    idx = 0

    class _Mutator(ast.NodeTransformer):
        def _is_hit(self) -> bool:
            nonlocal idx
            hit = idx == target_site_index
            idx += 1
            return hit

        def visit_Compare(self, node: ast.Compare) -> ast.AST:
            if len(node.ops) == 1 and type(node.ops[0]) in _CMP_MUTATIONS:
                if self._is_hit():
                    new_cls = _CMP_MUTATIONS[type(node.ops[0])][0]
                    node.ops = [new_cls()]
                    return node
            return self.generic_visit(node)

        def visit_BoolOp(self, node: ast.BoolOp) -> ast.AST:
            if type(node.op) in _BOOL_MUTATIONS:
                if self._is_hit():
                    node.op = _BOOL_MUTATIONS[type(node.op)][0]()
                    return node
            return self.generic_visit(node)

        def visit_UnaryOp(self, node: ast.UnaryOp) -> ast.AST:
            if isinstance(node.op, ast.Not):
                if self._is_hit():
                    return ast.copy_location(node.operand, node)
            return self.generic_visit(node)

        def visit_Constant(self, node: ast.Constant) -> ast.AST:
            if type(node.value) is bool:
                if self._is_hit():
                    return ast.copy_location(ast.Constant(value=not node.value), node)
            return self.generic_visit(node)

        def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
            if type(node.op) in _ARITH_MUTATIONS:
                if self._is_hit():
                    node.op = _ARITH_MUTATIONS[type(node.op)][0]()
                    return node
            return self.generic_visit(node)

    mutated = _Mutator().visit(cloned)
    ast.fix_missing_locations(mutated)
    return ast.unparse(mutated) + "\n"


def _select_sites(sites: list[MutantSite], max_mutants: int) -> list[MutantSite]:
    if max_mutants <= 0 or len(sites) <= max_mutants:
        return list(sites)
    # Deterministic even stride across the file so late functions are covered too.
    step = len(sites) / max_mutants
    selected: list[MutantSite] = []
    seen: set[int] = set()
    for i in range(max_mutants):
        pos = min(len(sites) - 1, int(i * step))
        if pos not in seen:
            seen.add(pos)
            selected.append(sites[pos])
    return selected


def _build_shadow_workspace(repo_root: Path, target_rel: Path, tmp_root: Path) -> Path:
    """Create a fast symlink-overlay copy of repo_root with a real mutable copy of target_rel."""
    parts = target_rel.parts
    cur_src = repo_root
    cur_dst = tmp_root
    cur_dst.mkdir(parents=True, exist_ok=True)

    for depth, part in enumerate(parts):
        is_leaf = depth == len(parts) - 1
        for entry in cur_src.iterdir():
            name = entry.name
            if name in _SKIP_OVERLAY_DIRS or name == part:
                continue
            dst_entry = cur_dst / name
            if not dst_entry.exists() and not dst_entry.is_symlink():
                os.symlink(entry, dst_entry)
        next_src = cur_src / part
        next_dst = cur_dst / part
        if is_leaf:
            next_dst.write_text(next_src.read_text(encoding="utf-8"), encoding="utf-8")
            return next_dst
        next_dst.mkdir(parents=True, exist_ok=True)
        cur_src = next_src
        cur_dst = next_dst

    raise ValueError(f"Invalid target path: {target_rel}")


_SITECUSTOMIZE_SRC = """import importlib.machinery
import importlib.util
import os
import sys

_ORIGIN = os.environ.get("MALLET_MUT_ORIGIN", "")
_SHADOW = os.environ.get("MALLET_MUT_SHADOW", "")


class _MalletMutFinder:
    def find_spec(self, fullname, path=None, target=None):
        if not _ORIGIN or not _SHADOW:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is None or not getattr(spec, "origin", None):
            return None
        try:
            if os.path.realpath(spec.origin) == _ORIGIN:
                locs = spec.submodule_search_locations
                return importlib.util.spec_from_file_location(
                    fullname, _SHADOW, submodule_search_locations=locs
                )
        except OSError:
            return None
        return None


if _ORIGIN and _SHADOW:
    sys.meta_path.insert(0, _MalletMutFinder())
"""


def _run_test_cmd(
    test_cmd: str,
    cwd: Path,
    shadow_target: Path,
    origin_target: Path,
    hook_dir: Path,
    timeout: int,
) -> str:
    """Execute test_cmd in shadow workspace with import-hook redirection; return status."""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MALLET_MUT_ORIGIN"] = os.path.realpath(str(origin_target))
    env["MALLET_MUT_SHADOW"] = str(shadow_target)
    extra_paths = [str(hook_dir), str(cwd), str(shadow_target.parent)]
    existing_pp = env.get("PYTHONPATH", "")
    if existing_pp:
        extra_paths.append(existing_pp)
    env["PYTHONPATH"] = os.pathsep.join(extra_paths)

    try:
        proc = subprocess.run(
            test_cmd,
            shell=True,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return "timeout"
    return "passed" if proc.returncode == 0 else "failed"


def run_mutation_oracle(
    *,
    repo: Path,
    target: Path,
    test_cmd: str,
    max_mutants: int = 25,
    timeout: int = 10,
    min_score: float = 0.70,
) -> dict[str, Any]:
    """Run AST mutation testing on target inside an isolated temp workspace."""
    repo_root = repo.resolve()
    target_abs = target.resolve() if target.is_absolute() else (repo_root / target).resolve()
    if not target_abs.is_file():
        raise FileNotFoundError(f"Target file not found: {target}")
    try:
        target_rel = target_abs.relative_to(repo_root)
    except ValueError as exc:
        raise ValueError("Target file must reside inside --repo.") from exc

    source_text = target_abs.read_text(encoding="utf-8")
    tree = ast.parse(source_text, filename=target_rel.as_posix())
    all_sites = _collect_mutant_sites(tree)
    selected = _select_sites(all_sites, max_mutants)

    with tempfile.TemporaryDirectory(prefix="mallet-mut-") as td:
        tmp_repo = Path(td) / "workspace"
        hook_dir = Path(td) / "hook"
        hook_dir.mkdir(parents=True, exist_ok=True)
        (hook_dir / "sitecustomize.py").write_text(_SITECUSTOMIZE_SRC, encoding="utf-8")
        shadow_target = _build_shadow_workspace(repo_root, target_rel, tmp_repo)

        baseline = _run_test_cmd(test_cmd, tmp_repo, shadow_target, target_abs, hook_dir, timeout)
        if baseline != "passed":
            return {
                "repo": ".",
                "target": target_rel.as_posix(),
                "test_cmd": test_cmd,
                "baseline_ok": False,
                "baseline_status": baseline,
                "total_candidates": len(all_sites),
                "total_mutants": 0,
                "killed": 0,
                "survived": 0,
                "timeout": 0,
                "mutation_score": 0.0,
                "min_score": min_score,
                "meets_min_score": False,
                "survivors": [],
            }

        killed = 0
        survived = 0
        timed_out = 0
        survivors: list[dict[str, Any]] = []

        for run_idx, site in enumerate(selected, start=1):
            mutated_src = _apply_mutant(tree, site.site_index)
            shadow_target.write_text(mutated_src, encoding="utf-8")
            outcome = _run_test_cmd(test_cmd, tmp_repo, shadow_target, target_abs, hook_dir, timeout)
            if outcome == "failed":
                killed += 1
            elif outcome == "timeout":
                timed_out += 1
            else:
                survived += 1
                survivors.append(
                    {
                        "id": f"M{run_idx}",
                        "line": site.line,
                        "operator": site.operator,
                        "description": site.description,
                    }
                )
        # Restore shadow copy cleanly (temp dir is deleted on exit regardless)
        shadow_target.write_text(source_text, encoding="utf-8")

    total = len(selected)
    score = round((killed + timed_out) / total, 4) if total > 0 else 1.0
    return {
        "repo": ".",
        "target": target_rel.as_posix(),
        "test_cmd": test_cmd,
        "baseline_ok": True,
        "total_candidates": len(all_sites),
        "total_mutants": total,
        "killed": killed,
        "survived": survived,
        "timeout": timed_out,
        "mutation_score": score,
        "min_score": min_score,
        "meets_min_score": score >= min_score,
        "survivors": survivors,
    }


def _render_text(res: dict[str, Any]) -> str:
    if not res.get("baseline_ok"):
        return (
            f"Mutation Oracle ({res['target']}): BASELINE FAILED ({res.get('baseline_status')})\n"
            f"  test_cmd: {res['test_cmd']}"
        )
    pct = res["mutation_score"] * 100.0
    lines = [
        f"Mutation Oracle ({res['target']}): score={res['mutation_score']:.4f} ({pct:.1f}%)",
        f"  mutants={res['total_mutants']} (candidates={res['total_candidates']}), "
        f"killed={res['killed']}, survived={res['survived']}, timeout={res['timeout']}",
    ]
    for s in res.get("survivors") or []:
        lines.append(f"  SURVIVED {s['id']} line {s['line']} [{s['operator']}]: {s['description']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Zero-dependency stdlib AST mutation-testing oracle.")
    p.add_argument("--target", type=Path, required=True, help="Target Python source file (repo-relative or absolute).")
    p.add_argument("--test-cmd", required=True, help="Shell command to execute target test suite.")
    p.add_argument("--repo", type=Path, default=Path("."), help="Repository root (default: .).")
    p.add_argument("--max-mutants", type=int, default=25, help="Maximum mutants to evaluate (default: 25).")
    p.add_argument("--timeout", type=int, default=10, help="Per-mutant test timeout in seconds (default: 10).")
    p.add_argument("--min-score", type=float, default=0.70, help="Advisory minimum score threshold (default: 0.70).")
    p.add_argument("--fail-below", type=float, default=None, help="Exit non-zero if mutation_score < SCORE.")
    p.add_argument("--format", choices=("text", "json"), default="text", help="Output format (text|json).")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_mutants < 1:
        print("ERROR: --max-mutants must be >= 1", file=sys.stderr)
        return 2
    if args.timeout < 1:
        print("ERROR: --timeout must be >= 1", file=sys.stderr)
        return 2
    try:
        res = run_mutation_oracle(
            repo=args.repo,
            target=args.target,
            test_cmd=args.test_cmd,
            max_mutants=args.max_mutants,
            timeout=args.timeout,
            min_score=args.min_score,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(res, indent=2))
    else:
        print(_render_text(res))

    if not res.get("baseline_ok"):
        return 2
    if args.fail_below is not None and res["mutation_score"] < args.fail_below:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
