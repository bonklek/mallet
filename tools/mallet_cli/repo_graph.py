"""Zero-dependency Codebase Knowledge Graph, impact analysis, and CoALA context packer (`mallet graph`)."""

from __future__ import annotations

import ast
import json
import posixpath
import re
from collections import deque
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .autocritique import _is_test_file
from .git_audit import (
    atomic_write_json,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
)

_EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".go": "go",
    ".rs": "rust",
}

_SKIP_DIRS = frozenset(
    {".git", ".mallet", "__pycache__", "node_modules", ".venv", "venv", "target", "dist", "build"}
)
_PY_SOURCE_ROOTS = ("tools", "src", "lib", "pkg")
_MAX_INDEX_FILE_BYTES = 512 * 1024

_JS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]|require\(\s*['"]([^'"]+)['"]\s*\)"""
)
_JS_SYMBOL_RE = re.compile(
    r"""^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(function|class)\s+([A-Za-z_][A-Za-z0-9_]*)""",
    re.MULTILINE,
)
_GO_SINGLE_IMPORT_RE = re.compile(r'^\s*import\s+(?:[A-Za-z0-9_.]+\s+)?"([^"]+)"', re.MULTILINE)
_GO_BLOCK_IMPORT_RE = re.compile(r"import\s*\((.*?)\)", re.DOTALL)
_GO_QUOTED_RE = re.compile(r'"([^"]+)"')
_GO_FUNC_RE = re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.MULTILINE)
_RUST_MOD_RE = re.compile(r"^\s*(?:pub\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;", re.MULTILINE)
_RUST_USE_RE = re.compile(r"^\s*(?:pub\s+)?use\s+((?:crate|super|self)(?:::[A-Za-z0-9_*{} ,]+)+)\s*;", re.MULTILINE)
_RUST_FN_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
_RUST_TYPE_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _graph_index_path(resolved_state: Path) -> Path:
    return resolved_state / "graph" / "index.json"


def _norm_rel(path_str: str) -> str:
    clean = path_str.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


def _list_indexable_files(root: Path) -> list[str]:
    files: list[str] = []
    if (root / ".git").exists():
        proc = run_git(root, ["ls-files", "-z"], check=False)
        if proc.returncode == 0 and proc.stdout:
            for raw in proc.stdout.split("\0"):
                rel = _norm_rel(raw)
                if not rel:
                    continue
                if Path(rel).suffix.lower() in _EXT_TO_LANG and (root / rel).is_file():
                    files.append(rel)
            return sorted(set(files))

    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in _SKIP_DIRS for part in rel_parts):
            continue
        if path.suffix.lower() in _EXT_TO_LANG:
            files.append(path.relative_to(root).as_posix())
    return sorted(set(files))


def _read_source_text(path: Path) -> str:
    try:
        if path.stat().st_size > _MAX_INDEX_FILE_BYTES:
            return path.read_bytes()[:_MAX_INDEX_FILE_BYTES].decode("utf-8", errors="replace")
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _extract_python_info(text: str) -> tuple[list[str], list[str], list[str], list[tuple[int, str, list[str]]]]:
    """Return (classes, functions, raw_imports, structured_from_imports)."""
    classes: list[str] = []
    functions: list[str] = []
    raw_imports: list[str] = []
    from_imports: list[tuple[int, str, list[str]]] = []

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return classes, functions, raw_imports, from_imports

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node.name)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name:
                    raw_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [alias.name for alias in node.names if alias.name and alias.name != "*"]
            prefix = "." * node.level
            raw_imports.append(f"{prefix}{mod}" if mod else prefix)
            from_imports.append((node.level, mod, names))

    return (
        list(dict.fromkeys(classes)),
        list(dict.fromkeys(functions)),
        list(dict.fromkeys(r for r in raw_imports if r)),
        from_imports,
    )


def _extract_js_ts_info(text: str) -> tuple[list[str], list[str], list[str]]:
    classes: list[str] = []
    functions: list[str] = []
    raw_imports: list[str] = []
    for match in _JS_IMPORT_RE.finditer(text):
        spec = match.group(1) or match.group(2)
        if spec:
            raw_imports.append(spec)
    for match in _JS_SYMBOL_RE.finditer(text):
        kind, name = match.group(1), match.group(2)
        if kind == "class":
            classes.append(name)
        else:
            functions.append(name)
    return list(dict.fromkeys(classes)), list(dict.fromkeys(functions)), list(dict.fromkeys(raw_imports))


def _extract_go_info(text: str) -> tuple[list[str], list[str], list[str]]:
    raw_imports: list[str] = []
    for m in _GO_SINGLE_IMPORT_RE.finditer(text):
        raw_imports.append(m.group(1))
    for blk in _GO_BLOCK_IMPORT_RE.finditer(text):
        for m in _GO_QUOTED_RE.finditer(blk.group(1)):
            raw_imports.append(m.group(1))
    functions = [m.group(1) for m in _GO_FUNC_RE.finditer(text)]
    return [], list(dict.fromkeys(functions)), list(dict.fromkeys(raw_imports))


def _extract_rust_info(text: str) -> tuple[list[str], list[str], list[str]]:
    raw_imports: list[str] = []
    for m in _RUST_MOD_RE.finditer(text):
        raw_imports.append(f"mod::{m.group(1)}")
    for m in _RUST_USE_RE.finditer(text):
        raw_imports.append(m.group(1))
    classes = [m.group(1) for m in _RUST_TYPE_RE.finditer(text)]
    functions = [m.group(1) for m in _RUST_FN_RE.finditer(text)]
    return list(dict.fromkeys(classes)), list(dict.fromkeys(functions)), list(dict.fromkeys(raw_imports))


def _build_python_module_map(py_files: list[str]) -> dict[str, str]:
    mod_map: dict[str, str] = {}

    def _register(mod_name: str, rel_path: str) -> None:
        if mod_name and mod_name not in mod_map:
            mod_map[mod_name] = rel_path

    for rel in py_files:
        p = Path(rel)
        parts = list(p.parts)
        if parts[-1] == "__init__.py":
            mod_parts = parts[:-1]
        else:
            mod_parts = [*parts[:-1], p.stem]

        if mod_parts:
            _register(".".join(mod_parts), rel)
            if mod_parts[0] in _PY_SOURCE_ROOTS and len(mod_parts) >= 2:
                _register(".".join(mod_parts[1:]), rel)
            elif len(mod_parts) >= 3 and mod_parts[1] == "src":
                _register(".".join(mod_parts[2:]), rel)
    return mod_map


def _resolve_python_imports(
    rel: str,
    raw_imports: list[str],
    from_imports: list[tuple[int, str, list[str]]],
    py_mod_map: dict[str, str],
    all_files_set: set[str],
) -> list[str]:
    resolved: list[str] = []
    seen: set[str] = set()

    def _add(target: str | None) -> None:
        if target and target != rel and target in all_files_set and target not in seen:
            seen.add(target)
            resolved.append(target)

    def _lookup_dotted(mod_name: str) -> str | None:
        cur = mod_name
        while cur:
            if cur in py_mod_map:
                return py_mod_map[cur]
            if "." not in cur:
                break
            cur = cur.rsplit(".", 1)[0]
        return None

    for spec in raw_imports:
        if spec.startswith("."):
            continue
        _add(_lookup_dotted(spec))

    rel_dir = posixpath.dirname(rel)
    for level, mod, names in from_imports:
        if level > 0:
            base_dir = rel_dir
            for _ in range(level - 1):
                base_dir = posixpath.dirname(base_dir)
            rel_mod_path = mod.replace(".", "/") if mod else ""
            candidates: list[str] = []
            if rel_mod_path:
                base = posixpath.normpath(posixpath.join(base_dir, rel_mod_path)) if base_dir else rel_mod_path
                candidates.extend([f"{base}.py", f"{base}/__init__.py"])
                for name in names:
                    candidates.append(f"{base}/{name}.py")
            else:
                for name in names:
                    base = posixpath.normpath(posixpath.join(base_dir, name)) if base_dir else name
                    candidates.extend([f"{base}.py", f"{base}/__init__.py"])
            for cand in candidates:
                _add(_norm_rel(cand))
        else:
            if mod:
                _add(_lookup_dotted(mod))
                for name in names:
                    _add(_lookup_dotted(f"{mod}.{name}"))

    return sorted(resolved)


def _resolve_js_ts_imports(rel: str, raw_imports: list[str], all_files_set: set[str]) -> list[str]:
    rel_dir = posixpath.dirname(rel)
    resolved: list[str] = []
    seen: set[str] = set()
    exts = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", "/index.ts", "/index.tsx", "/index.js")

    for spec in raw_imports:
        if not spec.startswith("."):
            continue
        base = posixpath.normpath(posixpath.join(rel_dir, spec))
        if base.startswith(".."):
            continue
        for ext in exts:
            cand = _norm_rel(base + ext)
            if cand != rel and cand in all_files_set and cand not in seen:
                seen.add(cand)
                resolved.append(cand)
                break
    return sorted(resolved)


def _resolve_go_rust_imports(rel: str, lang: str, raw_imports: list[str], all_files_set: set[str]) -> list[str]:
    rel_dir = posixpath.dirname(rel)
    resolved: list[str] = []
    seen: set[str] = set()

    if lang == "rust":
        for spec in raw_imports:
            if spec.startswith("mod::"):
                mod_name = spec[5:]
                for cand in (
                    posixpath.normpath(posixpath.join(rel_dir, f"{mod_name}.rs")),
                    posixpath.normpath(posixpath.join(rel_dir, mod_name, "mod.rs")),
                ):
                    c = _norm_rel(cand)
                    if c != rel and c in all_files_set and c not in seen:
                        seen.add(c)
                        resolved.append(c)
            elif spec.startswith("crate::"):
                seg = spec.split("::")[1].split("{")[0].strip()
                for f in all_files_set:
                    if f != rel and f.endswith(f"/{seg}.rs") or f == f"{seg}.rs":
                        if f not in seen:
                            seen.add(f)
                            resolved.append(f)
    elif lang == "go":
        for spec in raw_imports:
            tail = spec.rsplit("/", 1)[-1]
            for f in all_files_set:
                if f != rel and f.endswith(".go") and posixpath.dirname(f).endswith(tail):
                    if f not in seen:
                        seen.add(f)
                        resolved.append(f)
    return sorted(resolved)


def _base_stem(rel: str) -> str:
    name = Path(rel).name.lower()
    for suffix in (
        ".test.ts",
        ".test.tsx",
        ".test.js",
        ".test.jsx",
        ".spec.ts",
        ".spec.tsx",
        ".spec.js",
        ".spec.jsx",
        "_test.py",
        "_test.go",
        "_test.rs",
    ):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    stem = Path(rel).stem.lower()
    if stem.startswith("test_"):
        return stem[5:]
    return stem


def build_repo_graph(
    repo: Path | None = None,
    *,
    state_dir: Path | None = None,
    write: bool = True,
) -> dict[str, Any]:
    """Index intra-repo imports, symbols, and test reachability into <state_dir>/graph/index.json."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    files = _list_indexable_files(root)
    all_files_set = set(files)
    py_mod_map = _build_python_module_map([f for f in files if f.endswith(".py")])

    nodes: dict[str, dict[str, Any]] = {}
    py_from_map: dict[str, list[tuple[int, str, list[str]]]] = {}
    total_lines = 0

    for rel in files:
        lang = _EXT_TO_LANG[Path(rel).suffix.lower()]
        text = _read_source_text(root / rel)
        line_count = len(text.splitlines()) if text else 0
        total_lines += line_count

        if lang == "python":
            classes, functions, raw_imports, from_imports = _extract_python_info(text)
            py_from_map[rel] = from_imports
        elif lang in ("typescript", "javascript"):
            classes, functions, raw_imports = _extract_js_ts_info(text)
        elif lang == "go":
            classes, functions, raw_imports = _extract_go_info(text)
        else:
            classes, functions, raw_imports = _extract_rust_info(text)

        nodes[rel] = {
            "path": rel,
            "language": lang,
            "is_test": _is_test_file(rel),
            "line_count": line_count,
            "classes": classes,
            "functions": functions,
            "raw_imports": raw_imports,
            "imports": [],
            "imported_by": [],
            "related_tests": [],
        }

    # Resolve intra-repo directed edges
    edge_count = 0
    for rel, node in nodes.items():
        lang = node["language"]
        if lang == "python":
            targets = _resolve_python_imports(
                rel, node["raw_imports"], py_from_map.get(rel, []), py_mod_map, all_files_set
            )
        elif lang in ("typescript", "javascript"):
            targets = _resolve_js_ts_imports(rel, node["raw_imports"], all_files_set)
        else:
            targets = _resolve_go_rust_imports(rel, lang, node["raw_imports"], all_files_set)

        node["imports"] = targets
        edge_count += len(targets)
        for target in targets:
            nodes[target]["imported_by"].append(rel)

    for node in nodes.values():
        node["imported_by"] = sorted(set(node["imported_by"]))

    # Map related tests via 2-hop reverse import reachability + stem matching
    test_by_stem: dict[str, list[str]] = {}
    for rel, node in nodes.items():
        if node["is_test"]:
            stem = _base_stem(rel)
            if stem and stem != "__init__":
                test_by_stem.setdefault(stem, []).append(rel)

    for rel, node in nodes.items():
        if node["is_test"]:
            continue
        related: set[str] = set()
        # 2-hop reverse BFS for test files
        queue: deque[tuple[str, int]] = deque([(rel, 0)])
        visited = {rel}
        while queue:
            cur, depth = queue.popleft()
            if depth >= 2:
                continue
            for importer in nodes[cur]["imported_by"]:
                if importer in visited:
                    continue
                visited.add(importer)
                if nodes[importer]["is_test"]:
                    related.add(importer)
                else:
                    queue.append((importer, depth + 1))

        stem = _base_stem(rel)
        if stem and stem != "__init__":
            related.update(test_by_stem.get(stem, []))
        node["related_tests"] = sorted(related)

    graph: dict[str, Any] = {
        "version": MALLET_VERSION,
        "generated_at": utc_now_iso(),
        "repo": ".",
        "file_count": len(nodes),
        "edge_count": edge_count,
        "total_lines": total_lines,
        "nodes": nodes,
    }

    if write:
        idx_path = _graph_index_path(resolved_state)
        with state_lock(resolved_state, "repo-graph"):
            atomic_write_json(idx_path, graph)

    return graph


def _load_or_build_graph(root: Path, resolved_state: Path) -> dict[str, Any]:
    idx_path = _graph_index_path(resolved_state)
    if idx_path.is_file():
        try:
            raw = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("nodes"), dict):
                return raw
        except (json.JSONDecodeError, OSError):
            pass
    return build_repo_graph(root, state_dir=resolved_state, write=False)


def compute_graph_impact(
    repo: Path | None = None,
    *,
    files: list[str],
    max_depth: int = 3,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Traverse reverse-dependency edges up to max_depth and propose contract_dependencies rules."""
    if not isinstance(files, list) or not files or not all(isinstance(f, str) and f.strip() for f in files):
        raise ValueError("files must be a non-empty list of file path strings.")
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or max_depth < 1:
        raise ValueError(f"max_depth must be an integer >= 1, got {max_depth!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    graph = _load_or_build_graph(root, resolved_state)
    nodes: dict[str, dict[str, Any]] = graph.get("nodes", {})

    seed_files = list(dict.fromkeys(_norm_rel(f) for f in files))
    seed_set = set(seed_files)

    impacted_all: set[str] = set()
    impacted_tests: set[str] = set()
    traversed_edges = 0
    suggested_contract_rules: list[dict[str, Any]] = []

    for seed in seed_files:
        if seed not in nodes:
            continue
        impacted_tests.update(nodes[seed].get("related_tests", []))
        seed_non_test_deps: set[str] = set()
        queue: deque[tuple[str, int]] = deque([(seed, 0)])
        visited = {seed}

        while queue:
            cur, depth = queue.popleft()
            if depth >= max_depth:
                continue
            for importer in nodes.get(cur, {}).get("imported_by", []):
                traversed_edges += 1
                if importer in visited:
                    continue
                visited.add(importer)
                if importer not in seed_set:
                    impacted_all.add(importer)
                    if nodes.get(importer, {}).get("is_test"):
                        impacted_tests.add(importer)
                    else:
                        seed_non_test_deps.add(importer)
                queue.append((importer, depth + 1))

        if len(seed_non_test_deps) >= 2:
            slug = _SLUG_RE.sub("-", Path(seed).stem.lower()).strip("-") or "module"
            suggested_contract_rules.append(
                {
                    "name": f"graph-{slug}-dependents",
                    "contracts": [seed],
                    "dependents": sorted(seed_non_test_deps)[:10],
                    "lenses": ["architecture", "bug-audit"],
                }
            )

    return {
        "repo": str(root),
        "seed_files": seed_files,
        "max_depth": max_depth,
        "impacted_files": sorted(impacted_all),
        "impacted_tests": sorted(impacted_tests),
        "suggested_contract_rules": suggested_contract_rules,
        "edge_count": traversed_edges,
    }


_SIG_LINE_RE = re.compile(r"^(?:async\s+def|def|class)\s+[A-Za-z][A-Za-z0-9_]*|^__all__\s*=")


def _pack_target_lines(all_lines: list[str], cap: int, is_hub: bool) -> list[str]:
    if len(all_lines) <= cap or not is_hub or cap <= 3:
        return all_lines[:cap]
    tail_sigs = [ln.rstrip() for ln in all_lines[cap:] if _SIG_LINE_RE.match(ln)]
    if not tail_sigs:
        return all_lines[:cap]
    kept = tail_sigs[: min(len(tail_sigs), max(2, cap // 2))]
    head_len = max(1, cap - 1 - len(kept))
    return [*all_lines[:head_len], "# ... [hub signatures preserved]", *kept][:cap]


def _make_symbol_summary_lines(rel: str, node: dict[str, Any], max_lines: int) -> list[str]:
    if max_lines <= 0:
        return []
    classes = node.get("classes") or []
    funcs = node.get("functions") or []
    if max_lines == 1:
        parts = [f"# {rel}"]
        if classes:
            parts.append("classes=" + ",".join(classes[:6]))
        if funcs:
            parts.append("funcs=" + ",".join(funcs[:8]))
        return [" | ".join(parts)]
    lines = [f"# {rel} ({node.get('language', 'unknown')}, {node.get('line_count', 0)} lines)"]
    if classes and len(lines) < max_lines:
        lines.append("classes: " + ", ".join(classes[:12]))
    if funcs and len(lines) < max_lines:
        lines.append("functions: " + ", ".join(funcs[:16]))
    return lines[:max_lines]


def _safe_query_episodic_warnings(root: Path, paths: list[str], resolved_state: Path) -> list[dict[str, Any]]:
    try:
        from . import episodic_memory

        fn = getattr(episodic_memory, "query_episodic_warnings", None)
        if callable(fn):
            res = fn(root, paths=paths, state_dir=resolved_state)
            return res if isinstance(res, list) else []
    except Exception:
        return []
    return []


def pack_graph_context(
    repo: Path | None = None,
    *,
    target: str,
    budget_lines: int = 200,
    state_dir: Path | None = None,
    exclude_split: str | None = None,
    exclude_paths: set[str] | None = None,
) -> dict[str, Any]:
    """Pack a minimal CoALA working-memory context slice for target + 1-hop imports/importers within budget_lines."""
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target must be a non-empty file path string.")
    if isinstance(budget_lines, bool) or not isinstance(budget_lines, int) or budget_lines < 1:
        raise ValueError(f"budget_lines must be an integer >= 1, got {budget_lines!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    from .git_audit import _resolve_excluded_paths
    heldout = _resolve_excluded_paths(root, exclude_split, exclude_paths, resolved_state)
    graph = _load_or_build_graph(root, resolved_state)
    nodes: dict[str, dict[str, Any]] = graph.get("nodes", {})

    norm_target = _norm_rel(target)
    if norm_target in heldout:
        raise ValueError(f"Target file '{norm_target}' belongs to excluded held-out split.")
    full_target = root / norm_target
    if norm_target not in nodes and not full_target.is_file():
        raise FileNotFoundError(f"Target file not found in repository graph or worktree: {norm_target}")

    target_node = nodes.get(
        norm_target,
        {"path": norm_target, "language": "unknown", "line_count": 0, "classes": [], "functions": [], "imports": [], "imported_by": []},
    )
    target_text = _read_source_text(full_target) if full_target.is_file() else ""
    target_all_lines = target_text.splitlines()
    total_repo_lines = max(int(graph.get("total_lines", 0)), len(target_all_lines))

    slices: list[dict[str, Any]] = []
    remaining = budget_lines

    # 1. Target file slice (hub-aware: reserve 45% for 1-hop neighbors on hubs, else 35%)
    raw_imports = list(target_node.get("imports", []))
    raw_importers = list(target_node.get("imported_by", []))
    excluded_heldout = {p for p in (*raw_imports, *raw_importers) if p in heldout}
    direct_imports = [p for p in raw_imports if p not in heldout]
    direct_importers = [p for p in raw_importers if p not in heldout]
    has_neighbors = bool(direct_imports or direct_importers)
    is_hub = len(direct_importers) >= 3
    pct = 55 if is_hub else 65
    target_cap = max(1, (budget_lines * pct) // 100) if has_neighbors and budget_lines >= 10 else budget_lines
    target_take = min(remaining, target_cap, max(1, len(target_all_lines)))
    target_excerpt_lines = _pack_target_lines(target_all_lines, target_take, is_hub)
    slices.append({
        "path": norm_target, "role": "target", "line_count": len(target_excerpt_lines),
        "symbols": {"classes": list(target_node.get("classes", [])), "functions": list(target_node.get("functions", []))},
        "excerpt": "\n".join(target_excerpt_lines),
    })
    remaining -= len(target_excerpt_lines)

    # 2. 1-hop direct imports & importers (adaptive per-neighbor line cap prevents hub importer truncation)
    neighbors = [("import", p) for p in direct_imports] + [("imported_by", p) for p in direct_importers]
    for idx, (role, npath) in enumerate(neighbors):
        if remaining <= 0:
            break
        imp_node = nodes.get(npath)
        if not imp_node:
            continue
        per_cap = max(1, min(3, remaining // max(1, len(neighbors) - idx)))
        summary_lines = _make_symbol_summary_lines(npath, imp_node, per_cap)
        if not summary_lines:
            continue
        slices.append({
            "path": npath, "role": role, "line_count": len(summary_lines),
            "symbols": {"classes": list(imp_node.get("classes", [])), "functions": list(imp_node.get("functions", []))},
            "excerpt": "\n".join(summary_lines),
        })
        remaining -= len(summary_lines)

    used_lines = sum(s["line_count"] for s in slices)
    reduction_pct = round(((total_repo_lines - used_lines) / total_repo_lines) * 100.0, 2) if total_repo_lines > 0 else 0.0
    episodic_warnings = _safe_query_episodic_warnings(root, [norm_target, *direct_imports, *direct_importers], resolved_state)
    return {
        "repo": str(root), "target": norm_target, "budget_lines": budget_lines, "used_lines": used_lines,
        "total_repo_lines": total_repo_lines, "reduction_pct": reduction_pct, "hub_aware": is_hub,
        "excluded_heldout_count": len(excluded_heldout), "slices": slices, "episodic_warnings": episodic_warnings,
    }


pack_context = pack_graph_context
