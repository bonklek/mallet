"""One-call thin-orchestrator turn planner (`mallet goal step`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .git_audit import resolve_repo_root, resolve_state_dir
from .orchestrator import check_goal, compute_pulse, get_goal_status

VALID_STEP_DECISIONS: tuple[str, ...] = ("stop", "retire", "dispatch", "wait")


def build_orchestrator_step(
    repo: Path | None = None,
    check: bool = False,
    advance_cycle: bool = False,
    progress: bool = False,
    max_workers: int = 4,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Plan one concrete thin-orchestrator turn in a single compact call."""
    if not isinstance(check, bool):
        raise ValueError(f"check must be a boolean, got {check!r}")
    if not isinstance(advance_cycle, bool):
        raise ValueError(f"advance_cycle must be a boolean, got {advance_cycle!r}")
    if not isinstance(progress, bool):
        raise ValueError(f"progress must be a boolean, got {progress!r}")
    if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
        raise ValueError(f"max_workers must be an integer >= 1, got {max_workers!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    goal_doc = get_goal_status(root, state_dir=resolved_state)
    if check and goal_doc is not None:
        goal_doc = check_goal(
            root,
            advance_cycle=advance_cycle,
            made_progress=True if progress else None,
            state_dir=resolved_state,
        )

    pulse = compute_pulse(
        repo=root,
        max_active_workers=max_workers,
        state_dir=resolved_state,
    )
    actions: list[dict[str, Any]] = list(pulse.get("orchestrator_actions") or [])
    portfolio: dict[str, Any] = dict(pulse.get("portfolio") or {})
    roster_summary: dict[str, Any] = dict(pulse.get("roster_summary") or {})
    goal_summary: dict[str, Any] | None = pulse.get("goal")

    active_count = int(roster_summary.get("active_count", 0))
    retire_workers = list(
        dict.fromkeys(
            str(a["target"])
            for a in actions
            if a.get("action") == "retire_worker" and a.get("target")
        )
    )

    failed_criteria: list[str] = []
    goal_objective = ""
    if isinstance(goal_doc, dict):
        goal_objective = str(goal_doc.get("objective", "")).strip()
        for crit in goal_doc.get("success_criteria") or []:
            if isinstance(crit, dict) and not crit.get("passed") and crit.get("id"):
                failed_criteria.append(str(crit["id"]))

    stop_reason: str | None = None
    dispatch_slots: list[dict[str, Any]] = []

    goal_stopped = (
        goal_summary is not None and not bool(goal_summary.get("continue_loop", True))
    ) or any(a.get("action") == "stop_goal_loop" for a in actions)

    if goal_stopped:
        decision = "stop"
        if goal_summary is not None:
            stop_reason = str(goal_summary.get("stop_reason") or goal_summary.get("status") or "goal_stopped")
        else:
            stop_reason = "goal_stopped"
    elif retire_workers:
        decision = "retire"
    else:
        available_slots = max(0, max_workers - active_count)
        if available_slots == 0:
            decision = "wait"
        else:
            decision = "dispatch"
            rec_axis = str(portfolio.get("recommended_axis", "exploit"))
            role_by_axis = {
                "exploit": "implementer",
                "explore": "autocritique-scout",
                "compound": "compounding-eng",
            }
            seed_tasks: list[tuple[str, str, str]] = []
            for act in actions:
                kind = str(act.get("action", ""))
                role = str(act.get("role") or role_by_axis.get(rec_axis, "implementer"))
                target = str(act.get("target") or rec_axis)
                reason = str(act.get("reason") or "").strip()
                if kind == "delegate_review":
                    seed_tasks.append(
                        (
                            "verifier-reviewer",
                            f"review:{target}",
                            f"Review and verify completed work from {target}; return <=10-line Summary Envelope.",
                        )
                    )
                elif kind == "s_curve_jump":
                    seed_tasks.append(
                        (
                            "autocritique-scout",
                            "greenfield:s-curve-jump",
                            f"Run greenfield discovery for S-curve jump ({reason[:60]}).",
                        )
                    )
                elif kind == "route_campaign":
                    seed_tasks.append(
                        (
                            "implementer",
                            f"campaign:{target}",
                            f"Execute next disjoint milestone in {target} ({reason[:60]}).",
                        )
                    )
                elif kind == "spawn_worker":
                    area = goal_objective[:60] if goal_objective else f"{rec_axis}-axis"
                    crit_note = f" (failed: {', '.join(failed_criteria[:3])})" if failed_criteria else ""
                    seed_tasks.append(
                        (
                            role,
                            area,
                            f"Advance {area}{crit_note}; stay within disjoint paths and return Summary Envelope."[:120],
                        )
                    )

            if not seed_tasks:
                default_role = role_by_axis.get(rec_axis, "implementer")
                area = goal_objective[:60] if goal_objective else f"{rec_axis}-axis"
                seed_tasks.append(
                    (
                        default_role,
                        area,
                        f"Execute bounded {rec_axis} task for {area}; return <=10-line Summary Envelope."[:120],
                    )
                )

            for slot_idx in range(available_slots):
                role, area, hint = seed_tasks[slot_idx] if slot_idx < len(seed_tasks) else seed_tasks[-1]
                dispatch_slots.append(
                    {
                        "slot": slot_idx + 1,
                        "role": role,
                        "objective_area": area,
                        "failed_criteria": list(failed_criteria[:5]),
                        "brief_hint": hint[:120],
                    }
                )

    stalled_cycles = int(goal_doc.get("stalled_cycles", 0)) if isinstance(goal_doc, dict) else 0
    max_stalled_cycles = int(goal_doc.get("max_stalled_cycles", 0)) if isinstance(goal_doc, dict) else 0

    return {
        "repo": ".",
        "decision": decision,
        "stop_reason": stop_reason,
        "retire_workers": retire_workers,
        "dispatch_slots": dispatch_slots,
        "failed_criteria": failed_criteria,
        "stalled_cycles": stalled_cycles,
        "max_stalled_cycles": max_stalled_cycles,
        "goal": goal_summary,
        "s_curve_phase": str(pulse.get("s_curve_phase", "insufficient_history")),
        "recommended_axis": str(portfolio.get("recommended_axis", "exploit")),
        "active_workers": active_count,
        "max_workers": max_workers,
    }


def render_orchestrator_step_text(step: dict[str, Any]) -> str:
    """Render a strictly bounded (< 2,500 chars) thin-orchestrator turn plan."""
    decision = str(step.get("decision", "wait"))
    lines: list[str] = [
        f"Decision: {decision}"
        + (f" (stop_reason={step['stop_reason']})" if step.get("stop_reason") else ""),
        (
            f"Portfolio: axis={step.get('recommended_axis', 'exploit')}, "
            f"s_curve={step.get('s_curve_phase', 'insufficient_history')}, "
            f"workers={step.get('active_workers', 0)}/{step.get('max_workers', 4)}"
        ),
    ]
    goal = step.get("goal")
    if isinstance(goal, dict):
        lines.append(
            f"Goal: {goal.get('goal_id')} [{goal.get('status')}] "
            f"criteria={goal.get('criteria_passed', 0)}/{goal.get('criteria_total', 0)} "
            f"cycles={goal.get('cycles_completed', 0)}/{goal.get('max_cycles', 0)} "
            f"stalled={step.get('stalled_cycles', 0)}/{step.get('max_stalled_cycles', 0)}"
        )
    retire_list = step.get("retire_workers") or []
    if retire_list:
        lines.append("Retire: " + ", ".join(str(w) for w in retire_list[:8]))
    slots = step.get("dispatch_slots") or []
    if slots:
        lines.append(f"Dispatch ({len(slots)} slot(s)):")
        for s in slots[:6]:
            fc = s.get("failed_criteria") or []
            fc_note = f" [failed: {','.join(fc[:3])}]" if fc else ""
            lines.append(
                f"  - slot {s.get('slot')}: role={s.get('role')} area={s.get('objective_area')}{fc_note} "
                f"| {s.get('brief_hint', '')}"
            )
    text = "\n".join(lines)
    if len(text) >= 2490:
        text = text[:2480].rstrip() + "\n...(truncated)"
    return text
