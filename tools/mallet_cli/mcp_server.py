"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server for Mallet."""

from __future__ import annotations

import json
import sys
from typing import Any, Callable, TextIO

from . import __version__
from .autocritique import generate_autocritique_dossier
from .campaign import VALID_MILESTONE_STATUSES, get_campaign_status, update_milestone
from .doctor import run_doctor
from .git_audit import record_audit, scan_repo
from .mcp_eval_tools import (
    EVAL_PLAN_DISPATCH,
    EVAL_PLAN_TOOLS,
    dispatch_eval_plan_tool,
)
from .mcp_tools_compounding import (
    COMPOUNDING_DISPATCH,
    COMPOUNDING_TOOLS,
    _AMBITION_PROP,
    _REPO_PROP,
    _SNAPSHOT_PROP,
    _STATE_DIR_PROP,
    _opt_bool,
    _opt_int,
    _opt_path,
    _opt_str,
    _opt_str_list,
    _req_nonneg_int,
    _req_str,
    _req_str_list,
    dispatch_compounding_tool,
)
from .next_action import compute_next_action
from .research_dedup import lookup_research
from .status import collect_status
from .verifier_guard import check_all_locks

MCP_PROTOCOL_VERSION = "2024-11-05"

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

_CORE_TOOLS: list[dict[str, Any]] = [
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
                "ambition": _AMBITION_PROP,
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
                "ambition": _AMBITION_PROP,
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
]

TOOL_DEFINITIONS: list[dict[str, Any]] = [*_CORE_TOOLS, *COMPOUNDING_TOOLS]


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


_CORE_TOOL_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mallet_next": _dispatch_mallet_next,
    "mallet_autocritique": _dispatch_mallet_autocritique,
    "mallet_status": _dispatch_mallet_status,
    "mallet_doctor": _dispatch_mallet_doctor,
    "mallet_scan": _dispatch_mallet_scan,
    "mallet_research_lookup": _dispatch_mallet_research_lookup,
    "mallet_verify_lock_check_all": _dispatch_mallet_verify_lock_check_all,
    "mallet_record_audit": _dispatch_mallet_record_audit,
    "mallet_campaign_status": _dispatch_mallet_campaign_status,
    "mallet_campaign_update_milestone": _dispatch_mallet_campaign_update_milestone,
}

EXTENDED_TOOL_DEFINITIONS: list[dict[str, Any]] = [*TOOL_DEFINITIONS, *EVAL_PLAN_TOOLS]

_TOOL_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    **_CORE_TOOL_DISPATCH,
    **COMPOUNDING_DISPATCH,
    **EVAL_PLAN_DISPATCH,
}

_TOOL_ALLOWED_KEYS: dict[str, frozenset[str]] = {
    td["name"]: frozenset(td["inputSchema"].get("properties", {}).keys())
    for td in EXTENDED_TOOL_DEFINITIONS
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
    if name not in _TOOL_ALLOWED_KEYS:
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
        core_handler = _CORE_TOOL_DISPATCH.get(name)
        if core_handler is not None:
            result = core_handler(args)
        else:
            comp_res = dispatch_compounding_tool(name, args)
            if comp_res is not None:
                result = comp_res
            else:
                eval_res = dispatch_eval_plan_tool(name, args)
                if eval_res is None:
                    return _tool_result_payload({"error": f"Unknown tool: {name}"}, is_error=True)
                result = eval_res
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

    if msg.get("jsonrpc") != "2.0":
        return _jsonrpc_error(
            msg.get("id") if "id" in msg else None,
            -32600,
            "Invalid Request: jsonrpc must be '2.0'.",
        )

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
        include_ext = isinstance(params, dict) and params.get("include_extended") is True
        tools_payload = EXTENDED_TOOL_DEFINITIONS if include_ext else TOOL_DEFINITIONS
        return _jsonrpc_result(req_id, {"tools": tools_payload}) if has_id else None

    if method == "tools/call":
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params: expected object for tools/call.")
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return _jsonrpc_error(req_id, -32602, "Invalid params: missing tool 'name'.")
        tool_args = params.get("arguments", {})
        if not isinstance(tool_args, dict):
            if not has_id:
                return None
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
