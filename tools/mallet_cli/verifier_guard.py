"""SHA-256 cryptographic file locking, mutable allowlist, env guards, and median+MAD benchmark comparison."""

from __future__ import annotations

import hashlib
import json
import os
import statistics
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_audit import _match_pattern, resolve_repo_root, resolve_state_dir, run_git, utc_now_iso

_MAD_SCALE = 1.4826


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
) -> dict[str, Any]:
    if not files:
        raise ValueError("At least one file must be specified to create a verifier lock.")
    if metric_direction is not None and metric_direction not in ("maximize", "minimize"):
        raise ValueError("metric_direction must be 'maximize' or 'minimize'.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    locked: dict[str, dict[str, Any]] = {}

    for raw in files:
        p = Path(raw)
        abs_path = p.resolve() if p.is_absolute() else (root / p).resolve()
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

    if output is not None:
        lockfile_abs = output.resolve() if output.is_absolute() else (root / output).resolve()
    else:
        lockfile_abs = resolved_state / "locks" / f"{run_id}.lock.json"

    lockfile_abs.parent.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {
        "version": MALLET_VERSION,
        "run_id": run_id,
        "created_at": utc_now_iso(),
        "algorithm": "sha256",
        "repo_root": str(root),
        "files": dict(sorted(locked.items())),
    }
    if command:
        payload["command"] = command
    if metric_direction:
        payload["metric_direction"] = metric_direction
    if allow_mutable is not None:
        payload["allowed_mutable_globs"] = list(allow_mutable)
    if lock_env:
        payload["locked_env"] = {var: os.environ.get(var) for var in lock_env}
    if min_runs is not None or min_effect_pct is not None:
        payload["stats_policy"] = {
            "min_runs": min_runs if min_runs is not None else 5,
            "min_effect_pct": min_effect_pct if min_effect_pct is not None else 2.0,
            "method": "median_mad",
        }

    lockfile_abs.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    try:
        lockfile_display = lockfile_abs.relative_to(root).as_posix()
    except ValueError:
        lockfile_display = str(lockfile_abs)

    return {
        "lockfile": lockfile_display,
        "lockfile_abs": str(lockfile_abs),
        "run_id": run_id,
        "file_count": len(locked),
        "files": payload["files"],
        "allowed_mutable_globs": payload.get("allowed_mutable_globs"),
        "locked_env": payload.get("locked_env"),
        "stats_policy": payload.get("stats_policy"),
    }


def _git_dirty_files(repo: Path) -> list[str]:
    proc = run_git(repo, ["status", "--porcelain", "-uall"], check=False)
    if proc.returncode != 0 or not proc.stdout:
        return []
    dirty: list[str] = []
    for raw_line in proc.stdout.splitlines():
        if len(raw_line) < 4:
            continue
        path_part = raw_line[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        path_part = path_part.strip('"')
        if path_part:
            dirty.append(path_part)
    return dirty


def check_lock(lockfile: Path, repo: Path | None = None) -> dict[str, Any]:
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

    # 1. Verify SHA-256 of every locked file
    for rel_key, meta in files_spec.items():
        target = Path(rel_key)
        abs_target = target if target.is_absolute() else (base_root / target)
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

    # 2. Check mutable allowlist against git status --porcelain
    allowed_globs = payload.get("allowed_mutable_globs")
    if isinstance(allowed_globs, list):
        try:
            lock_rel = lock_path.relative_to(base_root).as_posix()
        except ValueError:
            lock_rel = None
        for dirty_path in _git_dirty_files(base_root):
            if dirty_path == lock_rel or dirty_path.startswith(".mallet/"):
                continue
            if not any(_match_pattern(dirty_path, glob) for glob in allowed_globs):
                violations.append(
                    {
                        "path": dirty_path,
                        "reason": "outside_mutable_allowlist",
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
        "checked_count": len(files_spec),
        "violations": violations,
    }


def _load_samples(path: Path) -> tuple[list[float], str | None]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    direction: str | None = None
    if isinstance(raw, list):
        samples = raw
    elif isinstance(raw, dict):
        direction = raw.get("direction") or raw.get("metric_direction")
        samples = raw.get("samples") if "samples" in raw else raw.get("values")
    else:
        samples = None
    if not isinstance(samples, list) or not all(isinstance(x, (int, float)) for x in samples):
        raise ValueError(f"Expected a JSON list of numbers or object with 'samples'/'values' in {path}")
    return [float(x) for x in samples], direction


def _median_and_mad(samples: list[float]) -> tuple[float, float]:
    med = float(statistics.median(samples))
    deviations = [abs(x - med) for x in samples]
    mad = float(statistics.median(deviations))
    return med, mad


def compare_benchmarks(
    baseline_path: Path,
    candidate_path: Path,
    min_runs: int = 5,
    min_effect_pct: float = 2.0,
    direction: str | None = None,
) -> dict[str, Any]:
    b_samples, b_dir = _load_samples(baseline_path)
    c_samples, c_dir = _load_samples(candidate_path)
    resolved_dir = direction or b_dir or c_dir or "minimize"
    if resolved_dir not in ("minimize", "maximize"):
        raise ValueError(f"Unsupported metric direction: {resolved_dir!r}")

    if len(b_samples) < min_runs or len(c_samples) < min_runs:
        return {
            "ok": False,
            "verdict": "INCONCLUSIVE_NOISE",
            "reason": f"Insufficient runs: baseline={len(b_samples)}, candidate={len(c_samples)}, required>={min_runs}",
            "direction": resolved_dir,
            "min_runs": min_runs,
            "min_effect_pct": min_effect_pct,
            "baseline": {"count": len(b_samples)},
            "candidate": {"count": len(c_samples)},
        }

    med_b, mad_b = _median_and_mad(b_samples)
    med_c, mad_c = _median_and_mad(c_samples)
    band_b = _MAD_SCALE * mad_b
    band_c = _MAD_SCALE * mad_c

    denom = abs(med_b) if med_b != 0 else 1.0
    if resolved_dir == "minimize":
        effect_pct = ((med_b - med_c) / denom) * 100.0
        separated_improved = (med_c + band_c) < (med_b - band_b)
        separated_regressed = (med_c - band_c) > (med_b + band_b)
    else:
        effect_pct = ((med_c - med_b) / denom) * 100.0
        separated_improved = (med_c - band_c) > (med_b + band_b)
        separated_regressed = (med_c + band_c) < (med_b - band_b)

    if effect_pct >= min_effect_pct and separated_improved:
        verdict = "IMPROVED"
        ok = True
        reason = (
            f"Statistically separated {effect_pct:.2f}% improvement "
            f"(>= {min_effect_pct:.2f}%, non-overlapping median+/-1.4826*MAD bands)."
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
            "or MAD bands overlap (noise)."
        )

    return {
        "ok": ok,
        "verdict": verdict,
        "reason": reason,
        "method": "median_mad",
        "direction": resolved_dir,
        "min_runs": min_runs,
        "min_effect_pct": min_effect_pct,
        "effect_pct": round(effect_pct, 4),
        "baseline": {
            "count": len(b_samples),
            "median": round(med_b, 6),
            "mad": round(mad_b, 6),
            "band": round(band_b, 6),
        },
        "candidate": {
            "count": len(c_samples),
            "median": round(med_c, 6),
            "mad": round(mad_c, 6),
            "band": round(band_c, 6),
        },
    }
