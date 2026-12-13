"""Text output renderers for the mallet CLI."""

from __future__ import annotations

from typing import Any


def _render_ambition_text(data: dict[str, Any]) -> str:
    if "removed" in data and "effective_policy" not in data:
        verb = "Removed" if data["removed"] else "No path policy found for"
        return f"{verb} pattern '{data['pattern']}' in {data['repo']}."
    pol = data["effective_policy"]
    sources = data.get("sources") or {}
    lines = [
        f"Mallet Ambition Policy (tier={pol['tier']}, strategy={pol.get('strategy', 'balanced')}, repo={data['repo']})",
    ]
    if data.get("matched_path_policy"):
        lines.append(f"  matched_path_policy:           {data['matched_path_policy']}")
    for key in (
        "min_impact_tier",
        "min_blast_radius",
        "require_campaign",
        "require_quantified_north_star",
        "allow_breaking_refactor",
        "allow_public_api_break",
        "allow_schema_migration",
        "allow_new_dependencies",
        "allow_greenfield",
        "exploration_ratio",
        "compounding_ratio",
        "max_files_per_pr",
        "required_gates",
        "min_churn_90d",
        "min_file_loc",
        "prioritize_lenses",
        "plateau_escalation_after",
        "max_consecutive_incremental",
    ):
        val = pol.get(key)
        rendered = ", ".join(val) if isinstance(val, list) else str(val)
        src = f"  [{sources[key]}]" if key in sources else ""
        lines.append(f"  {key + ':':31s}{rendered}{src}")
    if data.get("overrides"):
        lines.append("  custom_overrides:              " + ", ".join(sorted(data["overrides"].keys())))
    if data.get("path_policies"):
        lines.append("  path_policies:                 " + ", ".join(sorted(data["path_policies"].keys())))
    return "\n".join(lines)


def _render_autocritique_text(data: dict[str, Any]) -> str:
    s = data["summary"]
    st = data["stack"]
    lines = [
        f"Mallet Strategic Autocritique Dossier (repo={data['repo']}, snapshot={data['snapshot']})",
        (
            f"Summary: {s['total_files']} files, {s['total_source_loc']} source LOC, "
            f"{s['subsystem_count']} subsystems, {s['monolith_file_count']} monoliths (>=500 LOC), "
            f"{s['coupled_pair_count']} co-change pairs"
        ),
        f"Stack: languages={', '.join(st['languages']) or 'general'} | monorepo={st['monorepo']} | "
        f"ci={st['has_ci']} | tests={st['has_tests']} | locks={st['verifier_lock_count']}",
        f"Recommended lenses: {', '.join(st['recommended_lenses'])}",
    ]
    ws_pkgs = st.get("workspace_packages") or []
    if ws_pkgs:
        lines.append(f"Workspace packages ({len(ws_pkgs)}): {', '.join(ws_pkgs[:10])}")
    local_ci = st.get("local_ci_entrypoints") or []
    if local_ci:
        lines.append(f"Local CI entrypoints: {', '.join(local_ci[:8])}")
    if data["top_subsystems"]:
        lines.append("\nTop Subsystems by Leverage:")
        for sub in data["top_subsystems"][:5]:
            lines.append(
                f"  - {sub['subsystem']} ({sub['file_count']} files, {sub['source_loc']} LOC, "
                f"churn_90d={sub['churn_90d']}, monoliths={sub['monolith_count']}, score={sub['leverage_score']})"
            )
    if data["cochange_clusters"]:
        lines.append("\nTop Co-Change Coupling Pairs:")
        for pair in data["cochange_clusters"][:5]:
            lines.append(
                f"  - {pair['file_a']} <-> {pair['file_b']} "
                f"({pair['shared_commits']} shared commits, jaccard={pair['jaccard']})"
            )
    test_pairs = data.get("test_cochange_pairs") or []
    if test_pairs:
        lines.append("\nSource-Test Co-Change Pairs (separated):")
        for pair in test_pairs[:5]:
            lines.append(
                f"  - {pair['file_a']} <-> {pair['file_b']} "
                f"({pair['shared_commits']} shared commits, jaccard={pair['jaccard']})"
            )
    if data["candidate_areas"]:
        lines.append(f"\nCandidate Strategic AREAS ({len(data['candidate_areas'])}):")
        for idx, area in enumerate(data["candidate_areas"], 1):
            lines.append(f"  {idx}. [{area['impact_tier']}/{area['blast_radius']}] {area['title']}")
            lines.append(f"     Evidence: {area['evidence']}")
            lines.append(f"     North Star: {area['north_star']}")
            lines.append(f"     Init Cmd: {area['suggested_campaign_cmd']}")
    rec_policies = data.get("recommended_path_policies") or []
    if rec_policies:
        lines.append(f"\nRecommended Path Policies ({len(rec_policies)}):")
        for pol in rec_policies:
            lines.append(f"  - {pol['package']}: {pol['command']}")
    return "\n".join(lines)


def _render_init_text(data: dict[str, Any]) -> str:
    lines = [f"Initialized mallet in {data['repo']} (state_dir={data['state_dir']})"]
    if data["created_dirs"]:
        lines.append("Created directories: " + ", ".join(data["created_dirs"]))
    status = "created" if data["config_created"] else ("updated" if data.get("config_updated") else "kept existing")
    lines.append(f"Config ({status}): {data['config_path']}")
    if data.get("detected_stack"):
        st = data["detected_stack"]
        lines.append(
            f"Detected stack: languages={', '.join(st['languages']) or 'general'} | "
            f"monorepo={st['monorepo']} | ci={st['has_ci']} | tests={st['has_tests']}"
        )
        lines.append("Configured lenses: " + ", ".join(data.get("recommended_lenses", [])))
    return "\n".join(lines)


def _render_scan_text(data: dict[str, Any]) -> str:
    s = data["summary"]
    lines = [
        f"Mallet scan (lens={data['lens']}, min_lens_version={data['min_lens_version']}, repo={data['repo']})",
        (
            f"Summary: {s['actionable']} actionable "
            f"({s['modified_since_audit']} modified_since_audit, {s['stale_lens_version']} stale_lens_version, "
            f"{s['never_audited']} never_audited, {s['renamed_since_audit']} renamed_since_audit), "
            f"{s['up_to_date']} up_to_date (skipped), {s['ignored']} ignored, "
            f"{s['prior_audit_runs']} prior audit runs"
        ),
    ]
    if not data["files"]:
        lines.append("No unaudited, modified, or stale files found.")
    else:
        for item in data["files"]:
            extra = f" (from {item['previous_path']})" if item.get("previous_path") else ""
            lines.append(
                f"  [{item['status']}] {item['path']}{extra} "
                f"(score={item['priority_score']}: {item['priority_reason']})"
            )
    return "\n".join(lines)


def _render_record_audit_text(data: dict[str, Any]) -> str:
    lines = [
        f"Recorded audit manifest: {data['manifest_path']} ({data['files_recorded']} files, "
        f"lens_version={data['lens_version']}, scope_type={data['scope_type']})",
        "",
        "Git commit trailers:",
        data["trailers_text"],
    ]
    return "\n".join(lines)


def _render_research_lookup_text(data: dict[str, Any]) -> str:
    lines = [
        f"Research lookup for {data['query']!r}: {data['match_count']} match(es) out of {data['total_entries']} entries"
    ]
    for m in data["matches"]:
        tags = ", ".join(m["applicability_tags"]) if m["applicability_tags"] else "-"
        lines.append(
            f"  {m['id']} [{m['status']}] (score={m['score']}, evidence={m['evidence_count']}, dead_ends={m['dead_ends_count']}, tags={tags})"
        )
        if m["title"]:
            lines.append(f"    {m['title']}")
    return "\n".join(lines)


def _render_research_add_text(data: dict[str, Any]) -> str:
    if not data["ok"]:
        lines = [f"BLOCKED ({data['action']}): {data['message']}"]
        for sim in data.get("similar_entries", []):
            lines.append(f"  - {sim['id']}: {sim['title']} ({'; '.join(sim['reasons'])})")
        return "\n".join(lines)
    return f"Research entry {data['action']}: {data['id']} -> {data['path']}"


def _render_research_check_text(data: dict[str, Any]) -> str:
    if data["ok"]:
        return f"OK: {data['path']} ({data.get('id', '')}) has no schema errors or duplicates."
    lines = [f"FAILED: {data['path']}"]
    for err in data["errors"]:
        lines.append(f"  ERROR: {err}")
    for sim in data["similar_entries"]:
        lines.append(f"  SIMILAR: {sim['id']} ({'; '.join(sim['reasons'])})")
    return "\n".join(lines)


def _render_research_reindex_text(data: dict[str, Any]) -> str:
    return (
        f"Reindexed {data['entry_count']} research entry(ies) and {data['alias_count']} alias(es) "
        f"-> {data['index_path']}"
    )


def _render_research_stale_text(data: dict[str, Any]) -> str:
    if data["ok"]:
        return f"OK: no stale dead_ends found (max_age_days={data['max_age_days']})."
    lines = [f"STALE DEAD ENDS FOUND ({data['stale_count']}):"]
    for item in data["stale_dead_ends"]:
        lines.append(f"  {item['id']}[{item['dead_end_index']}]: {item['approach']} ({'; '.join(item['reasons'])})")
    return "\n".join(lines)


def _render_research_update_dead_end_text(data: dict[str, Any]) -> str:
    de = data["dead_end"]
    return f"Updated {data['id']}[{data['index']}] -> status={de['status']} ({data['path']})"


def _render_next_text(data: dict[str, Any]) -> str:
    lines = [
        f"Next action: {data['action']} (lens={data['lens']}, mode={data['mode']})",
        f"  Reason:  {data['reason']}",
    ]
    if data["targets"]:
        lines.append("  Targets: " + ", ".join(data["targets"]))
    lines.append(f"  Command: {data['recommended_command']}")
    return "\n".join(lines)


def _render_doctor_text(data: dict[str, Any]) -> str:
    status = "OK" if data["ok"] else "FAILED"
    lines = [f"Mallet doctor: {status} (repo={data['repo']}, state_dir={data['state_dir']})"]
    for chk in data["checks"]:
        mark = "PASS" if chk["ok"] else "FAIL"
        lines.append(f"  [{mark}] {chk['name']}: {chk['detail']}")
    for warn in data["warnings"]:
        lines.append(f"  [WARN] {warn}")
    avail = [k for k, v in data["toolchains"].items() if v]
    lines.append("  Toolchains: " + (", ".join(avail) if avail else "none detected"))
    return "\n".join(lines)


def _render_audit_compact_text(data: dict[str, Any]) -> str:
    if not data["compacted"]:
        return f"No compaction needed for lens={data['lens']} ({data['source_manifests']} manifest(s))."
    prefix = "[DRY-RUN] Would compact" if data["dry_run"] else "Compacted"
    return (
        f"{prefix} {data['source_manifests']} manifest(s) for lens={data['lens']} "
        f"into {data['output_manifest']} ({data['files_count']} file(s))."
    )


def _render_issue_list_text(data: dict[str, Any]) -> str:
    issues = data.get("issues", [])
    lines = [f"Issues ({len(issues)} total):"]
    for item in issues:
        lines.append(f"  [{item.get('queue_state', 'unknown')}] {item.get('path') or item.get('url')}")
    return "\n".join(lines)


def _render_experiment_close_text(data: dict[str, Any]) -> str:
    return f"Closed experiment {data.get('run_id')} -> status={data.get('status')}"


def _render_experiment_list_text(data: dict[str, Any]) -> str:
    runs = data.get("experiments", [])
    if not runs:
        return "No experiment ledgers found."
    lines = [f"Experiments ({len(runs)}):"]
    for exp in runs:
        lines.append(
            f"  {exp['run_id']} [{exp.get('status', 'active')}] "
            f"({exp.get('metric')} {exp.get('direction')}, best={exp.get('best_score')}, "
            f"iters={exp.get('total_iterations')}, esc={exp.get('recommended_escalation')})"
        )
    return "\n".join(lines)


def _render_campaign_text(data: dict[str, Any]) -> str:
    if "campaigns" in data:
        runs = data["campaigns"]
        if not runs:
            return "No campaigns found."
        lines = [f"Campaigns ({len(runs)}):"]
        for c in runs:
            lines.append(
                f"  {c['campaign_id']} [{c.get('status', 'active')}] ({c.get('impact_tier')}/{c.get('blast_radius')}) "
                f"{c.get('completed_milestones', 0)}/{c.get('total_milestones', 0)} milestones — {c.get('title')}"
            )
        return "\n".join(lines)
    if "milestone" in data and "summary" in data:
        ms = data["milestone"]
        return f"Campaign {data['campaign_id']} milestone #{ms['index']} [{ms['status']}]: {ms['title']}"
    if "milestones" in data:
        lines = [
            f"Campaign {data['campaign_id']} [{data['status']}] ({data['impact_tier']}/{data['blast_radius']}): {data['title']}",
            f"  Area:       {data['area']}",
            f"  North Star: {data['north_star']}",
            f"  Progress:   {data['completed_milestones']}/{data['total_milestones']} ({data['progress_pct']}%)",
        ]
        for ms in data["milestones"]:
            lines.append(f"    [{ms['index']}] ({ms['status']}) [{ms['lens']}] {ms['title']}")
        return "\n".join(lines)
    return f"Campaign {data.get('campaign_id')} -> {data.get('status', 'ok')} ({data.get('path', '')})"


def _render_lock_create_text(data: dict[str, Any]) -> str:
    return f"Created verifier lock {data['lockfile']} ({data['file_count']} file(s), run_id={data['run_id']})"


def _render_lock_check_text(data: dict[str, Any]) -> str:
    if data["ok"]:
        return f"OK: all {data['checked_count']} locked file(s) and guards intact (run_id={data['run_id']})"
    lines = [f"TAMPERING DETECTED ({len(data['violations'])} violation(s), run_id={data['run_id']}):"]
    for v in data["violations"]:
        if v["reason"] == "env_changed":
            lines.append(f"  [env_changed] {v['env_var']} (expected={v['expected']!r}, actual={v['actual']!r})")
        elif v["reason"] == "baseline_commit_unreachable":
            lines.append(f"  [baseline_commit_unreachable] {v['baseline_commit']}: {v.get('message', '')}")
        elif "allowlist" in v["reason"]:
            lines.append(f"  [{v['reason']}] {v['path']}")
        else:
            lines.append(f"  [{v['reason']}] {v['path']} (expected={v.get('expected_sha256')}, actual={v.get('actual_sha256')})")
    return "\n".join(lines)


def _render_lock_compare_text(data: dict[str, Any]) -> str:
    return f"{data['verdict']}: {data['reason']}"


def _render_lock_run_text(data: dict[str, Any]) -> str:
    status = "PASS" if data.get("ok") else "FAIL"
    return (
        f"Locked verifier {status}: exit_code={data.get('exit_code')}, "
        f"timed_out={data.get('timed_out')}, duration={data.get('duration_seconds')}s"
    )


def _render_lock_bench_text(data: dict[str, Any]) -> str:
    cmp_res = data.get("comparison", data)
    return (
        f"Interleaved bench ({data.get('order', 'abba')}, runs={data.get('runs')}): "
        f"{cmp_res.get('verdict')} — {cmp_res.get('reason', '')}"
    )


def _render_lock_check_all_text(data: dict[str, Any]) -> str:
    if data.get("ok"):
        return f"OK: checked {data.get('checked_count', 0)} verifier lock(s) (strict={data.get('strict', False)})."
    lines = [f"FAILED ({data.get('reason', 'lock_check_failed')}):"]
    for m in data.get("missing_locks", []):
        lines.append(f"  [missing_required_lock] {m}")
    for f in data.get("failed_locks", []):
        lines.append(f"  [failed_lock] {f.get('lockfile')}: {len(f.get('violations', []))} violation(s)")
    return "\n".join(lines)


def _render_experiment_diff_text(data: dict[str, Any]) -> str:
    return (
        f"Experiment {data.get('run_id')} ({data.get('metric')} {data.get('direction')}): "
        f"winner={data.get('winner')}, delta={data.get('delta')}"
    )


def _render_issue_validate_text(data: dict[str, Any]) -> str:
    if data["valid"]:
        return f"VALID ({data['format']}): {data['path']} (fingerprint={data['fingerprint']})"
    lines = [f"INVALID ({data['format']}): {data['path']}"]
    for err in data["errors"]:
        lines.append(f"  ERROR: {err}")
    return "\n".join(lines)


def _render_issue_budget_text(data: dict[str, Any]) -> str:
    return (
        f"{data['status']}: open={data['open_count']}/{data['max_open']} "
        f"(remaining={data['remaining']}, source={data['source']})"
    )


def _render_issue_claim_text(data: dict[str, Any]) -> str:
    if data["ok"]:
        c = data["claim"]
        return f"CLAIMED: {data['path']} by {c['claimed_by']} until {c['lease_expires_at']}"
    if data["status"] == "LEASE_HELD":
        c = data["claim"]
        return f"LEASE_HELD: {data['path']} held by {c['claimed_by']} until {c['lease_expires_at']}"
    return f"{data['status']}: {data['path']} ({len(data.get('pr_collisions', []))} open PR collision(s))"


def _render_issue_release_text(data: dict[str, Any]) -> str:
    if data["ok"]:
        extra = f" (pr_url={data['pr_url']})" if data.get("pr_url") else ""
        return f"RELEASED: {data['path']} by {data['worker']}{extra}"
    return f"{data['status']}: {data['path']}"


def _render_experiment_init_text(data: dict[str, Any]) -> str:
    lg = data["ledger"]
    return (
        f"Initialized experiment ledger {data['path']} "
        f"(run_id={data['run_id']}, metric={lg['metric']}, direction={lg['direction']})"
    )


def _render_experiment_record_text(data: dict[str, Any]) -> str:
    it = data["iteration"]
    return (
        f"Recorded iteration #{it['iteration']} (island={it['island']}, score={it['score']}, status={it['status']}): "
        f"best={data['best_score']}, streak={data['consecutive_non_improving']}, "
        f"escalation={data['recommended_escalation']}"
    )


def _render_experiment_status_text(data: dict[str, Any]) -> str:
    return (
        f"Experiment {data['run_id']} ({data['metric']} {data['direction']}): "
        f"iterations={data['total_iterations']}, best={data['best_score']} (iter #{data['best_iteration']}), "
        f"streak={data['consecutive_non_improving']}/{data['plateau_threshold']}, "
        f"plateau={data['plateau_triggered']}, escalation={data['recommended_escalation']}"
    )


def _render_status_text(data: dict[str, Any]) -> str:
    a = data["audits"]
    r = data["research"]
    lk = data["locks"]
    exp = data["experiments"]
    iss = data["issues"]
    lines = [
        f"Mallet status (repo={data['repo']}, state_dir={data['state_dir']})",
        f"  Audits:      {a['total_runs']} run(s), {a['unique_covered_files']}/{a['total_tracked_files']} live tracked file(s) up-to-date",
        f"  Research:    {r['entries']} entry(ies), {r['evidence_items']} evidence, {r['dead_ends_active']} active / {r['dead_ends_stale']} stale dead_ends",
        f"  Locks:       {lk['active_count']} active verifier lock(s)",
        f"  Experiments: {exp['active_count']} active ledger(s)",
        f"  Issues:      {iss['open_count']}/{iss['max_open']} ({iss['budget_status']})",
    ]
    for lens, info in a["by_lens"].items():
        lines.append(
            f"    - {lens}: {info['up_to_date_files']}/{info['total_tracked_files']} ({info['coverage_pct']}%), "
            f"{info['runs']} run(s), v{info['max_lens_version']}"
        )
    return "\n".join(lines)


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
