"""Monorepo workspace manifest detection and local CI entrypoint discovery."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from .git_audit import run_git

_LOCAL_CI_PREFIXES = ("tools/", "scripts/", "ci/", ".github/", "bin/", "hack/")
_LOCAL_CI_TOKEN_SPLIT_RE = re.compile(r"[\s;&|()\"'=`]+")


def _clean_workspace_pattern(raw: str) -> str:
    pat = raw.strip().strip("'\"")
    while pat.startswith("./"):
        pat = pat[2:]
    return pat.strip("/").replace("\\", "/")


def _workspace_glob_regex(pattern: str) -> re.Pattern[str] | None:
    core = _clean_workspace_pattern(pattern)
    if not core:
        return None
    out: list[str] = []
    i = 0
    n = len(core)
    while i < n:
        if core[i : i + 2] == "**":
            out.append(".+")
            i += 2
        elif core[i] == "*":
            out.append("[^/]+")
            i += 1
        elif core[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(core[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _parse_pnpm_workspace_yaml(text: str) -> list[str]:
    patterns: list[str] = []
    in_packages = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not raw_line[0].isspace():
            in_packages = stripped.startswith("packages:")
            continue
        if in_packages and stripped.startswith("-"):
            val = stripped[1:].split("#", 1)[0].strip().strip("'\"")
            if val:
                patterns.append(val)
    return patterns


def _parse_go_work(text: str) -> list[str]:
    patterns: list[str] = []
    in_use_block = False
    for raw_line in text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        if in_use_block:
            if line == ")":
                in_use_block = False
                continue
            val = line.strip("'\"")
            if val:
                patterns.append(val)
            continue
        if (line.startswith("use ") and "(" in line) or line == "use(":
            in_use_block = True
            continue
        if line.startswith("use "):
            val = line[4:].strip().strip("'\"")
            if val:
                patterns.append(val)
    return patterns


def _read_manifest_text(
    repo: Path,
    rel_path: str,
    tracked_set: set[str],
    snapshot: str = "head",
) -> str | None:
    """Read a manifest file from HEAD (snapshot='head') or the working tree (snapshot='worktree')."""
    if rel_path not in tracked_set:
        return None
    if snapshot == "head":
        proc = run_git(repo, ["show", f"HEAD:{rel_path}"], check=False)
        if proc.returncode == 0:
            return proc.stdout
        return None
    full = repo / rel_path
    if full.is_symlink() or not full.is_file():
        return None
    try:
        return full.read_text(encoding="utf-8")
    except OSError:
        return None


def _load_package_json(repo: Path, tracked_set: set[str], snapshot: str = "head") -> dict[str, Any]:
    pkg_text = _read_manifest_text(repo, "package.json", tracked_set, snapshot=snapshot)
    if pkg_text is None:
        return {}
    try:
        data = json.loads(pkg_text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _detect_monorepo_workspaces(
    repo: Path,
    tracked_files: list[str],
    snapshot: str = "head",
) -> tuple[bool, list[str], list[str]]:
    """Detect monorepo workspace manifests and expand workspace globs against tracked_files."""
    tracked_set = set(tracked_files)
    dir_prefixes: set[str] = set()
    for rel in tracked_files:
        parts = rel.split("/")
        for idx in range(1, len(parts)):
            dir_prefixes.add("/".join(parts[:idx]))

    manifests: list[str] = []
    raw_patterns: list[str] = []

    pkg_data = _load_package_json(repo, tracked_set, snapshot=snapshot)
    ws = pkg_data.get("workspaces")
    ws_list: list[str] = []
    if isinstance(ws, list):
        ws_list = [str(x) for x in ws if isinstance(x, str) and x.strip()]
    elif isinstance(ws, dict) and isinstance(ws.get("packages"), list):
        ws_list = [str(x) for x in ws["packages"] if isinstance(x, str) and x.strip()]
    if ws_list:
        manifests.append("package.json")
        raw_patterns.extend(ws_list)

    pnpm_text = _read_manifest_text(repo, "pnpm-workspace.yaml", tracked_set, snapshot=snapshot)
    if pnpm_text is not None:
        manifests.append("pnpm-workspace.yaml")
        raw_patterns.extend(_parse_pnpm_workspace_yaml(pnpm_text))

    cargo_text = _read_manifest_text(repo, "Cargo.toml", tracked_set, snapshot=snapshot)
    if cargo_text is not None:
        try:
            cargo_data = tomllib.loads(cargo_text)
        except (tomllib.TOMLDecodeError, ValueError):
            cargo_data = {}
        ws_tbl = cargo_data.get("workspace") if isinstance(cargo_data, dict) else None
        if isinstance(ws_tbl, dict):
            manifests.append("Cargo.toml")
            for m in ws_tbl.get("members") or []:
                if isinstance(m, str) and m.strip():
                    raw_patterns.append(m)
            for ex in ws_tbl.get("exclude") or []:
                if isinstance(ex, str) and ex.strip():
                    raw_patterns.append("!" + ex.lstrip("!"))

    gowork_text = _read_manifest_text(repo, "go.work", tracked_set, snapshot=snapshot)
    if gowork_text is not None:
        manifests.append("go.work")
        raw_patterns.extend(_parse_go_work(gowork_text))

    for marker in ("nx.json", "turbo.json", "lerna.json"):
        if marker in tracked_set:
            manifests.append(marker)

    inc_rxs: list[re.Pattern[str]] = []
    exc_rxs: list[re.Pattern[str]] = []
    for raw in raw_patterns:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("!"):
            rx = _workspace_glob_regex(s[1:])
            if rx is not None:
                exc_rxs.append(rx)
        else:
            rx = _workspace_glob_regex(s)
            if rx is not None:
                inc_rxs.append(rx)

    matched_pkgs: set[str] = set()
    if inc_rxs:
        for d in dir_prefixes:
            if any(rx.match(d) for rx in inc_rxs) and not any(rx.match(d) for rx in exc_rxs):
                matched_pkgs.add(d)

    if not matched_pkgs:
        conventional = {
            f"{p.split('/')[0]}/{p.split('/')[1]}"
            for p in tracked_files
            if p.startswith(("packages/", "apps/", "services/", "crates/", "libs/")) and p.count("/") >= 2
        }
        if len(conventional) >= 2 or (manifests and conventional):
            matched_pkgs = conventional

    workspace_packages = sorted(matched_pkgs)
    is_monorepo = bool(manifests) or len(workspace_packages) >= 2
    return is_monorepo, workspace_packages, sorted(dict.fromkeys(manifests))


def _detect_local_ci_entrypoints(
    repo: Path,
    tracked_files: list[str],
    snapshot: str = "head",
) -> list[str]:
    """Detect tracked local CI/check scripts referenced by package.json scripts, Makefile, or pyproject.toml."""
    tracked_set = set(tracked_files)
    candidate_blobs: list[str] = []

    pkg_data = _load_package_json(repo, tracked_set, snapshot=snapshot)
    scripts = pkg_data.get("scripts")
    if isinstance(scripts, dict):
        for val in scripts.values():
            if isinstance(val, str) and val.strip():
                candidate_blobs.append(val)

    for mk in ("Makefile", "GNUmakefile"):
        mk_text = _read_manifest_text(repo, mk, tracked_set, snapshot=snapshot)
        if mk_text is not None:
            candidate_blobs.append(mk_text)

    pyproj_text = _read_manifest_text(repo, "pyproject.toml", tracked_set, snapshot=snapshot)
    if pyproj_text is not None:
        try:
            pyproj_data = tomllib.loads(pyproj_text)
        except (tomllib.TOMLDecodeError, ValueError):
            pyproj_data = {}

        def _collect_strings(obj: Any) -> None:
            if isinstance(obj, str):
                candidate_blobs.append(obj)
            elif isinstance(obj, list):
                for item in obj:
                    _collect_strings(item)
            elif isinstance(obj, dict):
                for v in obj.values():
                    _collect_strings(v)

        _collect_strings(pyproj_data)

    found: set[str] = set()
    for blob in candidate_blobs:
        for raw_tok in _LOCAL_CI_TOKEN_SPLIT_RE.split(blob):
            tok = raw_tok.strip()
            while tok.startswith("./"):
                tok = tok[2:]
            if not tok or tok not in tracked_set:
                continue
            if tok.startswith(_LOCAL_CI_PREFIXES):
                found.add(tok)
    return sorted(found)
