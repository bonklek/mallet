"""Text output renderers for greenfield, compounding, graph, playbook, loop, verify, evolve, resources, and kickoff."""

from __future__ import annotations

from typing import Any


def _render_greenfield_text(data: dict[str, Any]) -> str:
    if "negative_space_opportunities" in data:
        present = ", ".join(data.get("present_archetypes", [])) or "none"
        absent = ", ".join(data.get("absent_archetypes", [])) or "none"
        lines = [
            f"Mallet Greenfield Negative-Space Scan (repo={data.get('repo')}, snapshot={data.get('snapshot', 'head')})",
            f"  Present archetypes: {present}",
            f"  Absent archetypes:  {absent}",
            f"  Existing proposals: {data.get('existing_proposals_count', 0)} | Avoid dead ends: {len(data.get('avoid_dead_ends', []))}",
        ]
        opps = data.get("negative_space_opportunities", [])
        if opps:
            lines.append(f"\nNegative-Space Opportunities ({len(opps)}):")
            for idx, opp in enumerate(opps, 1):
                lines.append(f"  {idx}. [{opp['archetype']}] {opp['why_absent']}")
                lines.append(f"     Probe: {opp['suggested_probe']}")
                if opp.get("example_spike_cmd"):
                    lines.append(f"     Cmd:   {opp['example_spike_cmd']}")
        return "\n".join(lines)
    if "proposals" in data:
        props = data["proposals"]
        if not props:
            return "No greenfield proposals found."
        lines = [f"Greenfield Proposals ({len(props)}):"]
        for p in props:
            lines.append(
                f"  - {p['opportunity_id']} [{p['status']}] ({p['archetype']}): {p['title']}"
            )
        return "\n".join(lines)
    if data.get("promoted_campaign_id"):
        return (
            f"Promoted greenfield proposal {data['opportunity_id']} -> "
            f"campaign {data['promoted_campaign_id']} ({data.get('campaign_path', '')})"
        )
    if data.get("research_entry_id"):
        return (
            f"Rejected greenfield proposal {data['opportunity_id']} -> "
            f"dead end logged at {data['research_entry_id']}"
        )
    return (
        f"Greenfield proposal {data.get('opportunity_id')} [{data.get('status', 'proposed')}]: "
        f"{data.get('title', '')} ({data.get('path', '')})"
    )


def _render_meta_measure_text(data: dict[str, Any]) -> str:
    acc = data.get("acceleration", {})
    rec = data.get("recent", {})
    pri = data.get("prior", {})
    ks = data.get("knowledge_substrate", {})
    lines = [
        f"Mallet Meta-Compounding Scorecard (repo={data.get('repo')}, trajectory={acc.get('trajectory')})",
        (
            f"  Recent window ({rec.get('commit_count', 0)} commits): "
            f"verified_wins={rec.get('verified_wins', 0)}, "
            f"rework={rec.get('rework_commits', 0)} ({rec.get('rework_rate_pct', 0.0)}%), "
            f"repeat_churn_files={len(rec.get('repeat_churn_files', []))}"
        ),
        (
            f"  Prior window  ({pri.get('commit_count', 0)} commits): "
            f"verified_wins={pri.get('verified_wins', 0)}, "
            f"rework={pri.get('rework_commits', 0)} ({pri.get('rework_rate_pct', 0.0)}%)"
        ),
        (
            f"  Acceleration: throughput_delta={acc.get('throughput_delta_pct')}%, "
            f"rework_delta={acc.get('rework_delta_pct')}%"
        ),
        (
            f"  Knowledge substrate: research={ks.get('research_entries', 0)} "
            f"(dead_ends={ks.get('active_dead_ends', 0)}), "
            f"locks={ks.get('verifier_locks', 0)}, "
            f"contracts={ks.get('contract_dependencies', 0)}, "
            f"campaigns={ks.get('completed_campaigns', 0)}, "
            f"density={ks.get('knowledge_density_per_campaign', 0.0)}/campaign"
        ),
    ]
    tel = data.get("telemetry")
    if isinstance(tel, dict):
        fpar_str = f"{tel['fpar_pct']}%" if tel.get("fpar_pct") is not None else "n/a"
        wc_str = f"{tel['median_wall_clock_sec']}s" if tel.get("median_wall_clock_sec") is not None else "n/a"
        vf_str = f"{tel['median_verify_sec']}s" if tel.get("median_verify_sec") is not None else "n/a"
        lev_str = str(tel["substrate_leverage_ratio"]) if tel.get("substrate_leverage_ratio") is not None else "n/a"
        lines.append(
            f"  Telemetry: events={tel.get('event_count', 0)}, "
            f"fpar={fpar_str}, "
            f"median_wall_clock={wc_str}, "
            f"median_verify={vf_str}, "
            f"substrate_leverage={lev_str}"
        )
    wl = data.get("wrights_law")
    if isinstance(wl, dict):
        lines.append(
            f"  Wright's Law: slope_b={wl.get('slope_b')}, "
            f"r_squared={wl.get('r_squared')}, "
            f"points={wl.get('sample_points', 0)} "
            f"({wl.get('effort_metric', 'n/a')}) — {wl.get('interpretation', 'n/a')}"
        )
    sc = data.get("s_curve")
    if isinstance(sc, dict):
        lines.append(
            f"  S-Curve: phase={sc.get('phase', 'insufficient_history')} "
            f"(confidence={sc.get('confidence', 'low')}) — {sc.get('rationale', '')}"
        )
    opps = data.get("meta_leverage_opportunities", [])
    if opps:
        lines.append(f"\nMeta-Leverage Opportunities ({len(opps)}):")
        for idx, opp in enumerate(opps, 1):
            lines.append(
                f"  {idx}. [{opp['category']}] ({opp['expected_multiplier']}) {opp['evidence']}"
            )
            lines.append(f"     Action: {opp['recommended_action']}")
    return "\n".join(lines)


render_meta_measure_text = _render_meta_measure_text


def _render_meta_record_text(data: dict[str, Any]) -> str:
    return (
        f"Recorded meta telemetry event: campaign={data.get('campaign_id')}, "
        f"lens={data.get('lens')}, verified_win={data.get('verified_win')}, "
        f"first_pass={data.get('first_pass')}, attempts={data.get('attempts')}"
    )


def _render_meta_compare_text(data: dict[str, Any]) -> str:
    before = data.get("before", {})
    after = data.get("after", {})
    deltas = data.get("deltas", {})
    lines = [
        f"Mallet Meta Compare: {data.get('before_ref')} -> {data.get('after_ref')}",
        (
            f"  Before ({data.get('before_ref')}): commits={before.get('commit_count', 0)}, "
            f"verified_wins={before.get('verified_wins', 0)}, "
            f"rework={before.get('rework_commits', 0)} ({before.get('rework_rate_pct', 0.0)}%)"
        ),
        (
            f"  After ({data.get('after_ref')}): commits={after.get('commit_count', 0)}, "
            f"verified_wins={after.get('verified_wins', 0)}, "
            f"rework={after.get('rework_commits', 0)} ({after.get('rework_rate_pct', 0.0)}%)"
        ),
        (
            f"  Deltas: verified_wins_delta={deltas.get('verified_wins_delta')}, "
            f"throughput_delta={deltas.get('throughput_delta_pct')}%, "
            f"rework_delta={deltas.get('rework_delta_pct')}%, "
            f"verdict={deltas.get('verdict')}"
        ),
    ]
    return "\n".join(lines)


def _render_meta_distill_failures_text(data: dict[str, Any]) -> str:
    by_src = data.get("by_source", {})
    return (
        f"Distilled episodic memory: total={data.get('total_episodes', 0)}, "
        f"added={data.get('added_episodes', 0)} "
        f"(git_revert={by_src.get('git_revert', 0)}, "
        f"experiment_failure={by_src.get('experiment_failure', 0)}, "
        f"research_dead_end={by_src.get('research_dead_end', 0)})"
    )


def _render_meta_allocate_text(data: dict[str, Any]) -> str:
    alloc = data.get("allocation", {})
    sub = data.get("substrate_readiness", {})
    jump = data.get("s_curve_jump", {})
    lines = [
        (
            f"Mallet Portfolio Allocation (s_curve={data.get('s_curve_phase', 'insufficient_history')}, "
            f"recommended_axis={data.get('recommended_axis', 'exploit')})"
        ),
        (
            f"  Budget split: exploit={alloc.get('exploit_pct', 0.0)}%, "
            f"explore={alloc.get('explore_pct', 0.0)}%, "
            f"compound={alloc.get('compound_pct', 0.0)}%"
        ),
        (
            f"  Substrate readiness: playbooks={sub.get('active_playbooks', 0)}, "
            f"repo_graph={sub.get('has_repo_graph', False)}, "
            f"episodic={sub.get('episodic_count', 0)}, "
            f"evolve_archives={sub.get('evolve_archives', 0)}"
        ),
        f"  Recommended command: {data.get('recommended_command', '')}",
        f"  Rationale: {data.get('rationale', '')}",
    ]
    if jump.get("needed"):
        lines.append(f"  S-Curve Jump Protocol (trigger={jump.get('trigger_phase')}):")
        for idx, step in enumerate(jump.get("protocol", []), 1):
            lines.append(f"    {idx}. {step}")
    return "\n".join(lines)


def _render_graph_text(data: dict[str, Any]) -> str:
    if "impacted_files" in data:
        lines = [
            f"Mallet Graph Impact: seeds={', '.join(data.get('seed_files', []))}",
            f"  Impacted files ({len(data.get('impacted_files', []))}): {', '.join(data.get('impacted_files', [])[:10]) or 'none'}",
            f"  Impacted tests ({len(data.get('impacted_tests', []))}): {', '.join(data.get('impacted_tests', [])[:10]) or 'none'}",
            f"  Suggested contract rules: {len(data.get('suggested_contract_rules', []))} | Edges: {data.get('edge_count', 0)}",
        ]
        return "\n".join(lines)
    if "slices" in data:
        lines = [
            (
                f"Mallet Graph Context: target={data.get('target')} "
                f"({data.get('used_lines', 0)}/{data.get('budget_lines', 0)} lines, "
                f"{data.get('reduction_pct', 0.0)}% reduction vs {data.get('total_repo_lines', 0)} repo lines)"
            ),
            f"  Slices: {len(data.get('slices', []))} | Episodic warnings: {len(data.get('episodic_warnings', []))}",
        ]
        return "\n".join(lines)
    nodes = data.get("nodes", {})
    file_count = len(nodes) if isinstance(nodes, dict) else data.get("file_count", 0)
    return (
        f"Mallet Repo Graph built: files={file_count}, "
        f"edges={data.get('edge_count', 0)}, "
        f"path={data.get('index_path', data.get('path', 'graph/index.json'))}"
    )


def _render_playbook_text(data: dict[str, Any]) -> str:
    if "playbooks" in data and isinstance(data["playbooks"], list):
        items = data["playbooks"]
        lines = [f"Mallet Playbooks ({len(items)}):"]
        for pb in items:
            stats = pb.get("stats", {})
            lines.append(
                f"  - {pb.get('playbook_id')} [{pb.get('status', 'active')}] {pb.get('title', '')} "
                f"(uses={stats.get('uses', 0)}, passes={stats.get('passes', 0)}, failures={stats.get('failures', 0)})"
            )
        return "\n".join(lines)
    if "results" in data and "passed" in data and "failed" in data:
        status = "PASS" if data.get("ok") else "FAIL"
        lines = [
            f"Mallet Playbook Verify [{status}]: {data.get('passed', 0)}/{data.get('total', 0)} passed, "
            f"{data.get('failed', 0)} failed"
        ]
        for r in data.get("results", []):
            tag = "OK" if r.get("ok") else "FAIL"
            lines.append(f"  - [{tag}] {r.get('playbook_id')} (rc={r.get('returncode')}, {r.get('duration_sec')}s)")
        return "\n".join(lines)
    if "returncode" in data and "playbook_id" in data:
        tag = "PASS" if data.get("ok") else "FAIL"
        return (
            f"Playbook {data.get('playbook_id')} [{tag}]: rc={data.get('returncode')}, "
            f"duration={data.get('duration_sec')}s"
        )
    if "dry_run" in data:
        flagged = data.get("candidates", data.get("flagged", data.get("pruned", [])))
        retired = data.get("retired", data.get("retired_ids", []))
        return (
            f"Mallet Playbook Prune (dry_run={data.get('dry_run', True)}): "
            f"flagged={len(flagged)}, retired={len(retired)}"
        )
    pb_id = data.get("playbook_id") or (data.get("playbook") or {}).get("playbook_id")
    return f"Playbook registered: {pb_id} ({data.get('oracle_path') or data.get('path') or 'ok'})"


def _render_loop_profile_text(data: dict[str, Any]) -> str:
    lines = [
        (
            f"Mallet Loop Profile: total_p50={data.get('total_p50_sec', 0.0)}s, "
            f"bottleneck={data.get('bottleneck_command') or 'none'} "
            f"({data.get('bottleneck_share_pct', 0.0)}%)"
        )
    ]
    for item in data.get("commands", []):
        lines.append(
            f"  - p50={item.get('p50_sec')}s p95={item.get('p95_sec')}s "
            f"ok_rate={item.get('ok_rate')} cmd={item.get('command')}"
        )
    return "\n".join(lines)


def _render_verify_changed_text(data: dict[str, Any]) -> str:
    tag = "PASS" if data.get("ok") else "FAIL"
    lines = [
        (
            f"Mallet Verify [{tag}] (dry_run={data.get('dry_run', False)}, "
            f"duration={data.get('duration_sec', 0.0)}s): "
            f"changed={len(data.get('changed_files', []))}, "
            f"tests={len(data.get('selected_tests', []))}, "
            f"playbooks={len(data.get('selected_playbooks', []))}, "
            f"locks_checked={data.get('locks_checked', False)}"
        )
    ]
    for step in data.get("steps", []):
        st = "OK" if step.get("ok") else "FAIL"
        lines.append(
            f"  - [{st}] {step.get('name', step.get('kind', 'step'))} "
            f"({step.get('duration_sec', 0.0)}s)"
        )
    return "\n".join(lines)


def _render_evolve_text(data: dict[str, Any]) -> str:
    if "reflection_hypotheses" in data:
        lines = [
            (
                f"Mallet Evolve Reflect ({data.get('run_id')}): "
                f"analyzed={data.get('analyzed_candidates', 0)}, "
                f"weakest_axis={data.get('weakest_axis')}"
            )
        ]
        tokens = data.get("recurring_failure_tokens", [])
        if tokens:
            lines.append(f"  Recurring failure tokens: {', '.join(str(t) for t in tokens[:8])}")
        for idx, hyp in enumerate(data.get("reflection_hypotheses", []), 1):
            lines.append(f"  {idx}. {hyp}")
        return "\n".join(lines)
    if "frontier" in data and isinstance(data["frontier"], list):
        lines = [
            (
                f"Mallet Evolve Frontier ({data.get('run_id')}): "
                f"{data.get('frontier_count', len(data['frontier']))}/{data.get('total_candidates', 0)} on frontier, "
                f"promoted={data.get('promoted_candidate_id') or 'none'}"
            )
        ]
        for c in data["frontier"]:
            lines.append(
                f"  - {c.get('candidate_id')}: quality={c.get('quality')}, "
                f"efficiency={c.get('efficiency')}, safety={c.get('safety')}"
            )
        if data.get("headroom_hint"):
            lines.append(f"  Headroom hint: {data['headroom_hint']}")
        return "\n".join(lines)
    if "promoted_candidate_id" in data and "candidate_id" in data:
        return (
            f"Promoted candidate {data.get('promoted_candidate_id')} in archive {data.get('run_id')}"
        )
    if "candidate" in data and isinstance(data["candidate"], dict):
        c = data["candidate"]
        return (
            f"Recorded candidate {c.get('candidate_id')} in {data.get('run_id')} "
            f"(frontier={c.get('is_frontier')}, quality={c.get('quality')}, "
            f"efficiency={c.get('efficiency')}, safety={c.get('safety')})"
        )
    return (
        f"Initialized evolve archive {data.get('run_id')} "
        f"(target={data.get('target_artifact')}, lock={data.get('evaluator_lock') or 'none'})"
    )


def _render_resources_text(data: dict[str, Any]) -> str:
    if "matched_packs" in data:
        matched = data.get("matched_packs", [])
        lines = [
            (
                f"Mallet Resource Match ({len(matched)}/{data.get('total_catalog_packs', len(matched))} packs matched, "
                f"features={len(data.get('detected_features', []))})"
            )
        ]
        for mp in matched:
            sigs = ", ".join(str(s) for s in mp.get("matched_signals", [])[:4])
            lines.append(
                f"  - {mp.get('pack_id')} [{mp.get('domain')}] score={mp.get('score')} — {mp.get('title', '')}"
                + (f" (signals: {sigs})" if sigs else "")
            )
        return "\n".join(lines)
    if "packs" in data and isinstance(data["packs"], list):
        packs = data["packs"]
        lines = [f"Mallet Resource Packs ({len(packs)}):"]
        for p in packs:
            lines.append(f"  - {p.get('pack_id')} [{p.get('domain')}] — {p.get('title', '')}")
        return "\n".join(lines)
    lines = [
        f"Mallet Resource Pack: {data.get('pack_id')} [{data.get('domain')}] — {data.get('title', '')}",
        f"  Exemplars ({len(data.get('exemplars', []))}):",
    ]
    for ex in data.get("exemplars", []):
        lines.append(f"    - {ex.get('name')}: {ex.get('why_gold_standard', '')} ({ex.get('url', '')})")
    rubric = data.get("critique_rubric", [])
    if rubric:
        lines.append(f"  Critique Rubric ({len(rubric)} criteria):")
        for r in rubric:
            lines.append(f"    - {r.get('criterion')}: PASS={r.get('pass_anchor')} | FAIL={r.get('fail_anchor')}")
    return "\n".join(lines)


def _render_kickoff_text(data: dict[str, Any]) -> str:
    doc = data.get("doctor") or {}
    graph = data.get("repo_graph") or {}
    port = data.get("portfolio") or {}
    alloc = port.get("allocation") or {}
    nxt = data.get("next_action") or {}
    lines = [
        f"Mallet Kickoff ({data.get('repo', '.')}, initialized={data.get('initialized', False)})",
        f"  Doctor: {'OK' if doc.get('ok') else 'FAIL'} (failed_checks={len(doc.get('failed_checks', []))})",
        f"  Repo Graph: files={graph.get('file_count', 0)}, edges={graph.get('edge_count', 0)}",
    ]
    top_rsc = data.get("top_resources") or []
    if top_rsc:
        ids = ", ".join(str(r.get("pack_id")) for r in top_rsc)
        lines.append(f"  Top Resources: {ids}")
    top_areas = data.get("top_areas") or []
    if top_areas:
        lines.append(f"  Top Strategic AREAS ({len(top_areas)}):")
        for idx, area in enumerate(top_areas, 1):
            title = area.get("title") or area.get("area_id") or str(area)
            lines.append(f"    {idx}. {title}")
    if alloc:
        lines.append(
            f"  Portfolio: axis={port.get('recommended_axis', 'exploit')} "
            f"(exploit={alloc.get('exploit_pct', 0.0)}%, "
            f"explore={alloc.get('explore_pct', 0.0)}%, "
            f"compound={alloc.get('compound_pct', 0.0)}%)"
        )
    if nxt:
        lines.append(
            f"  Next Action: {nxt.get('action', 'stop')} (lens={nxt.get('lens', 'n/a')}) -> "
            f"{nxt.get('recommended_command', '')}"
        )
    return "\n".join(lines)


def _render_pulse_text(data: dict[str, Any]) -> str:
    """Render a compact thin-orchestrator pulse summary (strictly <= 35 lines)."""
    port = data.get("portfolio") or {}
    roster = data.get("roster_summary") or {}
    active = roster.get("active_count", 0)
    max_w = roster.get("max_active_workers", 4)
    axis = port.get("recommended_axis", "exploit")
    phase = data.get("s_curve_phase", "unknown")
    slope = data.get("wrights_law_slope_b")
    fpar = data.get("fpar_pct")
    rework = data.get("rework_rate_pct", 0.0)
    slope_str = str(slope) if slope is not None else "n/a"
    fpar_str = f"{fpar}%" if fpar is not None else "n/a"
    lines = [
        f"Mallet Pulse ({data.get('repo', '.')}) | phase={phase} | axis={axis} | workers={active}/{max_w}",
        f"  Metrics: wrights_b={slope_str} | fpar={fpar_str} | rework={rework}%",
        f"  Portfolio: exploit={port.get('exploit_pct', 0.0)}% "
        f"explore={port.get('explore_pct', 0.0)}% "
        f"compound={port.get('compound_pct', 0.0)}% "
        f"(s_curve_jump={port.get('s_curve_jump_needed', False)})",
    ]
    goal = data.get("goal")
    if isinstance(goal, dict) and goal.get("goal_id"):
        stop = goal.get("stop_reason")
        stop_suffix = f" stop={stop}" if stop else ""
        lines.append(
            f"  Goal: {goal.get('goal_id')} [{goal.get('status', 'active')}] "
            f"criteria={goal.get('criteria_passed', 0)}/{goal.get('criteria_total', 0)} "
            f"cycles={goal.get('cycles_completed', 0)}/{goal.get('max_cycles', 0)} "
            f"continue={goal.get('continue_loop', True)}{stop_suffix}"
        )
    campaigns = data.get("active_campaigns") or []
    if campaigns:
        camp_str = ", ".join(
            f"{c.get('id')} ({c.get('pending_milestones', 0)}/{c.get('total_milestones', 0)} pending)"
            for c in campaigns[:3]
        )
        lines.append(f"  Active Campaigns: {camp_str}")
    retire = roster.get("retire_candidates") or []
    if retire:
        lines.append(f"  Retire Candidates: {', '.join(str(r) for r in retire[:6])}")
    workers = roster.get("workers") or []
    if workers:
        lines.append(f"  Active Roster ({len(workers)}):")
        for w in workers[:6]:
            flag = " [RETIRE]" if w.get("retire") else ""
            lines.append(
                f"    - {w.get('id')} [{w.get('role')}] progress={w.get('progress', 0)} "
                f"stalled={w.get('stalled', 0)}{flag}"
            )
    actions = data.get("orchestrator_actions") or []
    if actions:
        lines.append(f"  Orchestrator Actions ({len(actions)}):")
        for act in actions[:5]:
            lines.append(
                f"    - [{act.get('action', 'action')}] {act.get('target', '')} "
                f"(role={act.get('role', 'n/a')}): {act.get('reason', '')}"
            )
    return "\n".join(lines[:35])


def _render_roster_text(data: dict[str, Any]) -> str:
    """Render elastic worker roster list or single-worker mutation output."""
    if "workers" in data:
        workers = data.get("workers") or []
        status_filter = data.get("status") or "all"
        lines = [f"Mallet Roster (status={status_filter}, count={len(workers)})"]
        for w in workers:
            wid = w.get("worker_id", "unknown")
            role = w.get("role", "worker")
            st = w.get("status", "active")
            area = w.get("objective_area", "")
            stalls = w.get("cycles_without_progress", 0)
            thresh = w.get("retirement_threshold", 3)
            rec = " [RETIRE]" if w.get("retirement_recommended") else ""
            lines.append(f"  - {wid} [{role}] ({st}, stalled={stalls}/{thresh}){rec} — {area}")
        if not workers:
            lines.append("  (no workers registered)")
        return "\n".join(lines)
    wid = data.get("worker_id", "unknown")
    role = data.get("role", "worker")
    st = data.get("status", "active")
    area = data.get("objective_area", "")
    stalls = data.get("cycles_without_progress", 0)
    thresh = data.get("retirement_threshold", 3)
    prog = data.get("progress_events", 0)
    lines = [
        f"Mallet Worker: {wid} [{role}] status={st} (progress={prog}, stalled={stalls}/{thresh})",
    ]
    if area:
        lines.append(f"  Objective: {area}")
    if data.get("retirement_recommended"):
        lines.append("  Hysteresis: retirement_recommended=True")
    if data.get("retire_reason"):
        lines.append(f"  Reason: {data['retire_reason']}")
    return "\n".join(lines)


def _render_goal_text(data: dict[str, Any]) -> str:
    """Render a machine-checked Goal Contract status or check result."""
    if data.get("status") == "none" and data.get("goal") is None:
        return "Mallet Goal: (no active goal contract)"
    gid = data.get("goal_id", "unknown")
    st = data.get("status", "active")
    cycles = data.get("cycles_completed", 0)
    max_c = data.get("max_cycles", 20)
    stalled = data.get("stalled_cycles", 0)
    max_s = data.get("max_stalled_cycles", 3)
    cont = data.get("continue_loop", True)
    lines = [
        f"Mallet Goal: {gid} [{st}] continue_loop={cont} "
        f"(cycles={cycles}/{max_c}, stalled={stalled}/{max_s})",
    ]
    if data.get("objective"):
        lines.append(f"  Objective: {data['objective']}")
    if data.get("stop_reason"):
        lines.append(f"  Stop Reason: {data['stop_reason']}")
    criteria = data.get("success_criteria") or []
    if criteria:
        passed = sum(1 for c in criteria if c.get("passed"))
        lines.append(f"  Criteria ({passed}/{len(criteria)} passed):")
        for c in criteria:
            mark = "PASS" if c.get("passed") else "FAIL"
            lines.append(f"    - [{mark}] {c.get('id', '?')}: {c.get('description', '')}")
    return "\n".join(lines)
