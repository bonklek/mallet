"""Closed-loop 3-axis portfolio controller and S-curve jump protocol (`mallet meta allocate`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .ambition_policy import explain_ambition_policy
from .git_audit import load_config, resolve_repo_root, resolve_state_dir
from .meta_compounding import measure_compounding
from .playbooks import list_playbooks


def _count_episodic_records(resolved_state: Path) -> int:
    path = resolved_state / "meta" / "episodic.jsonl"
    if not path.is_file():
        return 0
    count = 0
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                if isinstance(json.loads(stripped), dict):
                    count += 1
            except json.JSONDecodeError:
                continue
    except OSError:
        return 0
    return count


def _count_evolve_archives(resolved_state: Path) -> int:
    edir = resolved_state / "evolve"
    if not edir.is_dir():
        return 0
    return len(list(edir.glob("*.json")))


def _normalize_allocation(exploit: float, explore: float, compound: float) -> dict[str, float]:
    e1 = max(0.0, float(exploit))
    e2 = max(0.0, float(explore))
    e3 = max(0.0, float(compound))
    total = e1 + e2 + e3
    if total <= 0.0:
        return {"exploit_pct": 60.0, "explore_pct": 20.0, "compound_pct": 20.0}
    exploit_pct = round((e1 / total) * 100.0, 2)
    explore_pct = round((e2 / total) * 100.0, 2)
    compound_pct = round(100.0 - exploit_pct - explore_pct, 2)
    return {
        "exploit_pct": exploit_pct,
        "explore_pct": explore_pct,
        "compound_pct": compound_pct,
    }


def allocate_portfolio(
    repo: Path | None = None,
    *,
    ambition: str | None = None,
    strategy: str | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute a 3-axis (exploit/explore/compound) budget allocation and S-curve jump protocol."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    policy = explain_ambition_policy(cfg, cli_ambition=ambition, cli_strategy=strategy)["effective_policy"]

    meta = measure_compounding(repo=root, state_dir=resolved_state)
    active_playbooks = len(list_playbooks(root, status="active", state_dir=resolved_state))
    has_repo_graph = (resolved_state / "graph" / "index.json").is_file()
    episodic_count = _count_episodic_records(resolved_state)
    evolve_archives = _count_evolve_archives(resolved_state)

    phase = str(meta.get("s_curve", {}).get("phase") or "insufficient_history")
    wl = meta.get("wrights_law") or {}
    tel = meta.get("telemetry") or {}
    rec_win = meta.get("recent") or {}
    acc = meta.get("acceleration") or {}

    slope_b = wl.get("slope_b")
    fpar_pct = tel.get("fpar_pct")
    substrate_leverage_ratio = tel.get("substrate_leverage_ratio")

    effort_metric = str(wl.get("effort_metric") or "")
    sample_size = int(wl.get("sample_points") or 0)
    raw_r2 = wl.get("r_squared")
    r_squared = round(float(raw_r2), 4) if isinstance(raw_r2, (int, float)) else 0.0
    telem_count = int(tel.get("event_count") or 0)

    if effort_metric == "telemetry_wall_clock_sec" or telem_count >= 3:
        evidence_source = "telemetry"
    elif sample_size > 0:
        evidence_source = "git_proxy"
    else:
        evidence_source = "insufficient"

    if evidence_source == "telemetry" and sample_size >= 5 and r_squared >= 0.3:
        confidence = "high"
    elif sample_size >= 3 and r_squared >= 0.15:
        confidence = "medium"
    else:
        confidence = "inconclusive"

    base_explore = float(policy.get("exploration_ratio", 0.05)) * 100.0
    base_compound = float(policy.get("compounding_ratio", 0.05)) * 100.0
    base_exploit = max(10.0, 100.0 - base_explore - base_compound)

    thin_substrate = (active_playbooks == 0) or (episodic_count == 0) or (not has_repo_graph)
    s_curve_jump: dict[str, Any] = {
        "needed": False,
        "trigger_phase": phase,
        "protocol": [],
    }

    inconclusive_git_proxy = (
        evidence_source == "git_proxy"
        and confidence == "inconclusive"
        and acc.get("trajectory") != "diminishing_returns"
        and float(rec_win.get("rework_rate_pct") or 0.0) < 25.0
    )

    if phase in ("plateau_saturation", "regressing") and inconclusive_git_proxy:
        s_curve_jump = {
            "needed": False,
            "trigger_phase": phase,
            "protocol": [],
            "suppressed_reason": "inconclusive_git_proxy",
        }
        exploit_w = max(base_exploit, 60.0)
        explore_w = max(base_explore, 15.0)
        compound_w = max(base_compound, 25.0) if thin_substrate else max(base_compound, 15.0)
        recommended_axis = "compound" if thin_substrate else "exploit"
        recommended_command = "mallet meta record --help" if thin_substrate else "mallet next --repo ."
        rationale = (
            f"Proxy evidence is inconclusive for phase '{phase}' "
            f"(source={evidence_source}, n={sample_size}, R2={r_squared:.2f} < 0.15); "
            "suppressing spurious S-curve jump until measured telemetry confirms regression."
        )
    elif phase in ("plateau_saturation", "regressing"):
        s_curve_jump = {
            "needed": True,
            "trigger_phase": phase,
            "protocol": [
                "mallet greenfield scan --repo .",
                "mallet evolve reflect --run-id <id> --repo .",
                "mallet meta distill-failures --repo .",
            ],
        }
        explore_w = max(base_explore + 25.0, 35.0)
        compound_w = max(base_compound + 25.0, 35.0)
        exploit_w = max(20.0, 100.0 - explore_w - compound_w)
        if phase == "regressing":
            recommended_axis = "compound"
            recommended_command = "mallet meta distill-failures --repo ."
            rationale = (
                f"S-curve phase is '{phase}'; trigger S-curve jump protocol to cut rework and "
                "re-harden evaluators/memory before further exploitation."
            )
        else:
            recommended_axis = "explore"
            recommended_command = "mallet greenfield scan --repo ."
            rationale = (
                f"S-curve phase is '{phase}'; trigger S-curve jump protocol to shift onto a higher-leverage "
                "greenfield curve and evolve the harness."
            )
    elif phase == "superlinear_ascent":
        exploit_w = max(base_exploit, 70.0)
        explore_w = max(base_explore, 10.0)
        compound_w = max(base_compound, 10.0)
        recommended_axis = "exploit"
        recommended_command = "mallet next --repo ."
        rationale = (
            f"S-curve phase is 'superlinear_ascent' (slope_b={slope_b}); prioritize exploitation while "
            "preserving baseline exploration and compounding maintenance."
        )
    elif phase in ("foothill", "insufficient_history") or thin_substrate:
        compound_w = max(base_compound + 35.0, 45.0)
        explore_w = max(base_explore, 10.0)
        exploit_w = max(20.0, 100.0 - compound_w - explore_w)
        recommended_axis = "compound"
        if not has_repo_graph:
            recommended_command = "mallet graph build --repo ."
        elif episodic_count == 0:
            recommended_command = "mallet meta distill-failures --repo ."
        elif active_playbooks == 0:
            recommended_command = "mallet playbook list --repo ."
        else:
            recommended_command = "mallet meta measure --repo ."
        rationale = (
            f"Phase '{phase}' with thin substrate (graph={has_repo_graph}, playbooks={active_playbooks}, "
            f"episodic={episodic_count}); boost compounding budget to build durable leverage."
        )
    else:
        exploit_w = max(base_exploit, 60.0)
        explore_w = max(base_explore, 15.0)
        compound_w = max(base_compound, 15.0)
        recommended_axis = "exploit"
        recommended_command = "mallet next --repo ."
        rationale = (
            f"S-curve phase is '{phase}' with healthy substrate; maintain steady exploitation "
            "backed by ongoing exploration and compounding."
        )

    allocation = _normalize_allocation(exploit_w, explore_w, compound_w)

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "s_curve_phase": phase,
        "wrights_law_slope_b": slope_b,
        "fpar_pct": fpar_pct,
        "substrate_leverage_ratio": substrate_leverage_ratio,
        "evidence_source": evidence_source,
        "sample_size": sample_size,
        "r_squared": r_squared,
        "confidence": confidence,
        "s_curve_jump_recommended": bool(s_curve_jump["needed"]),
        "substrate_readiness": {
            "active_playbooks": active_playbooks,
            "has_repo_graph": has_repo_graph,
            "episodic_count": episodic_count,
            "evolve_archives": evolve_archives,
        },
        "allocation": allocation,
        "recommended_axis": recommended_axis,
        "recommended_command": recommended_command,
        "s_curve_jump": s_curve_jump,
        "rationale": rationale,
    }


def render_portfolio_text(data: dict[str, Any]) -> str:
    """Render a concise text summary of portfolio allocation and evidence confidence."""
    alloc = data.get("allocation") or {}
    conf = str(data.get("confidence", "inconclusive"))
    src = str(data.get("evidence_source", "insufficient"))
    n = int(data.get("sample_size", 0))
    r2 = float(data.get("r_squared", 0.0))
    jump_needed = bool((data.get("s_curve_jump") or {}).get("needed", False))
    lines = [
        f"Portfolio Allocation: exploit={alloc.get('exploit_pct', 0.0):.1f}%, "
        f"explore={alloc.get('explore_pct', 0.0):.1f}%, "
        f"compound={alloc.get('compound_pct', 0.0):.1f}%",
        f"  Phase: {data.get('s_curve_phase', 'insufficient_history')} | "
        f"confidence={conf} (source={src}, n={n}, R2={r2:.2f})",
        f"  Recommended: {data.get('recommended_axis', 'exploit')} -> {data.get('recommended_command', '')}",
        f"  S-Curve Jump: {'YES' if jump_needed else 'no'}",
        f"  Rationale: {data.get('rationale', '')}",
    ]
    return "\n".join(lines)


compute_portfolio_allocation = allocate_portfolio
