"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server for Mallet."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, TextIO

from . import __version__
from .autocritique import generate_autocritique_dossier
from .campaign import VALID_MILESTONE_STATUSES, get_campaign_status, update_milestone
from .doctor import run_doctor
from .git_audit import record_audit, scan_repo
from .greenfield import GREENFIELD_ARCHETYPES, propose_greenfield, scan_greenfield
from .meta_compounding import measure_compounding
from .next_action import compute_next_action
from .research_dedup import lookup_research
from .status import collect_status
from .verifier_guard import check_all_locks

MCP_PROTOCOL_VERSION = "2024-11-05"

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
_PATHS_PROP: dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Optional repo-relative path/glob scope filters.",
}
_OWNERS_PROP: dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Optional CODEOWNERS handles to scope analysis.",
}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "mallet_next",
        "description": "Compute the deterministic next highest-leverage hillclimbing action for a repository.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "lens": {"type": "string", "description": "Optional explicit lens (e.g. bug-audit, greenfield)."},
                "ambition": {
                    "type": "string",
                    "enum": ["conservative", "standard", "high", "moonshot"],
                    "description": "Optional ambition tier override.",
                },
                "strategy": {"type": "string", "description": "Optional strategy override."},
                "snapshot": _SNAPSHOT_PROP,
                "paths": _PATHS_PROP,
                "owners": _OWNERS_PROP,
                "separate_test_coupling": {
                    "type": "boolean",
                    "description": "Separate source+test co-change pairs from production-to-production coupling.",
                },
            },
        },
    },
    {
        "name": "mallet_autocritique",
        "description": "Generate a strategic repository dossier and 3-5 evidence-backed high-leverage AREAS.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "ambition": {
                    "type": "string",
                    "enum": ["conservative", "standard", "high", "moonshot"],
                    "description": "Optional ambition tier override.",
                },
                "strategy": {"type": "string", "description": "Optional strategy override."},
                "snapshot": _SNAPSHOT_PROP,
                "paths": _PATHS_PROP,
                "owners": _OWNERS_PROP,
                "separate_test_coupling": {
                    "type": "boolean",
                    "description": "Separate source+test co-change pairs from production-to-production coupling.",
                },
            },
        },
    },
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
        "name": "mallet_status",
        "description": "Return cross-lens audit coverage, active campaigns, experiments, and dead-end health.",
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
        "name": "mallet_doctor",
        "description": "Run pre-flight environment, git, config, CODEOWNERS, and verifier lock readiness checks.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "strict_locks": {
                    "type": "boolean",
                    "description": "Fail if zero active lockfiles exist.",
                },
                "required_locks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Lock run IDs or paths that must exist and pass integrity checks.",
                },
            },
        },
    },
    {
        "name": "mallet_scan",
        "description": "Scan tracked files for a specific lens to list unaudited or modified files.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["lens"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "lens": {"type": "string", "minLength": 1, "description": "Audit lens name (e.g. bug-audit)."},
                "snapshot": _SNAPSHOT_PROP,
                "paths": _PATHS_PROP,
                "limit": {"type": "integer", "minimum": 1, "description": "Optional max files to return."},
            },
        },
    },
    {
        "name": "mallet_research_lookup",
        "description": "Search persisted prior-art research entries and logged dead ends to avoid duplicate work.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "query": {"type": "string", "description": "Search query (empty or '*' lists all entries)."},
                "dead_ends_only": {
                    "type": "boolean",
                    "description": "When true, return only entries with active dead ends.",
                },
            },
        },
    },
    {
        "name": "mallet_verify_lock_check_all",
        "description": "Verify SHA-256 integrity of all active verifier lockfiles in the state directory.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "strict": {
                    "type": "boolean",
                    "description": "Fail closed if zero lockfiles exist.",
                },
                "required_locks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Lock run IDs or paths that must be present and valid.",
                },
            },
        },
    },
    {
        "name": "mallet_record_audit",
        "description": "Record audited file blob SHAs into an audit manifest and emit Mallet-* provenance trailers.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["lens", "files"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "lens": {"type": "string", "minLength": 1, "description": "Audit lens name (e.g. bug-audit)."},
                "files": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string"},
                    "description": "Repo-relative file paths audited in this run.",
                },
                "snapshot": _SNAPSHOT_PROP,
                "summary": {"type": "string", "description": "Optional findings summary."},
                "mode": {
                    "type": "string",
                    "enum": ["pr", "issue", "hybrid", "note"],
                    "description": "Audit mode (default: 'pr').",
                },
            },
        },
    },
    {
        "name": "mallet_campaign_status",
        "description": "Return progress summary, milestones, and next pending milestone for a campaign.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["campaign_id"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "campaign_id": {"type": "string", "minLength": 1, "description": "Target campaign ID."},
            },
        },
    },
    {
        "name": "mallet_campaign_update_milestone",
        "description": "Update a campaign milestone's status, outcome summary, and optional PR URL.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["campaign_id", "index", "status"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "campaign_id": {"type": "string", "minLength": 1, "description": "Target campaign ID."},
                "index": {"type": "integer", "minimum": 0, "description": "Zero-based milestone index."},
                "status": {
                    "type": "string",
                    "enum": list(VALID_MILESTONE_STATUSES),
                    "description": "New milestone status.",
                },
                "outcome": {"type": "string", "description": "Optional outcome summary."},
                "pr_url": {"type": "string", "description": "Optional pull request URL."},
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
                "ambition": {
                    "type": "string",
                    "enum": ["conservative", "standard", "high", "moonshot"],
                    "description": "Optional ambition tier override.",
                },
                "strategy": {
                    "type": "string",
                    "enum": ["balanced", "speed", "hardening", "modernize", "cost"],
                    "description": "Optional strategy profile override.",
                },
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
                "ambition": {
                    "type": "string",
                    "enum": ["conservative", "standard", "high", "moonshot"],
                    "description": "Optional ambition tier override.",
                },
                "strategy": {
                    "type": "string",
                    "enum": ["balanced", "speed", "hardening", "modernize", "cost"],
                    "description": "Optional strategy profile override.",
                },
                "snapshot": _SNAPSHOT_PROP,
            },
        },
    },
]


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


def _dispatch_mallet_next(args: dict[str, Any]) -> dict[str, Any]:
    return compute_next_action(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        lens=_opt_str(args, "lens"),
        ambition=_opt_str(args, "ambition"),
        strategy=_opt_str(args, "strategy"),
        snapshot=_opt_str(args, "snapshot"),
        paths=_opt_str_list(args, "paths"),
        owners=_opt_str_list(args, "owners"),
    )


def _dispatch_mallet_autocritique(args: dict[str, Any]) -> dict[str, Any]:
    return generate_autocritique_dossier(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        ambition=_opt_str(args, "ambition"),
        strategy=_opt_str(args, "strategy"),
        snapshot=_opt_str(args, "snapshot", "head") or "head",
        paths=_opt_str_list(args, "paths"),
        owners=_opt_str_list(args, "owners"),
        separate_test_coupling=_opt_bool(args, "separate_test_coupling", False),
    )


def _dispatch_mallet_greenfield_scan(args: dict[str, Any]) -> dict[str, Any]:
    return scan_greenfield(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        snapshot=_opt_str(args, "snapshot", "head") or "head",
    )


def _dispatch_mallet_status(args: dict[str, Any]) -> dict[str, Any]:
    return collect_status(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        snapshot=_opt_str(args, "snapshot"),
    )


def _dispatch_mallet_doctor(args: dict[str, Any]) -> dict[str, Any]:
    return run_doctor(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        strict_locks=_opt_bool(args, "strict_locks", False),
        required_locks=_opt_str_list(args, "required_locks"),
    )


def _dispatch_mallet_scan(args: dict[str, Any]) -> dict[str, Any]:
    return scan_repo(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        lens=_req_str(args, "lens"),
        snapshot=_opt_str(args, "snapshot"),
        paths=_opt_str_list(args, "paths"),
        limit=_opt_int(args, "limit"),
    )


def _dispatch_mallet_research_lookup(args: dict[str, Any]) -> dict[str, Any]:
    return lookup_research(
        query=_opt_str(args, "query", "") or "",
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        dead_ends_only=_opt_bool(args, "dead_ends_only", False),
    )


def _dispatch_mallet_verify_lock_check_all(args: dict[str, Any]) -> dict[str, Any]:
    return check_all_locks(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        strict=_opt_bool(args, "strict", False),
        required_locks=_opt_str_list(args, "required_locks"),
    )


def _dispatch_mallet_record_audit(args: dict[str, Any]) -> dict[str, Any]:
    return record_audit(
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
        lens=_req_str(args, "lens"),
        files=_req_str_list(args, "files"),
        snapshot=_opt_str(args, "snapshot"),
        findings_summary=_opt_str(args, "summary"),
        mode=_opt_str(args, "mode", "pr") or "pr",
    )


def _dispatch_mallet_campaign_status(args: dict[str, Any]) -> dict[str, Any]:
    return get_campaign_status(
        campaign_id=_req_str(args, "campaign_id"),
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_campaign_update_milestone(args: dict[str, Any]) -> dict[str, Any]:
    return update_milestone(
        campaign_id=_req_str(args, "campaign_id"),
        index=_req_nonneg_int(args, "index"),
        status=_req_str(args, "status"),
        outcome=_opt_str(args, "outcome"),
        pr_url=_opt_str(args, "pr_url"),
        repo=_opt_path(args, "repo"),
        state_dir=_opt_path(args, "state_dir"),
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


_TOOL_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mallet_next": _dispatch_mallet_next,
    "mallet_autocritique": _dispatch_mallet_autocritique,
    "mallet_greenfield_scan": _dispatch_mallet_greenfield_scan,
    "mallet_status": _dispatch_mallet_status,
    "mallet_doctor": _dispatch_mallet_doctor,
    "mallet_scan": _dispatch_mallet_scan,
    "mallet_research_lookup": _dispatch_mallet_research_lookup,
    "mallet_verify_lock_check_all": _dispatch_mallet_verify_lock_check_all,
    "mallet_record_audit": _dispatch_mallet_record_audit,
    "mallet_campaign_status": _dispatch_mallet_campaign_status,
    "mallet_campaign_update_milestone": _dispatch_mallet_campaign_update_milestone,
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
}

_TOOL_ALLOWED_KEYS: dict[str, frozenset[str]] = {
    td["name"]: frozenset(td["inputSchema"].get("properties", {}).keys())
    for td in TOOL_DEFINITIONS
}


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _tool_result_payload(payload: Any, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, default=str)}],
        "isError": is_error,
    }


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute a single MCP tool call and return an MCP CallToolResult payload."""
    handler = _TOOL_DISPATCH.get(name)
    if handler is None:
        return _tool_result_payload({"error": f"Unknown tool: {name}"}, is_error=True)

    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        return _tool_result_payload({"error": "Tool arguments must be a JSON object."}, is_error=True)

    allowed = _TOOL_ALLOWED_KEYS[name]
    unknown = sorted(k for k in args.keys() if k not in allowed)
    if unknown:
        return _tool_result_payload(
            {"error": f"Unknown parameter(s) for '{name}': {', '.join(unknown)}"},
            is_error=True,
        )

    try:
        result = handler(args)
    except Exception as exc:
        return _tool_result_payload(
            {"error": str(exc), "error_type": type(exc).__name__},
            is_error=True,
        )
    return _tool_result_payload(result, is_error=False)


def handle_jsonrpc_message(msg: Any) -> dict[str, Any] | None:
    """Process one parsed JSON-RPC 2.0 message; return a response dict or None for notifications."""
    if not isinstance(msg, dict):
        return _jsonrpc_error(None, -32600, "Invalid Request: expected JSON object.")

    req_id = msg.get("id")
    has_id = "id" in msg
    method = msg.get("method")
    params = msg.get("params")

    if not isinstance(method, str) or not method:
        return _jsonrpc_error(req_id if has_id else None, -32600, "Invalid Request: missing method.")

    if method == "notifications/initialized" or (method.startswith("notifications/") and not has_id):
        return None

    if method == "initialize":
        result = {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mallet", "version": __version__},
        }
        return _jsonrpc_result(req_id, result) if has_id else None

    if method == "ping":
        return _jsonrpc_result(req_id, {}) if has_id else None

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": TOOL_DEFINITIONS}) if has_id else None

    if method == "tools/call":
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params: expected object for tools/call.")
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return _jsonrpc_error(req_id, -32602, "Invalid params: missing tool 'name'.")
        tool_args = params.get("arguments", {})
        if not isinstance(tool_args, dict):
            return _jsonrpc_result(
                req_id,
                _tool_result_payload({"error": "Invalid 'arguments': expected JSON object."}, is_error=True),
            )
        call_res = call_tool(tool_name.strip(), tool_args)
        return _jsonrpc_result(req_id, call_res) if has_id else None

    if not has_id:
        return None
    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


handle_message = handle_jsonrpc_message


def handle_raw_line(line: str) -> dict[str, Any] | None:
    """Parse and dispatch one newline-delimited JSON-RPC 2.0 request line."""
    stripped = line.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return _jsonrpc_error(None, -32700, f"Parse error: {exc.msg}")
    return handle_jsonrpc_message(parsed)


def serve_stdio(
    in_stream: TextIO | None = None,
    out_stream: TextIO | None = None,
) -> int:
    """Run the newline-delimited JSON-RPC 2.0 stdio loop until EOF."""
    reader = sys.stdin if in_stream is None else in_stream
    writer = sys.stdout if out_stream is None else out_stream

    for raw_line in reader:
        response = handle_raw_line(raw_line)
        if response is not None:
            writer.write(json.dumps(response, separators=(",", ":")) + "\n")
            writer.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--version" in args:
        sys.stderr.write(f"mallet-mcp {__version__}\n")
        return 0
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
