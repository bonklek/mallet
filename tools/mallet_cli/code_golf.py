"""Zero-dependency Code Golf scorer, AST minifier, zlib packer, and idiom catalog (`mallet golf`)."""

from __future__ import annotations

import ast
import builtins
import io
import json
import keyword
import subprocess
import tokenize
import zlib
from pathlib import Path
from typing import Any, Optional

from .git_audit import resolve_repo_root

_BUILTIN_NAMES: frozenset[str] = frozenset(dir(builtins)) | frozenset(keyword.kwlist)

_INT_BINOPS: dict[type[ast.operator], Any] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.FloorDiv: lambda a, b: a // b if b != 0 else None,
    ast.Mod: lambda a, b: a % b if b != 0 else None,
    ast.Pow: lambda a, b: a ** b if 0 <= b <= 20 and abs(a) <= 1000 else None,
    ast.LShift: lambda a, b: a << b if 0 <= b <= 40 else None,
    ast.RShift: lambda a, b: a >> b if 0 <= b <= 64 else None,
    ast.BitOr: lambda a, b: a | b,
    ast.BitAnd: lambda a, b: a & b,
    ast.BitXor: lambda a, b: a ^ b,
}


def _portable_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def _build_zlib_wrapper(payload: bytes) -> bytes:
    """Wrap payload in a PEP-263 Latin-1 raw-DEFLATE (-9) self-executing Python stub."""
    comp = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=-9)
    compressed = comp.compress(payload) + comp.flush()
    quote = b"'" if compressed.count(b"'") <= compressed.count(b'"') else b'"'
    qbyte = quote[0]
    esc_map = {0x5C: b"\\\\", 0x0A: b"\\n", 0x0D: b"\\r", 0x00: b"\\x00", qbyte: b"\\" + quote}
    out = bytearray()
    for b in compressed:
        out.extend(esc_map.get(b, bytes((b,))))
    return b"#coding:L1\nimport zlib;exec(zlib.decompress(bytes(" + quote + bytes(out) + quote + b",'L1'),-9))"


def _run_golf_test(test_cmd: str, cwd: Path, timeout: int = 30) -> tuple[bool, int, str]:
    try:
        proc = subprocess.run(test_cmd, shell=True, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0, proc.returncode, (proc.stderr or proc.stdout or "").strip()[:240]
    except subprocess.TimeoutExpired:
        return False, 124, f"Timed out after {timeout}s"


def score_golf_file(
    path: Path | str,
    test_cmd: str = "",
    max_bytes: Optional[int] = None,
    repo: Optional[Path] = None,
) -> dict[str, Any]:
    """Score a code-golf file on exact UTF-8/raw bytes with correctness-before-bytes gating."""
    root = resolve_repo_root(repo, require_git=False) if repo is not None else Path.cwd().resolve()
    raw_path = Path(path)
    target_abs = raw_path.resolve() if raw_path.is_absolute() else (root / raw_path).resolve()
    if not target_abs.is_file():
        raise FileNotFoundError(f"Golf target file not found: {path}")

    data = target_abs.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")

    raw_len = len(data)
    non_empty = sum(1 for ln in text.splitlines() if ln.strip())
    zlib_len = len(_build_zlib_wrapper(data))

    ok = True
    disqualified_reason: Optional[str] = None
    test_ok: Optional[bool] = None
    test_detail = ""
    if test_cmd and test_cmd.strip():
        cwd = root if repo is not None else target_abs.parent
        t_ok, _rc, t_msg = _run_golf_test(test_cmd.strip(), cwd=cwd)
        test_ok = t_ok
        test_detail = t_msg
        if not t_ok:
            ok = False
            disqualified_reason = "test_failed"

    if ok and max_bytes is not None and raw_len > max_bytes:
        ok = False
        disqualified_reason = "exceeds_max_bytes"

    return {
        "repo": ".",
        "file": _portable_path(target_abs, root),
        "ok": ok,
        "disqualified_reason": disqualified_reason,
        "bytes": raw_len,
        "chars": len(text),
        "non_empty_lines": non_empty,
        "trailing_newline": data.endswith(b"\n"),
        "zlib_wrapped_bytes": zlib_len,
        "zlib_beats_raw": zlib_len < raw_len,
        "max_bytes": max_bytes,
        "test_ok": test_ok,
        "test_detail": test_detail,
    }


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[1:] or [ast.Pass()]
    return body


class _StripAndFold(ast.NodeTransformer):
    def visit_Module(self, node: ast.Module) -> ast.AST:
        self.generic_visit(node)
        node.body = _strip_docstring(node.body)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        self.generic_visit(node)
        node.body = _strip_docstring(node.body)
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
        node.body = _strip_docstring(node.body)
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self.visit_FunctionDef(node)  # type: ignore[arg-type]

    def visit_AnnAssign(self, node: ast.AnnAssign) -> Optional[ast.AST]:
        self.generic_visit(node)
        if node.value is None:
            return None
        return ast.copy_location(ast.Assign(targets=[node.target], value=node.value), node)

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        if not (isinstance(node.left, ast.Constant) and isinstance(node.right, ast.Constant)):
            return node
        lv, rv = node.left.value, node.right.value
        if type(lv) is int and type(rv) is int:
            fn = _INT_BINOPS.get(type(node.op))
            if fn is not None:
                res = fn(lv, rv)
                if isinstance(res, int) and abs(res) < 10**12:
                    return ast.copy_location(ast.Constant(value=res), node)
        elif isinstance(lv, str) and isinstance(rv, str) and isinstance(node.op, ast.Add):
            if len(lv) + len(rv) <= 64:
                return ast.copy_location(ast.Constant(value=lv + rv), node)
        elif isinstance(lv, str) and type(rv) is int and isinstance(node.op, ast.Mult):
            if 0 <= rv <= 64 and len(lv) * rv <= 64:
                return ast.copy_location(ast.Constant(value=lv * rv), node)
        return node


def _short_name_pool() -> list[str]:
    singles = [chr(c) for c in range(ord("a"), ord("z") + 1)] + [chr(c) for c in range(ord("A"), ord("Z") + 1)]
    doubles = [f"{a}{b}" for a in "abcdefghijklmnopqrstuvwxyz" for b in "0123456789"]
    return singles + doubles


def _mangle_function_locals(tree: ast.Module, keep_names: set[str]) -> None:
    """Scope-aware single-letter local variable/parameter renaming inside functions."""
    module_protected: set[str] = set(_BUILTIN_NAMES) | set(keep_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module_protected.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                module_protected.add(alias.asname or alias.name)

    pool = _short_name_pool()

    for stmt in tree.body:
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if any(isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for ch in ast.walk(stmt) if ch is not stmt):
            continue
        non_local: set[str] = set()
        used_names: set[str] = set(module_protected)
        freq: dict[str, int] = {}
        local_defs: set[str] = set()
        all_args = list(stmt.args.posonlyargs) + list(stmt.args.args) + list(stmt.args.kwonlyargs)
        for extra_a in (stmt.args.vararg, stmt.args.kwarg):
            if extra_a:
                all_args.append(extra_a)
        for a in all_args:
            used_names.add(a.arg)
            if a.arg not in module_protected:
                local_defs.add(a.arg)
                freq[a.arg] = freq.get(a.arg, 0) + 1
        for sub in ast.walk(stmt):
            if isinstance(sub, (ast.Global, ast.Nonlocal)):
                non_local.update(sub.names)
            elif isinstance(sub, ast.Name):
                used_names.add(sub.id)
                if isinstance(sub.ctx, ast.Store) and sub.id not in module_protected:
                    local_defs.add(sub.id)
                freq[sub.id] = freq.get(sub.id, 0) + 1
            elif isinstance(sub, ast.ExceptHandler) and sub.name:
                used_names.add(sub.name)
                if sub.name not in module_protected:
                    local_defs.add(sub.name)
                    freq[sub.name] = freq.get(sub.name, 0) + 1
        candidates = sorted(
            (n for n in local_defs if n not in non_local and n not in module_protected and len(n) > 1),
            key=lambda n: (-freq.get(n, 0), n),
        )
        mapping: dict[str, str] = {}
        taken = set(used_names)
        for orig in candidates:
            short = next((c for c in pool if c not in taken), None)
            if short and len(short) < len(orig):
                mapping[orig] = short
                taken.add(short)
        if not mapping:
            continue
        for a in all_args:
            if a.arg in mapping:
                a.arg = mapping[a.arg]
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Name) and sub.id in mapping:
                sub.id = mapping[sub.id]
            elif isinstance(sub, ast.ExceptHandler) and sub.name in mapping:
                sub.name = mapping[sub.name]


def _compact_python_text(unparsed: str) -> str:
    """Compact 4-space indentation to 1-space and trim safe inter-token spaces."""
    indented_lines: list[str] = []
    for line in unparsed.splitlines():
        if not line.strip():
            continue
        lead = len(line) - len(line.lstrip(" "))
        indented_lines.append(" " * (lead // 4) + line.lstrip(" "))
    base = "\n".join(indented_lines)

    # Safe token-level spacing compaction (verified by ast.parse)
    out_lines: list[str] = []
    for line in indented_lines:
        lead_len = len(line) - len(line.lstrip(" "))
        body = line[lead_len:]
        try:
            toks = list(tokenize.generate_tokens(io.StringIO(body).readline))
            parts: list[str] = []
            prev_type: Optional[int] = None
            prev_str = ""
            for ttype, tstr, _s, _e, _ln in toks:
                if ttype in (tokenize.ENDMARKER, tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT):
                    continue
                if prev_type is not None:
                    need_space = (
                        (prev_type in (tokenize.NAME, tokenize.NUMBER) and ttype in (tokenize.NAME, tokenize.NUMBER))
                        or (prev_type == tokenize.NUMBER and tstr == ".")
                        or (prev_str in ("-", "+") and tstr in ("-", "+"))
                        or (prev_type == tokenize.NAME and ttype == tokenize.STRING and prev_str in ("return", "yield", "raise", "assert", "in", "is", "and", "or", "not", "elif", "if"))
                    )
                    if need_space:
                        parts.append(" ")
                parts.append(tstr)
                prev_type = ttype
                prev_str = tstr
            out_lines.append(" " * lead_len + "".join(parts))
        except tokenize.TokenError:
            out_lines.append(line)

    candidate = "\n".join(out_lines)
    try:
        ast.parse(candidate)
        return candidate
    except SyntaxError:
        return base


def minify_python_source(
    source: str,
    mangle: bool = False,
    keep_names: Optional[set[str]] = None,
    try_zlib: bool = False,
    structural: bool = False,
    optimize_for_zlib: bool = False,
) -> dict[str, Any]:
    """AST-minify Python source with optional structural transforms, mangling, and best wrapper."""
    from .code_golf_advanced import (
        apply_structural_golf_transforms,
        compress_best_python_wrapper,
        optimize_identifiers_for_zlib,
    )

    orig_bytes = source.encode("utf-8")
    tree = ast.parse(source)
    uses_doc = any(
        (isinstance(n, ast.Name) and n.id == "__doc__")
        or (isinstance(n, ast.Attribute) and n.attr == "__doc__")
        for n in ast.walk(tree)
    )
    if not uses_doc:
        tree = _StripAndFold().visit(tree)  # type: ignore[assignment]
        ast.fix_missing_locations(tree)

    if mangle and not optimize_for_zlib:
        _mangle_function_locals(tree, set(keep_names or set()))

    unparsed = ast.unparse(tree)
    if structural:
        unparsed = apply_structural_golf_transforms(unparsed)

    compacted = _compact_python_text(unparsed)
    best_comp = compress_best_python_wrapper(compacted.encode("utf-8"))
    if optimize_for_zlib:
        opt_res = optimize_identifiers_for_zlib(compacted, keep_names=set(keep_names or set()))
        opt_src = _compact_python_text(opt_res["source"])
        opt_comp = compress_best_python_wrapper(opt_src.encode("utf-8"))
        if opt_comp["byte_len"] <= best_comp["byte_len"]:
            compacted = opt_src
            best_comp = opt_comp

    min_bytes = compacted.encode("utf-8")
    zlib_bytes: bytes = best_comp["wrapped_bytes"]
    comp_method = str(best_comp.get("method") or "zlib_raw_deflate")

    if try_zlib and len(zlib_bytes) < len(min_bytes):
        chosen = zlib_bytes
        strategy = "zlib_raw_deflate" if comp_method.startswith(("zlib", "zopfli")) else comp_method
    else:
        chosen = min_bytes
        strategy = "ast_minified"

    saved = len(orig_bytes) - len(chosen)
    saved_pct = round((saved / len(orig_bytes)) * 100.0, 2) if orig_bytes else 0.0
    return {
        "source_bytes": chosen,
        "original_bytes": len(orig_bytes),
        "minified_bytes": len(chosen),
        "saved_bytes": saved,
        "saved_pct": saved_pct,
        "strategy": strategy,
        "compression_method": comp_method,
        "zlib_wrapped_bytes": len(zlib_bytes),
    }


def minify_golf_file(
    path: Path | str,
    output_path: Optional[Path | str] = None,
    in_place: bool = False,
    mangle: bool = False,
    keep_names: Optional[list[str]] = None,
    try_zlib: bool = False,
    structural: bool = False,
    optimize_for_zlib: bool = False,
    test_cmd: str = "",
    repo: Optional[Path] = None,
) -> dict[str, Any]:
    """Minify a Python file safely; verify --test-cmd before committing in-place or output writes."""
    root = resolve_repo_root(repo, require_git=False) if repo is not None else Path.cwd().resolve()
    raw_in = Path(path)
    src_abs = raw_in.resolve() if raw_in.is_absolute() else (root / raw_in).resolve()
    if not src_abs.is_file():
        raise FileNotFoundError(f"Golf target file not found: {path}")

    orig_bytes = src_abs.read_bytes()
    min_res = minify_python_source(
        orig_bytes.decode("utf-8"),
        mangle=mangle,
        keep_names=set(keep_names or []),
        try_zlib=try_zlib,
        structural=structural,
        optimize_for_zlib=optimize_for_zlib,
    )
    cand_bytes: bytes = min_res["source_bytes"]
    dest_abs: Optional[Path] = None
    if output_path is not None:
        raw_out = Path(output_path)
        dest_abs = raw_out.resolve() if raw_out.is_absolute() else (root / raw_out).resolve()
    elif in_place:
        dest_abs = src_abs
    ok, written, test_ok, error_msg = True, False, None, ""
    if dest_abs is not None:
        dest_existed = dest_abs.is_file()
        prev_dest = dest_abs.read_bytes() if dest_existed else None
        dest_abs.parent.mkdir(parents=True, exist_ok=True)
        dest_abs.write_bytes(cand_bytes)
        if test_cmd and test_cmd.strip():
            t_ok, _rc, t_msg = _run_golf_test(test_cmd.strip(), cwd=root if repo is not None else dest_abs.parent)
            test_ok = t_ok
            if not t_ok:
                ok, error_msg = False, t_msg or "test_failed"
                if dest_existed and prev_dest is not None:
                    dest_abs.write_bytes(prev_dest)
                elif dest_abs.exists():
                    dest_abs.unlink()
            else:
                written = True
        else:
            written = True

    return {
        "repo": ".",
        "file": _portable_path(src_abs, root),
        "output": _portable_path(dest_abs, root) if dest_abs is not None else None,
        "ok": ok,
        "written": written,
        "test_ok": test_ok,
        "error": error_msg,
        "original_bytes": min_res["original_bytes"],
        "minified_bytes": min_res["minified_bytes"],
        "saved_bytes": min_res["saved_bytes"],
        "saved_pct": min_res["saved_pct"],
        "strategy": min_res["strategy"],
        "zlib_wrapped_bytes": min_res["zlib_wrapped_bytes"],
    }


def compare_golf_files(
    baseline: Path | str,
    candidate: Path | str,
    test_cmd: str = "",
    repo: Optional[Path] = None,
) -> dict[str, Any]:
    """Compare baseline vs candidate byte/char/line counts and optional test verification."""
    b_res = score_golf_file(baseline, test_cmd="", repo=repo)
    c_res = score_golf_file(candidate, test_cmd=test_cmd, repo=repo)
    delta_bytes = c_res["bytes"] - b_res["bytes"]
    saved_bytes = -delta_bytes
    saved_pct = round((saved_bytes / b_res["bytes"]) * 100.0, 2) if b_res["bytes"] > 0 else 0.0
    return {
        "repo": ".",
        "baseline": b_res["file"],
        "candidate": c_res["file"],
        "baseline_bytes": b_res["bytes"],
        "candidate_bytes": c_res["bytes"],
        "delta_bytes": delta_bytes,
        "saved_bytes": saved_bytes,
        "saved_pct": saved_pct,
        "delta_chars": c_res["chars"] - b_res["chars"],
        "delta_lines": c_res["non_empty_lines"] - b_res["non_empty_lines"],
        "candidate_ok": c_res["ok"],
        "improved": bool(c_res["ok"] and c_res["bytes"] < b_res["bytes"]),
    }


_IDIOMS: dict[str, list[dict[str, str]]] = {
    "python": [
        {"idiom": "-~x / ~-x", "instead_of": "x+1 / x-1", "saves": "0-2B (higher precedence)", "note": "Avoids parens in shifts/slices."},
        {"idiom": "open(0)", "instead_of": "sys.stdin", "saves": "13B+", "note": "Reads stdin without importing sys."},
        {"idiom": ":= (walrus)", "instead_of": "separate assignment", "saves": "2-6B", "note": "Inline bind inside comprehensions/loops."},
        {"idiom": "#coding:L1\\nimport zlib;exec(zlib.decompress(bytes('...','L1'),-9))", "instead_of": "raw repetitive tables", "saves": "20-60% on >200B", "note": "Raw DEFLATE wbits=-9 skips 6-byte zlib header/checksum."},
        {"idiom": "[a,b][cond]", "instead_of": "b if cond else a", "saves": "4-6B", "note": "Branchless boolean indexing."},
        {"idiom": "zip(*g)", "instead_of": "nested transpose loops", "saves": "20-40B", "note": "Transposes 2D grids/matrices in 7 bytes."},
        {"idiom": "re.sub(p,lambda m:...,s)", "instead_of": "manual token scan", "saves": "15-40B", "note": "Callable replacement handles stateful/computed substitutions."},
        {"idiom": "exec(\"step;\"*N)", "instead_of": "for _ in range(N):", "saves": "4-10B", "note": "Unrolls fixed-count loops and pairs well with zlib."},
        {"idiom": "f=lambda x:(t:=...)", "instead_of": "def f(x): t=...; return ...", "saves": "8-14B", "note": "Walrus-bound lambda eliminates def/return overhead."},
        {"idiom": "AVOID u16 char-golf trap", "instead_of": "bytes(...,'u16') in byte contests", "saves": "avoids 1.5x UTF-8 bloat", "note": "UTF-16 packing shrinks char count but expands UTF-8 bytes."},
    ],
    "javascript": [
        {"idiom": "!0 / !1", "instead_of": "true / false", "saves": "2-3B", "note": "Boolean literals via unary NOT."},
        {"idiom": "+s / ~~x", "instead_of": "Number(s) / Math.trunc(x)", "saves": "6-10B", "note": "Fast numeric coercion & 32-bit truncation."},
        {"idiom": "['No','Yes'][+v]", "instead_of": "v?'Yes':'No'", "saves": "1-3B", "note": "Compact indexed selection."},
        {"idiom": "RegPack (~39B stub)", "instead_of": "raw repetitive JS <4KB", "saves": "20-45%", "note": "for(i of chars)with(_.split(i))_=join(pop()) dictionary unpacker."},
        {"idiom": "Roadroller", "instead_of": "RegPack on 4-13KB+ JS", "saves": "10-25% over RegPack", "note": "Context-mixing entropy packer for larger JS demos."},
    ],
    "rust": [
        {"idiom": "std::fs::read_to_string('/dev/stdin')", "instead_of": "io::stdin().read_to_string", "saves": "15B+", "note": "One-liner FD-0 stdin read on POSIX."},
        {"idiom": "fn main(){...}", "instead_of": "multi-fn modules", "saves": "10B+", "note": "Inline closures avoid explicit type signatures."},
    ],
    "universal": [
        {"idiom": "Two-phase MDL reformulation", "instead_of": "syntax-only squeezing", "saves": "30-70%", "note": "Replace algorithm before minifying tokens."},
        {"idiom": "Correctness-before-bytes lock", "instead_of": "manual spot checks", "saves": "0 regressions", "note": "Lock test oracle via mallet verify-lock before golfing."},
    ],
}


def get_golf_idioms(lang: str = "all") -> dict[str, Any]:
    """Return curated high-signal code-golf idioms for python, javascript, rust, universal, or all."""
    clean = str(lang or "all").strip().lower()
    if clean == "all":
        return {"lang": "all", "idioms": _IDIOMS}
    if clean not in _IDIOMS:
        raise ValueError(f"Unsupported idiom language {lang!r}; expected one of: all, {', '.join(_IDIOMS)}")
    return {"lang": clean, "idioms": {clean: _IDIOMS[clean]}}


def register_golf_subparser(subparsers: Any) -> None:
    """Register `mallet golf score|minify|compare|idioms` subcommands."""
    p_golf = subparsers.add_parser("golf", help="Zero-dep Code Golf byte scorer, AST minifier, and idiom catalog.")
    gsub = p_golf.add_subparsers(dest="golf_cmd", required=True)

    p_sc = gsub.add_parser("score", help="Score exact byte size and optional correctness test.")
    p_sc.add_argument("file", nargs="?", type=Path, default=None, help="Target file path.")
    p_sc.add_argument("--file", dest="file_opt", type=Path, default=None, help="Target file path (flag form).")
    p_sc.add_argument("--test-cmd", default="", help="Correctness test command (correctness-before-bytes).")
    p_sc.add_argument("--max-bytes", type=int, default=None, help="Optional hard byte ceiling.")
    p_sc.add_argument("--repo", type=Path, default=None)
    p_sc.add_argument("--format", choices=("text", "json"), default="text")

    p_mn = gsub.add_parser("minify", help="AST-minify Python source with optional local mangling and zlib.")
    p_mn.add_argument("file", nargs="?", type=Path, default=None, help="Target Python file path.")
    p_mn.add_argument("--file", dest="file_opt", type=Path, default=None, help="Target Python file path (flag form).")
    p_mn.add_argument("--output", type=Path, default=None, help="Output file path.")
    p_mn.add_argument("--in-place", action="store_true", help="Overwrite target file in place (restored on test failure).")
    p_mn.add_argument("--mangle", action="store_true", help="Scope-aware single-letter local variable mangling.")
    p_mn.add_argument("--keep", action="append", default=[], help="Symbol name to preserve during mangling (repeatable).")
    p_mn.add_argument("--try-zlib", action="store_true", help="Use best compressed wrapper (zlib/zopfli/bz2/lzma) if smaller.")
    p_mn.add_argument("--structural", action="store_true", help="Apply structural golf transforms (def->lambda, if/else->ternary).")
    p_mn.add_argument("--optimize-for-zlib", action="store_true", help="Entropy-guided identifier renaming for DEFLATE compression.")
    p_mn.add_argument("--test-cmd", default="", help="Verify candidate passes this command before keeping output.")
    p_mn.add_argument("--repo", type=Path, default=None)
    p_mn.add_argument("--format", choices=("text", "json"), default="text")

    p_cp = gsub.add_parser("compare", help="Compare baseline vs candidate byte counts.")
    p_cp.add_argument("--baseline", type=Path, required=True, help="Baseline file path.")
    p_cp.add_argument("--candidate", type=Path, required=True, help="Candidate file path.")
    p_cp.add_argument("--test-cmd", default="", help="Optional test command for candidate.")
    p_cp.add_argument("--repo", type=Path, default=None)
    p_cp.add_argument("--format", choices=("text", "json"), default="text")

    p_id = gsub.add_parser("idioms", help="Show curated high-signal code-golf idioms.")
    p_id.add_argument("--lang", choices=("all", "python", "javascript", "rust", "universal"), default="all")
    p_id.add_argument("--format", choices=("text", "json"), default="text")

    p_bk = gsub.add_parser("breakdown", help="Tokenize a Python file into exact byte buckets and byte-ladder leverage.")
    p_bk.add_argument("file", nargs="?", type=Path, default=None, help="Target Python file path.")
    p_bk.add_argument("--file", dest="file_opt", type=Path, default=None, help="Target Python file path (flag form).")
    p_bk.add_argument("--repo", type=Path, default=None)
    p_bk.add_argument("--format", choices=("text", "json"), default="text")

    p_ar = gsub.add_parser("archive", help="Manage cross-task code-golf snippet archive (<state-dir>/golf/archive.json).")
    asub = p_ar.add_subparsers(dest="archive_cmd", required=True)

    p_aa = asub.add_parser("add", help="Add or update a best-byte solution snippet in the archive.")
    p_aa.add_argument("--task-id", required=True, help="Unique task identifier.")
    p_aa.add_argument("--file", type=Path, required=True, help="Solution file to archive.")
    p_aa.add_argument("--language", default="python", help="Solution language (default: python).")
    p_aa.add_argument("--tags", action="append", default=[], help="Comma-separated or repeatable tags.")
    p_aa.add_argument("--idioms", action="append", default=[], help="Comma-separated or repeatable idioms.")
    p_aa.add_argument("--strategy", default="manual", help="Golfing strategy label (default: manual).")
    p_aa.add_argument("--repo", type=Path, default=None)
    p_aa.add_argument("--state-dir", type=Path, default=None)
    p_aa.add_argument("--format", choices=("text", "json"), default="text")

    p_al = asub.add_parser("list", help="List archived code-golf snippets.")
    p_al.add_argument("--repo", type=Path, default=None)
    p_al.add_argument("--state-dir", type=Path, default=None)
    p_al.add_argument("--format", choices=("text", "json"), default="text")

    p_as = asub.add_parser("search", help="Search archived code-golf snippets by query, language, tag, or idiom.")
    p_as.add_argument("--query", default="", help="Free-text query.")
    p_as.add_argument("--language", default="", help="Filter by language.")
    p_as.add_argument("--tag", default="", help="Filter by tag.")
    p_as.add_argument("--idiom", default="", help="Filter by idiom.")
    p_as.add_argument("--repo", type=Path, default=None)
    p_as.add_argument("--state-dir", type=Path, default=None)
    p_as.add_argument("--format", choices=("text", "json"), default="text")


def _split_csv_list(raw: list[str] | None) -> list[str]:
    out: list[str] = []
    for item in raw or []:
        for part in str(item).split(","):
            if part.strip():
                out.append(part.strip())
    return list(dict.fromkeys(out))


def handle_golf_command(args: Any, repo: Optional[Path] = None, state_dir: Optional[Path] = None) -> int:
    """Execute a `mallet golf` CLI subcommand and return exit code."""
    use_repo = getattr(args, "repo", None) or repo
    use_state = getattr(args, "state_dir", None) or state_dir
    fmt = getattr(args, "format", "text")

    if args.golf_cmd == "score":
        target = args.file_opt or args.file
        if target is None:
            raise ValueError("Specify a target file path (positional or --file).")
        res = score_golf_file(target, test_cmd=args.test_cmd, max_bytes=args.max_bytes, repo=use_repo)
        if fmt == "json":
            print(json.dumps(res, indent=2))
        else:
            st = "OK" if res["ok"] else f"DISQUALIFIED ({res['disqualified_reason']})"
            print(f"Golf Score [{st}] {res['file']}: {res['bytes']}B (chars={res['chars']}, lines={res['non_empty_lines']}, zlib={res['zlib_wrapped_bytes']}B)")
        return 0 if res["ok"] else 1
    if args.golf_cmd == "minify":
        target = args.file_opt or args.file
        if target is None:
            raise ValueError("Specify a target Python file path (positional or --file).")
        res = minify_golf_file(
            target, output_path=args.output, in_place=args.in_place, mangle=args.mangle,
            keep_names=args.keep, try_zlib=args.try_zlib, structural=args.structural,
            optimize_for_zlib=args.optimize_for_zlib, test_cmd=args.test_cmd, repo=use_repo,
        )
        if fmt == "json":
            print(json.dumps(res, indent=2))
        else:
            st = "OK" if res["ok"] else f"FAILED ({res['error']})"
            print(f"Golf Minify [{st}] {res['file']}: {res['original_bytes']}B -> {res['minified_bytes']}B (saved {res['saved_bytes']}B / {res['saved_pct']}%, strategy={res['strategy']})")
        return 0 if res["ok"] else 1
    if args.golf_cmd == "compare":
        res = compare_golf_files(args.baseline, args.candidate, test_cmd=args.test_cmd, repo=use_repo)
        print(json.dumps(res, indent=2) if fmt == "json" else f"Golf Compare: {res['baseline_bytes']}B -> {res['candidate_bytes']}B (saved {res['saved_bytes']}B / {res['saved_pct']}%, improved={res['improved']})")
        return 0 if res["candidate_ok"] else 1
    if args.golf_cmd == "idioms":
        res = get_golf_idioms(args.lang)
        if fmt == "json":
            print(json.dumps(res, indent=2))
        else:
            for lang_name, items in res["idioms"].items():
                print(f"[{lang_name}]")
                for it in items:
                    print(f"  - {it['idiom']} (vs {it['instead_of']}, saves {it['saves']}): {it['note']}")
        return 0
    if args.golf_cmd == "breakdown":
        from .code_golf_advanced import analyze_golf_breakdown

        target = args.file_opt or args.file
        if target is None:
            raise ValueError("Specify a target Python file path (positional or --file).")
        root = resolve_repo_root(use_repo, require_git=False) if use_repo is not None else Path.cwd().resolve()
        target_abs = target.resolve() if target.is_absolute() else (root / target).resolve()
        res = analyze_golf_breakdown(target_abs)
        if fmt == "json":
            print(json.dumps(res, indent=2))
        else:
            b = res.get("buckets") or {}
            print(f"Golf Breakdown: lever={res.get('recommended_lever')} | buckets={b}")
        return 0
    if args.golf_cmd == "archive":
        from .code_golf_advanced import add_golf_archive_entry, list_golf_archive, search_golf_archive

        root = resolve_repo_root(use_repo, require_git=False) if use_repo is not None else Path.cwd().resolve()
        if args.archive_cmd == "add":
            fpath = args.file.resolve() if args.file.is_absolute() else (root / args.file).resolve()
            raw = fpath.read_bytes()
            try:
                snippet_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                snippet_text = raw.decode("latin-1")
            res = add_golf_archive_entry(
                root, task_id=args.task_id, language=args.language,
                snippet=snippet_text, byte_count=len(raw),
                tags=_split_csv_list(args.tags), idioms=_split_csv_list(args.idioms),
                strategy=args.strategy, state_dir=use_state,
            )
            print(json.dumps(res, indent=2) if fmt == "json" else f"Archived {args.task_id} ({len(raw)}B, lang={args.language})")
            return 0
        if args.archive_cmd == "list":
            res = list_golf_archive(root, state_dir=use_state)
            print(json.dumps(res, indent=2) if fmt == "json" else f"Golf Archive: {len(res.get('entries') or [])} entry(ies)")
            return 0
        res = search_golf_archive(root, query=args.query, language=args.language, tag=args.tag, idiom=args.idiom, state_dir=use_state)
        print(json.dumps(res, indent=2) if fmt == "json" else f"Golf Archive Search: {len(res.get('entries') or res.get('matches') or [])} match(es)")
        return 0
    raise ValueError(f"Unsupported golf subcommand: {args.golf_cmd!r}")
