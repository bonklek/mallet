"""GEPA / DGM Verifier-Locked 3D Pareto Harness & Process Evolution Engine (`mallet evolve`)."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_audit import (
    atomic_write_json,
    ensure_contained_path,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .verifier_guard import check_lock as _check_verifier_lock

_EVOLVE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_TRACE_TOKEN_RE = re.compile(r"[a-z][a-z0-9_-]{2,}")
_TRACE_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "line",
        "file",
        "error",
        "failed",
        "failure",
        "expected",
        "actual",
        "when",
        "while",
        "after",
        "before",
        "into",
        "not",
        "was",
        "were",
    }
)
_AXES: tuple[str, ...] = ("quality", "efficiency", "safety")


def _validate_evolve_id(raw_id: str, field_name: str = "run_id") -> str:
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    clean = raw_id.strip()
    if ".." in clean or "/" in clean or "\\" in clean or "\x00" in clean or not _EVOLVE_ID_RE.match(clean):
        raise ValueError(
            f"Invalid {field_name} {raw_id!r}: must match ^[a-z0-9][a-z0-9_-]{{1,63}}$."
        )
    return clean


def _validate_score(val: Any, axis: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise ValueError(f"Score '{axis}' must be a finite number, got {val!r}")
    return round(float(val), 6)


def _evolve_dir(resolved_state: Path) -> Path:
    return resolved_state / "evolve"


def _archive_path(resolved_state: Path, run_id: str) -> Path:
    clean_id = _validate_evolve_id(run_id, "run_id")
    edir = _evolve_dir(resolved_state)
    return ensure_contained_path(edir, edir / f"{clean_id}.json")


def _load_archive(path: Path, clean_id: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Evolve archive not found: {clean_id}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"Corrupted evolve archive '{clean_id}': {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("candidates"), list):
        raise ValueError(f"Corrupted evolve archive '{clean_id}': invalid structure.")
    return raw


def _resolve_lockfile_path(root: Path, resolved_state: Path, evaluator_lock: str) -> Path:
    locks_dir = resolved_state / "locks"
    raw = evaluator_lock.strip()
    cand_direct = Path(raw)
    if cand_direct.is_absolute() and cand_direct.is_file():
        return cand_direct
    if (root / raw).is_file():
        return (root / raw).resolve()
    if raw.endswith(".lock.json"):
        return locks_dir / raw
    return locks_dir / f"{raw}.lock.json"


def _enforce_evaluator_lock(root: Path, resolved_state: Path, evaluator_lock: str | None) -> None:
    if not evaluator_lock:
        return
    lock_path = _resolve_lockfile_path(root, resolved_state, evaluator_lock)
    if not lock_path.is_file():
        raise ValueError(
            f"LOCKED_EVALUATOR_MUTATED: evaluator lock '{evaluator_lock}' not found at {lock_path}"
        )
    try:
        res = _check_verifier_lock(lock_path, repo=root)
    except Exception as exc:
        raise ValueError(
            f"LOCKED_EVALUATOR_MUTATED: failed to verify evaluator lock '{evaluator_lock}': {exc}"
        ) from exc
    if not res.get("ok"):
        violations = res.get("violations") or []
        raise ValueError(
            f"LOCKED_EVALUATOR_MUTATED: evaluator lock '{evaluator_lock}' violated "
            f"({len(violations)} violation(s))"
        )


def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    ge_all = all(float(a[ax]) >= float(b[ax]) for ax in _AXES)
    gt_any = any(float(a[ax]) > float(b[ax]) for ax in _AXES)
    return ge_all and gt_any


def _recompute_pareto_frontier(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    frontier: list[dict[str, Any]] = []
    for idx, cand in enumerate(candidates):
        dominated = any(
            j != idx and _dominates(other, cand)
            for j, other in enumerate(candidates)
        )
        cand["is_frontier"] = not dominated
        if cand["is_frontier"]:
            frontier.append(cand)
    return frontier


def init_evolve_archive(
    repo: Path | None = None,
    *,
    run_id: str,
    target_artifact: str,
    evaluator_lock: str | None = None,
    description: str = "",
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Initialize a new verifier-locked 3D Pareto evolution archive under <state_dir>/evolve/<run_id>.json."""
    clean_id = _validate_evolve_id(run_id, "run_id")
    if not isinstance(target_artifact, str) or not target_artifact.strip():
        raise ValueError("target_artifact must be a non-empty string.")
    if evaluator_lock is not None and (not isinstance(evaluator_lock, str) or not evaluator_lock.strip()):
        raise ValueError("evaluator_lock must be a non-empty string or None.")
    if not isinstance(description, str):
        raise ValueError("description must be a string.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _archive_path(resolved_state, clean_id)

    with state_lock(resolved_state, "evolve"):
        if path.is_file():
            raise ValueError(f"Evolve archive already exists for run_id '{clean_id}': {path}")
        now = utc_now_iso()
        doc: dict[str, Any] = {
            "version": MALLET_VERSION,
            "run_id": clean_id,
            "target_artifact": target_artifact.strip(),
            "evaluator_lock": evaluator_lock.strip() if evaluator_lock else None,
            "description": description.strip(),
            "promoted_candidate_id": None,
            "promoted_reason": None,
            "promoted_at": None,
            "candidates": [],
            "created_at": now,
            "updated_at": now,
        }
        atomic_write_json(path, doc)

    return doc


def record_evolve_candidate(
    repo: Path | None = None,
    *,
    run_id: str,
    candidate_id: str,
    parent_id: str | None = None,
    quality: float,
    efficiency: float,
    safety: float,
    mutation_hypothesis: str = "",
    failure_trace: str = "",
    artifact_ref: str = "",
    check_lock: bool = True,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Record a scored candidate after verifying any locked evaluator and recompute the 3D Pareto frontier."""
    clean_run = _validate_evolve_id(run_id, "run_id")
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise ValueError("candidate_id must be a non-empty string.")
    clean_cand_id = candidate_id.strip()
    if parent_id is not None and (not isinstance(parent_id, str) or not parent_id.strip()):
        raise ValueError("parent_id must be a non-empty string or None.")

    q = _validate_score(quality, "quality")
    e = _validate_score(efficiency, "efficiency")
    s = _validate_score(safety, "safety")

    if not isinstance(mutation_hypothesis, str):
        raise ValueError("mutation_hypothesis must be a string.")
    if not isinstance(failure_trace, str):
        raise ValueError("failure_trace must be a string.")
    if not isinstance(artifact_ref, str):
        raise ValueError("artifact_ref must be a string.")
    if not isinstance(check_lock, bool):
        raise ValueError("check_lock must be a boolean.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _archive_path(resolved_state, clean_run)

    with state_lock(resolved_state, "evolve"):
        doc = _load_archive(path, clean_run)
        if check_lock:
            _enforce_evaluator_lock(root, resolved_state, doc.get("evaluator_lock"))

        candidates: list[dict[str, Any]] = doc["candidates"]
        if any(c.get("candidate_id") == clean_cand_id for c in candidates):
            raise ValueError(f"Duplicate candidate_id '{clean_cand_id}' in evolve archive '{clean_run}'.")

        now = utc_now_iso()
        cand: dict[str, Any] = {
            "candidate_id": clean_cand_id,
            "parent_id": parent_id.strip() if parent_id else None,
            "quality": q,
            "efficiency": e,
            "safety": s,
            "mutation_hypothesis": mutation_hypothesis.strip(),
            "failure_trace": failure_trace.strip(),
            "artifact_ref": artifact_ref.strip(),
            "is_frontier": True,
            "recorded_at": now,
        }
        candidates.append(cand)
        frontier = _recompute_pareto_frontier(candidates)
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    return {
        "run_id": clean_run,
        "candidate": cand,
        "total_candidates": len(candidates),
        "frontier_count": len(frontier),
        "is_frontier": cand["is_frontier"],
    }


def get_pareto_frontier(
    repo: Path | None = None,
    *,
    run_id: str,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Return the current 3D Pareto frontier and headroom hint for an evolve archive."""
    clean_run = _validate_evolve_id(run_id, "run_id")
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _archive_path(resolved_state, clean_run)
    doc = _load_archive(path, clean_run)
    candidates = doc["candidates"]
    frontier = _recompute_pareto_frontier(candidates)

    if not frontier:
        headroom_hint = "No candidates recorded yet; record a baseline candidate to anchor the frontier."
    else:
        best_by_axis = {ax: max(float(c[ax]) for c in frontier) for ax in _AXES}
        weakest = min(_AXES, key=lambda ax: best_by_axis[ax])
        headroom_hint = (
            f"Lowest frontier peak is '{weakest}' (max={best_by_axis[weakest]}); "
            f"mutate top frontier candidates to push '{weakest}' without regressing other axes."
        )

    return {
        "run_id": clean_run,
        "target_artifact": doc["target_artifact"],
        "evaluator_lock": doc.get("evaluator_lock"),
        "total_candidates": len(candidates),
        "frontier_count": len(frontier),
        "frontier": frontier,
        "promoted_candidate_id": doc.get("promoted_candidate_id"),
        "headroom_hint": headroom_hint,
    }


def reflect_on_traces(
    repo: Path | None = None,
    *,
    run_id: str,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """GEPA-style reflective trace analysis over dominated/low-scoring candidates."""
    clean_run = _validate_evolve_id(run_id, "run_id")
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _archive_path(resolved_state, clean_run)
    doc = _load_archive(path, clean_run)
    candidates = doc["candidates"]
    _recompute_pareto_frontier(candidates)

    if not candidates:
        return {
            "run_id": clean_run,
            "analyzed_candidates": 0,
            "weakest_axis": None,
            "recurring_failure_tokens": [],
            "reflection_hypotheses": [
                "Record at least one baseline candidate with scores and failure_trace to enable GEPA reflection."
            ],
        }

    # Focus reflection on dominated candidates and any candidate with a non-empty failure_trace
    focus = [c for c in candidates if (not c["is_frontier"]) or bool(c.get("failure_trace"))]
    if not focus:
        focus = list(candidates)

    axis_means = {ax: sum(float(c[ax]) for c in focus) / len(focus) for ax in _AXES}
    weakest_axis = min(_AXES, key=lambda ax: (axis_means[ax], _AXES.index(ax)))

    token_counts: Counter[str] = Counter()
    for c in focus:
        trace = str(c.get("failure_trace") or "").lower()
        for tok in set(_TRACE_TOKEN_RE.findall(trace)):
            if tok not in _TRACE_STOPWORDS:
                token_counts[tok] += 1

    recurring_tokens = [
        {"token": tok, "count": cnt}
        for tok, cnt in sorted(token_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
    ]

    hypotheses: list[str] = [
        f"Target weakest objective axis '{weakest_axis}' (mean={round(axis_means[weakest_axis], 3)}) "
        "by mutating a current Pareto-frontier parent rather than dominated branches."
    ]
    if recurring_tokens:
        top_toks = ", ".join(item["token"] for item in recurring_tokens[:4])
        hypotheses.append(
            f"Eliminate recurring failure cluster ({top_toks}) observed across {len(focus)} trace(s) "
            "before exploring orthogonal mutations."
        )
    dominated_count = sum(1 for c in candidates if not c["is_frontier"])
    if dominated_count > 0:
        hypotheses.append(
            f"Prune {dominated_count} dominated candidate lineage(s) and recombine traits from the "
            f"{len(candidates) - dominated_count} frontier candidate(s)."
        )

    return {
        "run_id": clean_run,
        "analyzed_candidates": len(focus),
        "weakest_axis": weakest_axis,
        "recurring_failure_tokens": recurring_tokens,
        "reflection_hypotheses": hypotheses,
    }


def promote_evolve_candidate(
    repo: Path | None = None,
    *,
    run_id: str,
    candidate_id: str,
    reason: str = "",
    force: bool = False,
    check_lock: bool = True,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Promote a Pareto-frontier candidate (enforcing evaluator lock and refusing dominated candidates unless force=True)."""
    clean_run = _validate_evolve_id(run_id, "run_id")
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise ValueError("candidate_id must be a non-empty string.")
    clean_cand_id = candidate_id.strip()
    if not isinstance(reason, str):
        raise ValueError("reason must be a string.")
    if not isinstance(force, bool):
        raise ValueError("force must be a boolean.")
    if not isinstance(check_lock, bool):
        raise ValueError("check_lock must be a boolean.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _archive_path(resolved_state, clean_run)

    with state_lock(resolved_state, "evolve"):
        doc = _load_archive(path, clean_run)
        if check_lock:
            _enforce_evaluator_lock(root, resolved_state, doc.get("evaluator_lock"))

        candidates = doc["candidates"]
        _recompute_pareto_frontier(candidates)
        target = next((c for c in candidates if c.get("candidate_id") == clean_cand_id), None)
        if target is None:
            raise FileNotFoundError(
                f"Candidate '{clean_cand_id}' not found in evolve archive '{clean_run}'."
            )
        if not target["is_frontier"] and not force:
            raise ValueError(
                f"DOMINATED_CANDIDATE: candidate '{clean_cand_id}' is dominated on the 3D Pareto frontier; "
                "pass force=True to override."
            )

        now = utc_now_iso()
        doc["promoted_candidate_id"] = clean_cand_id
        doc["promoted_reason"] = reason.strip() or None
        doc["promoted_at"] = now
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    return {
        "run_id": clean_run,
        "promoted_candidate_id": clean_cand_id,
        "is_frontier": target["is_frontier"],
        "forced": force and not target["is_frontier"],
        "reason": doc["promoted_reason"],
        "promoted_at": now,
        "candidate": target,
    }
