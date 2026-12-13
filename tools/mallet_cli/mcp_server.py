"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server for Mallet."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, TextIO

from . import __version__
from .autocritique import generate_autocritique_dossier
from .doctor import run_doctor
from .git_audit import scan_repo
from .greenfield import scan_greenfield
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


def _opt_str_list(args: dict[str, Any], key: str) -> list[str] | None:
    val = args.get(key)
    if val is None:
        return None
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        raise ValueError(f"Parameter '{key}' must be a list of strings.")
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


_TOOL_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "mallet_next": _dispatch_mallet_next,
    "mallet_autocritique": _dispatch_mallet_autocritique,
    "mallet_greenfield_scan": _dispatch_mallet_greenfield_scan,
    "mallet_status": _dispatch_mallet_status,
    "mallet_doctor": _dispatch_mallet_doctor,
    "mallet_scan": _dispatch_mallet_scan,
    "mallet_research_lookup": _dispatch_mallet_research_lookup,
    "mallet_verify_lock_check_all": _dispatch_mallet_verify_lock_check_all,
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
