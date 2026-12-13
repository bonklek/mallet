"""Compounding, greenfield, graph, playbook, evolve, resource, and kickoff MCP tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .greenfield import GREENFIELD_ARCHETYPES, propose_greenfield, scan_greenfield
from .mcp_tools_orchestrator import (
    ORCHESTRATOR_DISPATCH,
    ORCHESTRATOR_TOOLS,
    _AMBITION_PROP,
    _REPO_PROP,
    _SNAPSHOT_PROP,
    _STATE_DIR_PROP,
    _STRATEGY_ENUM_PROP,
    _dispatch_mallet_evolve_frontier,
    _dispatch_mallet_goal_manage,
    _dispatch_mallet_kickoff,
    _dispatch_mallet_meta_allocate,
    _dispatch_mallet_pulse,
    _dispatch_mallet_resources_match,
    _dispatch_mallet_roster_manage,
    _opt_bool,
    _opt_int,
    _opt_number,
    _opt_path,
    _opt_str,
    _opt_str_list,
    _req_str,
)
from .meta_compounding import measure_compounding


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
    *ORCHESTRATOR_TOOLS,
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


COMPOUNDING_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mallet_greenfield_scan": _dispatch_mallet_greenfield_scan,
    "mallet_greenfield_propose": _dispatch_mallet_greenfield_propose,
    "mallet_meta_measure": _dispatch_mallet_meta_measure,
    "mallet_meta_compare": _dispatch_mallet_meta_compare,
    "mallet_graph_impact": _dispatch_mallet_graph_impact,
    "mallet_graph_context": _dispatch_mallet_graph_context,
    "mallet_playbook_verify": _dispatch_mallet_playbook_verify,
    "mallet_verify_changed": _dispatch_mallet_verify_changed,
    **ORCHESTRATOR_DISPATCH,
}


def dispatch_compounding_tool(name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """Dispatch a compounding MCP tool by name, or return None if not handled here."""
    handler = COMPOUNDING_DISPATCH.get(name)
    if handler is None:
        return None
    return handler(args)
