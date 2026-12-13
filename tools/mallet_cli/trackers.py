"""Pluggable issue-tracker adapter registry (`github`, `linear`, `papertiger`, `jira`, `local-json`, `custom`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from . import MALLET_VERSION
from .git_audit import (
    atomic_write_json,
    ensure_contained_path,
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    utc_now_iso,
)

SUPPORTED_TRACKERS: tuple[str, ...] = (
    "auto",
    "github",
    "linear",
    "papertiger",
    "jira",
    "local-json",
    "custom",
)

_LINEAR_PRIORITY_MAP: dict[str, int] = {"P0": 1, "P1": 2, "P2": 3, "P3": 4}
_JIRA_PRIORITY_MAP: dict[str, str] = {"P0": "Highest", "P1": "High", "P2": "Medium", "P3": "Low"}
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _get_tracker_cfg(config: Optional[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(config, dict):
        return {}
    raw = config.get("tracker")
    return raw if isinstance(raw, dict) else {}


def _git_origin_url(root: Path) -> str:
    try:
        proc = run_git(root, ["config", "--get", "remote.origin.url"], check=False)
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:
        pass
    return ""


def detect_repo_trackers(
    repo: Path | str | None = None,
    config: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Detect available issue-tracker adapters for a repository in priority order."""
    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    cfg = config if config is not None else load_config(root)
    tcfg = _get_tracker_cfg(cfg)

    raw_configured = tcfg.get("adapter")
    configured: Optional[str] = None
    if isinstance(raw_configured, str) and raw_configured.strip():
        cand = raw_configured.strip().lower()
        if cand in SUPPORTED_TRACKERS:
            configured = cand

    detected: list[dict[str, str]] = []

    create_cmd = tcfg.get("create_cmd")
    if isinstance(create_cmd, list) and create_cmd and all(isinstance(x, str) and x.strip() for x in create_cmd):
        detected.append(
            {
                "adapter": "custom",
                "confidence": "high",
                "evidence": "config.tracker.create_cmd",
            }
        )

    pt_markers = [
        (".papertiger", (root / ".papertiger").is_dir()),
        ("papertiger.json", (root / "papertiger.json").is_file()),
        ("papertiger.yaml", (root / "papertiger.yaml").is_file()),
        (".papertiger.json", (root / ".papertiger.json").is_file()),
    ]
    pt_hit = next((name for name, ok in pt_markers if ok), None)
    if pt_hit is not None:
        detected.append(
            {
                "adapter": "papertiger",
                "confidence": "high",
                "evidence": f"repo marker {pt_hit}",
            }
        )

    linear_evidence: Optional[str] = None
    linear_conf = "high"
    if (root / ".linear").is_dir():
        linear_evidence = "repo marker .linear/"
    elif (root / ".linear.json").is_file():
        linear_evidence = "repo marker .linear.json"
    elif isinstance(tcfg.get("linear_team"), str) and tcfg["linear_team"].strip():
        linear_evidence = "config.tracker.linear_team"
    elif os.environ.get("LINEAR_API_KEY"):
        linear_evidence = "env LINEAR_API_KEY"
        linear_conf = "medium"
    if linear_evidence is not None:
        detected.append(
            {
                "adapter": "linear",
                "confidence": linear_conf,
                "evidence": linear_evidence,
            }
        )

    jira_evidence: Optional[str] = None
    if (root / ".jira").is_dir():
        jira_evidence = "repo marker .jira/"
    elif (root / ".jira.yml").is_file():
        jira_evidence = "repo marker .jira.yml"
    elif isinstance(tcfg.get("jira_project"), str) and tcfg["jira_project"].strip():
        jira_evidence = "config.tracker.jira_project"
    if jira_evidence is not None:
        detected.append(
            {
                "adapter": "jira",
                "confidence": "high",
                "evidence": jira_evidence,
            }
        )

    gh_evidence: Optional[str] = None
    if (root / ".github").is_dir():
        gh_evidence = "repo marker .github/"
    elif "github.com" in _git_origin_url(root).lower():
        gh_evidence = "git remote origin (github.com)"
    if gh_evidence is not None:
        detected.append(
            {
                "adapter": "github",
                "confidence": "high",
                "evidence": gh_evidence,
            }
        )

    detected.append(
        {
            "adapter": "local-json",
            "confidence": "fallback",
            "evidence": "built-in .mallet/issues/*.json fallback",
        }
    )

    if configured and configured != "auto":
        recommended = configured
    else:
        recommended = detected[0]["adapter"]

    return {
        "repo": ".",
        "configured": configured,
        "recommended": recommended,
        "detected": detected,
    }


def _collect_labels(ticket: dict[str, Any], tcfg: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    for raw in list(tcfg.get("default_labels") or []) + list(ticket.get("labels") or []):
        if isinstance(raw, str) and raw.strip() and raw.strip() not in labels:
            labels.append(raw.strip())
    lens = str(ticket.get("lens") or "").strip()
    if lens:
        lens_lbl = f"mallet:{lens}"
        if lens_lbl not in labels:
            labels.append(lens_lbl)
    return labels


def _render_ticket_body(ticket: dict[str, Any]) -> str:
    lines: list[str] = []
    prob = str(ticket.get("problem_statement") or ticket.get("description") or "").strip()
    if prob:
        lines.append("## Problem Statement")
        lines.append(prob)
        lines.append("")
    paths = [str(p) for p in (ticket.get("affected_paths") or []) if str(p).strip()]
    if paths:
        lines.append("## Affected Paths")
        lines.extend(f"- `{p}`" for p in paths)
        lines.append("")
    ac = [str(c) for c in (ticket.get("acceptance_criteria") or []) if str(c).strip()]
    if ac:
        lines.append("## Acceptance Criteria")
        lines.extend(f"- [ ] {c}" for c in ac)
        lines.append("")
    vcmd = str(ticket.get("verification_command") or "").strip()
    if vcmd:
        lines.append("## Verification Command")
        lines.append(f"```bash\n{vcmd}\n```")
        lines.append("")
    ng = [str(n) for n in (ticket.get("non_goals") or []) if str(n).strip()]
    if ng:
        lines.append("## Non-Goals")
        lines.extend(f"- {n}" for n in ng)
        lines.append("")
    fp = str(ticket.get("fingerprint") or "").strip()
    if fp:
        lines.append(f"Mallet-Fingerprint: `{fp}`")
    return "\n".join(lines).strip()


def format_ticket_for_tracker(
    ticket: dict[str, Any],
    adapter: str,
    config: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Render a structured Mallet ticket draft into an adapter-native payload and safe argv command."""
    if not isinstance(ticket, dict):
        raise ValueError("ticket must be a dict.")
    clean_adapter = str(adapter or "").strip().lower()
    if clean_adapter not in SUPPORTED_TRACKERS or clean_adapter == "auto":
        raise ValueError(
            f"Unsupported concrete tracker adapter {adapter!r}; expected one of "
            f"{tuple(a for a in SUPPORTED_TRACKERS if a != 'auto')}."
        )

    tcfg = _get_tracker_cfg(config)
    title = str(ticket.get("title") or "Untitled Mallet Ticket").strip()
    body = _render_ticket_body(ticket)
    priority = str(ticket.get("priority") or "P2").strip().upper()
    labels = _collect_labels(ticket, tcfg)
    fingerprint = str(ticket.get("fingerprint") or "").strip()

    if clean_adapter == "github":
        cmd = ["gh", "issue", "create", "--title", title, "--body", body]
        for lbl in labels:
            cmd.extend(["--label", lbl])
        return {
            "adapter": "github",
            "payload": {"title": title, "body": body, "labels": labels},
            "command": cmd,
        }

    if clean_adapter == "linear":
        lin_prio = _LINEAR_PRIORITY_MAP.get(priority, 3)
        payload: dict[str, Any] = {
            "title": title,
            "description": body,
            "priority": lin_prio,
            "labels": labels,
            "team": tcfg.get("linear_team"),
            "project": tcfg.get("linear_project"),
        }
        lin_cmd = tcfg.get("linear_cmd")
        cmd_out = list(lin_cmd) if isinstance(lin_cmd, list) and lin_cmd else None
        return {"adapter": "linear", "payload": payload, "command": cmd_out}

    if clean_adapter == "papertiger":
        payload = {
            "title": title,
            "description": body,
            "priority": priority,
            "labels": labels,
            "acceptance_criteria": list(ticket.get("acceptance_criteria") or []),
        }
        pt_cmd = tcfg.get("papertiger_cmd")
        if isinstance(pt_cmd, list) and pt_cmd:
            cmd_out = list(pt_cmd)
        else:
            cmd_out = ["pt", "add", "--title", title, "--priority", priority]
        return {"adapter": "papertiger", "payload": payload, "command": cmd_out}

    if clean_adapter == "jira":
        payload = {
            "summary": title,
            "description": body,
            "issuetype": str(tcfg.get("jira_issuetype") or "Task"),
            "priority": _JIRA_PRIORITY_MAP.get(priority, "Medium"),
            "labels": labels,
            "project": tcfg.get("jira_project"),
        }
        jira_cmd = tcfg.get("jira_cmd")
        cmd_out = list(jira_cmd) if isinstance(jira_cmd, list) and jira_cmd else None
        return {"adapter": "jira", "payload": payload, "command": cmd_out}

    if clean_adapter == "local-json":
        payload = {
            "version": MALLET_VERSION,
            "repo": ".",
            "ticket_id": str(ticket.get("ticket_id") or fingerprint or "ticket"),
            "fingerprint": fingerprint,
            "title": title,
            "lens": str(ticket.get("lens") or "architecture"),
            "priority": priority,
            "impact_tier": str(ticket.get("impact_tier") or "major"),
            "blast_radius": str(ticket.get("blast_radius") or "subsystem"),
            "affected_paths": list(ticket.get("affected_paths") or []),
            "problem_statement": str(ticket.get("problem_statement") or ""),
            "acceptance_criteria": list(ticket.get("acceptance_criteria") or []),
            "verification_command": str(ticket.get("verification_command") or ""),
            "non_goals": list(ticket.get("non_goals") or []),
            "labels": labels,
            "status": "open",
            "created_at": utc_now_iso(),
        }
        return {"adapter": "local-json", "payload": payload, "command": None}

    # custom adapter
    create_cmd = tcfg.get("create_cmd")
    if not isinstance(create_cmd, list) or not create_cmd or not all(isinstance(x, str) for x in create_cmd):
        raise ValueError("Custom tracker adapter requires a non-empty list in config['tracker']['create_cmd'].")
    subs = {
        "{title}": title,
        "{body}": body,
        "{priority}": priority,
        "{labels}": ",".join(labels),
        "{fingerprint}": fingerprint,
    }
    rendered_cmd: list[str] = []
    for tok in create_cmd:
        cur = tok
        for key, val in subs.items():
            if key in cur:
                cur = cur.replace(key, val)
        rendered_cmd.append(cur)
    return {"adapter": "custom", "payload": dict(ticket), "command": rendered_cmd}


def _safe_ticket_filename(ticket: dict[str, Any]) -> str:
    raw = str(ticket.get("ticket_id") or ticket.get("fingerprint") or "ticket").strip()
    clean = _SAFE_ID_RE.sub("-", raw).strip("-") or "ticket"
    return f"{clean[:80]}.json"


def publish_ticket(
    repo: Path | str | None,
    ticket: dict[str, Any],
    adapter: str,
    config: Optional[dict[str, Any]] = None,
    dry_run: bool = True,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Publish a structured ticket to the selected tracker adapter (dry-run safe by default)."""
    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    cfg = config if config is not None else load_config(root, state_dir=state_dir)
    resolved_adapter = str(adapter or "auto").strip().lower()
    if resolved_adapter == "auto":
        resolved_adapter = detect_repo_trackers(root, cfg)["recommended"]

    formatted = format_ticket_for_tracker(ticket, resolved_adapter, cfg)
    if dry_run:
        return {
            "status": "dry_run",
            "adapter": resolved_adapter,
            "formatted": formatted,
        }

    if resolved_adapter == "local-json":
        resolved_state = resolve_state_dir(root, state_dir)
        issues_dir = resolved_state / "issues"
        issues_dir.mkdir(parents=True, exist_ok=True)
        fname = _safe_ticket_filename(ticket)
        out_path = ensure_contained_path(issues_dir, issues_dir / fname)
        atomic_write_json(out_path, formatted["payload"])
        return {
            "status": "published",
            "adapter": "local-json",
            "external_ref": f"issues/{fname}",
            "returncode": 0,
        }

    cmd = formatted.get("command")
    if resolved_adapter in ("linear", "jira") and not cmd:
        return {
            "status": "ready_for_mcp",
            "adapter": resolved_adapter,
            "mcp_tool": "save_issue" if resolved_adapter == "linear" else None,
            "payload": formatted["payload"],
        }

    if not isinstance(cmd, list) or not cmd:
        return {
            "status": "error",
            "adapter": resolved_adapter,
            "error": f"No executable command configured for adapter '{resolved_adapter}'.",
            "returncode": 127,
        }

    exe = cmd[0]
    if shutil.which(exe) is None and not Path(exe).is_file():
        return {
            "status": "error",
            "adapter": resolved_adapter,
            "error": f"Executable not found: {exe}",
            "returncode": 127,
        }

    tmp_json_path: Optional[Path] = None
    try:
        needs_json = any("{ticket_json}" in tok for tok in cmd)
        argv = list(cmd)
        if needs_json:
            fd, tmp_name = tempfile.mkstemp(prefix="mallet-ticket-", suffix=".json")
            os.close(fd)
            tmp_json_path = Path(tmp_name)
            tmp_json_path.write_text(json.dumps(formatted["payload"], indent=2) + "\n", encoding="utf-8")
            argv = [tok.replace("{ticket_json}", str(tmp_json_path)) for tok in argv]

        proc = subprocess.run(
            argv,
            cwd=str(root),
            shell=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        ok = proc.returncode == 0
        return {
            "status": "published" if ok else "error",
            "adapter": resolved_adapter,
            "external_ref": proc.stdout.strip() or None,
            "returncode": proc.returncode,
            "stderr": proc.stderr.strip()[:300] if not ok else "",
        }
    finally:
        if tmp_json_path is not None and tmp_json_path.exists():
            try:
                tmp_json_path.unlink()
            except OSError:
                pass
