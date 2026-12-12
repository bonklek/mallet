"""Deterministic next-action router (`mallet next`) for Ralph-mode fresh-context iterations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .experiment_ledger import list_experiments
from .git_audit import resolve_repo_root, resolve_state_dir, scan_repo
from .issue_validator import _extract_pr_files, _load_prs_json, check_issue_budget
from .research_dedup import check_stale_dead_ends

VALID_NEXT_MODES = ("hybrid", "pr", "issue-only")


def compute_next_action(
    lens: str | None = None,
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
    selected_lens = (lens or "bug-audit").strip()

    # 1. Check active experiment plateau escalations
    for exp in list_experiments(repo=root, state_dir=resolved_state):
        if exp.get("plateau_triggered"):
            esc = str(exp.get("recommended_escalation", "tier1_prior_art"))
            run_id = str(exp["run_id"])
            action = "stop" if esc == "tier3_stop_and_log" else "escalate_experiment"
            return {
                "action": action,
                "lens": "metric-grind",
                "mode": mode,
                "reason": f"Experiment '{run_id}' hit plateau ({esc}).",
                "targets": [run_id],
                "recommended_command": f"mallet experiment status --run-id {run_id}",
                "details": exp,
            }

    # 2. Check stale dead_ends[] needing reconsideration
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

    # 3. Check issue budget cap
    budget = check_issue_budget(repo=root, state_dir=resolved_state, forge_json=forge_json)
    if mode == "issue-only" and not budget["ok"]:
        return {
            "action": "issue_cap_reached",
            "lens": selected_lens,
            "mode": mode,
            "reason": (
                f"Open issue cap reached ({budget['open_count']}/{budget['max_open']}); "
                "halt work-generation or flip to PR execution mode."
            ),
            "targets": [],
            "recommended_command": f"mallet next --lens {selected_lens} --mode pr",
            "details": budget,
        }

    # 4. Scan top-priority unaudited/modified files (filtering out files colliding with open PRs)
    scan = scan_repo(
        repo=root,
        lens=selected_lens,
        paths=paths,
        state_dir=resolved_state,
    )
    open_pr_files: set[str] = set()
    if prs_json is not None:
        for pr in _load_prs_json(prs_json):
            open_pr_files.update(_extract_pr_files(pr))

    candidates = [
        item for item in scan["files"] if item["path"] not in open_pr_files
    ]
    if candidates:
        top_targets = [item["path"] for item in candidates[:5]]
        path_flags = " ".join(f"--path {p}" for p in (paths or []))
        cmd = f"mallet scan --lens {selected_lens}" + (f" {path_flags}" if path_flags else "")
        return {
            "action": "audit_files",
            "lens": selected_lens,
            "mode": mode if (budget["ok"] or mode == "pr") else "pr",
            "reason": (
                f"{len(candidates)} actionable file(s) for lens '{selected_lens}' "
                f"(top: {candidates[0]['path']} [{candidates[0]['status']}])."
            ),
            "targets": top_targets,
            "recommended_command": cmd,
            "details": {
                "summary": scan["summary"],
                "filtered_by_open_prs": len(scan["files"]) - len(candidates),
            },
        }

    return {
        "action": "stop",
        "lens": selected_lens,
        "mode": mode,
        "reason": f"All tracked files in scope for lens '{selected_lens}' are up_to_date or covered by open PRs.",
        "targets": [],
        "recommended_command": "mallet status",
        "details": {"summary": scan["summary"]},
    }
