"""Goal Contract persistence, predicate evaluation, and history helpers (`orchestrator_goal_io`)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_audit import (
    atomic_write_json,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .orchestrator_templates import append_goal_history
from .playbooks import _exec_shell_cmd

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
        raise ValueError(
            f"Invalid {field_name} {raw_id!r}: must match ^[a-z0-9][a-z0-9_-]{{1,63}}$."
        )
    return clean


def _goal_path(resolved_state: Path) -> Path:
    return resolved_state / "orchestrator" / "goal.json"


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
