"""Compounding, greenfield, graph, playbook, evolve, resource, and kickoff MCP tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .greenfield import GREENFIELD_ARCHETYPES, propose_greenfield, scan_greenfield
from .meta_compounding import measure_compounding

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


def _req_str_list(args: dict[str, Any], key: str) -> list[str]:
    val = _opt_str_list(args, key)
    if not val:
        raise ValueError(f"Parameter '{key}' is required and must be a non-empty list of strings.")
    return val


def _req_nonneg_int(args: dict[str, Any], key: str) -> int:
    val = args.get(key)
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ValueError(f"Parameter '{key}' is required and must be an integer >= 0.")
    return val


COMPOUNDING_TOOLS: list[dict[str, Any]] = [
    {
        "name": "mallet_greenfield_scan",
        "description": "Profile repository negative space across the 7 orthogonal greenfield archetypes.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "snapshot": _SNAPSHOT_PROP,
            },
        },
    },
    {
        "name": "mallet_greenfield_propose",
        "description": "Create an anti-vibes greenfield negative-space proposal with falsifiable spike and kill criteria.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "opportunity_id",
                "title",
                "archetype",
                "why_absent",
                "orthogonal_to",
                "user_value_hypothesis",
                "validation_spike",
                "kill_criteria",
            ],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "opportunity_id": {"type": "string", "minLength": 1, "description": "Unique slug ID."},
                "title": {"type": "string", "minLength": 1, "description": "Concise proposal title."},
                "archetype": {
                    "type": "string",
                    "enum": list(GREENFIELD_ARCHETYPES),
                    "description": "Orthogonal greenfield archetype.",
                },
                "why_absent": {"type": "string", "minLength": 1, "description": "Evidence explaining the gap."},
                "orthogonal_to": {"type": "string", "minLength": 1, "description": "Contrast with existing lenses."},
                "user_value_hypothesis": {"type": "string", "minLength": 1, "description": "Quantified user value."},
                "validation_spike": {"type": "string", "minLength": 1, "description": "1-PR falsifiable spike."},
                "kill_criteria": {"type": "string", "minLength": 1, "description": "Explicit stop condition."},
                "target_lenses": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional target lenses for promotion.",
                },
            },
        },
    },
    {
        "name": "mallet_meta_measure",
        "description": "Measure second-order compounding acceleration, rework rate, knowledge substrate, and meta-leverage opportunities.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "window_commits": {
                    "type": "integer",
                    "minimum": 2,
                    "description": "Commits per comparison window (recent vs. prior, default 20).",
                },
                "rework_window_hours": {
                    "type": "number",
                    "minimum": 1,
                    "description": "Rework detection lookback window in hours (default 48).",
                },
            },
        },
    },
    {
        "name": "mallet_meta_compare",
        "description": "Compare counterfactual compounding windows anchored at before_ref vs. after_ref.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["before_ref"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "before_ref": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Baseline git ref (commit, tag, or branch).",
                },
                "after_ref": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Comparison git ref (default HEAD).",
                },
                "window_commits": {
                    "type": "integer",
                    "minimum": 2,
                    "description": "Commits per comparison window (default 20).",
                },
                "rework_window_hours": {
                    "type": "number",
                    "minimum": 1,
                    "description": "Rework detection lookback window in hours (default 48).",
                },
            },
        },
    },
    {
        "name": "mallet_graph_impact",
        "description": "Compute reverse-dependency impact, impacted tests, and suggested contract rules from the repo knowledge graph.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["files"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "files": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string"},
                    "description": "Seed repo-relative file paths to trace reverse dependencies from.",
                },
                "max_depth": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum reverse-dependency traversal depth (default 3).",
                },
            },
        },
    },
    {
        "name": "mallet_graph_context",
        "description": "Pack a minimal CoALA working-memory slice (1-hop imports, importers, and episodic warnings) for a target file.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["target"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "target": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Target repo-relative file path to pack context for.",
                },
                "budget_lines": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum total line budget for packed slices (default 200).",
                },
            },
        },
    },
    {
        "name": "mallet_playbook_verify",
        "description": "Verify one or all active procedural playbooks and their composed prerequisites.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "playbook_id": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Optional specific playbook ID to verify (defaults to all active playbooks).",
                },
            },
        },
    },
    {
        "name": "mallet_verify_changed",
        "description": "Run fast graph-impact-selected tests, matching playbooks, and verifier locks for changed files.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional explicit repo-relative file paths (defaults to git diff vs. base_ref).",
                },
                "base_ref": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Git ref to diff against when files is omitted (default HEAD).",
                },
                "max_depth": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum reverse-dependency traversal depth (default 3).",
                },
                "dry_run": {
                    "type": "boolean",
                    "description": "Preview selected tests and playbooks without executing them.",
                },
            },
        },
    },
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
        "description": "Manage machine-checked Goal Contracts for continuous orchestrator goal loops (status, set, check, close).",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "set", "check", "close"],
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
            },
        },
    },
]


def _dispatch_mallet_greenfield_scan(args: dict[str, Any]) -> dict[str, Any]:
    return scan_greenfield(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        snapshot=_opt_str(args, "snapshot", "head") or "head",
    )


def _dispatch_mallet_greenfield_propose(args: dict[str, Any]) -> dict[str, Any]:
    return propose_greenfield(
        opportunity_id=_req_str(args, "opportunity_id"),
        title=_req_str(args, "title"),
        archetype=_req_str(args, "archetype"),
        why_absent=_req_str(args, "why_absent"),
        orthogonal_to=_req_str(args, "orthogonal_to"),
        user_value_hypothesis=_req_str(args, "user_value_hypothesis"),
        validation_spike=_req_str(args, "validation_spike"),
        kill_criteria=_req_str(args, "kill_criteria"),
        target_lenses=_opt_str_list(args, "target_lenses"),
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_meta_measure(args: dict[str, Any]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "repo": _opt_path(args, "repo"),
        "state_dir": _opt_path(args, "state_dir"),
    }
    window_commits = _opt_int(args, "window_commits")
    if window_commits is not None:
        kwargs["window_commits"] = window_commits
    rework_window_hours = _opt_number(args, "rework_window_hours")
    if rework_window_hours is not None:
        kwargs["rework_window_hours"] = rework_window_hours
    return measure_compounding(**kwargs)


def _dispatch_mallet_meta_compare(args: dict[str, Any]) -> dict[str, Any]:
    from .meta_compounding import compare_compounding

    kwargs: dict[str, Any] = {
        "repo": _opt_path(args, "repo"),
        "before_ref": _req_str(args, "before_ref"),
        "after_ref": _opt_str(args, "after_ref", "HEAD") or "HEAD",
        "state_dir": _opt_path(args, "state_dir"),
    }
    window_commits = _opt_int(args, "window_commits")
    if window_commits is not None:
        kwargs["window_commits"] = window_commits
    rework_window_hours = _opt_number(args, "rework_window_hours")
    if rework_window_hours is not None:
        kwargs["rework_window_hours"] = rework_window_hours
    return compare_compounding(**kwargs)


def _dispatch_mallet_graph_impact(args: dict[str, Any]) -> dict[str, Any]:
    from .repo_graph import compute_graph_impact

    kwargs: dict[str, Any] = {
        "repo": _opt_path(args, "repo"),
        "files": _req_str_list(args, "files"),
        "state_dir": _opt_path(args, "state_dir"),
    }
    max_depth = _opt_int(args, "max_depth")
    if max_depth is not None:
        kwargs["max_depth"] = max_depth
    return compute_graph_impact(**kwargs)


def _dispatch_mallet_graph_context(args: dict[str, Any]) -> dict[str, Any]:
    from .repo_graph import pack_graph_context

    kwargs: dict[str, Any] = {
        "repo": _opt_path(args, "repo"),
        "target": _req_str(args, "target"),
        "state_dir": _opt_path(args, "state_dir"),
    }
    budget_lines = _opt_int(args, "budget_lines")
    if budget_lines is not None:
        kwargs["budget_lines"] = budget_lines
    return pack_graph_context(**kwargs)


def _dispatch_mallet_playbook_verify(args: dict[str, Any]) -> dict[str, Any]:
    from .playbooks import verify_playbooks

    return verify_playbooks(
        repo=_opt_path(args, "repo"),
        playbook_id=_opt_str(args, "playbook_id"),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_verify_changed(args: dict[str, Any]) -> dict[str, Any]:
    from .loop_profiler import verify_changed

    kwargs: dict[str, Any] = {
        "repo": _opt_path(args, "repo"),
        "files": _opt_str_list(args, "files"),
        "base_ref": _opt_str(args, "base_ref", "HEAD") or "HEAD",
        "dry_run": _opt_bool(args, "dry_run", False),
        "state_dir": _opt_path(args, "state_dir"),
    }
    max_depth = _opt_int(args, "max_depth")
    if max_depth is not None:
        kwargs["max_depth"] = max_depth
    return verify_changed(**kwargs)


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
        workers = list_workers(
            repo=repo,
            status=status,
            state_dir=state_dir,
        )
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
    raise ValueError(f"Unsupported goal action '{action}'. Must be one of: status, set, check, close.")


COMPOUNDING_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mallet_greenfield_scan": _dispatch_mallet_greenfield_scan,
    "mallet_greenfield_propose": _dispatch_mallet_greenfield_propose,
    "mallet_meta_measure": _dispatch_mallet_meta_measure,
    "mallet_meta_compare": _dispatch_mallet_meta_compare,
    "mallet_graph_impact": _dispatch_mallet_graph_impact,
    "mallet_graph_context": _dispatch_mallet_graph_context,
    "mallet_playbook_verify": _dispatch_mallet_playbook_verify,
    "mallet_verify_changed": _dispatch_mallet_verify_changed,
    "mallet_evolve_frontier": _dispatch_mallet_evolve_frontier,
    "mallet_meta_allocate": _dispatch_mallet_meta_allocate,
    "mallet_resources_match": _dispatch_mallet_resources_match,
    "mallet_kickoff": _dispatch_mallet_kickoff,
    "mallet_pulse": _dispatch_mallet_pulse,
    "mallet_roster_manage": _dispatch_mallet_roster_manage,
    "mallet_goal_manage": _dispatch_mallet_goal_manage,
}


def dispatch_compounding_tool(name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """Dispatch a compounding MCP tool by name, or return None if not handled here."""
    handler = COMPOUNDING_DISPATCH.get(name)
    if handler is None:
        return None
    return handler(args)
