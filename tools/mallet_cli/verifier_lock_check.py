"""SHA-256 lock verification, path confinement, mutable-allowlist checks, and env guards."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .git_audit import (
    _match_pattern,
    ensure_contained_path,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
)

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


def _resolve_lock_repo_root(lock_path: Path, payload: dict[str, Any], repo: Path | None) -> Path:
    if repo is not None:
        return resolve_repo_root(repo, require_git=False)
    raw_root = payload.get("repo_root")
    if isinstance(raw_root, str) and raw_root.strip():
        p = Path(raw_root.strip())
        if p.is_absolute():
            return p.resolve()
        if lock_path.parent.name == "locks" and lock_path.parent.parent.name == ".mallet":
            return (lock_path.parent.parent.parent / p).resolve()
        return resolve_repo_root(None, require_git=False)
    return lock_path.parent


def _resolve_required_lock_path(root: Path, locks_dir: Path, spec: str) -> Path:
    raw = spec.strip()
    p = Path(raw)
    if p.is_absolute():
        return p.resolve()
    if "/" in raw or "\\" in raw:
        return (root / p).resolve()
    filename = raw if raw.endswith(".lock.json") else f"{raw}.lock.json"
    return ensure_contained_path(locks_dir, locks_dir / filename)


def check_lock(
    lockfile: Path,
    repo: Path | None = None,
    allow_missing_baseline: bool = False,
    sidecars: dict[str, Path] | None = None,
) -> dict[str, Any]:
    lock_path = lockfile.resolve()
    if not lock_path.is_file():
        raise FileNotFoundError(f"Lockfile not found: {lockfile}")

    payload = json.loads(lock_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Lockfile must contain a JSON object.")
    if payload.get("algorithm") != "sha256":
        raise ValueError(f"Unsupported lock algorithm: {payload.get('algorithm')!r}")

    base_root = _resolve_lock_repo_root(lock_path, payload, repo)

    raw_files = payload.get("files")
    violations: list[dict[str, Any]] = []
    if not isinstance(raw_files, dict) or len(raw_files) == 0:
        files_spec: dict[str, Any] = {}
        violations.append(
            {
                "path": str(lock_path),
                "reason": "EMPTY_LOCK_CONTRACT",
                "message": (
                    "Verifier lockfile has missing, non-object, or empty 'files' map; "
                    "at least one locked file is required."
                ),
            }
        )
    else:
        files_spec = raw_files

    # 1. Verify SHA-256 and symlink containment of every locked file
    for rel_key, meta in files_spec.items():
        if not isinstance(meta, dict):
            violations.append(
                {
                    "path": str(rel_key),
                    "reason": "EMPTY_LOCK_CONTRACT",
                    "message": f"Invalid file lock entry for {rel_key!r}; expected JSON object with sha256.",
                }
            )
            continue
        if not isinstance(rel_key, str) or not rel_key.strip():
            violations.append(
                {
                    "path": str(rel_key),
                    "reason": "PATH_TRAVERSAL",
                    "message": "Locked file key must be a non-empty repo-relative path.",
                }
            )
            continue
        target = Path(rel_key)
        if target.is_absolute() or ".." in target.parts:
            violations.append(
                {
                    "path": rel_key,
                    "reason": "PATH_TRAVERSAL",
                    "message": f"Locked file key {rel_key!r} must be a repo-relative path without '..' traversal.",
                }
            )
            continue
        abs_target = base_root / target
        resolved_target = abs_target.resolve()
        if not _is_within_root(resolved_target, base_root):
            violations.append(
                {
                    "path": rel_key,
                    "reason": "symlink_escape",
                    "target": str(resolved_target),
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

    # 4. Check declared portable sidecar hashes (alias -> external path)
    declared_sidecars = payload.get("sidecars")
    if isinstance(declared_sidecars, list) and declared_sidecars:
        sidecar_map = {str(k): Path(v) for k, v in (sidecars or {}).items()}
        for sc in declared_sidecars:
            if not isinstance(sc, dict):
                continue
            alias = str(sc.get("alias") or "").strip()
            expected_sha = sc.get("sha256")
            if not alias:
                continue
            if alias not in sidecar_map:
                violations.append(
                    {
                        "path": f"sidecar:{alias}",
                        "alias": alias,
                        "reason": "sidecar_unmapped",
                        "expected_sha256": expected_sha,
                        "actual_sha256": None,
                    }
                )
                continue
            sc_path = sidecar_map[alias].expanduser().resolve()
            if not sc_path.is_file():
                violations.append(
                    {
                        "path": f"sidecar:{alias}",
                        "alias": alias,
                        "reason": "sidecar_missing",
                        "expected_sha256": expected_sha,
                        "actual_sha256": None,
                    }
                )
                continue
            actual_sha, actual_size = sha256_file(sc_path)
            if actual_sha != expected_sha:
                violations.append(
                    {
                        "path": f"sidecar:{alias}",
                        "alias": alias,
                        "reason": "sidecar_modified",
                        "expected_sha256": expected_sha,
                        "actual_sha256": actual_sha,
                        "expected_bytes": sc.get("bytes"),
                        "actual_bytes": actual_size,
                    }
                )

    return {
        "ok": len(violations) == 0,
        "lockfile": str(lock_path),
        "run_id": payload.get("run_id"),
        "baseline_commit": payload.get("baseline_commit"),
        "baseline_dirty_files": baseline_dirty_files,
        "protected_files": sorted(files_spec.keys()),
        "checked_count": len(files_spec),
        "violations": violations,
    }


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
        fail_closed = bool(strict or required_list)
        return {
            "ok": not fail_closed,
            "reason": "state_dir_missing" if fail_closed else "no_locks_found",
            "strict": strict if fail_closed else False,
            "state_dir": str(resolved_state),
            "locks_dir": str(locks_dir),
            "checked_count": 0,
            "required_locks": required_list if fail_closed else [],
            "missing_locks": list(required_list) if fail_closed else [],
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
