"""Command-line interface for mallet."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .ambition_policy import (
    AMBITION_PRESETS,
    VALID_STRATEGIES,
    explain_ambition_policy,
    remove_path_policy,
    resolve_ambition_policy,
    set_ambition_policy,
    set_path_policy,
)
from .autocritique import generate_autocritique_dossier
from .campaign import (
    VALID_BLAST_RADII,
    VALID_CAMPAIGN_STATUSES,
    VALID_IMPACT_TIERS,
    VALID_MILESTONE_STATUSES,
    add_milestone,
    close_campaign,
    get_campaign_status,
    init_campaign,
    list_campaigns,
    update_milestone,
)
from .doctor import run_doctor
from .experiment_ledger import (
    VALID_DIRECTIONS,
    VALID_ITERATION_STATUSES,
    get_experiment_status,
    init_experiment,
    record_experiment,
)
from .git_audit import GitError, VALID_SNAPSHOTS, compact_audits, init_repo, record_audit, scan_repo
from .issue_validator import check_issue_budget, claim_issue, release_issue, validate_issue
from .next_action import VALID_AMBITIONS, VALID_NEXT_MODES, compute_next_action
from .report import write_or_render_report
from .research_dedup import (
    VALID_DEAD_END_STATUSES,
    VALID_STATUSES,
    add_research_entry,
    check_research_file,
    check_stale_dead_ends,
    lookup_research,
    reindex_research,
    update_dead_end,
)
from .status import collect_status
from .verifier_guard import check_lock, compare_benchmarks, create_lock


def _emit(data: dict[str, Any], fmt: str, text_renderer: Any) -> None:
    if fmt == "json":
        print(json.dumps(data, indent=2))
    else:
        print(text_renderer(data))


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
    if data["candidate_areas"]:
        lines.append(f"\nCandidate Strategic AREAS ({len(data['candidate_areas'])}):")
        for idx, area in enumerate(data["candidate_areas"], 1):
            lines.append(f"  {idx}. [{area['impact_tier']}/{area['blast_radius']}] {area['title']}")
            lines.append(f"     Evidence: {area['evidence']}")
            lines.append(f"     North Star: {area['north_star']}")
            lines.append(f"     Init Cmd: {area['suggested_campaign_cmd']}")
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


def _add_common_state_args(p: argparse.ArgumentParser, include_repo: bool = True) -> None:
    if include_repo:
        p.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="External mallet state directory (overrides MALLET_STATE_DIR and <repo>/.mallet).",
    )
    p.add_argument("--format", choices=("text", "json"), default="text")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mallet",
        description="Zero-dependency hillclimbing provenance, dedup, and verification CLI.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--state-dir",
        dest="global_state_dir",
        type=Path,
        default=None,
        help="Global external mallet state directory (overrides MALLET_STATE_DIR and <repo>/.mallet).",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # mallet init
    p_init = subparsers.add_parser("init", help="Scaffold .mallet/ (or --state-dir) and default config.json.")
    p_init.add_argument(
        "--detect",
        action="store_true",
        help="Auto-detect repository stack, monorepo layout, CI/tests, and configure recommended lenses.",
    )
    p_init.add_argument(
        "--ambition",
        choices=VALID_AMBITIONS,
        default=None,
        help="Optional default ambition tier to persist in config.json (standard|high).",
    )
    p_init.add_argument(
        "--snapshot",
        choices=VALID_SNAPSHOTS,
        default="head",
        help="Snapshot mode for --detect file inspection: head (default) or worktree.",
    )
    _add_common_state_args(p_init)

    # mallet doctor
    p_doc = subparsers.add_parser("doctor", help="Run pre-flight environment readiness checks.")
    _add_common_state_args(p_doc)

    # mallet audit-compact
    p_cmp = subparsers.add_parser("audit-compact", help="Compact multiple per-lens audit manifests into one snapshot per lens_version.")
    p_cmp.add_argument("--lens", required=True, help="Audit lens to compact.")
    p_cmp.add_argument("--dry-run", action="store_true", help="Preview compaction without modifying files.")
    p_cmp.add_argument("--prune-deleted", action="store_true", help="Drop paths no longer present in HEAD.")
    _add_common_state_args(p_cmp)

    # mallet status
    p_status = subparsers.add_parser("status", help="Show cross-lens audit coverage, research, locks, experiments, and issue budget.")
    p_status.add_argument("--max-age-days", type=int, default=90, help="Stale dead-end age threshold (default: 90).")
    p_status.add_argument("--min-lens-version", type=int, default=None, help="Minimum lens_version required for up_to_date coverage.")
    p_status.add_argument("--snapshot", choices=VALID_SNAPSHOTS, default=None, help="Compare against HEAD or on-disk worktree.")
    p_status.add_argument("--forge-json", type=Path, default=None, help="JSON snapshot of live forge issues (`gh issue list --json`).")
    _add_common_state_args(p_status)

    # mallet report
    p_report = subparsers.add_parser("report", help="Generate a Markdown, standalone HTML, or JSON health/hillclimb report.")
    p_report.add_argument("--forge-json", type=Path, default=None, help="JSON snapshot of live forge issues.")
    p_report.add_argument("--prs-json", type=Path, default=None, help="JSON snapshot of live open PRs.")
    p_report.add_argument("--max-age-days", type=int, default=90)
    p_report.add_argument("--output", type=Path, default=None, help="Optional output file path.")
    p_report.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p_report.add_argument("--state-dir", type=Path, default=None, help="External mallet state directory.")
    p_report.add_argument("--format", choices=("markdown", "html", "json"), default="markdown")

    # mallet next
    p_next = subparsers.add_parser("next", help="Deterministically route the next bounded Ralph-mode action.")
    p_next.add_argument("--lens", default=None, help="Target audit lens (default: bug-audit).")
    p_next.add_argument("--lenses", default=None, help="Comma-separated lens rotation queue (e.g. bug-audit,security).")
    p_next.add_argument("--mode", choices=VALID_NEXT_MODES, default="hybrid")
    p_next.add_argument("--min-lens-version", type=int, default=None, help="Minimum lens_version required before files are considered up_to_date.")
    p_next.add_argument("--snapshot", choices=VALID_SNAPSHOTS, default=None, help="Evaluate against HEAD or on-disk worktree.")
    p_next.add_argument("--ambition", choices=VALID_AMBITIONS, default=None, help="Routing ambition tier (conservative|standard|high|moonshot).")
    p_next.add_argument("--strategy", choices=VALID_STRATEGIES, default=None, help="Orthogonal strategy profile (balanced|speed|hardening|modernize|cost).")
    p_next.add_argument("--path", dest="paths", action="append", default=None, help="Subtree prefix or glob (repeatable).")
    p_next.add_argument("--forge-json", type=Path, default=None, help="JSON snapshot of live forge issues.")
    p_next.add_argument("--prs-json", type=Path, default=None, help="JSON snapshot of live open PRs.")
    p_next.add_argument("--max-age-days", type=int, default=90)
    _add_common_state_args(p_next)

    # mallet scan
    p_scan = subparsers.add_parser("scan", help="Find unaudited, modified, renamed, or stale files for a lens.")
    p_scan.add_argument("--lens", required=True, help="Audit lens name (e.g., bug-audit, efficiency, security).")
    p_scan.add_argument("--limit", type=int, default=None, help="Maximum number of files to emit.")
    p_scan.add_argument(
        "--path",
        dest="paths",
        action="append",
        default=None,
        help="Restrict scan to a subtree prefix or glob (repeatable).",
    )
    p_scan.add_argument(
        "--history-depth",
        type=int,
        default=200,
        help="Max commits to inspect for Mallet-* trailers (0 skips git log walk; default: 200).",
    )
    p_scan.add_argument(
        "--min-lens-version",
        type=int,
        default=1,
        help="Re-queue files whose latest audit manifest has lens_version < N.",
    )
    p_scan.add_argument(
        "--snapshot",
        choices=VALID_SNAPSHOTS,
        default=None,
        help="Evaluate against HEAD (default) or on-disk worktree.",
    )
    p_scan.add_argument(
        "--include-up-to-date",
        action="store_true",
        help="Include up_to_date_files list in JSON output.",
    )
    _add_common_state_args(p_scan)

    # mallet record-audit
    p_rec = subparsers.add_parser(
        "record-audit",
        help="Write audits/<run-id>.json manifest and print Mallet-* git commit trailers.",
    )
    p_rec.add_argument("--lens", required=True, help="Audit lens name.")
    p_rec.add_argument("--files", nargs="+", required=True, help="Audited file paths.")
    p_rec.add_argument("--mode", choices=("pr", "issue", "hybrid", "note"), default="pr")
    p_rec.add_argument("--run-id", default=None, help="Explicit run ID (auto-generated if omitted).")
    p_rec.add_argument("--lens-version", type=int, default=1, help="Lens methodology version (default: 1).")
    p_rec.add_argument(
        "--scope-type",
        choices=("file", "subsystem"),
        default="file",
        help="Whether the audit covers individual files or cross-file subsystem boundaries.",
    )
    p_rec.add_argument("--scope", nargs="*", default=None, help="Optional scope globs/paths.")
    p_rec.add_argument("--summary", default=None, help="Optional findings summary.")
    p_rec.add_argument("--snapshot", choices=VALID_SNAPSHOTS, default=None, help="Hash files from HEAD (default) or on-disk worktree.")
    _add_common_state_args(p_rec)

    # mallet research
    p_res = subparsers.add_parser("research", help="Lookup, add/update, check, reindex, or check-stale research entries.")
    res_sub = p_res.add_subparsers(dest="research_cmd", required=True)

    p_res_lookup = res_sub.add_parser("lookup", help="Search research/ for prior findings, aliases, and dead ends.")
    p_res_lookup.add_argument("query", nargs="?", default="", help="Search query (empty or '*' lists all entries).")
    p_res_lookup.add_argument("--all", dest="list_all", action="store_true", help="Return all research entries.")
    p_res_lookup.add_argument("--tags", nargs="*", default=None, help="Optional applicability tags to match.")
    p_res_lookup.add_argument("--domain", default=None, help="Optional domain filter.")
    p_res_lookup.add_argument("--status", choices=VALID_STATUSES, default=None, help="Optional status filter.")
    p_res_lookup.add_argument("--dead-ends-only", action="store_true", help="Return only entries with >= 1 active dead_end.")
    p_res_lookup.add_argument("--limit", type=int, default=10)
    _add_common_state_args(p_res_lookup)

    p_res_add = res_sub.add_parser("add", help="Create or update a canonical domain/slug research entry.")
    p_res_add.add_argument("--id", required=True, dest="entry_id", help="Canonical ID in domain/slug format.")
    p_res_add.add_argument("--title", default=None, help="Short descriptive title (required for new entries).")
    p_res_add.add_argument("--summary", default=None, help="Concise technical summary.")
    p_res_add.add_argument("--tags", nargs="*", default=None, help="Applicability tags.")
    p_res_add.add_argument("--aliases", nargs="*", default=None, help="Synonym slugs or alternate terms.")
    p_res_add.add_argument("--status", choices=VALID_STATUSES, default=None)
    p_res_add.add_argument("--evidence", default=None, help="Append-only evidence item to record.")
    p_res_add.add_argument("--source", default=None, help="Source URL/paper/reference for the evidence.")
    p_res_add.add_argument("--dead-end", default=None, help="Failed approach to record in dead_ends[].")
    p_res_add.add_argument("--reason", default=None, help="Why the dead-end approach failed.")
    p_res_add.add_argument("--watch-files", nargs="*", default=None, help="Files whose changes invalidate the dead_end.")
    p_res_add.add_argument("--invalidated-when", default=None, help="Condition under which the dead_end becomes stale.")
    p_res_add.add_argument("--dead-end-status", choices=VALID_DEAD_END_STATUSES, default="active")
    p_res_add.add_argument("--commit", default=None, help="Associated commit SHA (tested_at_commit).")
    p_res_add.add_argument("--lens", default=None, help="Associated mallet lens.")
    p_res_add.add_argument("--supersedes", default=None, help="Canonical ID that this entry supersedes.")
    p_res_add.add_argument("--linked-issues", nargs="*", default=None)
    p_res_add.add_argument("--allow-similar", action="store_true", help="Override near-duplicate warning.")
    _add_common_state_args(p_res_add)

    p_res_check = res_sub.add_parser("check", help="Validate a research JSON file and check for duplicates.")
    p_res_check.add_argument("file", type=Path, help="Path to research JSON file.")
    _add_common_state_args(p_res_check)

    p_res_reindex = res_sub.add_parser("reindex", help="Deterministically rebuild research/INDEX.json from all entries.")
    _add_common_state_args(p_res_reindex)

    p_res_stale = res_sub.add_parser("check-stale", help="Check dead_ends[] for invalidated watched files or age.")
    p_res_stale.add_argument("--max-age-days", type=int, default=90)
    _add_common_state_args(p_res_stale)

    p_res_upd = res_sub.add_parser("update-dead-end", help="Transition a dead_end entry's status atomically.")
    p_res_upd.add_argument("entry_id", help="Canonical domain/slug research ID.")
    p_res_upd.add_argument("--index", type=int, required=True, help="Zero-based index in dead_ends[].")
    p_res_upd.add_argument("--status", choices=VALID_DEAD_END_STATUSES, required=True)
    p_res_upd.add_argument("--note", default=None, help="Optional rationale note.")
    _add_common_state_args(p_res_upd)

    # mallet verify-lock
    p_vl = subparsers.add_parser("verify-lock", help="Create, check, or statistically compare immutable verifiers.")
    vl_sub = p_vl.add_subparsers(dest="lock_cmd", required=True)

    p_vl_create = vl_sub.add_parser("create", help="Create a SHA-256 lockfile with optional mutable allowlist and env guards.")
    p_vl_create.add_argument("--run-id", required=True, help="Hillclimb run ID.")
    p_vl_create.add_argument("files", nargs="+", help="Files to lock.")
    p_vl_create.add_argument("--output", type=Path, default=None, help="Explicit output lockfile path.")
    p_vl_create.add_argument("--command", dest="verifier_command", default=None, help="Optional verifier command.")
    p_vl_create.add_argument("--metric-direction", choices=("maximize", "minimize"), default=None)
    p_vl_create.add_argument("--allow-mutable", nargs="*", default=None, help="Allowed mutable file globs.")
    p_vl_create.add_argument("--lock-env", nargs="*", default=None, help="Environment variable names to snapshot.")
    p_vl_create.add_argument("--allow-extra-args", action="store_true", help="Opt in to passing runtime --verifier-arg values in verify-lock run.")
    p_vl_create.add_argument("--allow-arg-prefix", dest="allowed_arg_prefixes", action="append", default=None, help="Restrict runtime --verifier-arg flags to allowed prefixes (repeatable).")
    p_vl_create.add_argument("--min-runs", type=int, default=None, help="stats_policy min_runs.")
    p_vl_create.add_argument("--min-effect-pct", type=float, default=None, help="stats_policy min_effect_pct.")
    _add_common_state_args(p_vl_create)

    p_vl_check = vl_sub.add_parser("check", help="Verify locked files, mutable allowlist, and env vars against a lockfile.")
    p_vl_check.add_argument("lockfile", type=Path, help="Path to lockfile JSON.")
    p_vl_check.add_argument(
        "--allow-missing-baseline",
        action="store_true",
        help="Allow check to proceed if baseline_commit is unreachable (shallow clone/rebase).",
    )
    _add_common_state_args(p_vl_check)

    p_vl_cmp = vl_sub.add_parser("compare", help="Compare baseline vs candidate benchmark JSON using median+MAD+IQR.")
    p_vl_cmp.add_argument("--baseline", type=Path, required=True, help="Baseline samples JSON file.")
    p_vl_cmp.add_argument("--candidate", type=Path, required=True, help="Candidate samples JSON file.")
    p_vl_cmp.add_argument("--min-runs", type=int, default=5, help="Minimum samples required per side (default: 5).")
    p_vl_cmp.add_argument("--min-effect-pct", type=float, default=2.0, help="Minimum median effect percent (default: 2.0).")
    p_vl_cmp.add_argument("--direction", choices=("minimize", "maximize"), default=None)
    p_vl_cmp.add_argument("--format", choices=("text", "json"), default="text")

    p_vl_run = vl_sub.add_parser("run", help="Atomically run pre-check, locked verifier command, and post-check.")
    p_vl_run.add_argument("lockfile", type=Path, help="Path to lockfile JSON.")
    p_vl_run.add_argument("--command", dest="verifier_command", default=None, help="Command (only used if lockfile has no stored command).")
    p_vl_run.add_argument("--verifier-arg", dest="verifier_args", action="append", default=None, help="Safe runtime argument appended to the locked verifier command (repeatable).")
    p_vl_run.add_argument("--timeout", type=int, default=300, help="Execution timeout in seconds (default: 300).")
    p_vl_run.add_argument("--allow-missing-baseline", action="store_true")
    p_vl_run.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p_vl_run.add_argument("--format", choices=("text", "json"), default="text")

    p_vl_bench = vl_sub.add_parser("bench", help="Run baseline vs candidate commands in interleaved ABBA/random order and compare.")
    p_vl_bench.add_argument("--baseline-cmd", required=True, help="Baseline benchmark command.")
    p_vl_bench.add_argument("--candidate-cmd", required=True, help="Candidate benchmark command.")
    p_vl_bench.add_argument("--runs", type=int, default=7, help="Paired trial count per side (default: 7).")
    p_vl_bench.add_argument("--order", choices=("abba", "random"), default="abba")
    p_vl_bench.add_argument("--baseline-out", type=Path, default=None, help="Optional JSON path to save baseline samples.")
    p_vl_bench.add_argument("--candidate-out", type=Path, default=None, help="Optional JSON path to save candidate samples.")
    p_vl_bench.add_argument("--min-effect-pct", type=float, default=2.0)
    p_vl_bench.add_argument("--direction", choices=("minimize", "maximize"), default="minimize")
    p_vl_bench.add_argument("--timeout", type=int, default=120, help="Per-trial command timeout in seconds (default: 120).")
    p_vl_bench.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p_vl_bench.add_argument("--format", choices=("text", "json"), default="text")

    p_vl_all = vl_sub.add_parser("check-all", help="Verify all (or required) lockfiles with optional strict enforcement.")
    p_vl_all.add_argument("--require-lock", dest="required_locks", action="append", default=None, help="Required lock run_id or filename (repeatable).")
    p_vl_all.add_argument("--strict", action="store_true", help="Fail if state_dir/locks is missing or 0 lockfiles exist.")
    p_vl_all.add_argument("--allow-missing-baseline", action="store_true")
    _add_common_state_args(p_vl_all)

    # mallet experiment
    p_exp = subparsers.add_parser("experiment", help="Manage persistent Ralph-mode experiment and island ledgers.")
    exp_sub = p_exp.add_subparsers(dest="exp_cmd", required=True)

    p_exp_init = exp_sub.add_parser("init", help="Initialize an experiment ledger for a continuous hillclimb run.")
    p_exp_init.add_argument("--run-id", required=True, help="Unique experiment run ID.")
    p_exp_init.add_argument("--metric", required=True, help="Target scalar metric name.")
    p_exp_init.add_argument("--direction", choices=VALID_DIRECTIONS, required=True)
    p_exp_init.add_argument("--plateau-threshold", type=int, default=None, help="Consecutive non-improving iterations before plateau (defaults to ambition policy or 5).")
    p_exp_init.add_argument("--island", default="main", help="Initial island branch name (default: main).")
    _add_common_state_args(p_exp_init)

    p_exp_rec = exp_sub.add_parser("record", help="Record an iteration outcome in an experiment ledger.")
    p_exp_rec.add_argument("--run-id", required=True, help="Experiment run ID.")
    p_exp_rec.add_argument("--score", type=float, required=True, help="Measured scalar score.")
    p_exp_rec.add_argument("--status", choices=VALID_ITERATION_STATUSES, required=True)
    p_exp_rec.add_argument("--commit", default=None, help="Associated commit SHA (defaults to HEAD).")
    p_exp_rec.add_argument("--island", default=None, help="Island branch name.")
    p_exp_rec.add_argument("--parent-iteration", type=int, default=None, help="Parent iteration number.")
    p_exp_rec.add_argument("--hypothesis", default=None, help="Short hypothesis tested in this iteration.")
    p_exp_rec.add_argument("--notes", default=None, help="Additional notes.")
    _add_common_state_args(p_exp_rec)

    p_exp_st = exp_sub.add_parser("status", help="Inspect current best score, streak, plateau, and islands.")
    p_exp_st.add_argument("--run-id", required=True, help="Experiment run ID.")
    _add_common_state_args(p_exp_st)

    p_exp_close = exp_sub.add_parser("close", help="Mark an experiment ledger as completed or archived.")
    p_exp_close.add_argument("run_id_pos", nargs="?", default=None, help="Experiment run ID (positional, optional if --run-id is used).")
    p_exp_close.add_argument("--run-id", dest="run_id_opt", default=None, help="Experiment run ID to close.")
    p_exp_close.add_argument("--status", choices=("completed", "archived"), default="completed")
    p_exp_close.add_argument("--reason", default=None, help="Optional close rationale.")
    _add_common_state_args(p_exp_close)

    p_exp_list = exp_sub.add_parser("list", help="List experiment ledgers with optional lifecycle status filter.")
    p_exp_list.add_argument("--status", choices=("active", "completed", "archived"), default=None, help="Filter by lifecycle status.")
    _add_common_state_args(p_exp_list)

    p_exp_sum = exp_sub.add_parser("summary", help="Export a PR/CI-ready per-island leaderboard summary for an experiment.")
    p_exp_sum.add_argument("--run-id", required=True, help="Experiment run ID.")
    p_exp_sum.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p_exp_sum.add_argument("--state-dir", type=Path, default=None, help="External mallet state directory.")
    p_exp_sum.add_argument("--format", choices=("markdown", "text", "json"), default="markdown")

    p_exp_diff = exp_sub.add_parser("diff", help="Compare two islands within an experiment ledger.")
    p_exp_diff.add_argument("--run-id", required=True, help="Experiment run ID.")
    p_exp_diff.add_argument("--island-a", required=True, help="First island name.")
    p_exp_diff.add_argument("--island-b", required=True, help="Second island name.")
    _add_common_state_args(p_exp_diff)

    # mallet campaign
    p_camp = subparsers.add_parser("campaign", help="Manage high-ambition multi-milestone campaigns from strategic AREAS.")
    camp_sub = p_camp.add_subparsers(dest="camp_cmd", required=True)

    p_camp_init = camp_sub.add_parser("init", help="Initialize a new strategic campaign.")
    p_camp_init.add_argument("--campaign-id", required=True, help="Unique campaign ID.")
    p_camp_init.add_argument("--title", required=True, help="Campaign title.")
    p_camp_init.add_argument("--area", required=True, help="Strategic AREA this campaign addresses.")
    p_camp_init.add_argument("--north-star", required=True, help="Measurable north-star target outcome.")
    p_camp_init.add_argument("--impact-tier", choices=VALID_IMPACT_TIERS, default="major")
    p_camp_init.add_argument("--blast-radius", choices=VALID_BLAST_RADII, default="subsystem")
    p_camp_init.add_argument("--lenses", nargs="*", default=None, help="Planned lenses for this campaign.")
    p_camp_init.add_argument("--target-paths", nargs="*", default=None, help="Target repo paths/subsystems.")
    _add_common_state_args(p_camp_init)

    p_camp_add = camp_sub.add_parser("add-milestone", help="Append a milestone to an active campaign.")
    p_camp_add.add_argument("--campaign-id", required=True, help="Campaign ID.")
    p_camp_add.add_argument("--title", required=True, help="Milestone title.")
    p_camp_add.add_argument("--lens", required=True, help="Mallet lens executing this milestone.")
    p_camp_add.add_argument("--verify-cmd", default=None, help="Objective verification command.")
    p_camp_add.add_argument("--issue-ref", default=None, help="Linked issue path or URL.")
    p_camp_add.add_argument("--status", choices=VALID_MILESTONE_STATUSES, default="pending")
    _add_common_state_args(p_camp_add)

    p_camp_upd = camp_sub.add_parser("update-milestone", help="Update a milestone's status, PR URL, or outcome.")
    p_camp_upd.add_argument("--campaign-id", required=True, help="Campaign ID.")
    p_camp_upd.add_argument("--index", type=int, required=True, help="Zero-based milestone index.")
    p_camp_upd.add_argument("--status", choices=VALID_MILESTONE_STATUSES, required=True)
    p_camp_upd.add_argument("--pr-url", default=None, help="PR URL implementing the milestone.")
    p_camp_upd.add_argument("--outcome", default=None, help="Measured outcome summary.")
    _add_common_state_args(p_camp_upd)

    p_camp_st = camp_sub.add_parser("status", help="Inspect a campaign's progress and next pending milestone.")
    p_camp_st.add_argument("--campaign-id", required=True, help="Campaign ID.")
    _add_common_state_args(p_camp_st)

    p_camp_ls = camp_sub.add_parser("list", help="List campaigns with optional lifecycle status filter.")
    p_camp_ls.add_argument("--status", choices=VALID_CAMPAIGN_STATUSES, default=None)
    _add_common_state_args(p_camp_ls)

    p_camp_cl = camp_sub.add_parser("close", help="Mark a campaign as completed or archived.")
    p_camp_cl.add_argument("--campaign-id", required=True, help="Campaign ID.")
    p_camp_cl.add_argument("--status", choices=("completed", "archived"), default="completed")
    p_camp_cl.add_argument("--reason", default=None, help="Close rationale.")
    _add_common_state_args(p_camp_cl)

    # mallet issue
    p_iss = subparsers.add_parser("issue", help="Validate issues, check budgets, and manage multiplayer claim leases.")
    iss_sub = p_iss.add_subparsers(dest="issue_cmd", required=True)

    p_iss_val = iss_sub.add_parser("validate", help="Validate issue fields, fingerprint, semantic overlap, and open-PR collisions.")
    p_iss_val.add_argument("issue_file", type=Path, help="Path to issue .md or .json file.")
    p_iss_val.add_argument("--issues-dir", type=Path, default=None, help="Directory of existing issues to check.")
    p_iss_val.add_argument("--forge-json", type=Path, default=None, help="JSON snapshot of live forge issues (`gh issue list --json`).")
    p_iss_val.add_argument("--prs-json", type=Path, default=None, help="JSON snapshot of live open PRs (`gh pr list --json`).")
    p_iss_val.add_argument("--min-impact", choices=VALID_IMPACT_TIERS, default=None, help="Minimum required impact_tier (anti-triviality floor).")
    _add_common_state_args(p_iss_val)

    p_iss_budget = iss_sub.add_parser("budget-check", help="Check whether open issue count has reached max_open cap.")
    p_iss_budget.add_argument("--max-open", type=int, default=None, help="Maximum allowed open issues (default from config: 15).")
    p_iss_budget.add_argument("--open-count", type=int, default=None, help="Explicit current open issue count.")
    p_iss_budget.add_argument("--issues-dir", type=Path, default=None, help="Directory to count open issues in.")
    p_iss_budget.add_argument("--forge-json", type=Path, default=None, help="JSON snapshot of live forge issues (`gh issue list --json`).")
    _add_common_state_args(p_iss_budget)

    p_iss_claim = iss_sub.add_parser("claim", help="Atomically claim a JSON issue with a timed lease and open-PR collision check.")
    p_iss_claim.add_argument("issue_file", type=Path, help="Path to issue .json file.")
    p_iss_claim.add_argument("--worker", required=True, help="Worker / agent identifier.")
    p_iss_claim.add_argument("--lease-minutes", type=int, default=60, help="Lease TTL in minutes (default: 60).")
    p_iss_claim.add_argument("--prs-json", type=Path, default=None, help="JSON snapshot of live open PRs (`gh pr list --json`).")
    p_iss_claim.add_argument("--force-expired", action="store_true", help="Override an existing lease.")
    _add_common_state_args(p_iss_claim)

    p_iss_rel = iss_sub.add_parser("release", help="Release a claimed JSON issue lease and optionally record pr_url.")
    p_iss_rel.add_argument("issue_file", type=Path, help="Path to issue .json file.")
    p_iss_rel.add_argument("--worker", required=True, help="Worker / agent identifier holding the lease.")
    p_iss_rel.add_argument("--pr-url", default=None, help="Optional PR URL implementing this issue.")
    _add_common_state_args(p_iss_rel)

    p_iss_list = iss_sub.add_parser("list", help="List local and forge issues grouped by claim/lease queue state.")
    p_iss_list.add_argument("--forge-json", type=Path, default=None, help="JSON snapshot of live forge issues.")
    p_iss_list.add_argument("--prs-json", type=Path, default=None, help="JSON snapshot of live open PRs.")
    _add_common_state_args(p_iss_list)

    p_iss_create = iss_sub.add_parser("create", help="Deterministically scaffold a schema-valid multiplayer issue with fingerprint.")
    p_iss_create.add_argument("--lens", required=True, help="Audit lens name.")
    p_iss_create.add_argument("--title", required=True, help="Concise issue title.")
    p_iss_create.add_argument("--scope", nargs="+", required=True, help="Repo-relative scope file paths.")
    p_iss_create.add_argument("--evidence", required=True, help="Concrete evidence or reproduction trace.")
    p_iss_create.add_argument("--acceptance", required=True, help="Acceptance criteria.")
    p_iss_create.add_argument("--verify-cmd", required=True, help="Verification command.")
    p_iss_create.add_argument("--priority", choices=("P0", "P1", "P2", "P3"), default="P1")
    p_iss_create.add_argument("--impact-tier", choices=VALID_IMPACT_TIERS, default=None, help="Expected impact tier (breakthrough|major|incremental).")
    p_iss_create.add_argument("--blast-radius", choices=VALID_BLAST_RADII, default=None, help="Expected blast radius (repo|subsystem|file).")
    p_iss_create.add_argument("--expected-reward", default=None, help="Quantified expected reward.")
    p_iss_create.add_argument("--campaign-id", default=None, help="Linked campaign ID.")
    p_iss_create.add_argument("--min-impact", choices=VALID_IMPACT_TIERS, default=None, help="Minimum required impact_tier (anti-triviality floor).")
    p_iss_create.add_argument("--evidence-type", default="repro_test")
    p_iss_create.add_argument("--out-of-scope", default=None, help="Explicit out-of-scope note.")
    p_iss_create.add_argument("--output", type=Path, default=None, help="Explicit output file path.")
    p_iss_create.add_argument("--ignore-budget", action="store_true", help="Bypass max_open_issues budget cap.")
    p_iss_create.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    p_iss_create.add_argument("--state-dir", type=Path, default=None, help="External mallet state directory.")
    p_iss_create.add_argument("--format", choices=("json", "markdown"), default="json")

    p_auto = subparsers.add_parser(
        "autocritique",
        help="Profile repository structure, hotspots, co-change coupling, and generate 3-5 strategic AREAS.",
    )
    p_auto.add_argument(
        "--snapshot",
        choices=VALID_SNAPSHOTS,
        default="head",
        help="Snapshot mode for file discovery: head (default) or worktree.",
    )
    p_auto.add_argument(
        "--path",
        action="append",
        default=[],
        help="Limit strategic dossier to a repo-relative path prefix or glob (repeatable).",
    )
    p_auto.add_argument(
        "--max-areas",
        type=int,
        default=5,
        help="Maximum candidate strategic AREAS to return (default: 5).",
    )
    p_auto.add_argument(
        "--ambition",
        choices=VALID_AMBITIONS,
        default=None,
        help="Override ambition tier for AREA filtering (conservative|standard|high|moonshot).",
    )
    p_auto.add_argument(
        "--strategy",
        choices=VALID_STRATEGIES,
        default=None,
        help="Override strategy profile for AREA ranking (balanced|speed|hardening|modernize|cost).",
    )
    _add_common_state_args(p_auto)

    # mallet ambition
    p_amb = subparsers.add_parser(
        "ambition",
        help="Inspect or configure mechanical ambition tiers, strategies, risk envelopes, and per-path policy overlays.",
    )
    amb_sub = p_amb.add_subparsers(dest="amb_cmd", required=True)

    p_amb_show = amb_sub.add_parser("show", help="Show resolved effective ambition policy and all 4 tier presets.")
    p_amb_show.add_argument("--ambition", choices=VALID_AMBITIONS, default=None, help="Preview a specific tier preset.")
    p_amb_show.add_argument("--strategy", choices=VALID_STRATEGIES, default=None, help="Preview a specific strategy profile.")
    p_amb_show.add_argument("--path", action="append", default=[], help="Preview effective policy for a path selector.")
    _add_common_state_args(p_amb_show)

    p_amb_explain = amb_sub.add_parser("explain", help="Explain effective policy provenance (preset -> repo -> path overlay -> CLI).")
    p_amb_explain.add_argument("--ambition", choices=VALID_AMBITIONS, default=None, help="Preview a specific tier preset.")
    p_amb_explain.add_argument("--strategy", choices=VALID_STRATEGIES, default=None, help="Preview a specific strategy profile.")
    p_amb_explain.add_argument("--path", action="append", default=[], help="Path selector(s) to evaluate path_policies against.")
    _add_common_state_args(p_amb_explain)

    def _parse_bool_flag(val: str) -> bool:
        low = val.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
        raise argparse.ArgumentTypeError(f"Expected true|false, got {val!r}")

    def _add_policy_knob_args(target_parser: argparse.ArgumentParser) -> None:
        target_parser.add_argument("--tier", choices=VALID_AMBITIONS, default=None, help="Ambition tier preset.")
        target_parser.add_argument("--strategy", choices=VALID_STRATEGIES, default=None, help="Orthogonal strategy profile.")
        target_parser.add_argument("--min-impact", choices=VALID_IMPACT_TIERS, default=None, help="Minimum impact_tier gate.")
        target_parser.add_argument("--min-blast-radius", choices=VALID_BLAST_RADII, default=None, help="Minimum blast_radius gate.")
        target_parser.add_argument("--require-campaign", type=_parse_bool_flag, default=None, help="Force campaign/autocritique before file scans (true|false).")
        target_parser.add_argument("--require-quantified-north-star", type=_parse_bool_flag, default=None, help="Require numeric/comparative/zero north_star in campaign init (true|false).")
        target_parser.add_argument("--allow-breaking-refactor", type=_parse_bool_flag, default=None, help="Allow breaking architectural refactors in autocritique (true|false).")
        target_parser.add_argument("--allow-public-api-break", type=_parse_bool_flag, default=None, help="Allow public API breaking changes (true|false).")
        target_parser.add_argument("--allow-schema-migration", type=_parse_bool_flag, default=None, help="Allow DB/schema migrations (true|false).")
        target_parser.add_argument("--allow-new-dependencies", type=_parse_bool_flag, default=None, help="Allow introducing new third-party dependencies (true|false).")
        target_parser.add_argument("--max-files-per-pr", type=int, default=None, help="Max files modified per PR iteration.")
        target_parser.add_argument("--required-gates", nargs="+", default=None, help="Required verification gates (e.g. tests verify_lock benchmark_delta).")
        target_parser.add_argument("--min-churn", type=int, default=None, help="Skip never_audited files below this 90d commit churn count.")
        target_parser.add_argument("--min-file-loc", type=int, default=None, help="Minimum LOC threshold for strategic profiling.")
        target_parser.add_argument("--prioritize-lenses", nargs="+", default=None, help="Ordered default lens priority queue.")
        target_parser.add_argument("--plateau-escalation-after", type=int, default=None, help="Consecutive flat iterations before plateau escalation.")
        target_parser.add_argument("--max-consecutive-incremental", type=int, default=None, help="Auto-ratchet to autocritique after N consecutive file-level audits.")

    p_amb_set = amb_sub.add_parser("set", help="Set default ambition tier and/or custom mechanical policy overrides.")
    _add_policy_knob_args(p_amb_set)
    p_amb_set.add_argument("--reset-overrides", action="store_true", help="Clear custom overrides and use the tier preset cleanly.")
    _add_common_state_args(p_amb_set)

    p_amb_set_path = amb_sub.add_parser("set-path", help="Configure a glob-keyed per-path policy overlay (e.g. packages/billing/**).")
    p_amb_set_path.add_argument("pattern", help="Repo-relative glob or directory prefix (e.g. packages/billing/**).")
    _add_policy_knob_args(p_amb_set_path)
    _add_common_state_args(p_amb_set_path)

    p_amb_rm_path = amb_sub.add_parser("rm-path", help="Remove a glob-keyed per-path policy overlay.")
    p_amb_rm_path.add_argument("pattern", help="Exact glob pattern previously registered with set-path.")
    _add_common_state_args(p_amb_rm_path)

    return parser


def _resolve_arg_state_dir(args: argparse.Namespace) -> Path | None:
    sub_sd = getattr(args, "state_dir", None)
    if sub_sd is not None:
        return sub_sd
    return getattr(args, "global_state_dir", None)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    state_dir = _resolve_arg_state_dir(args)

    try:
        if args.command == "init":
            res = init_repo(
                repo=args.repo,
                state_dir=state_dir,
                detect=args.detect,
                ambition=args.ambition,
                snapshot=args.snapshot,
            )
            _emit(res, args.format, _render_init_text)
            return 0

        if args.command == "doctor":
            res = run_doctor(repo=args.repo, state_dir=state_dir)
            _emit(res, args.format, _render_doctor_text)
            return 0 if res["ok"] else 1

        if args.command == "autocritique":
            res = generate_autocritique_dossier(
                repo=args.repo,
                state_dir=state_dir,
                snapshot=args.snapshot,
                paths=args.path or None,
                max_areas=args.max_areas,
                ambition=args.ambition,
                strategy=args.strategy,
            )
            _emit(res, args.format, _render_autocritique_text)
            return 0

        if args.command == "ambition":
            from .git_audit import load_config, resolve_repo_root, resolve_state_dir

            if args.amb_cmd in ("show", "explain"):
                root = resolve_repo_root(args.repo, require_git=False)
                resolved_state = resolve_state_dir(root, state_dir)
                cfg = load_config(root, state_dir=resolved_state)
                explained = explain_ambition_policy(
                    cfg,
                    cli_ambition=args.ambition,
                    cli_strategy=args.strategy,
                    paths=args.path or None,
                )
                res = {
                    "repo": str(root),
                    "state_dir": str(resolved_state),
                    "default_ambition": cfg.get("default_ambition", "standard"),
                    "overrides": cfg.get("ambition_policy") or {},
                    "path_policies": cfg.get("path_policies") or {},
                    "matched_path_policy": explained["matched_path_policy"],
                    "effective_policy": explained["effective_policy"],
                    "sources": explained["sources"],
                }
                if args.amb_cmd == "show":
                    res["presets"] = AMBITION_PRESETS
                _emit(res, args.format, _render_ambition_text)
                return 0

            if args.amb_cmd == "set":
                res = set_ambition_policy(
                    repo=args.repo,
                    state_dir=state_dir,
                    tier=args.tier,
                    strategy=args.strategy,
                    min_impact_tier=args.min_impact,
                    min_blast_radius=args.min_blast_radius,
                    require_campaign=args.require_campaign,
                    require_quantified_north_star=args.require_quantified_north_star,
                    allow_breaking_refactor=args.allow_breaking_refactor,
                    allow_public_api_break=args.allow_public_api_break,
                    allow_schema_migration=args.allow_schema_migration,
                    allow_new_dependencies=args.allow_new_dependencies,
                    max_files_per_pr=args.max_files_per_pr,
                    required_gates=args.required_gates,
                    min_churn_90d=args.min_churn,
                    min_file_loc=args.min_file_loc,
                    prioritize_lenses=args.prioritize_lenses,
                    plateau_escalation_after=args.plateau_escalation_after,
                    max_consecutive_incremental=args.max_consecutive_incremental,
                    reset_overrides=args.reset_overrides,
                )
                _emit(res, args.format, _render_ambition_text)
                return 0

            if args.amb_cmd == "set-path":
                res = set_path_policy(
                    pattern=args.pattern,
                    repo=args.repo,
                    state_dir=state_dir,
                    tier=args.tier,
                    strategy=args.strategy,
                    min_impact_tier=args.min_impact,
                    min_blast_radius=args.min_blast_radius,
                    require_campaign=args.require_campaign,
                    require_quantified_north_star=args.require_quantified_north_star,
                    allow_breaking_refactor=args.allow_breaking_refactor,
                    allow_public_api_break=args.allow_public_api_break,
                    allow_schema_migration=args.allow_schema_migration,
                    allow_new_dependencies=args.allow_new_dependencies,
                    max_files_per_pr=args.max_files_per_pr,
                    required_gates=args.required_gates,
                    min_churn_90d=args.min_churn,
                    min_file_loc=args.min_file_loc,
                    prioritize_lenses=args.prioritize_lenses,
                    plateau_escalation_after=args.plateau_escalation_after,
                    max_consecutive_incremental=args.max_consecutive_incremental,
                )
                _emit(res, args.format, _render_ambition_text)
                return 0

            if args.amb_cmd == "rm-path":
                res = remove_path_policy(
                    pattern=args.pattern,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_ambition_text)
                return 0

        if args.command == "audit-compact":
            res = compact_audits(
                repo=args.repo,
                lens=args.lens,
                state_dir=state_dir,
                dry_run=args.dry_run,
                prune_deleted=args.prune_deleted,
            )
            _emit(res, args.format, _render_audit_compact_text)
            return 0

        if args.command == "status":
            res = collect_status(
                repo=args.repo,
                state_dir=state_dir,
                max_age_days=args.max_age_days,
                forge_json=args.forge_json,
                min_lens_version=args.min_lens_version,
                snapshot=args.snapshot,
            )
            _emit(res, args.format, _render_status_text)
            return 0

        if args.command == "report":
            _data, rendered = write_or_render_report(
                fmt=args.format,
                output=args.output,
                repo=args.repo,
                state_dir=state_dir,
                forge_json=args.forge_json,
                prs_json=args.prs_json,
                max_age_days=args.max_age_days,
            )
            if args.output is not None:
                print(f"Wrote {args.format} report to {args.output}")
            else:
                print(rendered, end="")
            return 0

        if args.command == "next":
            res = compute_next_action(
                lens=args.lens,
                lenses=args.lenses,
                mode=args.mode,
                paths=args.paths,
                forge_json=args.forge_json,
                prs_json=args.prs_json,
                repo=args.repo,
                state_dir=state_dir,
                max_age_days=args.max_age_days,
                min_lens_version=args.min_lens_version,
                snapshot=args.snapshot,
                ambition=args.ambition,
                strategy=args.strategy,
            )
            _emit(res, args.format, _render_next_text)
            return 0

        if args.command == "scan":
            res = scan_repo(
                repo=args.repo,
                lens=args.lens,
                limit=args.limit,
                include_up_to_date=args.include_up_to_date,
                min_lens_version=args.min_lens_version,
                state_dir=state_dir,
                paths=args.paths,
                history_depth=args.history_depth,
                snapshot=args.snapshot,
            )
            _emit(res, args.format, _render_scan_text)
            return 0

        if args.command == "record-audit":
            res = record_audit(
                repo=args.repo,
                lens=args.lens,
                files=args.files,
                mode=args.mode,
                run_id=args.run_id,
                scope=args.scope,
                findings_summary=args.summary,
                lens_version=args.lens_version,
                scope_type=args.scope_type,
                state_dir=state_dir,
                snapshot=args.snapshot,
            )
            _emit(res, args.format, _render_record_audit_text)
            return 0

        if args.command == "research":
            if args.research_cmd == "lookup":
                kwargs: dict[str, Any] = {
                    "query": args.query,
                    "repo": args.repo,
                    "tags": args.tags,
                    "limit": args.limit,
                    "state_dir": state_dir,
                    "list_all": args.list_all,
                }
                if args.domain is not None:
                    kwargs["domain"] = args.domain
                if args.status is not None:
                    kwargs["status"] = args.status
                if args.dead_ends_only:
                    kwargs["dead_ends_only"] = True
                res = lookup_research(**kwargs)
                _emit(res, args.format, _render_research_lookup_text)
                return 0

            if args.research_cmd == "add":
                res = add_research_entry(
                    entry_id=args.entry_id,
                    repo=args.repo,
                    title=args.title,
                    summary=args.summary,
                    tags=args.tags,
                    aliases=args.aliases,
                    status=args.status,
                    evidence=args.evidence,
                    source=args.source,
                    commit_sha=args.commit,
                    dead_end=args.dead_end,
                    dead_end_reason=args.reason,
                    watch_files=args.watch_files,
                    invalidated_when=args.invalidated_when,
                    dead_end_status=args.dead_end_status,
                    lens=args.lens,
                    supersedes=args.supersedes,
                    linked_issues=args.linked_issues,
                    allow_similar=args.allow_similar,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_research_add_text)
                return 0 if res["ok"] else 2

            if args.research_cmd == "check":
                res = check_research_file(file_path=args.file, repo=args.repo, state_dir=state_dir)
                _emit(res, args.format, _render_research_check_text)
                return 0 if res["ok"] else 1

            if args.research_cmd == "reindex":
                res = reindex_research(repo=args.repo, state_dir=state_dir)
                _emit(res, args.format, _render_research_reindex_text)
                return 0

            if args.research_cmd == "check-stale":
                res = check_stale_dead_ends(
                    repo=args.repo,
                    max_age_days=args.max_age_days,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_research_stale_text)
                return 0 if res["ok"] else 2

            if args.research_cmd == "update-dead-end":
                res = update_dead_end(
                    entry_id=args.entry_id,
                    index=args.index,
                    status=args.status,
                    note=args.note,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_research_update_dead_end_text)
                return 0

        if args.command == "verify-lock":
            if args.lock_cmd == "create":
                create_lock_kwargs: dict[str, Any] = {
                    "run_id": args.run_id,
                    "files": args.files,
                    "repo": args.repo,
                    "output": args.output,
                    "command": args.verifier_command,
                    "metric_direction": args.metric_direction,
                    "allow_mutable": args.allow_mutable,
                    "lock_env": args.lock_env,
                    "min_runs": args.min_runs,
                    "min_effect_pct": args.min_effect_pct,
                    "state_dir": state_dir,
                }
                if args.allow_extra_args:
                    create_lock_kwargs["allow_extra_args"] = True
                if args.allowed_arg_prefixes:
                    create_lock_kwargs["allowed_arg_prefixes"] = args.allowed_arg_prefixes
                res = create_lock(**create_lock_kwargs)
                _emit(res, args.format, _render_lock_create_text)
                return 0

            if args.lock_cmd == "check":
                res = check_lock(
                    lockfile=args.lockfile,
                    repo=args.repo,
                    allow_missing_baseline=args.allow_missing_baseline,
                )
                _emit(res, args.format, _render_lock_check_text)
                return 0 if res["ok"] else 2

            if args.lock_cmd == "compare":
                res = compare_benchmarks(
                    baseline_path=args.baseline,
                    candidate_path=args.candidate,
                    min_runs=args.min_runs,
                    min_effect_pct=args.min_effect_pct,
                    direction=args.direction,
                )
                _emit(res, args.format, _render_lock_compare_text)
                return 0 if res["ok"] else 2

            if args.lock_cmd == "run":
                from .verifier_guard import run_locked_verifier

                run_kwargs: dict[str, Any] = {
                    "lockfile": args.lockfile,
                    "command": args.verifier_command,
                    "repo": args.repo,
                    "timeout": args.timeout,
                    "allow_missing_baseline": args.allow_missing_baseline,
                }
                if args.verifier_args:
                    run_kwargs["extra_args"] = args.verifier_args
                res = run_locked_verifier(**run_kwargs)
                _emit(res, args.format, _render_lock_run_text)
                return 0 if res.get("ok") else 2

            if args.lock_cmd == "bench":
                from .benchmark_harness import run_interleaved_bench

                res = run_interleaved_bench(
                    baseline_cmd=args.baseline_cmd,
                    candidate_cmd=args.candidate_cmd,
                    runs=args.runs,
                    order=args.order,
                    baseline_out=args.baseline_out,
                    candidate_out=args.candidate_out,
                    min_effect_pct=args.min_effect_pct,
                    direction=args.direction,
                    repo=args.repo,
                    timeout=args.timeout,
                )
                _emit(res, args.format, _render_lock_bench_text)
                return 0 if res.get("ok") else 2

            if args.lock_cmd == "check-all":
                from .verifier_guard import check_all_locks

                res = check_all_locks(
                    repo=args.repo,
                    state_dir=state_dir,
                    required_locks=args.required_locks,
                    strict=args.strict,
                    allow_missing_baseline=args.allow_missing_baseline,
                )
                _emit(res, args.format, _render_lock_check_all_text)
                return 0 if res.get("ok") else 2

        if args.command == "experiment":
            if args.exp_cmd == "init":
                res = init_experiment(
                    run_id=args.run_id,
                    metric=args.metric,
                    direction=args.direction,
                    plateau_threshold=args.plateau_threshold,
                    island=args.island,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_experiment_init_text)
                return 0

            if args.exp_cmd == "record":
                res = record_experiment(
                    run_id=args.run_id,
                    score=args.score,
                    status=args.status,
                    commit_sha=args.commit,
                    island=args.island,
                    parent_iteration=args.parent_iteration,
                    hypothesis=args.hypothesis,
                    notes=args.notes,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_experiment_record_text)
                return 0

            if args.exp_cmd == "status":
                res = get_experiment_status(
                    run_id=args.run_id,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_experiment_status_text)
                return 0

            if args.exp_cmd == "close":
                from .experiment_ledger import close_experiment

                resolved_run_id = args.run_id_opt or args.run_id_pos
                if not resolved_run_id:
                    raise ValueError("experiment close requires --run-id <id> (or positional <run_id>).")
                res = close_experiment(
                    run_id=resolved_run_id,
                    status=args.status,
                    reason=args.reason,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_experiment_close_text)
                return 0

            if args.exp_cmd == "list":
                import inspect
                from .experiment_ledger import list_experiments

                sig = inspect.signature(list_experiments)
                if "status_filter" in sig.parameters:
                    runs = list_experiments(repo=args.repo, state_dir=state_dir, status_filter=args.status)
                else:
                    runs = list_experiments(repo=args.repo, state_dir=state_dir)
                    if args.status is not None:
                        runs = [e for e in runs if str(e.get("status", "active")) == args.status]
                res = {"count": len(runs), "status_filter": args.status, "experiments": runs}
                _emit(res, args.format, _render_experiment_list_text)
                return 0

            if args.exp_cmd == "summary":
                from .experiment_ledger import summarize_experiment

                res = summarize_experiment(
                    run_id=args.run_id,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                if args.format == "json":
                    print(json.dumps(res, indent=2))
                else:
                    print(res.get("markdown", ""))
                return 0

            if args.exp_cmd == "diff":
                from .experiment_ledger import compare_islands

                res = compare_islands(
                    run_id=args.run_id,
                    island_a=args.island_a,
                    island_b=args.island_b,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_experiment_diff_text)
                return 0

        if args.command == "campaign":
            if args.camp_cmd == "init":
                res = init_campaign(
                    campaign_id=args.campaign_id,
                    title=args.title,
                    area=args.area,
                    north_star=args.north_star,
                    impact_tier=args.impact_tier,
                    blast_radius=args.blast_radius,
                    lenses=args.lenses,
                    target_paths=args.target_paths,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_campaign_text)
                return 0

            if args.camp_cmd == "add-milestone":
                res = add_milestone(
                    campaign_id=args.campaign_id,
                    title=args.title,
                    lens=args.lens,
                    verify_cmd=args.verify_cmd,
                    issue_ref=args.issue_ref,
                    status=args.status,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_campaign_text)
                return 0

            if args.camp_cmd == "update-milestone":
                res = update_milestone(
                    campaign_id=args.campaign_id,
                    index=args.index,
                    status=args.status,
                    pr_url=args.pr_url,
                    outcome=args.outcome,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_campaign_text)
                return 0

            if args.camp_cmd == "status":
                res = get_campaign_status(
                    campaign_id=args.campaign_id,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_campaign_text)
                return 0

            if args.camp_cmd == "list":
                runs = list_campaigns(repo=args.repo, state_dir=state_dir, status_filter=args.status)
                res = {"count": len(runs), "status_filter": args.status, "campaigns": runs}
                _emit(res, args.format, _render_campaign_text)
                return 0

            if args.camp_cmd == "close":
                res = close_campaign(
                    campaign_id=args.campaign_id,
                    status=args.status,
                    reason=args.reason,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_campaign_text)
                return 0

        if args.command == "issue":
            if args.issue_cmd == "validate":
                val_kwargs: dict[str, Any] = {
                    "issue_file": args.issue_file,
                    "repo": args.repo,
                    "issues_dir": args.issues_dir,
                    "state_dir": state_dir,
                    "forge_json": args.forge_json,
                    "prs_json": args.prs_json,
                }
                if args.min_impact is not None:
                    val_kwargs["min_impact_tier"] = args.min_impact
                res = validate_issue(**val_kwargs)
                _emit(res, args.format, _render_issue_validate_text)
                return 0 if res["valid"] else 1

            if args.issue_cmd == "budget-check":
                res = check_issue_budget(
                    repo=args.repo,
                    max_open=args.max_open,
                    open_count=args.open_count,
                    issues_dir=args.issues_dir,
                    state_dir=state_dir,
                    forge_json=args.forge_json,
                )
                _emit(res, args.format, _render_issue_budget_text)
                return 0 if res["ok"] else 2

            if args.issue_cmd == "claim":
                res = claim_issue(
                    issue_file=args.issue_file,
                    worker=args.worker,
                    lease_minutes=args.lease_minutes,
                    prs_json=args.prs_json,
                    force_expired=args.force_expired,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_issue_claim_text)
                return 0 if res["ok"] else 2

            if args.issue_cmd == "release":
                res = release_issue(
                    issue_file=args.issue_file,
                    worker=args.worker,
                    pr_url=args.pr_url,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_issue_release_text)
                return 0 if res["ok"] else 2

            if args.issue_cmd == "list":
                from .issue_validator import list_issues

                res = list_issues(
                    repo=args.repo,
                    state_dir=state_dir,
                    forge_json=args.forge_json,
                    prs_json=args.prs_json,
                )
                _emit(res, args.format, _render_issue_list_text)
                return 0

            if args.issue_cmd == "create":
                from .issue_validator import create_issue

                create_kwargs: dict[str, Any] = {
                    "lens": args.lens,
                    "title": args.title,
                    "scope": args.scope,
                    "evidence": args.evidence,
                    "acceptance_criteria": args.acceptance,
                    "verification_command": args.verify_cmd,
                    "priority": args.priority,
                    "evidence_type": args.evidence_type,
                    "out_of_scope": args.out_of_scope,
                    "output": args.output,
                    "fmt": args.format,
                    "repo": args.repo,
                    "state_dir": state_dir,
                }
                if args.ignore_budget:
                    create_kwargs["ignore_budget"] = True
                if args.impact_tier is not None:
                    create_kwargs["impact_tier"] = args.impact_tier
                if args.blast_radius is not None:
                    create_kwargs["blast_radius"] = args.blast_radius
                if args.expected_reward is not None:
                    create_kwargs["expected_reward"] = args.expected_reward
                if args.campaign_id is not None:
                    create_kwargs["campaign_id"] = args.campaign_id
                if args.min_impact is not None:
                    create_kwargs["min_impact_tier"] = args.min_impact
                res = create_issue(**create_kwargs)
                print(json.dumps(res, indent=2))
                return 0 if res.get("ok", True) else 2

    except (GitError, ValueError, FileNotFoundError) as exc:
        print(f"mallet error: {exc}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
