"""Goal Contract lifecycle transitions: pause, resume, and strengthen-only amend."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .git_audit import (
    atomic_write_json,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .orchestrator_templates import append_goal_history


def parse_criterion_specs(raw_specs: list[str]) -> list[dict[str, str]]:
    """Parse repeatable 'ID::DESCRIPTION::CHECK_CMD' CLI criterion specs."""
    parsed: list[dict[str, str]] = []
    for raw in raw_specs or []:
        parts = raw.split("::", 2)
        if len(parts) != 3 or not all(p.strip() for p in parts):
            raise ValueError(
                f"Invalid --criterion {raw!r}: expected 'ID::DESCRIPTION::CHECK_CMD' with non-empty fields."
            )
        parsed.append({"id": parts[0].strip(), "description": parts[1].strip(), "check_cmd": parts[2].strip()})
    return parsed


def pause_goal(
    repo: Path | None = None,
    reason: str = "paused",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Pause an active Goal Contract while preserving cycles, stall count, and criteria."""
    from .orchestrator import _goal_path, get_goal_status

    if not isinstance(reason, str):
        raise ValueError("reason must be a string.")
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _goal_path(resolved_state)

    with state_lock(resolved_state, "orchestrator-goal"):
        doc = get_goal_status(root, state_dir=resolved_state)
        if doc is None:
            raise FileNotFoundError(f"No goal contract found at {path}")
        if str(doc.get("status", "")) != "active":
            raise ValueError(f"Cannot pause goal '{doc.get('goal_id')}' with status '{doc.get('status')}' (must be 'active').")
        doc = dict(doc)
        now = utc_now_iso()
        clean_reason = reason.strip() or "paused"
        doc["status"] = "paused"
        doc["continue_loop"] = False
        doc["stop_reason"] = "paused"
        doc["paused_at"] = now
        doc["pause_reason"] = clean_reason
        doc["repo"] = "."
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    append_goal_history(root, doc, "paused", state_dir=resolved_state)
    return doc


def resume_goal(
    repo: Path | None = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Resume a paused Goal Contract if cycle budget remains."""
    from .orchestrator import _goal_path, get_goal_status

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _goal_path(resolved_state)

    with state_lock(resolved_state, "orchestrator-goal"):
        doc = get_goal_status(root, state_dir=resolved_state)
        if doc is None:
            raise FileNotFoundError(f"No goal contract found at {path}")
        if str(doc.get("status", "")) != "paused":
            raise ValueError(f"Cannot resume goal '{doc.get('goal_id')}' with status '{doc.get('status')}' (must be 'paused').")
        cycles = int(doc.get("cycles_completed", 0))
        max_cycles = int(doc.get("max_cycles", 1))
        if cycles >= max_cycles:
            raise ValueError(
                f"Cannot resume goal '{doc.get('goal_id')}': cycles_completed ({cycles}) >= max_cycles ({max_cycles})."
            )
        doc = dict(doc)
        now = utc_now_iso()
        doc["status"] = "active"
        doc["continue_loop"] = True
        doc["stop_reason"] = None
        doc["paused_at"] = None
        doc["pause_reason"] = None
        doc["repo"] = "."
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    append_goal_history(root, doc, "resumed", state_dir=resolved_state)
    return doc


def amend_goal(
    repo: Path | None = None,
    add_criteria: Optional[list[dict[str, str]]] = None,
    max_cycles: Optional[int] = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Strengthen-only amendment for an active or paused Goal Contract."""
    from .orchestrator import _goal_path, get_goal_status

    new_criteria = list(add_criteria or [])
    if not new_criteria and max_cycles is None:
        raise ValueError("amend_goal requires at least one of add_criteria or max_cycles.")
    if max_cycles is not None and (isinstance(max_cycles, bool) or not isinstance(max_cycles, int) or max_cycles < 1):
        raise ValueError(f"max_cycles must be an integer >= 1, got {max_cycles!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _goal_path(resolved_state)

    with state_lock(resolved_state, "orchestrator-goal"):
        doc = get_goal_status(root, state_dir=resolved_state)
        if doc is None:
            raise FileNotFoundError(f"No goal contract found at {path}")
        cur_status = str(doc.get("status", ""))
        if cur_status not in ("active", "paused"):
            raise ValueError(
                f"Cannot amend goal '{doc.get('goal_id')}' with status '{cur_status}' (must be 'active' or 'paused')."
            )
        doc = dict(doc)
        cur_max = int(doc.get("max_cycles", 1))
        if max_cycles is not None:
            if max_cycles < cur_max:
                raise ValueError(
                    f"Strengthen-only amend_goal cannot shrink max_cycles ({max_cycles} < {cur_max})."
                )
            doc["max_cycles"] = max_cycles

        existing_criteria = [dict(c) for c in (doc.get("success_criteria") or []) if isinstance(c, dict)]
        existing_ids = {str(c.get("id", "")).strip() for c in existing_criteria}
        for item in new_criteria:
            if not isinstance(item, dict):
                raise ValueError("Each criterion must be a dict with 'id', 'description', and 'check_cmd'.")
            cid = str(item.get("id", "")).strip()
            desc = str(item.get("description", "")).strip()
            cmd = str(item.get("check_cmd", "")).strip()
            if not cid or not desc or not cmd:
                raise ValueError("Each criterion requires non-empty 'id', 'description', and 'check_cmd'.")
            if cid in existing_ids:
                raise ValueError(f"Duplicate criterion id: {cid!r}")
            existing_ids.add(cid)
            existing_criteria.append(
                {
                    "id": cid,
                    "description": desc,
                    "check_cmd": cmd,
                    "passed": False,
                    "last_checked_at": None,
                    "last_output": "",
                }
            )

        doc["success_criteria"] = existing_criteria
        doc["repo"] = "."
        doc["updated_at"] = utc_now_iso()
        atomic_write_json(path, doc)

    append_goal_history(root, doc, "amended", state_dir=resolved_state)
    return doc
