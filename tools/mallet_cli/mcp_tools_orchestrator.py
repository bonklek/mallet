"""Orchestrator, goal-contract, pulse, roster, portfolio, evolve, resources, and kickoff MCP tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

_REPO_PROP: dict[str, Any] = {
    "type": "string",
    "description": "Path to target git repository (defaults to current working directory).",
}
_STATE_DIR_PROP: dict[str, Any] = {
    "type": "string",
    "description": "Optional external Mallet state directory (zero-pollution mode).",
}
_SNAPSHOT_PROP: dict[str, Any] = {
    "type": "string",
    "enum": ["head", "worktree"],
    "description": "Git snapshot mode ('head' or 'worktree').",
}
_AMBITION_PROP: dict[str, Any] = {
    "type": "string",
    "enum": ["conservative", "standard", "high", "moonshot"],
    "description": "Optional ambition tier override.",
}
_STRATEGY_ENUM_PROP: dict[str, Any] = {
    "type": "string",
    "enum": ["balanced", "speed", "hardening", "modernize", "cost"],
    "description": "Optional strategy profile override.",
}


def _opt_path(args: dict[str, Any], key: str) -> Path | None:
    val = args.get(key)
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"Parameter '{key}' must be a non-empty path string.")
    return Path(val)


def _opt_str(args: dict[str, Any], key: str, default: str | None = None) -> str | None:
    val = args.get(key)
    if val is None:
        return default
    if not isinstance(val, str):
        raise ValueError(f"Parameter '{key}' must be a string.")
    return val


def _req_str(args: dict[str, Any], key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"Parameter '{key}' is required and must be a non-empty string.")
    return val.strip()


def _opt_bool(args: dict[str, Any], key: str, default: bool = False) -> bool:
    val = args.get(key)
    if val is None:
        return default
    if not isinstance(val, bool):
        raise ValueError(f"Parameter '{key}' must be a boolean.")
    return val


def _opt_int(args: dict[str, Any], key: str) -> int | None:
    val = args.get(key)
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, int) or val < 1:
        raise ValueError(f"Parameter '{key}' must be a positive integer.")
    return val


def _opt_number(args: dict[str, Any], key: str) -> float | None:
    val = args.get(key)
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"Parameter '{key}' must be a number.")
    return float(val)


def _opt_str_list(args: dict[str, Any], key: str) -> list[str] | None:
    val = args.get(key)
    if val is None:
        return None
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        raise ValueError(f"Parameter '{key}' must be a list of strings.")
    return val


ORCHESTRATOR_TOOLS: list[dict[str, Any]] = [
    {
        "name": "mallet_evolve_frontier",
        "description": "Inspect the 3D Pareto frontier, promoted candidate, and headroom hint for an evolve archive.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["run_id"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "run_id": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Evolution archive run ID.",
                },
            },
        },
    },
    {
        "name": "mallet_meta_allocate",
        "description": "Compute closed-loop 3-axis (exploit/explore/compound) portfolio allocation and S-curve jump protocol.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "ambition": _AMBITION_PROP,
                "strategy": _STRATEGY_ENUM_PROP,
            },
        },
    },
    {
        "name": "mallet_resources_match",
        "description": "Detect repository features and rank matching cross-domain exemplar resource packs and critique rubrics.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
            },
        },
    },
    {
        "name": "mallet_kickoff",
        "description": "One-command repo onboarding: init, doctor, AST graph, domain resource match, autocritique, portfolio, and next action.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "ambition": _AMBITION_PROP,
                "strategy": _STRATEGY_ENUM_PROP,
                "snapshot": _SNAPSHOT_PROP,
            },
        },
    },
    {
        "name": "mallet_pulse",
        "description": "Compute a compact thin-orchestrator goal-loop pulse with portfolio allocation, worker hysteresis, and spawn/retire recommendations.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "ambition": _AMBITION_PROP,
                "strategy": _STRATEGY_ENUM_PROP,
                "max_active_workers": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum concurrent active workers before hysteresis caps spawning (default 4).",
                },
            },
        },
    },
    {
        "name": "mallet_roster_manage",
        "description": "Manage the elastic worker roster: list, register, heartbeat, or retire workers.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "register", "heartbeat", "retire"],
                    "description": "Roster operation to perform.",
                },
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "worker_id": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Unique worker identifier (required for register, heartbeat, retire).",
                },
                "role": {
                    "type": "string",
                    "enum": [
                        "implementer",
                        "verifier-reviewer",
                        "autocritique-scout",
                        "researcher",
                        "compounding-eng",
                    ],
                    "description": "Worker role (required for register).",
                },
                "objective_area": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Bounded objective area owned by this worker (required for register).",
                },
                "assigned_paths": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "description": "Optional disjoint file/directory paths assigned to the worker.",
                },
                "metric_watch": {
                    "type": "string",
                    "description": "Metric name tracked for marginal-utility hysteresis (register).",
                },
                "retirement_threshold": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Consecutive stalled heartbeats before recommending retirement (register, default 3).",
                },
                "made_progress": {
                    "type": "boolean",
                    "description": "Whether the worker made verified progress on this heartbeat (default true).",
                },
                "metric_delta": {
                    "type": "number",
                    "description": "Optional signed metric delta observed during this heartbeat.",
                },
                "summary": {
                    "type": "string",
                    "description": "Short summary envelope for this heartbeat.",
                },
                "reason": {
                    "type": "string",
                    "description": "Retirement rationale (retire).",
                },
                "status": {
                    "type": "string",
                    "enum": ["active", "retired"],
                    "description": "Optional status filter for list.",
                },
            },
        },
    },
    {
        "name": "mallet_goal_manage",
        "description": "Manage machine-checked Goal Contracts for continuous orchestrator goal loops (status, set, check, close, pause, resume, amend, template_list, template_apply, history, step).",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "set", "check", "close", "pause", "resume", "amend", "template_list", "template_apply", "history", "step"],
                    "description": "Goal contract operation to perform.",
                },
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "goal_id": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Unique goal identifier (required for set).",
                },
                "objective": {
                    "type": "string",
                    "minLength": 1,
                    "description": "High-level objective statement (required for set).",
                },
                "criteria": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "description", "check_cmd"],
                        "properties": {
                            "id": {"type": "string", "minLength": 1},
                            "description": {"type": "string", "minLength": 1},
                            "check_cmd": {"type": "string", "minLength": 1},
                        },
                    },
                    "description": "Machine-checked success criteria list (required for set).",
                },
                "max_cycles": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum goal-loop cycles before budget stop (set, default 20).",
                },
                "max_stalled_cycles": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum consecutive stalled cycles before plateau stop (set, default 3).",
                },
                "advance_cycle": {
                    "type": "boolean",
                    "description": "Increment cycles_completed and stalled_cycles during check (default false).",
                },
                "made_progress": {
                    "type": "boolean",
                    "description": "Whether the completed cycle made verified progress (check).",
                },
                "timeout": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Per-criterion shell check timeout in seconds (check, default 60).",
                },
                "reason": {
                    "type": "string",
                    "description": "Closure rationale (close).",
                },
                "template_id": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Built-in Goal Contract template ID (required for template_apply).",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum history records to return (history, default 20).",
                },
                "check": {
                    "type": "boolean",
                    "description": "Evaluate goal check_cmd predicates before planning turn (step, default false).",
                },
                "progress": {
                    "type": "boolean",
                    "description": "Explicitly mark this cycle as having verified progress (step, default false).",
                },
                "max_workers": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum concurrent active workers for turn planning (step, default 4).",
                },
            },
        },
    },
]


def _dispatch_mallet_evolve_frontier(args: dict[str, Any]) -> dict[str, Any]:
    from .evolve import get_pareto_frontier

    return get_pareto_frontier(
        repo=_opt_path(args, "repo"),
        run_id=_req_str(args, "run_id"),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_meta_allocate(args: dict[str, Any]) -> dict[str, Any]:
    from .portfolio import allocate_portfolio

    return allocate_portfolio(
        repo=_opt_path(args, "repo"),
        ambition=_opt_str(args, "ambition"),
        strategy=_opt_str(args, "strategy"),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_resources_match(args: dict[str, Any]) -> dict[str, Any]:
    from .resources import match_repo_resources

    return match_repo_resources(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_kickoff(args: dict[str, Any]) -> dict[str, Any]:
    from .kickoff import run_kickoff

    return run_kickoff(
        repo=_opt_path(args, "repo"),
        ambition=_opt_str(args, "ambition"),
        strategy=_opt_str(args, "strategy"),
        snapshot=_opt_str(args, "snapshot", "head") or "head",
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_pulse(args: dict[str, Any]) -> dict[str, Any]:
    from .orchestrator import compute_pulse

    kwargs: dict[str, Any] = {
        "repo": _opt_path(args, "repo"),
        "ambition": _opt_str(args, "ambition"),
        "strategy": _opt_str(args, "strategy"),
        "state_dir": _opt_path(args, "state_dir"),
    }
    max_active_workers = _opt_int(args, "max_active_workers")
    if max_active_workers is not None:
        kwargs["max_active_workers"] = max_active_workers
    return compute_pulse(**kwargs)


def _dispatch_mallet_roster_manage(args: dict[str, Any]) -> dict[str, Any]:
    from .orchestrator import (
        heartbeat_worker,
        list_workers,
        register_worker,
        retire_worker,
    )

    action = _req_str(args, "action")
    repo = _opt_path(args, "repo")
    state_dir = _opt_path(args, "state_dir")

    if action == "list":
        status = _opt_str(args, "status")
        workers = list_workers(repo=repo, status=status, state_dir=state_dir)
        return {"count": len(workers), "status": status, "workers": workers}
    if action == "register":
        kwargs: dict[str, Any] = {
            "repo": repo,
            "worker_id": _req_str(args, "worker_id"),
            "role": _req_str(args, "role"),
            "objective_area": _req_str(args, "objective_area"),
            "assigned_paths": _opt_str_list(args, "assigned_paths"),
            "state_dir": state_dir,
        }
        metric_watch = _opt_str(args, "metric_watch")
        if metric_watch is not None:
            kwargs["metric_watch"] = metric_watch
        retirement_threshold = _opt_int(args, "retirement_threshold")
        if retirement_threshold is not None:
            kwargs["retirement_threshold"] = retirement_threshold
        return register_worker(**kwargs)
    if action == "heartbeat":
        return heartbeat_worker(
            repo=repo,
            worker_id=_req_str(args, "worker_id"),
            made_progress=_opt_bool(args, "made_progress", True),
            metric_delta=_opt_number(args, "metric_delta"),
            summary=_opt_str(args, "summary", "") or "",
            state_dir=state_dir,
        )
    if action == "retire":
        return retire_worker(
            repo=repo,
            worker_id=_req_str(args, "worker_id"),
            reason=_opt_str(args, "reason", "") or "",
            state_dir=state_dir,
        )
    raise ValueError(f"Unsupported roster action '{action}'. Must be one of: list, register, heartbeat, retire.")


def _dispatch_mallet_goal_manage(args: dict[str, Any]) -> dict[str, Any]:
    from .orchestrator import check_goal, close_goal, get_goal_status, set_goal

    action = _req_str(args, "action")
    repo = _opt_path(args, "repo")
    state_dir = _opt_path(args, "state_dir")

    if action == "status":
        goal = get_goal_status(repo=repo, state_dir=state_dir)
        return goal if goal is not None else {"status": "none", "goal": None}
    if action == "set":
        raw_criteria = args.get("criteria")
        if not isinstance(raw_criteria, list) or not raw_criteria:
            raise ValueError("Parameter 'criteria' is required and must be a non-empty list of criterion objects.")
        criteria: list[dict[str, str]] = []
        for idx, item in enumerate(raw_criteria):
            if not isinstance(item, dict):
                raise ValueError(f"criteria[{idx}] must be an object with 'id', 'description', and 'check_cmd'.")
            criteria.append(
                {
                    "id": _req_str(item, "id"),
                    "description": _req_str(item, "description"),
                    "check_cmd": _req_str(item, "check_cmd"),
                }
            )
        kwargs: dict[str, Any] = {
            "repo": repo,
            "goal_id": _req_str(args, "goal_id"),
            "objective": _req_str(args, "objective"),
            "criteria": criteria,
            "state_dir": state_dir,
        }
        max_cycles = _opt_int(args, "max_cycles")
        if max_cycles is not None:
            kwargs["max_cycles"] = max_cycles
        max_stalled = _opt_int(args, "max_stalled_cycles")
        if max_stalled is not None:
            kwargs["max_stalled_cycles"] = max_stalled
        return set_goal(**kwargs)
    if action == "check":
        made_progress_raw = args.get("made_progress")
        if made_progress_raw is not None and not isinstance(made_progress_raw, bool):
            raise ValueError("Parameter 'made_progress' must be a boolean.")
        kwargs_chk: dict[str, Any] = {
            "repo": repo,
            "advance_cycle": _opt_bool(args, "advance_cycle", False),
            "made_progress": made_progress_raw,
            "state_dir": state_dir,
        }
        timeout = _opt_int(args, "timeout")
        if timeout is not None:
            kwargs_chk["timeout"] = timeout
        return check_goal(**kwargs_chk)
    if action == "close":
        return close_goal(
            repo=repo,
            reason=_opt_str(args, "reason", "") or "",
            state_dir=state_dir,
        )
    if action == "pause":
        from .orchestrator_lifecycle import pause_goal

        return pause_goal(repo=repo, reason=_opt_str(args, "reason", "paused") or "paused", state_dir=state_dir)
    if action == "resume":
        from .orchestrator_lifecycle import resume_goal

        return resume_goal(repo=repo, state_dir=state_dir)
    if action == "amend":
        from .orchestrator_lifecycle import amend_goal

        raw_add = args.get("criteria")
        add_list: list[dict[str, str]] = []
        if raw_add is not None:
            if not isinstance(raw_add, list):
                raise ValueError("Parameter 'criteria' must be a list of criterion objects.")
            for idx, item in enumerate(raw_add):
                if not isinstance(item, dict):
                    raise ValueError(f"criteria[{idx}] must be an object with 'id', 'description', and 'check_cmd'.")
                add_list.append(
                    {
                        "id": _req_str(item, "id"),
                        "description": _req_str(item, "description"),
                        "check_cmd": _req_str(item, "check_cmd"),
                    }
                )
        return amend_goal(
            repo=repo,
            add_criteria=add_list or None,
            max_cycles=_opt_int(args, "max_cycles"),
            state_dir=state_dir,
        )
    if action == "template_list":
        from .orchestrator_templates import list_goal_templates

        return list_goal_templates()
    if action == "template_apply":
        from .orchestrator_templates import apply_goal_template

        kwargs_tpl: dict[str, Any] = {
            "repo": repo,
            "template_id": _req_str(args, "template_id"),
            "goal_id": _opt_str(args, "goal_id"),
            "state_dir": state_dir,
        }
        max_cycles_tpl = _opt_int(args, "max_cycles")
        if max_cycles_tpl is not None:
            kwargs_tpl["max_cycles"] = max_cycles_tpl
        max_stalled_tpl = _opt_int(args, "max_stalled_cycles")
        if max_stalled_tpl is not None:
            kwargs_tpl["max_stalled_cycles"] = max_stalled_tpl
        return apply_goal_template(**kwargs_tpl)
    if action == "history":
        from .orchestrator_templates import get_goal_history

        limit_val = _opt_int(args, "limit")
        return get_goal_history(repo=repo, limit=limit_val if limit_val is not None else 20, state_dir=state_dir)
    if action == "step":
        from .orchestrator_step import build_orchestrator_step

        max_workers_val = _opt_int(args, "max_workers")
        return build_orchestrator_step(
            repo=repo,
            check=_opt_bool(args, "check", False),
            advance_cycle=_opt_bool(args, "advance_cycle", False),
            progress=_opt_bool(args, "progress", False),
            max_workers=max_workers_val if max_workers_val is not None else 4,
            state_dir=state_dir,
        )
    raise ValueError(
        f"Unsupported goal action '{action}'. "
        "Must be one of: status, set, check, close, pause, resume, amend, template_list, template_apply, history, step."
    )


MALLET_DASHBOARD_TOOL_SCHEMA: dict[str, Any] = {
    "name": "mallet_dashboard",
    "description": "Generate the self-contained WCAG HTML5 Mission Control dashboard and return a compact summary.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "repo": _REPO_PROP,
            "state_dir": _STATE_DIR_PROP,
            "output": {
                "type": "string",
                "description": "Optional output HTML file path to write the rendered dashboard.",
            },
            "include_html": {
                "type": "boolean",
                "description": "If true, include rendered HTML in response (default: false for compact context).",
            },
        },
    },
}


def _dispatch_mallet_dashboard(args: dict[str, Any]) -> dict[str, Any]:
    from pathlib import Path

    from .dashboard import (
        build_mission_control_data,
        render_mission_control_html,
        write_mission_control_dashboard,
    )

    repo = _opt_path(args, "repo") or Path(".")
    state_dir = _opt_path(args, "state_dir")
    output = _opt_str(args, "output")
    include_html = _opt_bool(args, "include_html", False)

    if output:
        summary = write_mission_control_dashboard(repo, Path(output), state_dir=state_dir)
        if include_html:
            data = build_mission_control_data(repo, state_dir=state_dir)
            summary["html"] = render_mission_control_html(data)
        return summary

    data = build_mission_control_data(repo, state_dir=state_dir)
    roster = data.get("roster") or []
    goal = data.get("goal")
    pulse = data.get("pulse") or {}
    summary = {
        "repo": ".",
        "output": None,
        "goal_id": goal.get("goal_id") if isinstance(goal, dict) else None,
        "goal_status": goal.get("status") if isinstance(goal, dict) else "none",
        "active_workers": sum(1 for w in roster if w.get("status") == "active"),
        "retired_workers": sum(1 for w in roster if w.get("status") == "retired"),
        "phase": str(pulse.get("s_curve_phase", "insufficient_history")),
        "locks_ok": bool((data.get("locks") or {}).get("ok", True)),
        "playbooks_count": len(data.get("playbooks") or []),
        "evolve_archives": int((data.get("evolve") or {}).get("archive_count", 0)),
    }
    if include_html:
        summary["html"] = render_mission_control_html(data)
    return summary


ORCHESTRATOR_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mallet_evolve_frontier": _dispatch_mallet_evolve_frontier,
    "mallet_meta_allocate": _dispatch_mallet_meta_allocate,
    "mallet_resources_match": _dispatch_mallet_resources_match,
    "mallet_kickoff": _dispatch_mallet_kickoff,
    "mallet_pulse": _dispatch_mallet_pulse,
    "mallet_roster_manage": _dispatch_mallet_roster_manage,
    "mallet_goal_manage": _dispatch_mallet_goal_manage,
    "mallet_dashboard": _dispatch_mallet_dashboard,
}
