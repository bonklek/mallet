"""SHA-256 cryptographic file locking, baseline-commit mutable allowlist, env guards, and locked verifier runner."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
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
from .hw_fingerprint import compare_hw_fingerprints
from .stats_compare import (
    _MAD_SCALE,
    _attach_hw_compatibility,
    _load_samples,
    _median_mad_quartiles,
    compare_benchmarks,
)
from .verifier_lock_check import (
    _EPHEMERAL_CACHE_DIRS,
    _EXCLUDED_OVERRIDE_DIRS,
    _OVERRIDE_FILENAMES,
    _OVERRIDE_REL_SUFFIXES,
    _find_env_override_files,
    _git_committed_changes_since,
    _git_dirty_files,
    _is_ephemeral_cache_path,
    _is_override_path,
    _is_within_root,
    _resolve_lock_repo_root,
    _resolve_required_lock_path,
    check_all_locks,
    check_lock,
    sha256_file,
)


_SIDECAR_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def parse_sidecar_specs(raw_specs: list[str] | None) -> dict[str, Path]:
    """Parse repeatable ALIAS=PATH sidecar specifications into a validated mapping."""
    result: dict[str, Path] = {}
    for raw in raw_specs or []:
        if "=" not in raw:
            raise ValueError(f"Invalid --sidecar {raw!r}: expected ALIAS=PATH.")
        alias, path_str = raw.split("=", 1)
        alias = alias.strip()
        path_str = path_str.strip()
        if not _SIDECAR_ALIAS_RE.match(alias):
            raise ValueError(
                f"Invalid sidecar alias {alias!r}: must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$."
            )
        if not path_str:
            raise ValueError(f"Invalid --sidecar {raw!r}: path must be non-empty.")
        if alias in result:
            raise ValueError(f"Duplicate sidecar alias: {alias!r}.")
        result[alias] = Path(path_str)
    return result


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
    sidecars: dict[str, Path] | None = None,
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
        abs_path = unres_path.resolve()
        if not _is_within_root(abs_path, root):
            if unres_path.is_symlink():
                raise ValueError(f"Verifier file symlink escapes repository root: {raw}")
            raise ValueError(f"Verifier file path escapes repository root: {raw}")
        if not abs_path.is_file():
            raise FileNotFoundError(f"Verifier file not found: {raw}")
        key = abs_path.relative_to(root).as_posix()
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
        "repo_root": ".",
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
    sidecar_entries: list[dict[str, Any]] = []
    if sidecars:
        for alias in sorted(sidecars.keys()):
            if not _SIDECAR_ALIAS_RE.match(alias):
                raise ValueError(
                    f"Invalid sidecar alias {alias!r}: must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$."
                )
            sc_path = Path(sidecars[alias]).expanduser().resolve()
            if not sc_path.is_file():
                raise FileNotFoundError(f"Sidecar file not found for alias '{alias}': {sidecars[alias]}")
            sc_digest, sc_size = sha256_file(sc_path)
            sidecar_entries.append(
                {
                    "alias": alias,
                    "sha256": sc_digest,
                    "bytes": sc_size,
                }
            )
        payload["sidecars"] = sidecar_entries
    if min_runs is not None or min_effect_pct is not None:
        payload["stats_policy"] = {
            "min_runs": min_runs if min_runs is not None else 5,
            "min_effect_pct": min_effect_pct if min_effect_pct is not None else 2.0,
            "method": "median_mad",
        }

    atomic_write_json(lockfile_abs, payload)

    res: dict[str, Any] = {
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
    if sidecar_entries:
        res["sidecars"] = sidecar_entries
    return res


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


def _runner_failure(
    effective_cmd: str,
    reason: str,
    *,
    pre_check: dict[str, Any] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    res: dict[str, Any] = {
        "ok": False,
        "command": effective_cmd,
        "pre_check": pre_check,
        "exit_code": None,
        "timed_out": False,
        "post_check": None,
        "stdout": "",
        "stderr": "",
        "duration_seconds": 0.0,
        "reason": reason,
    }
    res.update(extra)
    return res


def run_locked_verifier(
    lockfile: Path,
    command: str | None = None,
    repo: Path | None = None,
    timeout: int = 300,
    allow_missing_baseline: bool = False,
    extra_args: list[str] | None = None,
    sidecars: dict[str, Path] | None = None,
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
            return _runner_failure(effective_cmd, "extra_args_not_allowed")
        if any(tok in base_cmd for tok in _COMPOUND_SHELL_TOKENS):
            return _runner_failure(effective_cmd, "compound_command_extra_args")
        allowed_prefixes = payload.get("allowed_arg_prefixes")
        if isinstance(allowed_prefixes, list):
            for arg in extra_args_list:
                if arg.startswith("-") and not any(
                    _matches_arg_prefix(arg, str(pref)) for pref in allowed_prefixes
                ):
                    return _runner_failure(
                        effective_cmd,
                        "disallowed_verifier_arg",
                        disallowed_arg=arg,
                        allowed_arg_prefixes=allowed_prefixes,
                    )

    run_cwd = _resolve_lock_repo_root(lock_path, payload, repo)

    pre_check = check_lock(
        lock_path,
        repo=repo,
        allow_missing_baseline=allow_missing_baseline,
        sidecars=sidecars,
    )
    if not pre_check["ok"]:
        return _runner_failure(
            effective_cmd,
            "Pre-execution verifier lock check failed; command was not executed.",
            pre_check=pre_check,
        )

    t0 = time.monotonic()
    timed_out = False
    try:
        cmd_arg: Any = shlex.split(base_cmd) + extra_args_list if extra_args_list else base_cmd
        proc = subprocess.run(
            cmd_arg,
            shell=not extra_args_list,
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
        sidecars=sidecars,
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
