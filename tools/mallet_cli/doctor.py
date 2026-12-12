"""Pre-flight environment readiness check (`mallet doctor`) with ancestor writability and active lock verification."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .git_audit import resolve_repo_root, resolve_state_dir, run_git
from .verifier_guard import check_lock

OPTIONAL_TOOLCHAINS = ("gh", "lean", "lake", "kani", "tlc", "verus", "dafny")


def _nearest_existing_ancestor(path: Path) -> Path:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return probe


def run_doctor(
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    overall_ok = True

    # 1. Python version >= 3.10
    py_ok = sys.version_info >= (3, 10)
    if not py_ok:
        overall_ok = False
    checks.append(
        {
            "name": "python_version",
            "ok": py_ok,
            "detail": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        }
    )

    # 2. Git CLI availability (invoke without -C so a missing --repo path doesn't misreport git_cli)
    try:
        git_ver = subprocess.run(
            ["git", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        git_ok = git_ver.returncode == 0
        git_detail = git_ver.stdout.strip() if git_ok else (git_ver.stderr.strip() or "git not found")
    except OSError as exc:
        git_ok = False
        git_detail = str(exc)
    if not git_ok:
        overall_ok = False
    checks.append(
        {
            "name": "git_cli",
            "ok": git_ok,
            "detail": git_detail,
        }
    )

    # 3. Git repository & shallow-clone status
    root = resolve_repo_root(repo, require_git=False)
    in_git = run_git(root, ["rev-parse", "--is-inside-work-tree"], check=False).returncode == 0
    is_shallow = False
    if in_git:
        sh_proc = run_git(root, ["rev-parse", "--is-shallow-repository"], check=False)
        is_shallow = sh_proc.returncode == 0 and sh_proc.stdout.strip().lower() == "true"
        if is_shallow:
            warnings.append(
                "Repository is a shallow clone; git churn defaults to 0 and history-only trailers may be truncated."
            )
    else:
        warnings.append(f"{root} is not inside a git work tree.")
    checks.append(
        {
            "name": "git_repo",
            "ok": in_git,
            "detail": f"{root} (shallow={is_shallow})" if in_git else "not a git repo",
        }
    )

    # 4. State dir writability (walks up ancestors so nested uninitialized --state-dir paths work)
    resolved_state = resolve_state_dir(root, state_dir)
    probe = _nearest_existing_ancestor(resolved_state)
    writable = probe.exists() and os.access(probe, os.W_OK)
    if not writable:
        overall_ok = False
    checks.append(
        {
            "name": "state_dir_writable",
            "ok": writable,
            "detail": f"{resolved_state} (checked ancestor {probe})" if probe != resolved_state else str(resolved_state),
        }
    )

    # 5. .mallet/config.json syntax & field-type validation
    cfg_path = resolved_state / "config.json"
    if cfg_path.is_file():
        cfg_errors: list[str] = []
        try:
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                cfg_errors.append("config.json must be a JSON object")
            else:
                if "max_open_issues" in parsed:
                    v = parsed["max_open_issues"]
                    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                        cfg_errors.append("max_open_issues must be a positive integer")
                if "min_lens_version" in parsed:
                    v = parsed["min_lens_version"]
                    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                        cfg_errors.append("min_lens_version must be a positive integer")
                for list_key in ("lenses", "ignore_patterns", "ignore_globs", "priority_paths"):
                    if list_key in parsed:
                        val = parsed[list_key]
                        if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                            cfg_errors.append(f"{list_key} must be a list of non-empty strings")
        except json.JSONDecodeError as exc:
            cfg_errors.append(f"Invalid JSON in config.json: {exc}")
        cfg_ok = len(cfg_errors) == 0
        if not cfg_ok:
            overall_ok = False
        checks.append(
            {
                "name": "config_json",
                "ok": cfg_ok,
                "detail": str(cfg_path) if cfg_ok else "; ".join(cfg_errors),
            }
        )
    else:
        warnings.append(f"Config not found at {cfg_path}; run `mallet init` to scaffold defaults.")
        checks.append({"name": "config_json", "ok": True, "detail": "not initialized (using defaults)"})

    # 5b. Scan state directories for corrupt / unparseable JSON files
    corrupt_state_files: list[str] = []
    for sub in ("audits", "research", "experiments", "issues"):
        sub_dir = resolved_state / sub
        if not sub_dir.is_dir():
            continue
        for jf in sorted(sub_dir.rglob("*.json")):
            try:
                loaded = json.loads(jf.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict):
                    corrupt_state_files.append(f"{jf.relative_to(resolved_state).as_posix()}: top-level must be JSON object")
            except (json.JSONDecodeError, OSError) as exc:
                corrupt_state_files.append(f"{jf.relative_to(resolved_state).as_posix()}: {exc}")
    if corrupt_state_files:
        overall_ok = False
    checks.append(
        {
            "name": "state_json_integrity",
            "ok": len(corrupt_state_files) == 0,
            "detail": (
                "all state JSON files valid"
                if not corrupt_state_files
                else f"{len(corrupt_state_files)} corrupt state file(s): {'; '.join(corrupt_state_files[:5])}"
            ),
        }
    )

    # 6. Active verifier locks integrity check
    locks_dir = resolved_state / "locks"
    lock_files = sorted(locks_dir.glob("*.lock.json")) if locks_dir.is_dir() else []
    active_locks = len(lock_files)
    broken_locks: list[str] = []
    for lf in lock_files:
        try:
            res = check_lock(lf, repo=root)
            if not res["ok"]:
                overall_ok = False
                reasons = ", ".join(str(v.get("reason", "violation")) for v in res.get("violations", []))
                broken_locks.append(f"{lf.name}: {reasons}")
        except Exception as exc:
            overall_ok = False
            broken_locks.append(f"{lf.name}: {exc}")

    checks.append(
        {
            "name": "active_locks",
            "ok": len(broken_locks) == 0,
            "detail": (
                f"{active_locks} active lockfile(s), all intact"
                if not broken_locks
                else f"{len(broken_locks)}/{active_locks} lockfile(s) failed: {'; '.join(broken_locks)}"
            ),
        }
    )

    # 7. Optional toolchains (informational)
    toolchains = {tool: (shutil.which(tool) is not None) for tool in OPTIONAL_TOOLCHAINS}

    return {
        "ok": overall_ok,
        "repo": str(root),
        "state_dir": str(resolved_state),
        "shallow_clone": is_shallow,
        "active_locks": active_locks,
        "broken_locks": broken_locks,
        "corrupt_state_files": corrupt_state_files,
        "checks": checks,
        "warnings": warnings,
        "toolchains": toolchains,
    }
