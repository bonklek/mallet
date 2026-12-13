"""Self-contained executive, PR, and standalone HTML dashboard report generator (`mallet report`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .ambition_policy import explain_ambition_policy
from .campaign import list_campaigns
from .experiment_ledger import list_experiments, summarize_experiment
from .git_audit import atomic_write_text, load_config, resolve_repo_root, resolve_state_dir, utc_now_iso
from .greenfield import list_greenfield_proposals
from .issue_validator import list_issues
from .meta_compounding import measure_compounding
from .report_html import _HTML_SCRIPT, _HTML_STYLES, _sanitize_shareable_text, render_report_html
from .research_dedup import check_stale_dead_ends, lookup_research
from .status import collect_status


def generate_report(
    repo: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    max_age_days: int = 90,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    stale_report = check_stale_dead_ends(
        repo=root,
        max_age_days=max_age_days,
        state_dir=resolved_state,
    )
    status_data = collect_status(
        repo=root,
        state_dir=resolved_state,
        max_age_days=max_age_days,
        forge_json=forge_json,
        precomputed_stale=stale_report,
    )
    issue_queue = list_issues(
        repo=root,
        state_dir=resolved_state,
        forge_json=forge_json,
        prs_json=prs_json,
    )
    dead_end_lookup = lookup_research(
        "",
        repo=root,
        limit=0,
        state_dir=resolved_state,
        list_all=True,
        dead_ends_only=True,
    )

    exp_summaries: list[dict[str, Any]] = []
    for exp in list_experiments(repo=root, state_dir=resolved_state):
        run_id = exp.get("run_id")
        if isinstance(run_id, str) and run_id:
            try:
                exp_summaries.append(
                    summarize_experiment(run_id=run_id, repo=root, state_dir=resolved_state)
                )
            except Exception:
                exp_summaries.append(exp)

    cfg = load_config(root, state_dir=resolved_state)
    policy_exp = explain_ambition_policy(cfg)
    eff_policy = policy_exp["effective_policy"]
    raw_path_policies = cfg.get("path_policies")
    path_policy_count = len(raw_path_policies) if isinstance(raw_path_policies, dict) else 0
    ambition_summary: dict[str, Any] = {
        "tier": str(eff_policy.get("tier", "standard")),
        "strategy": str(eff_policy.get("strategy", "balanced")),
        "min_impact": str(eff_policy.get("min_impact_tier", "incremental")),
        "min_impact_tier": str(eff_policy.get("min_impact_tier", "incremental")),
        "min_blast_radius": str(eff_policy.get("min_blast_radius", "file")),
        "require_campaign": bool(eff_policy.get("require_campaign", False)),
        "path_policy_count": path_policy_count,
    }

    gf_res = list_greenfield_proposals(repo=root, state_dir=resolved_state)
    gf_items = [
        {
            "opportunity_id": str(p.get("opportunity_id", "")),
            "title": str(p.get("title", "")),
            "archetype": str(p.get("archetype", "")),
            "status": str(p.get("status", "proposed")),
            "promoted_campaign_id": p.get("promoted_campaign_id"),
            "validation_spike": str(p.get("validation_spike", "")),
        }
        for p in gf_res.get("proposals", [])
        if isinstance(p, dict)
    ]
    greenfield_summary: dict[str, Any] = {
        "total_count": len(gf_items),
        "proposed_count": sum(1 for p in gf_items if p["status"] == "proposed"),
        "promoted_count": sum(1 for p in gf_items if p["status"] == "promoted_to_campaign"),
        "rejected_count": sum(1 for p in gf_items if p["status"] == "rejected_dead_end"),
        "items": gf_items,
    }

    campaign_items = [
        {
            "campaign_id": str(c.get("campaign_id", "")),
            "status": str(c.get("status", "active")),
            "title": str(c.get("title", "")),
            "impact_tier": str(c.get("impact_tier", "major")),
            "blast_radius": str(c.get("blast_radius", "subsystem")),
            "completed_milestones": int(c.get("completed_milestones", 0)),
            "total_milestones": int(c.get("total_milestones", 0)),
            "progress_pct": float(c.get("progress_pct", 0.0)),
            "north_star": str(c.get("north_star", "")),
        }
        for c in list_campaigns(repo=root, state_dir=resolved_state)
    ]
    total_milestones = sum(c["total_milestones"] for c in campaign_items)
    completed_milestones = sum(c["completed_milestones"] for c in campaign_items)
    milestone_completion_pct = (
        round((completed_milestones / total_milestones) * 100.0, 2)
        if total_milestones > 0
        else 0.0
    )
    campaigns_summary: dict[str, Any] = {
        "total_count": len(campaign_items),
        "active_count": sum(1 for c in campaign_items if c["status"] == "active"),
        "completed_count": sum(1 for c in campaign_items if c["status"] == "completed"),
        "velocity": {
            "total_milestones": total_milestones,
            "completed_milestones": completed_milestones,
            "milestone_completion_pct": milestone_completion_pct,
            "breakthrough_count": sum(1 for c in campaign_items if c["impact_tier"] == "breakthrough"),
            "greenfield_promoted_count": greenfield_summary["promoted_count"],
        },
        "items": campaign_items,
    }

    meta_summary: dict[str, Any] = {
        "trajectory": "insufficient_history",
        "recent_verified_wins": 0,
        "prior_verified_wins": 0,
        "throughput_delta_pct": None,
        "recent_rework_rate_pct": 0.0,
        "rework_delta_pct": None,
        "knowledge_density_per_campaign": 0.0,
        "wrights_law_slope_b": None,
        "s_curve_phase": "insufficient_history",
        "fpar_pct": None,
        "substrate_leverage_ratio": None,
        "portfolio_allocation": None,
        "top_opportunity": None,
    }
    try:
        meta_raw = measure_compounding(repo=root, state_dir=resolved_state)
        acc = meta_raw.get("acceleration") or {}
        rec = meta_raw.get("recent") or {}
        pri = meta_raw.get("prior") or {}
        sub = meta_raw.get("knowledge_substrate") or {}
        tel = meta_raw.get("telemetry") or {}
        wl = meta_raw.get("wrights_law") or {}
        sc = meta_raw.get("s_curve") or {}
        opps = meta_raw.get("meta_leverage_opportunities") or []
        top_opp = opps[0] if opps and isinstance(opps[0], dict) else None
        meta_summary = {
            "trajectory": str(acc.get("trajectory", "insufficient_history")),
            "recent_verified_wins": int(rec.get("verified_wins", 0)),
            "prior_verified_wins": int(pri.get("verified_wins", 0)),
            "throughput_delta_pct": acc.get("throughput_delta_pct"),
            "recent_rework_rate_pct": float(rec.get("rework_rate_pct", 0.0)),
            "rework_delta_pct": acc.get("rework_delta_pct"),
            "knowledge_density_per_campaign": float(sub.get("knowledge_density_per_campaign", 0.0)),
            "wrights_law_slope_b": wl.get("slope_b"),
            "s_curve_phase": str(sc.get("phase", "insufficient_history")),
            "fpar_pct": tel.get("fpar_pct"),
            "substrate_leverage_ratio": tel.get("substrate_leverage_ratio"),
            "portfolio_allocation": None,
            "top_opportunity": (
                {
                    "category": str(top_opp.get("category", "")),
                    "expected_multiplier": str(top_opp.get("expected_multiplier", "")),
                    "recommended_action": str(top_opp.get("recommended_action", "")),
                }
                if top_opp is not None
                else None
            ),
        }
    except Exception:
        pass

    try:
        from .portfolio import allocate_portfolio

        alloc_raw = allocate_portfolio(root, state_dir=resolved_state)
        alloc = alloc_raw.get("allocation") or {}
        jump = alloc_raw.get("s_curve_jump") or {}
        meta_summary["portfolio_allocation"] = {
            "exploit_pct": float(alloc.get("exploit_pct", 0.0)),
            "explore_pct": float(alloc.get("explore_pct", 0.0)),
            "compound_pct": float(alloc.get("compound_pct", 0.0)),
            "recommended_axis": str(alloc_raw.get("recommended_axis", "exploit")),
            "s_curve_jump_needed": bool(jump.get("needed", False)),
        }
    except Exception:
        pass

    return {
        "generated_at": utc_now_iso(),
        "repo": str(root),
        "state_dir": str(resolved_state),
        "status": status_data,
        "ambition_policy": ambition_summary,
        "campaigns": campaigns_summary,
        "greenfield": greenfield_summary,
        "meta_compounding": meta_summary,
        "experiments": exp_summaries,
        "issue_queue": {
            "total_count": issue_queue["total_count"],
            "open_count": issue_queue["open_count"],
            "claimable_count": issue_queue["claimable_count"],
            "counts": issue_queue["counts"],
            "top_claimable": issue_queue["claimable"][:10],
        },
        "dead_ends": {
            "entries_with_active_dead_ends": dead_end_lookup["match_count"],
            "stale_count": stale_report["stale_count"],
            "stale_items": stale_report["stale_dead_ends"],
            "active_entries": [
                {
                    "id": m["id"],
                    "title": m["title"],
                    "dead_ends_count": m["dead_ends_count"],
                    "active_dead_ends": m.get("active_dead_ends", []),
                }
                for m in dead_end_lookup["matches"]
            ],
        },
    }


def render_report_markdown(report: dict[str, Any]) -> str:
    st = report["status"]
    audits = st["audits"]
    research = st["research"]
    locks = st["locks"]
    issues = st["issues"]
    iq = report["issue_queue"]
    de = report["dead_ends"]

    lines = [
        "# Mallet Repository Health & Hillclimb Report",
        "",
        f"- **Repository:** `{report['repo']}`",
        f"- **Generated:** `{report['generated_at']}`",
        f"- **Live Tracked Files:** {audits['unique_covered_files']}/{audits['total_tracked_files']} up-to-date across {audits['total_runs']} audit run(s)",
        f"- **Issues:** {issues['open_count']}/{issues['max_open']} open (`{issues['budget_status']}`), {iq['claimable_count']} claimable, {iq['counts'].get('pr_linked', 0)} PR-linked",
        f"- **Research:** {research['entries']} entry(ies), {research['evidence_items']} evidence, {research['dead_ends_active']} active / {de['stale_count']} stale dead ends",
        f"- **Verifier Locks:** {locks['active_count']} active",
    ]

    lines.extend(["", "## Control Plane & Campaigns", ""])
    ap = report.get("ambition_policy") or {}
    lines.append(
        f"- **Ambition Policy:** tier=`{ap.get('tier', 'standard')}`, "
        f"strategy=`{ap.get('strategy', 'balanced')}`, "
        f"min_impact=`{ap.get('min_impact', 'incremental')}`, "
        f"min_blast_radius=`{ap.get('min_blast_radius', 'file')}`, "
        f"path_policies={ap.get('path_policy_count', 0)}"
    )
    camp = report.get("campaigns") or {}
    vel = camp.get("velocity") or {}
    lines.append(
        f"- **Campaign Velocity & ROI:** "
        f"{vel.get('completed_milestones', 0)}/{vel.get('total_milestones', 0)} milestones "
        f"({float(vel.get('milestone_completion_pct', 0.0)):.1f}%), "
        f"{vel.get('breakthrough_count', 0)} breakthrough, "
        f"{vel.get('greenfield_promoted_count', 0)} greenfield-promoted"
    )
    camp_items = camp.get("items", [])
    if not camp_items:
        lines.append("- **Campaigns:** _No campaigns recorded._")
    else:
        lines.append(
            f"- **Campaigns:** {camp.get('active_count', 0)} active, "
            f"{camp.get('completed_count', 0)} completed ({camp.get('total_count', len(camp_items))} total)"
        )
        lines.extend(
            [
                "",
                "| Campaign | Status | Title | Impact | Blast Radius | Milestones | North Star |",
                "|---|---|---|---|---|---:|---|",
            ]
        )
        for c in camp_items:
            lines.append(
                f"| `{c.get('campaign_id', '')}` | `{c.get('status', 'active')}` | {c.get('title', '')} "
                f"| `{c.get('impact_tier', '')}` | `{c.get('blast_radius', '')}` "
                f"| {c.get('completed_milestones', 0)}/{c.get('total_milestones', 0)} "
                f"| {c.get('north_star', '')} |"
            )

    lines.extend(["", "## Greenfield Proposals", ""])
    gf = report.get("greenfield") or {}
    gf_items = gf.get("items", [])
    if not gf_items:
        lines.append("_No greenfield proposals recorded._")
    else:
        lines.append(
            f"Proposals: **{gf.get('proposed_count', 0)}** proposed, "
            f"**{gf.get('promoted_count', 0)}** promoted, "
            f"**{gf.get('rejected_count', 0)}** rejected "
            f"({gf.get('total_count', len(gf_items))} total)."
        )
        lines.extend(
            [
                "",
                "| Opportunity | Status | Archetype | Title | Campaign |",
                "|---|---|---|---|---|",
            ]
        )
        for p in gf_items:
            cid = p.get("promoted_campaign_id") or "-"
            lines.append(
                f"| `{p.get('opportunity_id', '')}` | `{p.get('status', 'proposed')}` "
                f"| `{p.get('archetype', '')}` | {p.get('title', '')} | `{cid}` |"
            )

    lines.extend(["", "## Meta-Compounding Acceleration", ""])
    mc = report.get("meta_compounding") or {}
    mc_traj = str(mc.get("trajectory", "insufficient_history"))
    tp_delta = mc.get("throughput_delta_pct")
    tp_str = f"{float(tp_delta):+.1f}%" if isinstance(tp_delta, (int, float)) else "n/a"
    rw_delta = mc.get("rework_delta_pct")
    rw_str = f"{float(rw_delta):+.1f}%" if isinstance(rw_delta, (int, float)) else "n/a"
    lines.append(
        f"- **Trajectory:** `{mc_traj}` | "
        f"**Verified Wins:** {mc.get('recent_verified_wins', 0)} recent vs {mc.get('prior_verified_wins', 0)} prior ({tp_str}) | "
        f"**48h Rework Rate:** {float(mc.get('recent_rework_rate_pct', 0.0)):.1f}% (delta {rw_str}) | "
        f"**Knowledge Density:** {float(mc.get('knowledge_density_per_campaign', 0.0)):.2f}/campaign"
    )
    sc_phase = str(mc.get("s_curve_phase", "insufficient_history"))
    wl_slope = mc.get("wrights_law_slope_b")
    wl_str = f"{float(wl_slope):.3f}" if isinstance(wl_slope, (int, float)) else "n/a"
    fpar_val = mc.get("fpar_pct")
    fpar_str = f"{float(fpar_val):.1f}%" if isinstance(fpar_val, (int, float)) else "n/a"
    slr_val = mc.get("substrate_leverage_ratio")
    slr_str = f"{float(slr_val):.2f}" if isinstance(slr_val, (int, float)) else "n/a"
    lines.append(
        f"- **Learning Curve:** S-curve=`{sc_phase}` | "
        f"Wright's Law slope b=`{wl_str}` | "
        f"FPAR=`{fpar_str}` | "
        f"Substrate Leverage=`{slr_str}`"
    )
    pa = mc.get("portfolio_allocation")
    if isinstance(pa, dict):
        jump_lbl = "yes" if pa.get("s_curve_jump_needed") else "no"
        lines.append(
            f"- **Portfolio Allocation:** exploit={float(pa.get('exploit_pct', 0.0)):.1f}%, "
            f"explore={float(pa.get('explore_pct', 0.0)):.1f}%, "
            f"compound={float(pa.get('compound_pct', 0.0)):.1f}% "
            f"(recommended=`{pa.get('recommended_axis', 'exploit')}`, s_curve_jump=`{jump_lbl}`)"
        )
    top_opp = mc.get("top_opportunity")
    if isinstance(top_opp, dict) and top_opp.get("category"):
        mult = str(top_opp.get("expected_multiplier", "")).strip()
        mult_suffix = f" ({mult})" if mult else ""
        lines.append(
            f"- **Top Meta-Leverage Opportunity:** `{top_opp.get('category')}`{mult_suffix} — "
            f"{top_opp.get('recommended_action', '')}"
        )

    lines.extend(["", "## Per-Lens Coverage", ""])

    by_lens = audits.get("by_lens", {})
    if not by_lens:
        lines.append("_No audit manifests recorded yet._")
    else:
        lines.extend(
            [
                "| Lens | Coverage | Up-to-Date | Stale/Deleted | Runs | Max Version |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for lens, info in by_lens.items():
            lines.append(
                f"| `{lens}` | {info['coverage_pct']:.1f}% | {info['up_to_date_files']}/{info['total_tracked_files']} "
                f"| {info['stale_or_deleted_files']} | {info['runs']} | v{info['max_lens_version']} |"
            )

    lines.extend(["", "## Experiment Leaderboards", ""])
    exps = report.get("experiments", [])
    if not exps:
        lines.append("_No experiment ledgers recorded._")
    else:
        for exp in exps:
            if isinstance(exp.get("markdown"), str) and exp["markdown"].strip():
                lines.append(exp["markdown"].strip())
                lines.append("")
            else:
                lines.append(
                    f"- `{exp.get('run_id')}` [{exp.get('status', 'active')}]: "
                    f"metric=`{exp.get('metric')}` ({exp.get('direction')}), best=`{exp.get('best_score')}`"
                )

    lines.extend(["", "## Multiplayer Issue Queue", ""])
    counts = iq.get("counts", {})
    lines.append(
        f"Queue breakdown: **unclaimed**={counts.get('unclaimed', 0)}, "
        f"**lease_expired**={counts.get('lease_expired', 0)}, "
        f"**lease_active**={counts.get('lease_active', 0)}, "
        f"**pr_linked**={counts.get('pr_linked', 0)}, "
        f"**closed**={counts.get('closed', 0)}."
    )
    if iq["top_claimable"]:
        lines.extend(["", "| Priority | Lens | State | Issue |", "|---|---|---|---|"])
        for item in iq["top_claimable"]:
            lines.append(
                f"| `{item.get('priority') or '-'}` | `{item.get('lens') or '-'}` "
                f"| `{item.get('queue_state')}` | `{item.get('path')}` |"
            )

    lines.extend(["", "## Research Dead Ends", ""])
    if de["stale_items"]:
        lines.append(f"**Stale dead ends requiring review ({de['stale_count']}):**")
        for s in de["stale_items"]:
            lines.append(
                f"- `{s['id']}[{s['dead_end_index']}]` ({s.get('severity', 'warning')}): "
                f"{s.get('approach', '')} — {', '.join(s.get('reasons', []))}"
            )
    elif de["active_entries"]:
        lines.append(f"All {research['dead_ends_active']} active dead end(s) are current (0 stale).")
    else:
        lines.append("_No dead ends logged._")

    return _sanitize_shareable_text("\n".join(lines).rstrip() + "\n")


def write_or_render_report(
    fmt: str = "markdown",
    output: Path | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    max_age_days: int = 90,
) -> tuple[dict[str, Any], str]:
    data = generate_report(
        repo=repo,
        state_dir=state_dir,
        forge_json=forge_json,
        prs_json=prs_json,
        max_age_days=max_age_days,
    )
    if fmt == "json":
        rendered = json.dumps(data, indent=2) + "\n"
    elif fmt == "html":
        rendered = render_report_html(data)
    else:
        rendered = render_report_markdown(data)

    if output is not None:
        atomic_write_text(output.resolve(), rendered)
    return data, rendered


# Backwards-compatible / descriptive aliases
build_report = generate_report
render_markdown_report = render_report_markdown
render_html_report = render_report_html
