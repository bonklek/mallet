"""Thin-orchestrator compact pulse and elastic worker hysteresis roster (`mallet pulse`, `mallet roster`)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .campaign import list_campaigns
from .git_audit import (
    atomic_write_json,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .meta_compounding import measure_compounding
from .portfolio import allocate_portfolio

VALID_WORKER_ROLES: tuple[str, ...] = (
    "implementer",
    "verifier-reviewer",
    "autocritique-scout",
    "researcher",
    "compounding-eng",
)
VALID_WORKER_STATUSES: tuple[str, ...] = ("active", "retired")
_WORKER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


def _validate_worker_id(worker_id: str) -> str:
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ValueError("worker_id must be a non-empty string.")
    clean = worker_id.strip()
    if ".." in clean or "/" in clean or "\\" in clean or "\x00" in clean or not _WORKER_ID_RE.match(clean):
        raise ValueError(
            f"Invalid worker_id {worker_id!r}: must match ^[a-z0-9][a-z0-9_-]{{1,63}}$."
        )
    return clean


def _roster_path(resolved_state: Path) -> Path:
    return resolved_state / "orchestrator" / "roster.json"


def _load_roster_doc(resolved_state: Path) -> dict[str, Any]:
    path = _roster_path(resolved_state)
    if not path.is_file():
        return {
            "version": MALLET_VERSION,
            "repo": ".",
            "updated_at": utc_now_iso(),
            "workers": {},
        }
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError):
        return {
            "version": MALLET_VERSION,
            "repo": ".",
            "updated_at": utc_now_iso(),
            "workers": {},
        }
    if not isinstance(raw, dict) or not isinstance(raw.get("workers"), dict):
        return {
            "version": MALLET_VERSION,
            "repo": ".",
            "updated_at": utc_now_iso(),
            "workers": {},
        }
    return raw


def register_worker(
    repo: Path | None = None,
    *,
    worker_id: str,
    role: str,
    objective_area: str,
    assigned_paths: list[str] | None = None,
    metric_watch: str = "verified_wins",
    retirement_threshold: int = 3,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Register an active worker in <state_dir>/orchestrator/roster.json with hysteresis threshold."""
    clean_id = _validate_worker_id(worker_id)
    if not isinstance(role, str) or role not in VALID_WORKER_ROLES:
        raise ValueError(f"role must be one of {VALID_WORKER_ROLES}, got {role!r}")
    if not isinstance(objective_area, str) or not objective_area.strip():
        raise ValueError("objective_area must be a non-empty string.")
    if not isinstance(metric_watch, str) or not metric_watch.strip():
        raise ValueError("metric_watch must be a non-empty string.")
    if (
        isinstance(retirement_threshold, bool)
        or not isinstance(retirement_threshold, int)
        or retirement_threshold < 1
    ):
        raise ValueError(f"retirement_threshold must be an integer >= 1, got {retirement_threshold!r}")
    if assigned_paths is not None and not isinstance(assigned_paths, list):
        raise ValueError("assigned_paths must be a list of path strings or None.")
    clean_paths = list(
        dict.fromkeys(p.strip() for p in (assigned_paths or []) if isinstance(p, str) and p.strip())
    )

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "orchestrator-roster"):
        roster = _load_roster_doc(resolved_state)
        workers: dict[str, Any] = roster["workers"]
        if clean_id in workers and workers[clean_id].get("status") == "active":
            raise ValueError(f"Active worker already registered with worker_id '{clean_id}'.")
        now = utc_now_iso()
        entry: dict[str, Any] = {
            "worker_id": clean_id,
            "role": role,
            "objective_area": objective_area.strip(),
            "assigned_paths": clean_paths,
            "metric_watch": metric_watch.strip(),
            "retirement_threshold": retirement_threshold,
            "status": "active",
            "cycles_without_progress": 0,
            "progress_events": 0,
            "retirement_recommended": False,
            "last_metric_delta": None,
            "last_summary": "",
            "last_heartbeat_at": None,
            "retired_at": None,
            "retire_reason": None,
            "registered_at": now,
            "updated_at": now,
        }
        workers[clean_id] = entry
        roster["repo"] = "."
        roster["updated_at"] = now
        atomic_write_json(_roster_path(resolved_state), roster)

    return entry


def heartbeat_worker(
    repo: Path | None = None,
    *,
    worker_id: str,
    made_progress: bool,
    metric_delta: float | None = None,
    summary: str = "",
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Record a worker progress heartbeat and evaluate hysteresis retirement recommendation."""
    clean_id = _validate_worker_id(worker_id)
    if not isinstance(made_progress, bool):
        raise ValueError(f"made_progress must be a boolean, got {made_progress!r}")
    if metric_delta is not None:
        if (
            isinstance(metric_delta, bool)
            or not isinstance(metric_delta, (int, float))
            or not math.isfinite(metric_delta)
        ):
            raise ValueError(f"metric_delta must be a finite number or None, got {metric_delta!r}")
        clean_delta: float | None = round(float(metric_delta), 6)
    else:
        clean_delta = None
    if not isinstance(summary, str):
        raise ValueError("summary must be a string.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "orchestrator-roster"):
        roster = _load_roster_doc(resolved_state)
        workers: dict[str, Any] = roster["workers"]
        if clean_id not in workers:
            raise FileNotFoundError(f"Worker not found in roster: {clean_id}")
        entry = dict(workers[clean_id])
        if entry.get("status") != "active":
            raise ValueError(f"Cannot heartbeat retired worker '{clean_id}'.")

        now = utc_now_iso()
        threshold = max(1, int(entry.get("retirement_threshold", 3)))
        if made_progress:
            entry["cycles_without_progress"] = 0
            entry["progress_events"] = int(entry.get("progress_events", 0)) + 1
            entry["retirement_recommended"] = False
        else:
            stalled = int(entry.get("cycles_without_progress", 0)) + 1
            entry["cycles_without_progress"] = stalled
            entry["retirement_recommended"] = stalled >= threshold

        entry["last_metric_delta"] = clean_delta
        entry["last_summary"] = summary.strip()[:200]
        entry["last_heartbeat_at"] = now
        entry["updated_at"] = now

        workers[clean_id] = entry
        roster["repo"] = "."
        roster["updated_at"] = now
        atomic_write_json(_roster_path(resolved_state), roster)

    return entry


def retire_worker(
    repo: Path | None = None,
    *,
    worker_id: str,
    reason: str = "",
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Mark a registered worker as retired with timestamp and rationale."""
    clean_id = _validate_worker_id(worker_id)
    if not isinstance(reason, str):
        raise ValueError("reason must be a string.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "orchestrator-roster"):
        roster = _load_roster_doc(resolved_state)
        workers: dict[str, Any] = roster["workers"]
        if clean_id not in workers:
            raise FileNotFoundError(f"Worker not found in roster: {clean_id}")
        entry = dict(workers[clean_id])
        now = utc_now_iso()
        entry["status"] = "retired"
        entry["retirement_recommended"] = False
        entry["retired_at"] = now
        entry["retire_reason"] = reason.strip() or None
        entry["updated_at"] = now

        workers[clean_id] = entry
        roster["repo"] = "."
        roster["updated_at"] = now
        atomic_write_json(_roster_path(resolved_state), roster)

    return entry


def list_workers(
    repo: Path | None = None,
    *,
    status: str | None = None,
    state_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """List workers in the orchestrator roster, optionally filtered by status."""
    if status is not None and status not in VALID_WORKER_STATUSES:
        raise ValueError(f"status must be one of {VALID_WORKER_STATUSES}, got {status!r}")
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    roster = _load_roster_doc(resolved_state)
    items: list[dict[str, Any]] = []
    for wid in sorted(roster.get("workers", {}).keys()):
        entry = roster["workers"][wid]
        if not isinstance(entry, dict):
            continue
        if status is not None and entry.get("status", "active") != status:
            continue
        items.append(entry)
    return items


def compute_pulse(
    repo: Path | None = None,
    *,
    ambition: str | None = None,
    strategy: str | None = None,
    max_active_workers: int = 4,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute one ultra-compact, strictly bounded context-hygiene snapshot for a thin orchestrator."""
    if (
        isinstance(max_active_workers, bool)
        or not isinstance(max_active_workers, int)
        or max_active_workers < 1
    ):
        raise ValueError(f"max_active_workers must be an integer >= 1, got {max_active_workers!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    meta = measure_compounding(repo=root, state_dir=resolved_state)
    alloc = allocate_portfolio(root, ambition=ambition, strategy=strategy, state_dir=resolved_state)
    active_campaigns_raw = list_campaigns(repo=root, state_dir=resolved_state, status_filter="active")
    active_workers = list_workers(root, status="active", state_dir=resolved_state)

    compact_campaigns = [
        {
            "id": str(c["campaign_id"]),
            "pending_milestones": max(
                0, int(c.get("total_milestones", 0)) - int(c.get("completed_milestones", 0))
            ),
            "total_milestones": int(c.get("total_milestones", 0)),
        }
        for c in active_campaigns_raw[:3]
    ]

    retire_candidates = [w["worker_id"] for w in active_workers if bool(w.get("retirement_recommended"))]
    compact_workers = [
        {
            "id": w["worker_id"],
            "role": w["role"],
            "stalled": int(w.get("cycles_without_progress", 0)),
            "progress": int(w.get("progress_events", 0)),
            "retire": bool(w.get("retirement_recommended", False)),
        }
        for w in active_workers[:8]
    ]

    portfolio_alloc = alloc["allocation"]
    jump_needed = bool(alloc.get("s_curve_jump", {}).get("needed", False))
    rec_axis = str(alloc.get("recommended_axis", "exploit"))
    phase = str(alloc.get("s_curve_phase", "insufficient_history"))

    actions: list[dict[str, str]] = []
    # 1. Retire stalled workers hitting hysteresis threshold
    for w in active_workers:
        if w.get("retirement_recommended"):
            actions.append(
                {
                    "action": "retire_worker",
                    "target": w["worker_id"],
                    "role": w["role"],
                    "reason": f"{w['cycles_without_progress']} stalled cycles (>= {w['retirement_threshold']})",
                }
            )

    # 2. Trigger S-curve jump protocol if plateau/regressing
    if jump_needed:
        actions.append(
            {
                "action": "s_curve_jump",
                "target": "greenfield",
                "role": "autocritique-scout",
                "reason": f"S-curve phase '{phase}' requires regime jump",
            }
        )

    # 3. Delegate review when an implementer made progress and no verifier-reviewer is active
    has_reviewer = any(w.get("role") == "verifier-reviewer" for w in active_workers)
    if not has_reviewer:
        for w in active_workers:
            if w.get("role") == "implementer" and int(w.get("progress_events", 0)) > 0:
                actions.append(
                    {
                        "action": "delegate_review",
                        "target": w["worker_id"],
                        "role": "verifier-reviewer",
                        "reason": "Independent review needed for implementer progress",
                    }
                )
                break

    # 4. Route pending active campaign milestones
    for camp in compact_campaigns:
        if camp["pending_milestones"] > 0:
            actions.append(
                {
                    "action": "route_campaign",
                    "target": camp["id"],
                    "role": "implementer",
                    "reason": f"{camp['pending_milestones']} pending milestone(s)",
                }
            )

    # 5. Spawn worker if headroom exists
    effective_active = len(active_workers) - len(retire_candidates)
    if effective_active < max_active_workers:
        role_by_axis = {
            "exploit": "implementer",
            "explore": "autocritique-scout",
            "compound": "compounding-eng",
        }
        actions.append(
            {
                "action": "spawn_worker",
                "target": rec_axis,
                "role": role_by_axis.get(rec_axis, "implementer"),
                "reason": f"Headroom ({effective_active}/{max_active_workers}) for {rec_axis} axis",
            }
        )

    return {
        "repo": ".",
        "s_curve_phase": phase,
        "wrights_law_slope_b": alloc.get("wrights_law_slope_b"),
        "fpar_pct": alloc.get("fpar_pct"),
        "rework_rate_pct": meta.get("recent", {}).get("rework_rate_pct", 0.0),
        "portfolio": {
            "exploit_pct": portfolio_alloc["exploit_pct"],
            "explore_pct": portfolio_alloc["explore_pct"],
            "compound_pct": portfolio_alloc["compound_pct"],
            "recommended_axis": rec_axis,
            "s_curve_jump_needed": jump_needed,
        },
        "active_campaigns": compact_campaigns,
        "roster_summary": {
            "active_count": len(active_workers),
            "max_active_workers": max_active_workers,
            "retire_candidates": retire_candidates,
            "workers": compact_workers,
        },
        "orchestrator_actions": actions[:5],
    }
