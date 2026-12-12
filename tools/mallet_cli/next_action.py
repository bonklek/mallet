"""Deterministic Dual-Mode next-action router (`mallet next`) with claim_issue priority and lens rotation."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from .experiment_ledger import list_experiments
from .git_audit import _display_path, load_config, resolve_repo_root, resolve_state_dir, scan_repo
from .issue_validator import (
    _MD_CLAIM_RE,
    _extract_forge_issue_fields,
    _extract_pr_files,
    _extract_scalar_str,
    _extract_scope_files,
    _load_forge_issues,
    _load_prs_json,
    _parse_iso_utc,
    check_issue_budget,
    parse_issue_file,
)
from .research_dedup import check_stale_dead_ends

VALID_NEXT_MODES = ("hybrid", "pr", "issue-only")
_CLOSED_STATUSES = frozenset({"closed", "resolved", "done"})


def _find_claimable_issues(
    root: Path,
    state_dir: Path,
    open_pr_files: set[str],
    forge_json: Path | None = None,
) -> list[dict[str, Any]]:
    now = dt.datetime.now(dt.timezone.utc)
    claimable: list[dict[str, Any]] = []

    issues_dir = state_dir / "issues"
    if issues_dir.is_dir():
        for path in sorted(issues_dir.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in (".json", ".md", ".markdown"):
                continue
            try:
                raw_text = path.read_text(encoding="utf-8")
                fmt, fields = parse_issue_file(path)
            except Exception:
                continue

            claim: dict[str, Any] | None = None
            status_val = ""
            if fmt == "json":
                try:
                    raw_obj = json.loads(raw_text)
                    if isinstance(raw_obj, dict):
                        status_val = str(raw_obj.get("status", "")).strip().lower()
                        if isinstance(raw_obj.get("claim"), dict):
                            claim = raw_obj["claim"]
                except json.JSONDecodeError:
                    continue
            else:
                m = _MD_CLAIM_RE.search(raw_text)
                if m:
                    try:
                        parsed = json.loads(m.group(1))
                        if isinstance(parsed, dict):
                            claim = parsed
                    except json.JSONDecodeError:
                        claim = None

            if status_val in _CLOSED_STATUSES:
                continue
            if isinstance(claim, dict):
                if claim.get("pr_url"):
                    continue
                if claim.get("claimed_by"):
                    exp = _parse_iso_utc(claim.get("lease_expires_at"))
                    if exp is not None and exp > now:
                        continue

            scope_files = _extract_scope_files(fields.get("scope"))
            if scope_files and (scope_files & open_pr_files):
                continue

            claimable.append(
                {
                    "source": "local",
                    "target": _display_path(path, root),
                    "lens": _extract_scalar_str(fields.get("lens")) or None,
                    "scope_files": sorted(scope_files),
                    "command": f"mallet issue claim {_display_path(path, root)} --worker <worker-id>",
                }
            )

    if forge_json is not None:
        for item in _load_forge_issues(forge_json):
            if str(item.get("state", "open")).strip().lower() in _CLOSED_STATUSES:
                continue
            assignees = item.get("assignees") or []
            if isinstance(assignees, list) and len(assignees) > 0:
                continue
            fields = _extract_forge_issue_fields(item)
            scope_files = _extract_scope_files(fields.get("scope"))
            if scope_files and (scope_files & open_pr_files):
                continue
            ref = str(item.get("url") or f"forge#{item.get('number', '?')}")
            num = item.get("number")
            claimable.append(
                {
                    "source": "forge",
                    "target": ref,
                    "lens": _extract_scalar_str(fields.get("lens")) or None,
                    "scope_files": sorted(scope_files),
                    "command": f"gh issue edit {num} --add-assignee @me" if num else f"gh issue view {ref}",
                }
            )

    return claimable


def _parse_lens_queue(lens: str | None, lenses: str | None, cfg: dict[str, Any]) -> list[str]:
    if lenses:
        parsed = [item.strip() for item in lenses.split(",") if item.strip()]
        if parsed:
            return list(dict.fromkeys(parsed))
    if lens and lens.strip():
        return [lens.strip()]
    cfg_lenses = cfg.get("lenses")
    if isinstance(cfg_lenses, list):
        parsed = [str(item).strip() for item in cfg_lenses if str(item).strip()]
        if parsed:
            return list(dict.fromkeys(parsed))
    return ["bug-audit"]


def _experiment_needs_escalation(exp: dict[str, Any], root: Path, state_dir: Path) -> bool:
    """Return True only if experiment is active AND genuinely plateaued across active islands."""
    if str(exp.get("status", "active")).strip().lower() != "active":
        return False
    if not exp.get("plateau_triggered"):
        return False
    if str(exp.get("recommended_escalation", "continue")) == "continue":
        return False
    # Check full ledger if available to ensure sibling islands aren't still 'continue'
    run_id = exp.get("run_id")
    if isinstance(run_id, str) and run_id:
        ledger_file = state_dir / "experiments" / f"{run_id}.json"
        if ledger_file.is_file():
            try:
                ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
                if str(ledger.get("status", "active")).strip().lower() != "active":
                    return False
                islands = ledger.get("islands")
                if isinstance(islands, dict) and len(islands) > 1:
                    if any(
                        isinstance(isl, dict)
                        and isl.get("recommended_escalation") == "continue"
                        for isl in islands.values()
                    ):
                        return False
            except (json.JSONDecodeError, OSError):
                pass
    return True


def compute_next_action(
    lens: str | None = None,
    lenses: str | None = None,
    mode: str = "hybrid",
    paths: list[str] | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
    max_age_days: int = 90,
) -> dict[str, Any]:
    if mode not in VALID_NEXT_MODES:
        raise ValueError(f"Unsupported mode {mode!r}; expected one of {VALID_NEXT_MODES}")

    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    lens_queue = _parse_lens_queue(lens, lenses, cfg)
    primary_lens = lens_queue[0]

    # 1. Active experiment plateau escalations (ignoring closed/archived or sibling-progressing experiments)
    for exp in list_experiments(repo=root, state_dir=resolved_state):
        if _experiment_needs_escalation(exp, root, resolved_state):
            esc = str(exp.get("recommended_escalation", "tier1_prior_art"))
            run_id = str(exp["run_id"])
            action = "stop" if esc == "tier3_stop_and_log" else "escalate_experiment"
            return {
                "action": action,
                "lens": "metric-grind",
                "mode": mode,
                "reason": f"Active experiment '{run_id}' hit plateau ({esc}).",
                "targets": [run_id],
                "recommended_command": f"mallet experiment status --run-id {run_id}",
                "details": exp,
            }

    # 2. High-severity stale dead_ends[] (or any stale dead ends needing reconsideration)
    stale = check_stale_dead_ends(repo=root, max_age_days=max_age_days, state_dir=resolved_state)
    if stale["stale_count"] > 0:
        first = stale["stale_dead_ends"][0]
        return {
            "action": "revisit_dead_ends",
            "lens": "prior-art",
            "mode": mode,
            "reason": f"{stale['stale_count']} stale dead_end(s) invalidated by recent repo changes or age.",
            "targets": [f"{item['id']}[{item['dead_end_index']}]" for item in stale["stale_dead_ends"][:5]],
            "recommended_command": (
                f"mallet research update-dead-end {first['id']} "
                f"--index {first['dead_end_index']} --status revisited"
            ),
            "details": stale,
        }

    open_pr_files: set[str] = set()
    if prs_json is not None:
        for pr in _load_prs_json(prs_json):
            open_pr_files.update(_extract_pr_files(pr))

    # 3. Dual-Mode Execution Priority: in pr/hybrid mode, claim open claimable issues BEFORE scanning
    if mode in ("pr", "hybrid"):
        claimable = _find_claimable_issues(root, resolved_state, open_pr_files, forge_json=forge_json)
        if claimable:
            top = claimable[0]
            return {
                "action": "claim_issue",
                "lens": top["lens"] or primary_lens,
                "mode": mode,
                "reason": f"{len(claimable)} open claimable issue(s) available; execute before generating new work.",
                "targets": [item["target"] for item in claimable[:5]],
                "recommended_command": top["command"],
                "details": {"claimable_count": len(claimable), "top_issue": top},
            }

    # 4. Issue budget cap check (for issue-only generation mode)
    budget = check_issue_budget(repo=root, state_dir=resolved_state, forge_json=forge_json)
    if mode == "issue-only" and not budget["ok"]:
        return {
            "action": "issue_cap_reached",
            "lens": primary_lens,
            "mode": mode,
            "reason": (
                f"Open issue cap reached ({budget['open_count']}/{budget['max_open']}); "
                "halt work-generation or flip to PR execution mode."
            ),
            "targets": [],
            "recommended_command": f"mallet next --lens {primary_lens} --mode pr",
            "details": budget,
        }

    # 5. Scan across lens rotation queue until an actionable lens is found
    checked_lenses: list[str] = []
    last_summary: dict[str, Any] = {}
    for candidate_lens in lens_queue:
        checked_lenses.append(candidate_lens)
        scan = scan_repo(
            repo=root,
            lens=candidate_lens,
            paths=paths,
            state_dir=resolved_state,
        )
        last_summary = scan["summary"]
        candidates = [item for item in scan["files"] if item["path"] not in open_pr_files]
        if candidates:
            top_targets = [item["path"] for item in candidates[:5]]
            path_flags = " ".join(f"--path {p}" for p in (paths or []))
            cmd = f"mallet scan --lens {candidate_lens}" + (f" {path_flags}" if path_flags else "")
            return {
                "action": "audit_files",
                "lens": candidate_lens,
                "mode": mode if (budget["ok"] or mode == "pr") else "pr",
                "reason": (
                    f"{len(candidates)} actionable file(s) for lens '{candidate_lens}' "
                    f"(top: {candidates[0]['path']} [{candidates[0]['status']}])."
                ),
                "targets": top_targets,
                "recommended_command": cmd,
                "details": {
                    "summary": scan["summary"],
                    "checked_lenses": checked_lenses,
                    "filtered_by_open_prs": len(scan["files"]) - len(candidates),
                },
            }

    return {
        "action": "stop",
        "lens": primary_lens,
        "mode": mode,
        "reason": f"All tracked files across lens(es) {', '.join(checked_lenses)} are up_to_date or covered by open PRs.",
        "targets": [],
        "recommended_command": "mallet status",
        "details": {"checked_lenses": checked_lenses, "summary": last_summary},
    }
