"""SHA-256 cryptographic file locking, baseline-commit mutable allowlist, env guards, and median+MAD+IQR benchmark comparison."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shlex
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .hw_fingerprint import compare_hw_fingerprints
from .git_audit import (
    _match_pattern,
    atomic_write_json,
    ensure_contained_path,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    utc_now_iso,
    validate_run_id,
)

_MAD_SCALE = 1.4826

_OVERRIDE_FILENAMES = frozenset({
    "sitecustomize.py",
    "usercustomize.py",
    "pytest.ini",
    ".pytest.ini",
})
_OVERRIDE_REL_SUFFIXES = (
    ".cargo/config.toml",
    ".cargo/config",
)
_EXCLUDED_OVERRIDE_DIRS = frozenset({
    "node_modules",
    "target",
    "vendor",
})
_EPHEMERAL_CACHE_DIRS = frozenset({
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
})


def _is_ephemeral_cache_path(path_part: str) -> bool:
    norm = path_part.replace("\\", "/")
    if norm.endswith(".pyc"):
        return True
    return any(part in _EPHEMERAL_CACHE_DIRS for part in Path(norm).parts)


def _is_within_root(resolved: Path, root: Path) -> bool:
    try:
        resolved.relative_to(root.resolve())
        return True
    except ValueError:
        return False


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def create_lock(
    run_id: str,
    files: list[str],
    repo: Path | None = None,
    output: Path | None = None,
    command: str | None = None,
    metric_direction: str | None = None,
    allow_mutable: list[str] | None = None,
    lock_env: list[str] | None = None,
    min_runs: int | None = None,
    min_effect_pct: float | None = None,
    state_dir: Path | None = None,
    allow_extra_args: bool = False,
    allowed_arg_prefixes: list[str] | None = None,
) -> dict[str, Any]:
    run_id = validate_run_id(run_id)
    if not files:
        raise ValueError("At least one file must be specified to create a verifier lock.")
    if metric_direction is not None and metric_direction not in ("maximize", "minimize"):
        raise ValueError("metric_direction must be 'maximize' or 'minimize'.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    locked: dict[str, dict[str, Any]] = {}

    for raw in files:
        p = Path(raw)
        unres_path = p if p.is_absolute() else (root / p)
        if unres_path.is_symlink() and not _is_within_root(unres_path.resolve(), root):
            raise ValueError(f"Verifier file symlink escapes repository root: {raw}")
        abs_path = unres_path.resolve()
        if not abs_path.is_file():
            raise FileNotFoundError(f"Verifier file not found: {raw}")
        try:
            key = abs_path.relative_to(root).as_posix()
        except ValueError:
            key = str(abs_path)
        hex_digest, size_bytes = sha256_file(abs_path)
        locked[key] = {
            "sha256": hex_digest,
            "size_bytes": size_bytes,
        }

    if allow_mutable:
        for locked_key in sorted(locked):
            for glob in allow_mutable:
                if _match_pattern(locked_key, glob):
                    raise ValueError(
                        f"Locked verifier file '{locked_key}' overlaps with --allow-mutable glob '{glob}'. "
                        "Verifier files must remain strictly immutable."
                    )

    if output is not None:
        lockfile_abs = output.resolve() if output.is_absolute() else (root / output).resolve()
    else:
        locks_dir = resolved_state / "locks"
        locks_dir.mkdir(parents=True, exist_ok=True)
        lockfile_abs = ensure_contained_path(locks_dir, locks_dir / f"{run_id}.lock.json")

    lockfile_abs.parent.mkdir(parents=True, exist_ok=True)

    head_proc = run_git(root, ["rev-parse", "HEAD"], check=False)
    baseline_commit = head_proc.stdout.strip() if head_proc.returncode == 0 else ""

    try:
        lockfile_display = lockfile_abs.relative_to(root).as_posix()
    except ValueError:
        lockfile_display = str(lockfile_abs)

    baseline_dirty_files = sorted(
        p
        for p in _git_dirty_files(root)
        if p != lockfile_display and not p.startswith(".mallet/")
    )
    baseline_dirty_hashes: dict[str, str | None] = {}
    for rel_dirty in baseline_dirty_files:
        dirty_path = root / rel_dirty
        if dirty_path.is_symlink() and not _is_within_root(dirty_path.resolve(), root):
            raise ValueError(f"Dirty file symlink escapes repository root: {rel_dirty}")
        if dirty_path.is_file():
            baseline_dirty_hashes[rel_dirty] = sha256_file(dirty_path)[0]
        else:
            baseline_dirty_hashes[rel_dirty] = None

    payload: dict[str, Any] = {
        "version": MALLET_VERSION,
        "run_id": run_id,
        "created_at": utc_now_iso(),
        "algorithm": "sha256",
        "repo_root": str(root),
        "baseline_commit": baseline_commit,
        "baseline_dirty_files": baseline_dirty_files,
        "baseline_dirty_hashes": baseline_dirty_hashes,
        "files": dict(sorted(locked.items())),
    }
    if command:
        payload["command"] = command
    if metric_direction:
        payload["metric_direction"] = metric_direction
    if allow_mutable is not None:
        payload["allowed_mutable_globs"] = list(allow_mutable)
    if allow_extra_args:
        payload["allow_extra_args"] = True
    if allowed_arg_prefixes is not None:
        payload["allowed_arg_prefixes"] = list(allowed_arg_prefixes)
    if lock_env:
        payload["locked_env"] = {var: os.environ.get(var) for var in lock_env}
    if min_runs is not None or min_effect_pct is not None:
        payload["stats_policy"] = {
            "min_runs": min_runs if min_runs is not None else 5,
            "min_effect_pct": min_effect_pct if min_effect_pct is not None else 2.0,
            "method": "median_mad",
        }

    atomic_write_json(lockfile_abs, payload)

    return {
        "lockfile": lockfile_display,
        "lockfile_abs": str(lockfile_abs),
        "run_id": run_id,
        "baseline_commit": baseline_commit,
        "baseline_dirty_files": baseline_dirty_files,
        "baseline_dirty_hashes": baseline_dirty_hashes,
        "file_count": len(locked),
        "files": payload["files"],
        "allowed_mutable_globs": payload.get("allowed_mutable_globs"),
        "allow_extra_args": bool(payload.get("allow_extra_args", False)),
        "allowed_arg_prefixes": payload.get("allowed_arg_prefixes"),
        "locked_env": payload.get("locked_env"),
        "stats_policy": payload.get("stats_policy"),
    }


def _git_dirty_files(repo: Path) -> list[str]:
    proc = run_git(repo, ["status", "--porcelain", "-z", "-uall"], check=False)
    if proc.returncode != 0 or not proc.stdout:
        return []
    dirty: list[str] = []
    tokens = proc.stdout.split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        xy = entry[:2]
        path_part = entry[3:]
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            i += 1  # Skip original source path in NUL-delimited rename/copy pair
        if path_part:
            dirty.append(path_part)
    return dirty


def _git_committed_changes_since(repo: Path, baseline_commit: str) -> tuple[bool, list[str]]:
    """Return (reachable, changed_files) for baseline_commit..HEAD."""
    if not baseline_commit:
        return True, []
    verify = run_git(repo, ["rev-parse", "--verify", f"{baseline_commit}^{{commit}}"], check=False)
    if verify.returncode != 0:
        return False, []
    proc = run_git(repo, ["diff", "--name-only", "-z", f"{baseline_commit}..HEAD"], check=False)
    if proc.returncode != 0:
        return False, []
    return True, [p for p in proc.stdout.split("\0") if p]


def _is_override_path(path_part: str) -> bool:
    norm = path_part.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    parts = Path(norm).parts
    if any(part in _EXCLUDED_OVERRIDE_DIRS for part in parts):
        return False
    name = Path(norm).name
    if name == ".env" or name.startswith(".env."):
        return True
    if name in _OVERRIDE_FILENAMES:
        return True
    return any(norm == suffix or norm.endswith("/" + suffix) for suffix in _OVERRIDE_REL_SUFFIXES)


def _find_env_override_files(repo: Path) -> list[str]:
    """Pathspec-scoped check for untracked or gitignored runtime/build override files."""
    found: list[str] = []
    seen: set[str] = set()
    proc = run_git(
        repo,
        [
            "status",
            "--porcelain",
            "--ignored=matching",
            "-z",
            "--",
            ".env",
            ".env.*",
            "**/.env",
            "**/.env.*",
            "sitecustomize.py",
            "**/sitecustomize.py",
            "usercustomize.py",
            "**/usercustomize.py",
            ".cargo/config.toml",
            "**/.cargo/config.toml",
            ".cargo/config",
            "**/.cargo/config",
            "pytest.ini",
            "**/pytest.ini",
            ".pytest.ini",
            "**/.pytest.ini",
            ":!node_modules",
            ":!**/node_modules",
            ":!target",
            ":!**/target",
            ":!vendor",
            ":!**/vendor",
        ],
        check=False,
    )
    if proc.returncode == 0 and proc.stdout:
        tokens = proc.stdout.split("\0")
        i = 0
        while i < len(tokens):
            entry = tokens[i]
            i += 1
            if len(entry) < 4:
                continue
            status_code = entry[:2]
            path_part = entry[3:]
            if status_code[0] in ("R", "C") or status_code[1] in ("R", "C"):
                i += 1
            if status_code not in ("!!", "??"):
                continue
            if path_part.endswith("/"):
                # Ignored directory (e.g. `.cargo/`); check known override files inside it.
                dir_rel = path_part.rstrip("/")
                if any(part in _EXCLUDED_OVERRIDE_DIRS for part in Path(dir_rel).parts):
                    continue
                for suffix in _OVERRIDE_REL_SUFFIXES:
                    candidate_rel = suffix if dir_rel == ".cargo" else f"{dir_rel}/{Path(suffix).name}"
                    if _is_override_path(candidate_rel) and (repo / candidate_rel).is_file():
                        if candidate_rel not in seen:
                            seen.add(candidate_rel)
                            found.append(candidate_rel)
                continue
            if _is_override_path(path_part) and path_part not in seen:
                seen.add(path_part)
                found.append(path_part)
    return found


def check_lock(
    lockfile: Path,
    repo: Path | None = None,
    allow_missing_baseline: bool = False,
) -> dict[str, Any]:
    lock_path = lockfile.resolve()
    if not lock_path.is_file():
        raise FileNotFoundError(f"Lockfile not found: {lockfile}")

    payload = json.loads(lock_path.read_text(encoding="utf-8"))
    if payload.get("algorithm") != "sha256":
        raise ValueError(f"Unsupported lock algorithm: {payload.get('algorithm')!r}")

    if repo is not None:
        base_root = resolve_repo_root(repo, require_git=False)
    elif isinstance(payload.get("repo_root"), str) and payload["repo_root"]:
        base_root = Path(payload["repo_root"]).resolve()
    else:
        base_root = lock_path.parent

    files_spec = payload.get("files", {})
    violations: list[dict[str, Any]] = []

    # 1. Verify SHA-256 and symlink containment of every locked file
    for rel_key, meta in files_spec.items():
        target = Path(rel_key)
        abs_target = target if target.is_absolute() else (base_root / target)
        if abs_target.is_symlink() and not _is_within_root(abs_target.resolve(), base_root):
            violations.append(
                {
                    "path": rel_key,
                    "reason": "symlink_escape",
                    "target": str(abs_target.resolve()),
                }
            )
            continue
        if not abs_target.is_file():
            violations.append(
                {
                    "path": rel_key,
                    "reason": "missing",
                    "expected_sha256": meta.get("sha256"),
                    "actual_sha256": None,
                }
            )
            continue
        actual_sha, actual_size = sha256_file(abs_target)
        expected_sha = meta.get("sha256")
        if actual_sha != expected_sha:
            violations.append(
                {
                    "path": rel_key,
                    "reason": "modified",
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual_sha,
                    "expected_size_bytes": meta.get("size_bytes"),
                    "actual_size_bytes": actual_size,
                }
            )

    # 2. Check dirty-file symlink containment and mutable allowlist (uncommitted, committed, overrides)
    allowed_globs = payload.get("allowed_mutable_globs")
    baseline_dirty_files = [
        str(p) for p in payload.get("baseline_dirty_files", []) if isinstance(p, str)
    ]
    baseline_dirty_set = set(baseline_dirty_files)
    raw_dirty_hashes = payload.get("baseline_dirty_hashes")
    baseline_dirty_hashes: dict[str, str | None] | None = (
        raw_dirty_hashes if isinstance(raw_dirty_hashes, dict) else None
    )

    try:
        lock_rel = lock_path.relative_to(base_root).as_posix()
    except ValueError:
        lock_rel = None

    dirty_files = _git_dirty_files(base_root)
    symlink_escaped_paths: set[str] = set()
    for p in dirty_files:
        if p == lock_rel or p.startswith(".mallet/"):
            continue
        abs_p = base_root / p
        if abs_p.is_symlink() and not _is_within_root(abs_p.resolve(), base_root):
            symlink_escaped_paths.add(p)
            violations.append(
                {
                    "path": p,
                    "reason": "symlink_escape",
                    "target": str(abs_p.resolve()),
                }
            )

    if isinstance(allowed_globs, list):
        seen_violation_paths: set[str] = set(symlink_escaped_paths)
        candidates: list[tuple[str, str]] = []
        for p in dirty_files:
            if p in seen_violation_paths:
                continue
            if p in baseline_dirty_set:
                if baseline_dirty_hashes is not None and p in baseline_dirty_hashes:
                    abs_p = base_root / p
                    actual_hash = sha256_file(abs_p)[0] if abs_p.is_file() else None
                    if actual_hash != baseline_dirty_hashes[p]:
                        candidates.append((p, "baseline_dirty_file_modified"))
                continue
            candidates.append((p, "outside_mutable_allowlist"))
        baseline_commit = str(payload.get("baseline_commit") or "").strip()
        baseline_reachable, committed_changes = _git_committed_changes_since(base_root, baseline_commit)
        if baseline_commit and not baseline_reachable and not allow_missing_baseline:
            violations.append(
                {
                    "reason": "baseline_commit_unreachable",
                    "baseline_commit": baseline_commit,
                    "message": (
                        "baseline_commit is not reachable in git history (shallow clone or rebase); "
                        "pass --allow-missing-baseline to override."
                    ),
                }
            )
        for p in committed_changes:
            candidates.append((p, "committed_outside_mutable_allowlist"))
        for p in _find_env_override_files(base_root):
            candidates.append((p, "env_override_outside_mutable_allowlist"))

        for changed_path, reason in candidates:
            if changed_path == lock_rel or changed_path.startswith(".mallet/"):
                continue
            if reason == "outside_mutable_allowlist" and _is_ephemeral_cache_path(changed_path):
                continue
            if changed_path in seen_violation_paths:
                continue
            if not any(_match_pattern(changed_path, glob) for glob in allowed_globs):
                seen_violation_paths.add(changed_path)
                violations.append(
                    {
                        "path": changed_path,
                        "reason": reason,
                        "allowed_mutable_globs": allowed_globs,
                    }
                )

    # 3. Check locked environment variables
    locked_env = payload.get("locked_env")
    if isinstance(locked_env, dict):
        for var, expected_val in locked_env.items():
            actual_val = os.environ.get(var)
            if actual_val != expected_val:
                violations.append(
                    {
                        "env_var": var,
                        "reason": "env_changed",
                        "expected": expected_val,
                        "actual": actual_val,
                    }
                )

    return {
        "ok": len(violations) == 0,
        "lockfile": str(lock_path),
        "run_id": payload.get("run_id"),
        "baseline_commit": payload.get("baseline_commit"),
        "baseline_dirty_files": baseline_dirty_files,
        "checked_count": len(files_spec),
        "violations": violations,
    }


def _resolve_required_lock_path(root: Path, locks_dir: Path, spec: str) -> Path:
    raw = spec.strip()
    p = Path(raw)
    if p.is_absolute():
        return p.resolve()
    if "/" in raw or "\\" in raw:
        return (root / p).resolve()
    filename = raw if raw.endswith(".lock.json") else f"{raw}.lock.json"
    return ensure_contained_path(locks_dir, locks_dir / filename)


def check_all_locks(
    repo: Path | None = None,
    state_dir: Path | None = None,
    required_locks: list[str] | None = None,
    strict: bool = False,
    allow_missing_baseline: bool = False,
) -> dict[str, Any]:
    """Verify all lockfiles in state_dir/locks, with opt-in strict mode and required lock enforcement."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    locks_dir = resolved_state / "locks"
    required_list = [str(r).strip() for r in (required_locks or []) if str(r).strip()]

    if not resolved_state.is_dir() or not locks_dir.is_dir():
        if strict or required_list:
            return {
                "ok": False,
                "reason": "state_dir_missing",
                "strict": strict,
                "state_dir": str(resolved_state),
                "locks_dir": str(locks_dir),
                "checked_count": 0,
                "required_locks": required_list,
                "missing_locks": list(required_list),
                "failed_locks": [],
                "results": [],
            }
        return {
            "ok": True,
            "reason": "no_locks_found",
            "strict": False,
            "state_dir": str(resolved_state),
            "locks_dir": str(locks_dir),
            "checked_count": 0,
            "required_locks": [],
            "missing_locks": [],
            "failed_locks": [],
            "results": [],
        }

    target_paths: list[Path] = []
    seen_resolved: set[Path] = set()
    for lp in sorted(locks_dir.glob("*.lock.json")):
        rp = lp.resolve()
        if rp not in seen_resolved:
            seen_resolved.add(rp)
            target_paths.append(rp)

    missing_locks: list[str] = []
    for req in required_list:
        cand = _resolve_required_lock_path(root, locks_dir, req)
        if cand.is_file():
            if cand not in seen_resolved:
                seen_resolved.add(cand)
                target_paths.append(cand)
        else:
            missing_locks.append(req)

    results: list[dict[str, Any]] = []
    failed_locks: list[str] = []
    for lp in target_paths:
        try:
            res = check_lock(lp, repo=root, allow_missing_baseline=allow_missing_baseline)
        except (ValueError, json.JSONDecodeError, OSError) as exc:
            res = {
                "ok": False,
                "lockfile": str(lp),
                "run_id": None,
                "violations": [{"path": str(lp), "reason": "invalid_lockfile", "error": str(exc)}],
            }
        results.append(res)
        if not res["ok"]:
            failed_locks.append(str(lp))

    if missing_locks:
        ok = False
        reason = "missing_required_locks"
    elif strict and len(results) == 0:
        ok = False
        reason = "no_locks_found_in_strict_mode"
    elif failed_locks:
        ok = False
        reason = "lock_violations_found"
    else:
        ok = True
        reason = "all_locks_valid" if results else "no_locks_found"

    return {
        "ok": ok,
        "reason": reason,
        "strict": strict,
        "state_dir": str(resolved_state),
        "locks_dir": str(locks_dir),
        "checked_count": len(results),
        "required_locks": required_list,
        "missing_locks": missing_locks,
        "failed_locks": failed_locks,
        "results": results,
    }


def _coerce_text(val: str | bytes | None) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return val


_COMPOUND_SHELL_TOKENS = ("&&", "||", ";", "|", "\n", "`", "$(")


def _matches_arg_prefix(arg: str, prefix: str) -> bool:
    if arg == prefix:
        return True
    if prefix.endswith(("=", "-")):
        return arg.startswith(prefix)
    return arg.startswith(prefix + "=")


def run_locked_verifier(
    lockfile: Path,
    command: str | None = None,
    repo: Path | None = None,
    timeout: int = 300,
    allow_missing_baseline: bool = False,
    extra_args: list[str] | None = None,
) -> dict[str, Any]:
    """Atomically gate verifier execution with pre-check, bounded run, and post-check."""
    if timeout < 1:
        raise ValueError("timeout must be >= 1 second.")

    lock_path = lockfile.resolve()
    if not lock_path.is_file():
        raise FileNotFoundError(f"Lockfile not found: {lockfile}")

    payload = json.loads(lock_path.read_text(encoding="utf-8"))
    locked_cmd = str(payload.get("command") or "").strip()
    cli_cmd = str(command or "").strip()

    if locked_cmd and cli_cmd and cli_cmd != locked_cmd:
        raise ValueError(
            f"Cannot override locked verifier command {locked_cmd!r} with {cli_cmd!r}."
        )
    base_cmd = locked_cmd or cli_cmd
    if not base_cmd:
        raise ValueError("No verifier command found in lockfile and no --command was provided.")

    extra_args_list = [str(a) for a in (extra_args or [])]
    effective_cmd = (
        f"{base_cmd} {shlex.join(extra_args_list)}" if extra_args_list else base_cmd
    )

    if extra_args_list:
        if payload.get("allow_extra_args") is not True:
            return {
                "ok": False,
                "command": effective_cmd,
                "pre_check": None,
                "exit_code": None,
                "timed_out": False,
                "post_check": None,
                "stdout": "",
                "stderr": "",
                "duration_seconds": 0.0,
                "reason": "extra_args_not_allowed",
            }
        if any(tok in base_cmd for tok in _COMPOUND_SHELL_TOKENS):
            return {
                "ok": False,
                "command": effective_cmd,
                "pre_check": None,
                "exit_code": None,
                "timed_out": False,
                "post_check": None,
                "stdout": "",
                "stderr": "",
                "duration_seconds": 0.0,
                "reason": "compound_command_extra_args",
            }
        allowed_prefixes = payload.get("allowed_arg_prefixes")
        if isinstance(allowed_prefixes, list):
            for arg in extra_args_list:
                if arg.startswith("-") and not any(
                    _matches_arg_prefix(arg, str(pref)) for pref in allowed_prefixes
                ):
                    return {
                        "ok": False,
                        "command": effective_cmd,
                        "pre_check": None,
                        "exit_code": None,
                        "timed_out": False,
                        "post_check": None,
                        "stdout": "",
                        "stderr": "",
                        "duration_seconds": 0.0,
                        "reason": "disallowed_verifier_arg",
                        "disallowed_arg": arg,
                        "allowed_arg_prefixes": allowed_prefixes,
                    }

    if repo is not None:
        run_cwd = resolve_repo_root(repo, require_git=False)
    elif isinstance(payload.get("repo_root"), str) and payload["repo_root"]:
        run_cwd = Path(payload["repo_root"]).resolve()
    else:
        run_cwd = lock_path.parent

    pre_check = check_lock(
        lock_path,
        repo=repo,
        allow_missing_baseline=allow_missing_baseline,
    )
    if not pre_check["ok"]:
        return {
            "ok": False,
            "command": effective_cmd,
            "pre_check": pre_check,
            "exit_code": None,
            "timed_out": False,
            "post_check": None,
            "stdout": "",
            "stderr": "",
            "duration_seconds": 0.0,
            "reason": "Pre-execution verifier lock check failed; command was not executed.",
        }

    t0 = time.monotonic()
    timed_out = False
    try:
        if extra_args_list:
            argv = shlex.split(base_cmd) + extra_args_list
            proc = subprocess.run(
                argv,
                shell=False,
                cwd=str(run_cwd),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        else:
            proc = subprocess.run(
                base_cmd,
                shell=True,
                cwd=str(run_cwd),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        exit_code: int | None = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        stdout = _coerce_text(exc.stdout)
        stderr = _coerce_text(exc.stderr)
    except OSError as exc:
        exit_code = 127
        stdout = ""
        stderr = str(exc)
    duration_seconds = round(time.monotonic() - t0, 4)

    post_check = check_lock(
        lock_path,
        repo=repo,
        allow_missing_baseline=allow_missing_baseline,
    )
    ok = (
        bool(pre_check["ok"])
        and (exit_code == 0)
        and (not timed_out)
        and bool(post_check["ok"])
    )

    if not post_check["ok"]:
        reason = "Post-execution verifier lock check failed (mid-run modification detected)."
    elif timed_out:
        reason = f"Verifier command timed out after {timeout}s."
    elif exit_code != 0:
        reason = f"Verifier command exited with non-zero code {exit_code}."
    else:
        reason = "Pre-check, verifier execution, and post-check all passed."

    return {
        "ok": ok,
        "command": effective_cmd,
        "pre_check": pre_check,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "post_check": post_check,
        "stdout": stdout,
        "stderr": stderr,
        "duration_seconds": duration_seconds,
        "reason": reason,
    }


def _load_samples(path: Path) -> tuple[list[float], str | None, bool, dict[str, Any] | None]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    direction: str | None = None
    interleaved = False
    hw_fp: dict[str, Any] | None = None
    if isinstance(raw, list):
        samples = raw
    elif isinstance(raw, dict):
        direction = raw.get("direction") or raw.get("metric_direction")
        interleaved = bool(raw.get("interleaved", False))
        raw_hw = raw.get("hw_fingerprint")
        if isinstance(raw_hw, dict):
            hw_fp = raw_hw
        samples = raw.get("samples") if "samples" in raw else raw.get("values")
    else:
        samples = None
    if not isinstance(samples, list) or not all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))
        for x in samples
    ):
        raise ValueError(
            f"Expected a JSON list of finite numbers or object with 'samples'/'values' in {path}"
        )
    return [float(x) for x in samples], direction, interleaved, hw_fp


def _attach_hw_compatibility(
    result: dict[str, Any],
    hw_compat: dict[str, Any] | None,
) -> dict[str, Any]:
    if hw_compat is None:
        return result
    result["hw_compatibility"] = hw_compat
    if hw_compat.get("severity") != "none":
        diff_desc = ", ".join(
            f"{d['field']} ({d['baseline']} vs {d['candidate']})"
            for d in hw_compat.get("diffs", [])
        )
        msg = (
            f"Hardware/runtime fingerprint {hw_compat['severity']}: {diff_desc}"
            if diff_desc
            else f"Hardware/runtime fingerprint {hw_compat['severity']} detected."
        )
        result.setdefault("warnings", []).append(msg)
    return result


def _median_mad_quartiles(samples: list[float]) -> tuple[float, float, float, float]:
    med = float(statistics.median(samples))
    deviations = [abs(x - med) for x in samples]
    mad = float(statistics.median(deviations))
    if len(samples) >= 2:
        qs = statistics.quantiles(samples, n=4, method="inclusive")
        q25, q75 = float(qs[0]), float(qs[2])
    else:
        q25 = q75 = med
    return med, mad, q25, q75


def compare_benchmarks(
    baseline_path: Path,
    candidate_path: Path,
    min_runs: int = 5,
    min_effect_pct: float = 2.0,
    direction: str | None = None,
) -> dict[str, Any]:
    b_samples, b_dir, b_interleaved, b_hw = _load_samples(baseline_path)
    c_samples, c_dir, c_interleaved, c_hw = _load_samples(candidate_path)
    hw_compat = (
        compare_hw_fingerprints(b_hw, c_hw)
        if b_hw is not None and c_hw is not None
        else None
    )
    resolved_dir = direction or b_dir or c_dir or "minimize"
    interleaved = b_interleaved or c_interleaved
    if resolved_dir not in ("minimize", "maximize"):
        raise ValueError(f"Unsupported metric direction: {resolved_dir!r}")

    if len(b_samples) < min_runs or len(c_samples) < min_runs:
        return _attach_hw_compatibility(
            {
                "ok": False,
                "verdict": "INCONCLUSIVE_NOISE",
                "reason": f"Insufficient runs: baseline={len(b_samples)}, candidate={len(c_samples)}, required>={min_runs}",
                "direction": resolved_dir,
                "interleaved": interleaved,
                "min_runs": min_runs,
                "min_effect_pct": min_effect_pct,
                "baseline": {"count": len(b_samples)},
                "candidate": {"count": len(c_samples)},
            },
            hw_compat,
        )

    med_b, mad_b, q25_b, q75_b = _median_mad_quartiles(b_samples)
    med_c, mad_c, q25_c, q75_c = _median_mad_quartiles(c_samples)
    band_b = _MAD_SCALE * mad_b
    band_c = _MAD_SCALE * mad_c

    denom = abs(med_b) if med_b != 0 else 1.0
    noise_floor = abs(med_b) * (min_effect_pct / 100.0)

    baseline_stats = {
        "count": len(b_samples),
        "median": round(med_b, 6),
        "mad": round(mad_b, 6),
        "band": round(band_b, 6),
        "q25": round(q25_b, 6),
        "q75": round(q75_b, 6),
    }
    candidate_stats = {
        "count": len(c_samples),
        "median": round(med_c, 6),
        "mad": round(mad_c, 6),
        "band": round(band_c, 6),
        "q25": round(q25_c, 6),
        "q75": round(q75_c, 6),
    }

    # Paired per-trial delta path when both payloads declare interleaved=true and equal N >= min_runs
    if b_interleaved and c_interleaved and len(b_samples) == len(c_samples):
        deltas = [
            (b - c) if resolved_dir == "minimize" else (c - b)
            for b, c in zip(b_samples, c_samples)
        ]
        n_pairs = len(deltas)
        med_d, mad_d, q25_d, q75_d = _median_mad_quartiles(deltas)
        band_d = _MAD_SCALE * mad_d
        effect_pct = (med_d / denom) * 100.0
        pos_count = sum(1 for d in deltas if d > 0)
        neg_count = sum(1 for d in deltas if d < 0)
        pos_ratio = pos_count / n_pairs
        neg_ratio = neg_count / n_pairs
        effective_sep = max(band_d, noise_floor)

        paired_improved = (
            med_d >= effective_sep
            and (med_d - band_d) > 0
            and q25_d > 0
            and pos_ratio >= 0.75
        )
        paired_regressed = (
            (-med_d) >= effective_sep
            and (med_d + band_d) < 0
            and q75_d < 0
            and neg_ratio >= 0.75
        )

        if effect_pct >= min_effect_pct and paired_improved:
            verdict = "IMPROVED"
            ok = True
            reason = (
                f"Paired interleaved {effect_pct:.2f}% improvement "
                f"(>= {min_effect_pct:.2f}%, {pos_count}/{n_pairs} trials improved, "
                "non-overlapping paired MAD/IQR)."
            )
        elif paired_regressed and effect_pct <= -min_effect_pct:
            verdict = "REGRESSED"
            ok = False
            reason = (
                f"Paired interleaved {abs(effect_pct):.2f}% regression "
                f"({neg_count}/{n_pairs} trials regressed)."
            )
        else:
            verdict = "INCONCLUSIVE_NOISE"
            ok = False
            reason = (
                f"Paired interleaved effect {effect_pct:.2f}% is below threshold "
                f"({min_effect_pct:.2f}%), lacks sign consistency, or crosses zero."
            )

        return _attach_hw_compatibility(
            {
                "ok": ok,
                "verdict": verdict,
                "reason": reason,
                "method": "paired_median_mad",
                "direction": resolved_dir,
                "interleaved": True,
                "min_runs": min_runs,
                "min_effect_pct": min_effect_pct,
                "noise_floor": round(noise_floor, 6),
                "effect_pct": round(effect_pct, 4),
                "paired": {
                    "count": n_pairs,
                    "median_delta": round(med_d, 6),
                    "mad_delta": round(mad_d, 6),
                    "band_delta": round(band_d, 6),
                    "q25_delta": round(q25_d, 6),
                    "q75_delta": round(q75_d, 6),
                    "positive_count": pos_count,
                    "negative_count": neg_count,
                    "sign_consistency": round(max(pos_ratio, neg_ratio), 4),
                },
                "baseline": baseline_stats,
                "candidate": candidate_stats,
            },
            hw_compat,
        )

    effective_sep = max(band_b + band_c, noise_floor)
    delta = med_b - med_c if resolved_dir == "minimize" else med_c - med_b
    effect_pct = (delta / denom) * 100.0

    # Check both MAD+floor separation AND IQR separation (guards against quantized MAD==0 ties)
    if resolved_dir == "minimize":
        mad_improved = delta >= effective_sep and (med_c + band_c) < (med_b - band_b)
        iqr_improved = q75_c < q25_b
        mad_regressed = (-delta) >= effective_sep and (med_c - band_c) > (med_b + band_b)
        iqr_regressed = q25_c > q75_b
    else:
        mad_improved = delta >= effective_sep and (med_c - band_c) > (med_b + band_b)
        iqr_improved = q25_c > q75_b
        mad_regressed = (-delta) >= effective_sep and (med_c + band_c) < (med_b - band_b)
        iqr_regressed = q75_c < q25_b

    separated_improved = mad_improved and iqr_improved
    separated_regressed = mad_regressed and iqr_regressed

    if effect_pct >= min_effect_pct and separated_improved:
        verdict = "IMPROVED"
        ok = True
        reason = (
            f"Statistically separated {effect_pct:.2f}% improvement "
            f"(>= {min_effect_pct:.2f}%, non-overlapping MAD/IQR bands)."
        )
    elif separated_regressed and effect_pct <= -min_effect_pct:
        verdict = "REGRESSED"
        ok = False
        reason = f"Statistically separated {abs(effect_pct):.2f}% regression."
    else:
        verdict = "INCONCLUSIVE_NOISE"
        ok = False
        reason = (
            f"Effect {effect_pct:.2f}% is below threshold ({min_effect_pct:.2f}%) "
            "or MAD/IQR bands overlap (noise)."
        )

    return _attach_hw_compatibility(
        {
            "ok": ok,
            "verdict": verdict,
            "reason": reason,
            "method": "median_mad",
            "direction": resolved_dir,
            "interleaved": interleaved,
            "min_runs": min_runs,
            "min_effect_pct": min_effect_pct,
            "noise_floor": round(noise_floor, 6),
            "effect_pct": round(effect_pct, 4),
            "baseline": baseline_stats,
            "candidate": candidate_stats,
        },
        hw_compat,
    )
