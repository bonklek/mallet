"""Thin-orchestrator compact pulse and elastic worker hysteresis roster (`mallet pulse`, `mallet roster`)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .campaign import get_campaign_status, list_campaigns
from .git_audit import (
    atomic_write_json,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .meta_compounding import measure_compounding
from .orchestrator_paths import find_active_path_conflict, normalize_assigned_path
from .orchestrator_reviews import enqueue_review, list_reviews
from .orchestrator_templates import append_goal_history
from .playbooks import _exec_shell_cmd
from .portfolio import allocate_portfolio

VALID_WORKER_ROLES: tuple[str, ...] = (
    "implementer",
    "verifier-reviewer",
    "autocritique-scout",
    "researcher",
    "compounding-eng",
)
VALID_WORKER_STATUSES: tuple[str, ...] = ("active", "retired")
VALID_GOAL_STATUSES: tuple[str, ...] = (
    "active",
    "paused",
    "satisfied",
    "plateau_stopped",
    "budget_exhausted",
    "closed",
)
_WORKER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


def _validate_slug_id(raw_id: str, field_name: str = "worker_id") -> str:
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    clean = raw_id.strip()
    if ".." in clean or "/" in clean or "\\" in clean or "\x00" in clean or not _WORKER_ID_RE.match(clean):
        raise ValueError(f"Invalid {field_name} {raw_id!r}: must match ^[a-z0-9][a-z0-9_-]{{1,63}}$.")
    return clean


def _validate_worker_id(worker_id: str) -> str:
    return _validate_slug_id(worker_id, "worker_id")


def _goal_path(resolved_state: Path) -> Path:
    return resolved_state / "orchestrator" / "goal.json"


def _roster_path(resolved_state: Path) -> Path:
    return resolved_state / "orchestrator" / "roster.json"


def _empty_roster_doc() -> dict[str, Any]:
    return {"version": MALLET_VERSION, "repo": ".", "updated_at": utc_now_iso(), "workers": {}}


def _load_roster_doc(resolved_state: Path) -> dict[str, Any]:
    path = _roster_path(resolved_state)
    if not path.is_file():
        return _empty_roster_doc()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError):
        return _empty_roster_doc()
    if not isinstance(raw, dict) or not isinstance(raw.get("workers"), dict):
        return _empty_roster_doc()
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
    campaign_id: str = "",
    milestone_index: int | None = None,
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
    if isinstance(retirement_threshold, bool) or not isinstance(retirement_threshold, int) or retirement_threshold < 1:
        raise ValueError(f"retirement_threshold must be an integer >= 1, got {retirement_threshold!r}")
    if not isinstance(campaign_id, str):
        raise ValueError("campaign_id must be a string.")
    if milestone_index is not None and (
        isinstance(milestone_index, bool) or not isinstance(milestone_index, int) or milestone_index < 0
    ):
        raise ValueError(f"milestone_index must be a non-negative integer or None, got {milestone_index!r}")
    if assigned_paths is not None and not isinstance(assigned_paths, list):
        raise ValueError("assigned_paths must be a list of path strings or None.")
    clean_paths = list(dict.fromkeys(norm for p in (assigned_paths or []) if isinstance(p, str) and (norm := normalize_assigned_path(p))))
    clean_campaign = campaign_id.strip()

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "orchestrator-roster"):
        roster = _load_roster_doc(resolved_state)
        workers: dict[str, Any] = roster["workers"]
        if clean_id in workers and workers[clean_id].get("status") == "active":
            raise ValueError(f"Active worker already registered with worker_id '{clean_id}'.")
        conflict = find_active_path_conflict(list(workers.values()), clean_id, role, clean_paths)
        if conflict is not None:
            raise ValueError(
                f"Assigned path conflict: '{conflict['candidate_path']}' overlaps active worker "
                f"'{conflict['conflict_worker_id']}' ({conflict['owner_path']})."
            )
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
        if clean_campaign:
            entry["campaign_id"] = clean_campaign
        if milestone_index is not None:
            entry["milestone_index"] = milestone_index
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
    artifact_digest: str = "",
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Record a worker progress heartbeat and evaluate hysteresis retirement recommendation."""
    clean_id = _validate_worker_id(worker_id)
    if not isinstance(made_progress, bool):
        raise ValueError(f"made_progress must be a boolean, got {made_progress!r}")
    if metric_delta is not None:
        if isinstance(metric_delta, bool) or not isinstance(metric_delta, (int, float)) or not math.isfinite(metric_delta):
            raise ValueError(f"metric_delta must be a finite number or None, got {metric_delta!r}")
        clean_delta: float | None = round(float(metric_delta), 6)
    else:
        clean_delta = None
    if not isinstance(summary, str):
        raise ValueError("summary must be a string.")
    if not isinstance(artifact_digest, str):
        raise ValueError("artifact_digest must be a string.")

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

    if made_progress and entry.get("role") != "verifier-reviewer":
        enqueue_review(
            root,
            worker_id=clean_id,
            assigned_paths=list(entry.get("assigned_paths") or []),
            artifact_digest=artifact_digest.strip(),
            campaign_id=str(entry.get("campaign_id") or ""),
            milestone_index=entry["milestone_index"] if "milestone_index" in entry else None,
            state_dir=resolved_state,
        )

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


def set_goal(
    repo: Path | None = None,
    *,
    goal_id: str,
    objective: str,
    criteria: list[dict[str, str]],
    max_cycles: int = 20,
    max_stalled_cycles: int = 3,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist a machine-checked Goal Contract under <state_dir>/orchestrator/goal.json."""
    clean_id = _validate_slug_id(goal_id, "goal_id")
    if not isinstance(objective, str) or not objective.strip():
        raise ValueError("objective must be a non-empty string.")
    if isinstance(max_cycles, bool) or not isinstance(max_cycles, int) or max_cycles < 1:
        raise ValueError(f"max_cycles must be an integer >= 1, got {max_cycles!r}")
    if isinstance(max_stalled_cycles, bool) or not isinstance(max_stalled_cycles, int) or max_stalled_cycles < 1:
        raise ValueError(f"max_stalled_cycles must be an integer >= 1, got {max_stalled_cycles!r}")
    if not isinstance(criteria, list) or not criteria:
        raise ValueError("criteria must be a non-empty list of criterion dicts.")

    normalized_criteria: list[dict[str, Any]] = []
    seen_cids: set[str] = set()
    for item in criteria:
        if not isinstance(item, dict):
            raise ValueError("Each criterion must be a dict with 'id', 'description', and 'check_cmd'.")
        cid = str(item.get("id", "")).strip()
        desc = str(item.get("description", "")).strip()
        cmd = str(item.get("check_cmd", "")).strip()
        if not cid or not desc or not cmd:
            raise ValueError("Each criterion requires non-empty 'id', 'description', and 'check_cmd'.")
        if cid in seen_cids:
            raise ValueError(f"Duplicate criterion id: {cid!r}")
        seen_cids.add(cid)
        normalized_criteria.append(
            {
                "id": cid,
                "description": desc,
                "check_cmd": cmd,
                "passed": False,
                "last_checked_at": None,
                "last_output": "",
            }
        )

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    now = utc_now_iso()
    doc: dict[str, Any] = {
        "version": MALLET_VERSION,
        "repo": ".",
        "goal_id": clean_id,
        "objective": objective.strip(),
        "status": "active",
        "max_cycles": max_cycles,
        "max_stalled_cycles": max_stalled_cycles,
        "cycles_completed": 0,
        "stalled_cycles": 0,
        "continue_loop": True,
        "stop_reason": None,
        "success_criteria": normalized_criteria,
        "created_at": now,
        "updated_at": now,
        "closed_at": None,
        "close_reason": None,
    }
    prior_goal: dict[str, Any] | None = None
    with state_lock(resolved_state, "orchestrator-goal"):
        prior_goal = get_goal_status(root, state_dir=resolved_state)
        atomic_write_json(_goal_path(resolved_state), doc)
    if prior_goal is not None:
        append_goal_history(root, prior_goal, "replaced", state_dir=resolved_state)
    return doc


def get_goal_status(
    repo: Path | None = None,
    *,
    state_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Return the persisted Goal Contract dict, or None if no goal is set."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _goal_path(resolved_state)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError):
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("goal_id"), str):
        return None
    return raw


def check_goal(
    repo: Path | None = None,
    *,
    advance_cycle: bool = False,
    made_progress: bool | None = None,
    timeout: int = 60,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute all goal success_criteria predicates and evaluate deterministic termination."""
    if not isinstance(advance_cycle, bool):
        raise ValueError(f"advance_cycle must be a boolean, got {advance_cycle!r}")
    if made_progress is not None and not isinstance(made_progress, bool):
        raise ValueError(f"made_progress must be a boolean or None, got {made_progress!r}")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise ValueError(f"timeout must be an integer >= 1, got {timeout!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _goal_path(resolved_state)
    current = get_goal_status(root, state_dir=resolved_state)
    if current is None:
        raise FileNotFoundError(f"No active goal contract found at {path}")

    checked_criteria: list[dict[str, Any]] = []
    now = utc_now_iso()
    home_str, root_str = str(Path.home()), str(root.resolve())
    for crit in current.get("success_criteria") or []:
        ok, _rc, _dur, out, err = _exec_shell_cmd(str(crit["check_cmd"]), root, timeout)
        combined = (out + ("\n" + err if err else "")).strip().replace(root_str, ".").replace(str(root), ".").replace(home_str, "~")
        checked_criteria.append(
            {
                "id": str(crit["id"]),
                "description": str(crit["description"]),
                "check_cmd": str(crit["check_cmd"]),
                "passed": bool(ok),
                "last_checked_at": now,
                "last_output": combined[:300],
            }
        )

    terminal_event: str | None = None
    with state_lock(resolved_state, "orchestrator-goal"):
        doc = get_goal_status(root, state_dir=resolved_state)
        if doc is None:
            raise FileNotFoundError(f"No active goal contract found at {path}")
        prev_status = str(doc.get("status", "active"))
        prev_passed_count = sum(
            1 for c in (doc.get("success_criteria") or []) if isinstance(c, dict) and c.get("passed")
        )
        doc = dict(doc)
        doc["success_criteria"] = checked_criteria

        passed_count = sum(1 for c in checked_criteria if c["passed"])
        cycles = int(doc.get("cycles_completed", 0))
        stalled = int(doc.get("stalled_cycles", 0))
        if advance_cycle:
            cycles += 1
            effective_progress = (made_progress is True) or (passed_count > prev_passed_count)
            stalled = 0 if effective_progress else stalled + 1
        doc["cycles_completed"] = cycles
        doc["stalled_cycles"] = stalled

        all_passed = bool(checked_criteria) and all(c["passed"] for c in checked_criteria)
        max_cycles = max(1, int(doc.get("max_cycles", 20)))
        max_stalled = max(1, int(doc.get("max_stalled_cycles", 3)))

        if all_passed:
            doc["status"] = "satisfied"
            doc["continue_loop"] = False
            doc["stop_reason"] = "goal_satisfied"
            if prev_status != "satisfied":
                terminal_event = "satisfied"
        elif stalled >= max_stalled:
            doc["status"] = "plateau_stopped"
            doc["continue_loop"] = False
            doc["stop_reason"] = "plateau_reached"
            if prev_status != "plateau_stopped":
                terminal_event = "stalled"
        elif cycles >= max_cycles:
            doc["status"] = "budget_exhausted"
            doc["continue_loop"] = False
            doc["stop_reason"] = "max_cycles_reached"
            if prev_status != "budget_exhausted":
                terminal_event = "max_cycles"
        else:
            doc["status"] = "active"
            doc["continue_loop"] = True
            doc["stop_reason"] = None

        doc["repo"] = "."
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    if terminal_event is not None:
        append_goal_history(root, doc, terminal_event, state_dir=resolved_state)
    return doc


def close_goal(
    repo: Path | None = None,
    *,
    reason: str = "",
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Close the current Goal Contract and halt the goal loop."""
    if not isinstance(reason, str):
        raise ValueError("reason must be a string.")
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _goal_path(resolved_state)

    with state_lock(resolved_state, "orchestrator-goal"):
        doc = get_goal_status(root, state_dir=resolved_state)
        if doc is None:
            raise FileNotFoundError(f"No active goal contract found at {path}")
        doc = dict(doc)
        now = utc_now_iso()
        prior_stop = doc.get("stop_reason")
        prior_status = str(doc.get("status", ""))
        existing_term = doc.get("terminal_reason")
        if isinstance(existing_term, str) and existing_term.strip():
            term_reason: str | None = existing_term.strip()
        elif isinstance(prior_stop, str) and prior_stop.strip() and prior_stop != "closed":
            term_reason = prior_stop.strip()
        elif prior_status in ("satisfied", "plateau_stopped", "budget_exhausted", "max_cycles"):
            term_reason = prior_status
        else:
            term_reason = None
        if term_reason is not None:
            doc["terminal_reason"] = term_reason
        doc["status"] = "closed"
        doc["continue_loop"] = False
        doc["stop_reason"] = "closed"
        doc["closed_at"] = now
        doc["close_reason"] = reason.strip() or None
        doc["repo"] = "."
        doc["updated_at"] = now
        atomic_write_json(path, doc)
    append_goal_history(root, doc, "closed", state_dir=resolved_state)
    return doc


def compute_pulse(
    repo: Path | None = None,
    *,
    ambition: str | None = None,
    strategy: str | None = None,
    max_active_workers: int = 4,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute one ultra-compact, strictly bounded context-hygiene snapshot for a thin orchestrator."""
    if isinstance(max_active_workers, bool) or not isinstance(max_active_workers, int) or max_active_workers < 1:
        raise ValueError(f"max_active_workers must be an integer >= 1, got {max_active_workers!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    meta = measure_compounding(repo=root, state_dir=resolved_state)
    alloc = allocate_portfolio(root, ambition=ambition, strategy=strategy, state_dir=resolved_state)
    active_campaigns_raw = list_campaigns(repo=root, state_dir=resolved_state, status_filter="active")
    active_workers = list_workers(root, status="active", state_dir=resolved_state)
    goal_doc = get_goal_status(root, state_dir=resolved_state)
    review_summary = list_reviews(root, state_dir=resolved_state)
    pending_reviews = int(review_summary.get("pending_count", 0))
    pending_rev = review_summary.get("next_pending")

    goal_summary: dict[str, Any] | None = None
    if goal_doc is not None:
        crit_list = goal_doc.get("success_criteria") or []
        goal_summary = {
            "goal_id": str(goal_doc.get("goal_id", "")),
            "status": str(goal_doc.get("status", "active")),
            "criteria_passed": sum(1 for c in crit_list if isinstance(c, dict) and c.get("passed")),
            "criteria_total": len(crit_list),
            "cycles_completed": int(goal_doc.get("cycles_completed", 0)),
            "max_cycles": int(goal_doc.get("max_cycles", 20)),
            "continue_loop": bool(goal_doc.get("continue_loop", True)),
            "stop_reason": goal_doc.get("stop_reason"),
        }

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

    actions: list[dict[str, Any]] = []
    claimed_milestones: set[tuple[str, int]] = {
        (str(w.get("campaign_id", "")).strip(), int(w["milestone_index"]))
        for w in active_workers
        if w.get("campaign_id")
        and w.get("milestone_index") is not None
        and not isinstance(w.get("milestone_index"), bool)
    }
    terminal_goal_statuses = {"paused", "satisfied", "plateau_stopped", "budget_exhausted", "max_cycles", "closed"}
    goal_is_terminal = goal_summary is not None and (
        not goal_summary["continue_loop"] or goal_summary["status"] in terminal_goal_statuses
    )

    # 0. Terminal or paused goal: emit ONLY stop_goal_loop (+ retire_worker cleanup for non-paused terminal)
    if goal_is_terminal and goal_summary is not None:
        stop_reason = "paused" if goal_summary["status"] == "paused" else str(goal_summary["stop_reason"] or goal_summary["status"])
        actions.append({"action": "stop_goal_loop", "target": goal_summary["goal_id"], "role": "orchestrator", "reason": stop_reason})
        if goal_summary["status"] != "paused":
            for w in active_workers:
                actions.append({"action": "retire_worker", "target": w["worker_id"], "role": w["role"], "reason": f"Goal '{goal_summary['goal_id']}' is terminal ({goal_summary['status']})"})
    else:
        for w in active_workers:
            if w.get("retirement_recommended"):
                actions.append({"action": "retire_worker", "target": w["worker_id"], "role": w["role"], "reason": f"{w['cycles_without_progress']} stalled cycles (>= {w['retirement_threshold']})"})
        if jump_needed:
            actions.append({"action": "s_curve_jump", "target": "greenfield", "role": "autocritique-scout", "reason": f"S-curve phase '{phase}' requires regime jump"})
        if isinstance(pending_rev, dict):
            actions.append({"action": "delegate_review", "target": pending_rev["worker_id"], "review_id": pending_rev["review_id"], "role": "verifier-reviewer", "reason": f"Pending review {pending_rev['review_id']} for worker {pending_rev['worker_id']}"})
        elif not any(w.get("role") == "verifier-reviewer" for w in active_workers):
            for w in active_workers:
                if w.get("role") == "implementer" and int(w.get("progress_events", 0)) > 0:
                    actions.append({"action": "delegate_review", "target": w["worker_id"], "role": "verifier-reviewer", "reason": "Independent review needed for implementer progress"})
                    break
        for camp in compact_campaigns:
            if camp["pending_milestones"] > 0:
                try:
                    c_detail = get_campaign_status(camp["id"], repo=root, state_dir=resolved_state)
                    milestones = c_detail.get("milestones") or []
                except (FileNotFoundError, ValueError):
                    milestones = []
                open_ms = [
                    (idx, m)
                    for idx, m in enumerate(milestones)
                    if isinstance(m, dict) and str(m.get("status", "pending")) not in ("done", "skipped")
                ]
                if open_ms:
                    unclaimed = next(
                        ((idx, m) for idx, m in open_ms if (camp["id"], idx) not in claimed_milestones),
                        None,
                    )
                    if unclaimed is None:
                        continue
                    ms_idx, ms_doc = unclaimed
                    ms_title = str(ms_doc.get("title", "")).strip()[:60]
                    actions.append({
                        "action": "route_campaign",
                        "target": camp["id"],
                        "milestone_index": ms_idx,
                        "milestone_title": ms_title,
                        "role": "implementer",
                        "reason": f"Next unclaimed milestone #{ms_idx}: {ms_title}" if ms_title else f"Next unclaimed milestone #{ms_idx}",
                    })
                else:
                    actions.append({"action": "route_campaign", "target": camp["id"], "role": "implementer", "reason": f"{camp['pending_milestones']} pending milestone(s)"})
        effective_active = len(active_workers) - len(retire_candidates)
        if effective_active < max_active_workers:
            role_by_axis = {"exploit": "implementer", "explore": "autocritique-scout", "compound": "compounding-eng"}
            actions.append({"action": "spawn_worker", "target": rec_axis, "role": role_by_axis.get(rec_axis, "implementer"), "reason": f"Headroom ({effective_active}/{max_active_workers}) for {rec_axis} axis"})

    capped_actions = actions[:5]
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
        "goal": goal_summary,
        "pending_reviews": pending_reviews,
        "roster_summary": {
            "active_count": len(active_workers),
            "max_active_workers": max_active_workers,
            "retire_candidates": retire_candidates,
            "workers": compact_workers,
        },
        "orchestrator_actions": capped_actions,
        "deferred_actions": max(0, len(actions) - len(capped_actions)),
    }


from .orchestrator_lifecycle import amend_goal, pause_goal, resume_goal  # noqa: E402,F401
