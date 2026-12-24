"""Extended MCP tool schemas and dispatchers for Eval, Plan, and Code Golf (`mcp_eval_tools`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .mcp_tools_orchestrator import (
    _REPO_PROP,
    _STATE_DIR_PROP,
    _opt_bool,
    _opt_int,
    _opt_path,
    _opt_str,
    _opt_str_list,
    _req_str,
)

EVAL_PLAN_TOOLS: list[dict[str, Any]] = [
    {
        "name": "mallet_eval_matrix",
        "description": "Compute the 7x7 Eval Categories x Kinds coverage matrix and surface blind spots.",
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
        "name": "mallet_eval_check_splits",
        "description": "Verify zero exact/near-duplicate leakage across train/val/test eval splits and optional test lock.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["split_id"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "split_id": {
                    "type": "string",
                    "description": "Eval split manifest identifier under <state_dir>/evals/splits/<split_id>.json.",
                },
                "lock_test": {
                    "type": "boolean",
                    "description": "Create or verify the SHA-256 test split verifier lock (default: false).",
                },
            },
        },
    },
    {
        "name": "mallet_eval_run",
        "description": "Execute shell commands of explicitly named, trusted registered eval suites. Return per-suite outcomes; optionally record results.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["suite_ids"],
            "properties": {
                "repo": _REPO_PROP,
                "state_dir": _STATE_DIR_PROP,
                "suite_ids": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string", "minLength": 1},
                    "description": "Explicit registered suite IDs to execute. Review their commands first.",
                },
                "timeout_sec": {"type": "integer", "minimum": 1, "description": "Timeout per suite in seconds (default: 120)."},
                "record": {"type": "boolean", "description": "Append outcomes to the private eval run log (default: false)."},
            },
        },
    },
    {
        "name": "mallet_plan_detect",
        "description": "Auto-detect configured and available issue-tracker adapters for a repository.",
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
        "name": "mallet_golf_score",
        "description": "Score a code-golf file on exact bytes, chars, lines, compressed bytes, and optional test gate.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["file"],
            "properties": {
                "repo": _REPO_PROP,
                "file": {
                    "type": "string",
                    "description": "Target file path (repo-relative or absolute) to score.",
                },
                "test_cmd": {
                    "type": "string",
                    "description": "Optional correctness-before-bytes shell test command.",
                },
                "max_bytes": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Optional hard byte ceiling.",
                },
            },
        },
    },
]


def _dispatch_mallet_eval_matrix(args: dict[str, Any]) -> dict[str, Any]:
    from .eval_registry import build_eval_matrix

    return build_eval_matrix(
        repo=_opt_path(args, "repo") or Path("."),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_eval_check_splits(args: dict[str, Any]) -> dict[str, Any]:
    from .eval_splits import check_eval_splits

    return check_eval_splits(
        repo=_opt_path(args, "repo") or Path("."),
        split_id=_req_str(args, "split_id"),
        lock_test=_opt_bool(args, "lock_test", False),
        state_dir=_opt_path(args, "state_dir"),
    )


def _dispatch_mallet_eval_run(args: dict[str, Any]) -> dict[str, Any]:
    from .eval_runner import run_eval_suites

    suite_ids = _opt_str_list(args, "suite_ids")
    if not suite_ids or any(not suite_id.strip() for suite_id in suite_ids):
        raise ValueError("Parameter 'suite_ids' must contain explicitly selected non-empty suite IDs.")
    return run_eval_suites(
        repo_root=_opt_path(args, "repo") or Path("."),
        state_dir=_opt_path(args, "state_dir"),
        suite_ids=suite_ids,
        timeout_sec=_opt_int(args, "timeout_sec") or 120,
        record=_opt_bool(args, "record", False),
    )


def _dispatch_mallet_plan_detect(args: dict[str, Any]) -> dict[str, Any]:
    from .git_audit import load_config, resolve_repo_root
    from .trackers import detect_repo_trackers

    repo_arg = _opt_path(args, "repo") or Path(".")
    state_dir = _opt_path(args, "state_dir")
    root = resolve_repo_root(repo_arg, require_git=False)
    cfg = load_config(root, state_dir=state_dir)
    return detect_repo_trackers(root, config=cfg)


def _dispatch_mallet_golf_score(args: dict[str, Any]) -> dict[str, Any]:
    from .code_golf import score_golf_file

    return score_golf_file(
        path=_req_str(args, "file"),
        test_cmd=_opt_str(args, "test_cmd", "") or "",
        max_bytes=_opt_int(args, "max_bytes"),
        repo=_opt_path(args, "repo"),
    )


EVAL_PLAN_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mallet_eval_matrix": _dispatch_mallet_eval_matrix,
    "mallet_eval_check_splits": _dispatch_mallet_eval_check_splits,
    "mallet_eval_run": _dispatch_mallet_eval_run,
    "mallet_plan_detect": _dispatch_mallet_plan_detect,
    "mallet_golf_score": _dispatch_mallet_golf_score,
}


def dispatch_eval_plan_tool(name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """Dispatch an extended Eval/Plan/Golf MCP tool by name, or return None if unhandled."""
    handler = EVAL_PLAN_DISPATCH.get(name)
    if handler is None:
        return None
    return handler(args)
