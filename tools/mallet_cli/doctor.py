"""Pre-flight environment readiness check (`mallet doctor`)."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from .git_audit import resolve_repo_root, resolve_state_dir, run_git

OPTIONAL_TOOLCHAINS = ("gh", "lean", "lake", "kani", "tlc", "verus", "dafny")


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

    # 2. Git CLI availability
    target = (repo or Path.cwd()).resolve()
    git_ver = run_git(target, ["--version"], check=False)
    git_ok = git_ver.returncode == 0
    if not git_ok:
        overall_ok = False
    checks.append(
        {
            "name": "git_cli",
            "ok": git_ok,
            "detail": git_ver.stdout.strip() if git_ok else (git_ver.stderr.strip() or "git not found"),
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

    # 4. State dir writability
    resolved_state = resolve_state_dir(root, state_dir)
    probe = resolved_state if resolved_state.exists() else resolved_state.parent
    writable = probe.exists() and os.access(probe, os.W_OK)
    if not writable:
        overall_ok = False
    checks.append(
        {
            "name": "state_dir_writable",
            "ok": writable,
            "detail": str(resolved_state),
        }
    )

    # 5. .mallet/config.json validity
    cfg_path = resolved_state / "config.json"
    if cfg_path.is_file():
        try:
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg_ok = isinstance(parsed, dict)
            cfg_detail = str(cfg_path) if cfg_ok else "config.json is not a JSON object"
        except json.JSONDecodeError as exc:
            cfg_ok = False
            cfg_detail = f"Invalid JSON in config.json: {exc}"
        if not cfg_ok:
            overall_ok = False
        checks.append({"name": "config_json", "ok": cfg_ok, "detail": cfg_detail})
    else:
        warnings.append(f"Config not found at {cfg_path}; run `mallet init` to scaffold defaults.")
        checks.append({"name": "config_json", "ok": True, "detail": "not initialized (using defaults)"})

    # 6. Active verifier locks
    locks_dir = resolved_state / "locks"
    active_locks = len(list(locks_dir.glob("*.json"))) if locks_dir.is_dir() else 0
    checks.append(
        {
            "name": "active_locks",
            "ok": True,
            "detail": f"{active_locks} active lockfile(s)",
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
        "checks": checks,
        "warnings": warnings,
        "toolchains": toolchains,
    }
