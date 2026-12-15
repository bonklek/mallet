"""Self-contained, zero-CDN, WCAG-accessible interactive Mission Control HTML dashboard."""

from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Any, Optional

from . import MALLET_VERSION
from .dashboard_render import (
    _CSS,
    _JS,
    _esc,
    _fmt_num,
    _md_cell,
    _render_compounding_section,
    _render_goal_section,
    _render_portfolio_section,
    _render_roster_section,
    _safe_int,
    render_mission_control_html,
    render_step_summary_markdown,
)
from .evolve import get_pareto_frontier
from .git_audit import (
    atomic_write_text,
    resolve_repo_root,
    resolve_state_dir,
    utc_now_iso,
)
from .orchestrator import compute_pulse, get_goal_status, list_workers
from .playbooks import list_playbooks
from .redact import redact_text
from .verifier_guard import check_all_locks


def _load_goal_history_safe(root: Path, resolved_state: Path, limit: int = 12) -> list[dict[str, Any]]:
    try:
        from .orchestrator_templates import get_goal_history  # type: ignore[import-not-found]

        hist = get_goal_history(root, limit=limit, state_dir=resolved_state)
        if isinstance(hist, dict) and isinstance(hist.get("events"), list):
            return [h for h in hist["events"] if isinstance(h, dict)]
        if isinstance(hist, list):
            return [h for h in hist if isinstance(h, dict)]
    except Exception:
        pass

    hist_path = resolved_state / "orchestrator" / "goal-history.jsonl"
    if not hist_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        raw_text = hist_path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and item.get("goal_id"):
            entries.append(item)
    return entries[-limit:]


def _summarize_locks(root: Path, resolved_state: Path) -> dict[str, Any]:
    raw = check_all_locks(repo=root, state_dir=resolved_state, strict=False)
    items: list[dict[str, Any]] = []
    for res in raw.get("results") or []:
        if not isinstance(res, dict):
            continue
        run_id = res.get("run_id")
        if not run_id:
            lf = str(res.get("lockfile") or "unknown")
            run_id = Path(lf).name
        violations = res.get("violations") or []
        items.append(
            {
                "lock_id": str(run_id),
                "ok": bool(res.get("ok", False)),
                "checked_files": int(res.get("checked_files", 0)),
                "violation_count": len(violations),
            }
        )
    return {
        "ok": bool(raw.get("ok", True)),
        "reason": str(raw.get("reason", "no_locks_found")),
        "checked_count": int(raw.get("checked_count", len(items))),
        "failed_count": len(raw.get("failed_locks") or []),
        "locks": items,
    }


def _summarize_evolve(root: Path, resolved_state: Path) -> dict[str, Any]:
    evolve_dir = resolved_state / "evolve"
    archives: list[dict[str, Any]] = []
    if evolve_dir.is_dir():
        for path in sorted(evolve_dir.glob("*.json")):
            run_id = path.stem
            try:
                frontier = get_pareto_frontier(root, run_id=run_id, state_dir=resolved_state)
            except Exception:
                continue
            archives.append(
                {
                    "run_id": str(frontier.get("run_id", run_id)),
                    "target_artifact": str(frontier.get("target_artifact", "")),
                    "evaluator_lock": frontier.get("evaluator_lock"),
                    "total_candidates": int(frontier.get("total_candidates", 0)),
                    "frontier_count": int(frontier.get("frontier_count", 0)),
                    "promoted_candidate_id": frontier.get("promoted_candidate_id"),
                    "headroom_hint": str(frontier.get("headroom_hint", "")),
                }
            )
    return {"archive_count": len(archives), "archives": archives}


def _summarize_playbooks(root: Path, resolved_state: Path) -> list[dict[str, Any]]:
    raw = list_playbooks(root, state_dir=resolved_state)
    items: list[dict[str, Any]] = []
    for doc in raw:
        stats = doc.get("stats") if isinstance(doc.get("stats"), dict) else {}
        items.append(
            {
                "playbook_id": str(doc.get("playbook_id", "")),
                "title": str(doc.get("title", "")),
                "status": str(doc.get("status", "active")),
                "uses": int(stats.get("uses", 0)),
                "passes": int(stats.get("passes", 0)),
                "failures": int(stats.get("failures", 0)),
            }
        )
    return items


def _summarize_evals(root: Path, resolved_state: Path) -> dict[str, Any]:
    from .eval_registry import validate_eval_suites

    try:
        val = validate_eval_suites(root, state_dir=resolved_state)
        suites_count, valid = int(val.get("total", 0)), bool(val.get("ok", True))
    except Exception:
        suites_count, valid = 0, True
    sdir = resolved_state / "evals" / "splits"
    splits_count = len(list(sdir.glob("*.json"))) if sdir.is_dir() else 0
    return {"suites_count": suites_count, "splits_count": splits_count, "valid": valid}


def build_mission_control_data(
    repo: Path | str | None = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Aggregate portable Mission Control telemetry (never emitting local home paths)."""
    repo_path = Path(repo) if repo is not None else Path(".")
    root = resolve_repo_root(repo_path, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    pulse = compute_pulse(root, state_dir=resolved_state)
    goal_raw = get_goal_status(root, state_dir=resolved_state)
    goal_clean: dict[str, Any] | None = None
    if isinstance(goal_raw, dict):
        goal_clean = dict(goal_raw)
        goal_clean["repo"] = "."
        clean_criteria: list[dict[str, Any]] = []
        for crit in goal_raw.get("success_criteria") or []:
            if not isinstance(crit, dict):
                continue
            clean_criteria.append(
                {
                    "id": str(crit.get("id", "")),
                    "description": str(crit.get("description", "")),
                    "passed": bool(crit.get("passed", False)),
                    "last_checked_at": crit.get("last_checked_at"),
                }
            )
        goal_clean["success_criteria"] = clean_criteria

    history_clean: list[dict[str, Any]] = []
    for entry in _load_goal_history_safe(root, resolved_state):
        history_clean.append(
            {
                "goal_id": str(entry.get("goal_id", "")),
                "event": str(entry.get("event", "")),
                "status": str(entry.get("status", "")),
                "cycles_completed": int(entry.get("cycles_completed", 0)),
                "timestamp": str(entry.get("timestamp") or entry.get("recorded_at") or ""),
            }
        )

    workers_raw = list_workers(root, status=None, state_dir=resolved_state)
    roster = [
        {
            "worker_id": str(w.get("worker_id", "")),
            "role": str(w.get("role", "")),
            "status": str(w.get("status", "active")),
            "objective_area": str(w.get("objective_area", "")),
            "progress_events": int(w.get("progress_events", 0)),
            "cycles_without_progress": int(w.get("cycles_without_progress", 0)),
            "retirement_threshold": int(w.get("retirement_threshold", 3)),
            "retirement_recommended": bool(w.get("retirement_recommended", False)),
            "last_summary": str(w.get("last_summary") or ""),
        }
        for w in workers_raw
    ]

    return {
        "version": MALLET_VERSION,
        "repo": ".",
        "generated_at": utc_now_iso(),
        "goal": goal_clean,
        "goal_history": history_clean,
        "pulse": {
            "s_curve_phase": str(pulse.get("s_curve_phase", "insufficient_history")),
            "wrights_law_slope_b": pulse.get("wrights_law_slope_b"),
            "fpar_pct": pulse.get("fpar_pct"),
            "rework_rate_pct": pulse.get("rework_rate_pct", 0.0),
            "portfolio": dict(pulse.get("portfolio") or {}),
            "active_campaigns": list(pulse.get("active_campaigns") or []),
            "orchestrator_actions": list(pulse.get("orchestrator_actions") or []),
        },
        "roster": roster,
        "playbooks": _summarize_playbooks(root, resolved_state),
        "locks": _summarize_locks(root, resolved_state),
        "evolve": _summarize_evolve(root, resolved_state),
        "eval_summary": _summarize_evals(root, resolved_state),
    }


def write_mission_control_dashboard(
    repo: Path | str,
    output_path: Path | str,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Generate and atomically write the Mission Control HTML dashboard."""
    root = resolve_repo_root(Path(repo), require_git=False)
    data = build_mission_control_data(root, state_dir=state_dir)
    html_text = render_mission_control_html(data)

    raw_out = Path(output_path)
    out_abs = raw_out.resolve() if raw_out.is_absolute() else (root / raw_out).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(out_abs, html_text)

    try:
        out_display = out_abs.relative_to(root).as_posix()
    except ValueError:
        out_display = str(out_abs)

    roster = data.get("roster") or []
    active_count = sum(1 for w in roster if w.get("status") == "active")
    retired_count = sum(1 for w in roster if w.get("status") == "retired")
    goal = data.get("goal")
    pulse = data.get("pulse") or {}

    return {
        "repo": ".",
        "output": out_display,
        "bytes": len(html_text.encode("utf-8")),
        "goal_id": goal.get("goal_id") if isinstance(goal, dict) else None,
        "goal_status": goal.get("status") if isinstance(goal, dict) else "none",
        "active_workers": active_count,
        "retired_workers": retired_count,
        "phase": str(pulse.get("s_curve_phase", "insufficient_history")),
        "locks_ok": bool((data.get("locks") or {}).get("ok", True)),
        "playbooks_count": len(data.get("playbooks") or []),
        "evolve_archives": int((data.get("evolve") or {}).get("archive_count", 0)),
    }


def write_step_summary_markdown(
    repo: Path | str,
    output_path: Path | str,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Generate and atomically write the GitHub Actions Step Summary Markdown scorecard."""
    root = resolve_repo_root(Path(repo), require_git=False)
    data = build_mission_control_data(root, state_dir=state_dir)
    md_text = render_step_summary_markdown(data)

    raw_out = Path(output_path)
    out_abs = raw_out.resolve() if raw_out.is_absolute() else (root / raw_out).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(out_abs, md_text)

    try:
        out_display = out_abs.relative_to(root).as_posix()
    except ValueError:
        out_display = out_abs.name

    goal = data.get("goal")
    pulse = data.get("pulse") or {}
    return {
        "repo": ".",
        "output": out_display,
        "bytes": len(md_text.encode("utf-8")),
        "goal_id": goal.get("goal_id") if isinstance(goal, dict) else None,
        "goal_status": goal.get("status") if isinstance(goal, dict) else "none",
        "phase": str(pulse.get("s_curve_phase", "insufficient_history")),
        "locks_ok": bool((data.get("locks") or {}).get("ok", True)),
    }
