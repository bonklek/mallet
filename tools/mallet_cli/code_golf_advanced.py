"""Code Golf v2 advanced engine: exhaustive DEFLATE/bz2/lzma sweep, structural AST transforms, entropy renaming, breakdown, and cross-task archive."""

from __future__ import annotations

import ast
import builtins
import bz2
import io
import json
import keyword
import lzma
import tokenize
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from . import MALLET_VERSION
from .git_audit import (
    atomic_write_json,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)

_BUILTIN_NAMES: frozenset[str] = frozenset(dir(builtins)) | frozenset(keyword.kwlist)
_DYNAMIC_LOOKUP_CALLS: frozenset[str] = frozenset({"eval", "exec", "locals", "globals", "vars"})
_ZLIB_STRATEGIES: tuple[tuple[str, int], ...] = (
    ("default", zlib.Z_DEFAULT_STRATEGY),
    ("filtered", zlib.Z_FILTERED),
    ("huffman", zlib.Z_HUFFMAN_ONLY),
    ("rle", zlib.Z_RLE),
    ("fixed", zlib.Z_FIXED),
)
_DELIMITERS: tuple[bytes, ...] = (b"'", b'"', b"'''", b'"""')


def _escape_latin1_literal(data: bytes, delim: bytes) -> bytes:
    """Escape raw bytes into a valid PEP-263 Latin-1 Python string literal for `delim`."""
    is_triple = len(delim) == 3
    qbyte = delim[0]
    qchar = bytes((qbyte,))
    out = bytearray()
    for b in data:
        if b == 0x5C:
            out.extend(b"\\\\")
        elif b == 0x0D:
            out.extend(b"\\r")
        elif b == 0x00:
            out.extend(b"\\x00")
        elif b == 0x0A and not is_triple:
            out.extend(b"\\n")
        elif b == qbyte and not is_triple:
            out.extend(b"\\" + qchar)
        else:
            out.append(b)
    res = bytes(out)
    if is_triple:
        # Break any accidental triple-quote sequence inside triple-quoted body
        while delim in res:
            res = res.replace(delim, qchar + qchar + b"\\" + qchar)
        if res.endswith(qchar):
            res = res[:-1] + b"\\" + qchar
    return delim + res + delim


def _build_stub(mod: str, lit: bytes, wbits: Optional[int]) -> bytes:
    warg = f",{wbits}".encode("ascii") if wbits is not None else b""
    return b"#coding:L1\nimport " + mod.encode("ascii") + b";exec(" + mod.encode("ascii") + b".decompress(bytes(" + lit + b",'L1')" + warg + b"))"


def compress_best_python_wrapper(source_bytes: bytes) -> dict[str, Any]:
    """Sweep zlib strategies x wbits x memLevel x delimiters (+ optional zopfli, bz2, lzma) for shortest executable stub."""
    candidates: list[tuple[str, bytes, Optional[int], str]] = []
    seen_payloads: set[tuple[str, Optional[int], bytes]] = set()

    def _add(method: str, payload: bytes, wbits: Optional[int], mod: str) -> None:
        key = (mod, wbits, payload)
        if key not in seen_payloads:
            seen_payloads.add(key)
            candidates.append((method, payload, wbits, mod))

    for sname, strat in _ZLIB_STRATEGIES:
        for wbits in (-9, -15):
            for mem in (8, 9):
                try:
                    cobj = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=wbits, memLevel=mem, strategy=strat)
                    raw = cobj.compress(source_bytes) + cobj.flush()
                    _add(f"zlib:{sname}:w{wbits}:m{mem}", raw, wbits, "zlib")
                except zlib.error:
                    continue

    # Optional zopfli support (zero required deps)
    try:
        import zopfli.zlib as _zopfli_zlib  # type: ignore[import-not-found]

        zraw = _zopfli_zlib.compress(source_bytes)
        if isinstance(zraw, bytes) and len(zraw) > 6:
            _add("zopfli:w-15", zraw[2:-4], -15, "zlib")
    except Exception:
        pass

    if len(source_bytes) >= 400:
        _add("bz2:9", bz2.compress(source_bytes, compresslevel=9), None, "bz2")
        _add("lzma", lzma.compress(source_bytes), None, "lzma")

    best_bytes: Optional[bytes] = None
    best_meta: dict[str, Any] = {}

    for method, payload, wbits, mod in candidates:
        for delim in _DELIMITERS:
            lit = _escape_latin1_literal(payload, delim)
            stub = _build_stub(mod, lit, wbits)
            if best_bytes is not None and len(stub) >= len(best_bytes):
                continue
            try:
                compile(stub, "<golf_stub>", "exec")
            except SyntaxError:
                continue
            best_bytes = stub
            best_meta = {
                "wrapped_bytes": stub,
                "byte_len": len(stub),
                "method": method,
                "delimiter": delim.decode("ascii"),
                "wbits": wbits,
            }

    if best_bytes is None:
        raise RuntimeError("Failed to synthesize a valid compressed Python wrapper.")
    return best_meta


def _tree_references_doc(tree: ast.AST) -> bool:
    return any(
        (isinstance(n, ast.Name) and n.id == "__doc__") or (isinstance(n, ast.Attribute) and n.attr == "__doc__")
        for n in ast.walk(tree)
    )


class _StructuralGolfTransformer(ast.NodeTransformer):
    def __init__(self, keep_docstrings: bool) -> None:
        self.keep_docstrings = keep_docstrings

    def _strip_doc(self, body: list[ast.stmt]) -> list[ast.stmt]:
        if self.keep_docstrings:
            return body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            return body[1:] or [ast.Pass()]
        return body

    def visit_Module(self, node: ast.Module) -> ast.AST:
        self.generic_visit(node)
        node.body = self._strip_doc(node.body)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        self.generic_visit(node)
        node.body = self._strip_doc(node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.generic_visit(node)
        node.returns = None
        for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
            a.annotation = None
        if node.args.vararg:
            node.args.vararg.annotation = None
        if node.args.kwarg:
            node.args.kwarg.annotation = None
        node.body = self._strip_doc(node.body)

        # Single-statement `def f(args): return expr` -> `f = lambda args: expr`
        if (
            not node.decorator_list
            and len(node.body) == 1
            and isinstance(node.body[0], ast.Return)
            and node.body[0].value is not None
        ):
            ret_val = node.body[0].value
            has_disallowed = any(isinstance(sub, (ast.Yield, ast.YieldFrom, ast.Await)) for sub in ast.walk(ret_val))
            if not has_disallowed:
                lam = ast.Lambda(args=node.args, body=ret_val)
                assign = ast.Assign(targets=[ast.Name(id=node.name, ctx=ast.Store())], value=lam)
                return ast.copy_location(assign, node)
        return node

    def visit_If(self, node: ast.If) -> ast.AST:
        self.generic_visit(node)
        if len(node.body) == 1 and len(node.orelse) == 1:
            b0, e0 = node.body[0], node.orelse[0]
            if (
                isinstance(b0, ast.Assign)
                and isinstance(e0, ast.Assign)
                and len(b0.targets) == 1
                and len(e0.targets) == 1
                and isinstance(b0.targets[0], ast.Name)
                and isinstance(e0.targets[0], ast.Name)
                and b0.targets[0].id == e0.targets[0].id
            ):
                ternary = ast.IfExp(test=node.test, body=b0.value, orelse=e0.value)
                assign = ast.Assign(targets=[ast.Name(id=b0.targets[0].id, ctx=ast.Store())], value=ternary)
                return ast.copy_location(assign, node)
        return node


def apply_structural_golf_transforms(source: str) -> str:
    """Apply safe structural AST golf rewrites (def->lambda, if/else->ternary, __doc__ guard)."""
    tree = ast.parse(source)
    keep_doc = _tree_references_doc(tree)
    transformed = _StructuralGolfTransformer(keep_docstrings=keep_doc).visit(tree)
    ast.fix_missing_locations(transformed)
    return ast.unparse(transformed)


def _has_dynamic_lookup(func: ast.AST) -> bool:
    for node in ast.walk(func):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _DYNAMIC_LOOKUP_CALLS:
            return True
    return False


def _collect_mangleable_scopes(tree: ast.Module, keep_names: set[str]) -> tuple[list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, list[str], set[str]]], int]:
    module_protected = set(_BUILTIN_NAMES) | set(keep_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module_protected.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                module_protected.add(alias.asname or alias.name)

    scopes: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, list[str], set[str]]] = []
    skipped_dynamic = 0
    for stmt in tree.body:
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if _has_dynamic_lookup(stmt):
            skipped_dynamic += 1
            continue
        if any(isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for ch in ast.walk(stmt) if ch is not stmt):
            continue
        non_local: set[str] = set()
        used: set[str] = set(module_protected)
        freq: Counter[str] = Counter()
        defs: set[str] = set()
        all_args = list(stmt.args.posonlyargs) + list(stmt.args.args) + list(stmt.args.kwonlyargs)
        for ex in (stmt.args.vararg, stmt.args.kwarg):
            if ex:
                all_args.append(ex)
        for a in all_args:
            used.add(a.arg)
            if a.arg not in module_protected:
                defs.add(a.arg)
                freq[a.arg] += 1
        for sub in ast.walk(stmt):
            if isinstance(sub, (ast.Global, ast.Nonlocal)):
                non_local.update(sub.names)
            elif isinstance(sub, ast.Name):
                used.add(sub.id)
                if isinstance(sub.ctx, ast.Store) and sub.id not in module_protected:
                    defs.add(sub.id)
                freq[sub.id] += 1
        cands = sorted((n for n in defs if n not in non_local and n not in module_protected), key=lambda n: (-freq[n], n))
        if cands:
            scopes.append((stmt, cands, used))
    return scopes, skipped_dynamic


def _apply_scope_mapping(source: str, keep_names: set[str], scope_maps: list[dict[str, str]]) -> str:
    tree = ast.parse(source)
    scopes, _ = _collect_mangleable_scopes(tree, keep_names)
    for (stmt, _cands, _used), mapping in zip(scopes, scope_maps):
        all_args = list(stmt.args.posonlyargs) + list(stmt.args.args) + list(stmt.args.kwonlyargs)
        for ex in (stmt.args.vararg, stmt.args.kwarg):
            if ex:
                all_args.append(ex)
        for a in all_args:
            if a.arg in mapping:
                a.arg = mapping[a.arg]
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Name) and sub.id in mapping:
                sub.id = mapping[sub.id]
    ast.fix_missing_locations(tree)
    return ast.unparse(tree)


def optimize_identifiers_for_zlib(
    source: str,
    keep_names: Optional[set[str]] = None,
    max_iters: int = 30,
) -> dict[str, Any]:
    """Entropy-guided identifier renaming + greedy pairwise swap optimization for DEFLATE byte length."""
    keep_set = set(keep_names or set())
    tree = ast.parse(source)
    scopes, skipped_dynamic = _collect_mangleable_scopes(tree, keep_set)

    # Prioritize single-letter names that already cluster with Python syntax character frequencies
    default_order = "irneftoasldcumpgbhvxykwzjqIRNEFTOASLDCUMPGBHVXYKWZJQ"
    char_freq = Counter(ch for ch in source if ch.isascii() and ch.isalpha())
    pool = sorted(default_order, key=lambda c: (-char_freq.get(c, 0), default_order.index(c)))

    scope_maps: list[dict[str, str]] = []
    for _stmt, cands, used in scopes:
        taken = set(used) - set(cands)
        mapping: dict[str, str] = {}
        for orig in cands:
            pick = next((ch for ch in pool if ch not in taken), None)
            if pick is not None:
                mapping[orig] = pick
                taken.add(pick)
        scope_maps.append(mapping)

    best_src = _apply_scope_mapping(source, keep_set, scope_maps) if scope_maps else source
    best_wrap = compress_best_python_wrapper(best_src.encode("utf-8"))

    # Greedy pairwise swaps to improve Huffman/LZ77 clustering
    iters = 0
    for s_idx, mapping in enumerate(scope_maps):
        keys = list(mapping.keys())
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                if iters >= max_iters:
                    break
                iters += 1
                trial_maps = [dict(m) for m in scope_maps]
                k1, k2 = keys[i], keys[j]
                trial_maps[s_idx][k1], trial_maps[s_idx][k2] = trial_maps[s_idx][k2], trial_maps[s_idx][k1]
                trial_src = _apply_scope_mapping(source, keep_set, trial_maps)
                trial_wrap = compress_best_python_wrapper(trial_src.encode("utf-8"))
                if trial_wrap["byte_len"] < best_wrap["byte_len"]:
                    scope_maps = trial_maps
                    best_src = trial_src
                    best_wrap = trial_wrap
            if iters >= max_iters:
                break

    return {
        "source": best_src,
        "raw_bytes": len(best_src.encode("utf-8")),
        "zlib_bytes": best_wrap["byte_len"],
        "method": best_wrap["method"],
        "wrapped_bytes": best_wrap["wrapped_bytes"],
        "skipped_dynamic_scopes": skipped_dynamic,
    }


def analyze_golf_breakdown(path: Path | str) -> dict[str, Any]:
    """Tokenize a Python file into exact byte buckets, compute the optimization ladder, and recommend top lever."""
    from .code_golf import minify_python_source

    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Golf target file not found: {path}")
    raw_bytes = p.read_bytes()
    text = raw_bytes.decode("utf-8", errors="latin-1")

    buckets: dict[str, int] = {k: 0 for k in ("imports", "whitespace_indent", "comments", "identifiers", "literals", "operators_syntax")}
    import_lines: set[int] = set()
    try:
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)) and hasattr(node, "lineno"):
                end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
                for ln in range(node.lineno, end_ln + 1):
                    import_lines.add(ln)
    except SyntaxError:
        pass

    accounted = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            ttype, tstr, start, _end, _line = tok
            if ttype in (tokenize.ENDMARKER, tokenize.DEDENT):
                continue
            b_len = len(tstr.encode("utf-8"))
            if ttype in (tokenize.INDENT, tokenize.NEWLINE, tokenize.NL):
                buckets["whitespace_indent"] += b_len
            elif ttype == tokenize.COMMENT:
                buckets["comments"] += b_len
            elif start[0] in import_lines:
                buckets["imports"] += b_len
            elif ttype == tokenize.NAME:
                buckets["identifiers"] += b_len
            elif ttype in (tokenize.STRING, tokenize.NUMBER):
                buckets["literals"] += b_len
            else:
                buckets["operators_syntax"] += b_len
            accounted += b_len
    except tokenize.TokenError:
        pass
    if len(raw_bytes) > accounted:
        buckets["whitespace_indent"] += len(raw_bytes) - accounted

    ast_min = minify_python_source(text, mangle=True, try_zlib=False)["minified_bytes"]
    struct_src = apply_structural_golf_transforms(text)
    struct_bytes = len(struct_src.encode("utf-8"))
    zlib_best = compress_best_python_wrapper(raw_bytes)["byte_len"]
    ent_best = optimize_identifiers_for_zlib(struct_src, max_iters=10)["zlib_bytes"]

    ladder = {
        "raw": len(raw_bytes),
        "ast_minified": ast_min,
        "structural": struct_bytes,
        "zlib_best": zlib_best,
        "entropy_zlib_best": ent_best,
    }
    if min(zlib_best, ent_best) < ast_min:
        lever = "zlib_compression"
    elif ast_min < len(raw_bytes) * 0.85:
        lever = "ast_and_mangle"
    else:
        lever = "algorithmic_rewrite"

    return {
        "repo": ".",
        "file": p.name,
        "buckets": buckets,
        "ladder": ladder,
        "recommended_lever": lever,
    }


def _archive_path(resolved_state: Path) -> Path:
    return resolved_state / "golf" / "archive.json"


def _load_archive(resolved_state: Path) -> dict[str, Any]:
    path = _archive_path(resolved_state)
    if not path.is_file():
        return {"version": MALLET_VERSION, "repo": ".", "updated_at": utc_now_iso(), "entries": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("entries"), dict):
            raw["repo"] = "."
            return raw
    except (UnicodeDecodeError, json.JSONDecodeError, OSError):
        pass
    return {"version": MALLET_VERSION, "repo": ".", "updated_at": utc_now_iso(), "entries": {}}


def add_golf_archive_entry(
    repo: Path | str | None,
    task_id: str,
    language: str,
    snippet: str,
    byte_count: int,
    tags: Optional[list[str]] = None,
    idioms: Optional[list[str]] = None,
    strategy: str = "manual",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Add or improve a cross-task code-golf snippet in <state_dir>/golf/archive.json."""
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("task_id must be a non-empty string.")
    if isinstance(byte_count, bool) or not isinstance(byte_count, int) or byte_count < 0:
        raise ValueError(f"byte_count must be a non-negative integer, got {byte_count!r}")

    clean_id = task_id.strip()
    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "golf-archive"):
        doc = _load_archive(resolved_state)
        entries: dict[str, Any] = doc["entries"]
        existing = entries.get(clean_id)
        if isinstance(existing, dict) and int(existing.get("byte_count", byte_count + 1)) < byte_count:
            return {
                "repo": ".",
                "task_id": clean_id,
                "updated": False,
                "reason": "existing_entry_smaller",
                "best_byte_count": int(existing["byte_count"]),
                "entry": dict(existing),
            }

        now = utc_now_iso()
        entry = {
            "task_id": clean_id,
            "language": str(language or "python").strip().lower(),
            "snippet": snippet,
            "byte_count": byte_count,
            "tags": sorted({str(t).strip().lower() for t in (tags or []) if str(t).strip()}),
            "idioms": sorted({str(i).strip() for i in (idioms or []) if str(i).strip()}),
            "strategy": str(strategy or "manual").strip(),
            "updated_at": now,
        }
        entries[clean_id] = entry
        doc["repo"] = "."
        doc["updated_at"] = now
        atomic_write_json(_archive_path(resolved_state), doc)
        return {
            "repo": ".",
            "task_id": clean_id,
            "updated": True,
            "best_byte_count": byte_count,
            "entry": dict(entry),
        }


def list_golf_archive(repo: Path | str | None = None, state_dir: Optional[Path] = None) -> dict[str, Any]:
    """List all archived cross-task code-golf snippets."""
    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    doc = _load_archive(resolved_state)
    items = [dict(doc["entries"][k]) for k in sorted(doc["entries"].keys()) if isinstance(doc["entries"][k], dict)]
    return {"repo": ".", "count": len(items), "entries": items}


def search_golf_archive(
    repo: Path | str | None = None,
    query: str = "",
    language: str = "",
    tag: str = "",
    idiom: str = "",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Search archived cross-task code-golf snippets by query, language, tag, or idiom."""
    all_res = list_golf_archive(repo=repo, state_dir=state_dir)
    q = query.strip().lower()
    lang_f = language.strip().lower()
    tag_f = tag.strip().lower()
    idiom_f = idiom.strip().lower()

    matches: list[dict[str, Any]] = []
    for item in all_res["entries"]:
        if lang_f and str(item.get("language", "")).lower() != lang_f:
            continue
        if tag_f and tag_f not in [str(t).lower() for t in (item.get("tags") or [])]:
            continue
        if idiom_f and not any(idiom_f in str(i).lower() for i in (item.get("idioms") or [])):
            continue
        if q:
            haystack = " ".join(
                [str(item.get("task_id", "")), str(item.get("snippet", "")), str(item.get("strategy", ""))]
                + [str(t) for t in (item.get("tags") or [])]
                + [str(i) for i in (item.get("idioms") or [])]
            ).lower()
            if q not in haystack:
                continue
        matches.append(item)
    return {"repo": ".", "count": len(matches), "entries": matches}
