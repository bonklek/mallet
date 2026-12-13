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
    explain_ambition_policy,
    remove_path_policy,
    resolve_ambition_policy,
    set_ambition_policy,
    set_path_policy,
)
from .autocritique import generate_autocritique_dossier
from .campaign import (
    add_milestone,
    close_campaign,
    get_campaign_status,
    init_campaign,
    list_campaigns,
    update_milestone,
)
from .cli_parser import _add_common_state_args, _add_policy_knob_args, _parse_bool_flag, build_parser
from .doctor import run_doctor
from .experiment_ledger import (
    get_experiment_status,
    init_experiment,
    record_experiment,
)
from .git_audit import GitError, compact_audits, init_repo, record_audit, scan_repo
from .issue_validator import check_issue_budget, claim_issue, release_issue, validate_issue
from .next_action import compute_next_action
from .report import write_or_render_report
from .research_dedup import (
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


from .cli_renderers import (
    _render_ambition_text,
    _render_audit_compact_text,
    _render_autocritique_text,
    _render_campaign_text,
    _render_doctor_text,
    _render_experiment_close_text,
    _render_experiment_diff_text,
    _render_experiment_init_text,
    _render_experiment_list_text,
    _render_experiment_record_text,
    _render_experiment_status_text,
    _render_init_text,
    _render_issue_budget_text,
    _render_issue_claim_text,
    _render_issue_list_text,
    _render_issue_release_text,
    _render_issue_validate_text,
    _render_lock_bench_text,
    _render_lock_check_all_text,
    _render_lock_check_text,
    _render_lock_compare_text,
    _render_lock_create_text,
    _render_lock_run_text,
    _render_next_text,
    _render_record_audit_text,
    _render_research_add_text,
    _render_research_check_text,
    _render_research_lookup_text,
    _render_research_reindex_text,
    _render_research_stale_text,
    _render_research_update_dead_end_text,
    _render_scan_text,
    _render_status_text,
)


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
            res = run_doctor(
                repo=args.repo,
                state_dir=state_dir,
                strict_locks=args.strict_locks,
                required_locks=args.required_locks,
            )
            _emit(res, args.format, _render_doctor_text)
            return 0 if res["ok"] else 1

        if args.command == "autocritique":
            res = generate_autocritique_dossier(
                repo=args.repo,
                state_dir=state_dir,
                snapshot=args.snapshot,
                paths=args.path or None,
                owners=args.owners,
                max_areas=args.max_areas,
                ambition=args.ambition,
                strategy=args.strategy,
                separate_test_coupling=args.separate_test_coupling,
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
                    allow_greenfield=args.allow_greenfield,
                    exploration_ratio=args.exploration_ratio,
                    compounding_ratio=args.compounding_ratio,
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
                    allow_greenfield=args.allow_greenfield,
                    exploration_ratio=args.exploration_ratio,
                    compounding_ratio=args.compounding_ratio,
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

        if args.command == "greenfield":
            from .cli_renderers import _render_greenfield_text
            from .greenfield import (
                list_greenfield_proposals,
                promote_greenfield_proposal,
                propose_greenfield,
                reject_greenfield_proposal,
                scan_greenfield,
            )

            if args.gf_cmd == "scan":
                res = scan_greenfield(repo=args.repo, state_dir=state_dir, snapshot=args.snapshot)
                _emit(res, args.format, _render_greenfield_text)
                return 0
            if args.gf_cmd == "propose":
                res = propose_greenfield(
                    opportunity_id=args.opportunity_id,
                    title=args.title,
                    archetype=args.archetype,
                    why_absent=args.why_absent,
                    orthogonal_to=args.orthogonal_to,
                    user_value_hypothesis=args.value_hypothesis,
                    validation_spike=args.validation_spike,
                    kill_criteria=args.kill_criteria,
                    target_lenses=args.lenses,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_greenfield_text)
                return 0
            if args.gf_cmd == "list":
                res = list_greenfield_proposals(repo=args.repo, state_dir=state_dir, status=args.status)
                _emit(res, args.format, _render_greenfield_text)
                return 0
            if args.gf_cmd == "promote":
                res = promote_greenfield_proposal(
                    opportunity_id=args.opportunity_id,
                    campaign_id=args.campaign_id,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_greenfield_text)
                return 0
            if args.gf_cmd == "reject":
                res = reject_greenfield_proposal(
                    opportunity_id=args.opportunity_id,
                    reason=args.reason,
                    repo=args.repo,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_greenfield_text)
                return 0

        if args.command == "meta":
            from .cli_renderers import (
                _render_meta_compare_text,
                _render_meta_measure_text,
                _render_meta_record_text,
            )
            from .meta_compounding import (
                compare_compounding,
                measure_compounding,
                record_telemetry_event,
            )

            if args.meta_cmd == "measure":
                res = measure_compounding(
                    repo=args.repo,
                    state_dir=state_dir,
                    window_commits=args.window_commits,
                    rework_window_hours=args.rework_window_hours,
                )
                _emit(res, args.format, _render_meta_measure_text)
                return 0
            if args.meta_cmd == "record":
                res = record_telemetry_event(
                    repo=args.repo,
                    campaign_id=args.campaign_id,
                    lens=args.lens,
                    verified_win=args.verified_win,
                    first_pass=args.first_pass,
                    wall_clock_sec=args.wall_clock_sec,
                    verify_sec=args.verify_sec,
                    attempts=args.attempts,
                    rework_within_48h=args.rework,
                    tokens_used=args.tokens_used,
                    substrate_hits=args.substrate_hits,
                    milestone_index=args.milestone_index,
                    notes=args.notes,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_meta_record_text)
                return 0
            if args.meta_cmd == "compare":
                res = compare_compounding(
                    repo=args.repo,
                    before_ref=args.before_ref,
                    after_ref=args.after_ref,
                    window_commits=args.window_commits,
                    rework_window_hours=args.rework_window_hours,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_meta_compare_text)
                return 0
            if args.meta_cmd == "distill-failures":
                from .cli_renderers import _render_meta_distill_failures_text
                from .episodic_memory import distill_episodic_failures

                res = distill_episodic_failures(
                    repo=args.repo,
                    limit_commits=args.limit_commits,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_meta_distill_failures_text)
                return 0
            if args.meta_cmd == "allocate":
                from .cli_renderers import _render_meta_allocate_text
                from .portfolio import allocate_portfolio

                res = allocate_portfolio(
                    repo=args.repo,
                    ambition=args.ambition,
                    strategy=args.strategy,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_meta_allocate_text)
                return 0

        if args.command == "graph":
            from .cli_renderers import _render_graph_text
            from .repo_graph import build_repo_graph, compute_graph_impact, pack_graph_context

            if args.graph_cmd == "build":
                res = build_repo_graph(repo=args.repo, state_dir=state_dir, write=True)
                _emit(res, args.format, _render_graph_text)
                return 0
            if args.graph_cmd == "impact":
                res = compute_graph_impact(
                    repo=args.repo,
                    files=args.files,
                    max_depth=args.max_depth,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_graph_text)
                return 0
            if args.graph_cmd == "context":
                res = pack_graph_context(
                    repo=args.repo,
                    target=args.target,
                    budget_lines=args.budget_lines,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_graph_text)
                return 0

        if args.command == "playbook":
            from .cli_renderers import _render_playbook_text
            from .playbooks import (
                add_playbook,
                list_playbooks,
                prune_playbooks,
                run_playbook,
                scaffold_oracle,
                verify_playbooks,
            )

            if args.playbook_cmd == "add":
                res = add_playbook(
                    repo=args.repo,
                    playbook_id=args.playbook_id,
                    title=args.title,
                    command=args.playbook_command,
                    applies_to=args.applies_to,
                    composes=args.composes,
                    description=args.description,
                    self_test_cmd=args.self_test_cmd,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_playbook_text)
                return 0
            if args.playbook_cmd == "list":
                items = list_playbooks(
                    repo=args.repo,
                    status=args.status,
                    path=args.path,
                    state_dir=state_dir,
                )
                res = {"count": len(items), "playbooks": items}
                _emit(res, args.format, _render_playbook_text)
                return 0
            if args.playbook_cmd == "run":
                res = run_playbook(
                    repo=args.repo,
                    playbook_id=args.playbook_id,
                    timeout=args.timeout,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_playbook_text)
                return 0 if res.get("ok", False) else 1
            if args.playbook_cmd == "verify":
                res = verify_playbooks(
                    repo=args.repo,
                    playbook_id=args.playbook_id,
                    timeout=args.timeout,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_playbook_text)
                return 0 if res.get("ok", False) else 1
            if args.playbook_cmd == "prune":
                res = prune_playbooks(
                    repo=args.repo,
                    max_failure_rate=args.max_failure_rate,
                    min_uses_for_rate=args.min_uses,
                    stale_days=args.stale_days,
                    dry_run=not args.apply,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_playbook_text)
                return 0
            if args.playbook_cmd == "scaffold-oracle":
                res = scaffold_oracle(
                    repo=args.repo,
                    oracle_id=args.oracle_id,
                    title=args.title,
                    pattern=args.pattern,
                    applies_to=args.applies_to,
                    message=args.message,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_playbook_text)
                return 0

        if args.command == "loop":
            from .cli_renderers import _render_loop_profile_text
            from .loop_profiler import profile_loop

            if args.loop_cmd == "profile":
                res = profile_loop(
                    repo=args.repo,
                    commands=args.profile_commands,
                    runs=args.runs,
                    timeout=args.timeout,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_loop_profile_text)
                return 0

        if args.command == "verify":
            from .cli_renderers import _render_verify_changed_text
            from .loop_profiler import verify_changed

            res = verify_changed(
                repo=args.repo,
                files=args.files,
                base_ref=args.base_ref,
                max_depth=args.max_depth,
                run_playbooks=not args.no_playbooks,
                check_locks=not args.no_locks,
                dry_run=args.dry_run,
                timeout=args.timeout,
                state_dir=state_dir,
            )
            _emit(res, args.format, _render_verify_changed_text)
            return 0 if res.get("ok", False) else 1

        if args.command == "evolve":
            from .cli_renderers import _render_evolve_text
            from .evolve import (
                get_pareto_frontier,
                init_evolve_archive,
                promote_evolve_candidate,
                record_evolve_candidate,
                reflect_on_traces,
            )

            if args.evolve_cmd == "init":
                res = init_evolve_archive(
                    repo=args.repo,
                    run_id=args.run_id,
                    target_artifact=args.target_artifact,
                    evaluator_lock=args.evaluator_lock,
                    description=args.description,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_evolve_text)
                return 0
            if args.evolve_cmd == "record":
                res = record_evolve_candidate(
                    repo=args.repo,
                    run_id=args.run_id,
                    candidate_id=args.candidate_id,
                    parent_id=args.parent_id,
                    quality=args.quality,
                    efficiency=args.efficiency,
                    safety=args.safety,
                    mutation_hypothesis=args.mutation_hypothesis,
                    failure_trace=args.failure_trace,
                    artifact_ref=args.artifact_ref,
                    check_lock=not args.no_check_lock,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_evolve_text)
                return 0
            if args.evolve_cmd == "frontier":
                res = get_pareto_frontier(
                    repo=args.repo,
                    run_id=args.run_id,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_evolve_text)
                return 0
            if args.evolve_cmd == "reflect":
                res = reflect_on_traces(
                    repo=args.repo,
                    run_id=args.run_id,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_evolve_text)
                return 0
            if args.evolve_cmd == "promote":
                res = promote_evolve_candidate(
                    repo=args.repo,
                    run_id=args.run_id,
                    candidate_id=args.candidate_id,
                    reason=args.reason,
                    force=args.force,
                    check_lock=not args.no_check_lock,
                    state_dir=state_dir,
                )
                _emit(res, args.format, _render_evolve_text)
                return 0

        if args.command == "resources":
            from .cli_renderers import _render_resources_text
            from .resources import get_resource_pack, list_resource_packs, match_repo_resources

            if args.resources_cmd == "list":
                packs = list_resource_packs(domain=args.domain)
                res = {"count": len(packs), "domain": args.domain, "packs": packs}
                _emit(res, args.format, _render_resources_text)
                return 0
            if args.resources_cmd == "match":
                res = match_repo_resources(repo=args.repo, state_dir=state_dir)
                _emit(res, args.format, _render_resources_text)
                return 0
            if args.resources_cmd == "show":
                res = get_resource_pack(pack_id=args.pack_id)
                _emit(res, args.format, _render_resources_text)
                return 0

        if args.command == "kickoff":
            from .cli_renderers import _render_kickoff_text
            from .kickoff import run_kickoff

            res = run_kickoff(
                repo=args.repo,
                ambition=args.ambition,
                strategy=args.strategy,
                snapshot=args.snapshot,
                state_dir=state_dir,
            )
            _emit(res, args.format, _render_kickoff_text)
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
                owners=args.owners,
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
            scoped_owners = list(
                dict.fromkeys(o.strip() for o in (args.owners or []) if o and o.strip())
            )
            if scoped_owners:
                from .codeowners import resolve_owner_scope
                from .git_audit import (
                    _all_contract_patterns,
                    _matches_path_scope,
                    is_ignored,
                    list_snapshot_blobs,
                    load_config,
                    load_ignore_patterns,
                    resolve_repo_root,
                    resolve_snapshot,
                    resolve_state_dir,
                )

                root = resolve_repo_root(args.repo, require_git=True)
                resolved_state = resolve_state_dir(root, state_dir)
                cfg = load_config(root, state_dir=resolved_state)
                resolved_snapshot = resolve_snapshot(args.snapshot, cfg)
                ignore_patterns = load_ignore_patterns(root, state_dir=resolved_state)
                all_blobs = list_snapshot_blobs(
                    root,
                    snapshot=resolved_snapshot,
                    paths=None,
                    ignore_patterns=ignore_patterns,
                    contract_patterns=_all_contract_patterns(cfg, lens=args.lens),
                )
                non_ignored_tracked = sorted(
                    rel for rel in all_blobs.keys() if not is_ignored(rel, ignore_patterns)
                )
                owner_file_set, unmatched_owners, owner_warnings = resolve_owner_scope(
                    root, scoped_owners, non_ignored_tracked
                )
                scoped_paths = [p for p in (args.paths or []) if p.strip()]
                if scoped_paths:
                    effective_owner_set = {
                        rel for rel in owner_file_set if _matches_path_scope(rel, scoped_paths)
                    }
                    if owner_file_set and not effective_owner_set:
                        owner_warnings.append(
                            f"No files matched intersection of owner(s) ({', '.join(scoped_owners)}) "
                            f"and path(s) ({', '.join(scoped_paths)})"
                        )
                else:
                    effective_owner_set = owner_file_set

                filtered_blobs = {
                    rel: sha for rel, sha in all_blobs.items() if rel in effective_owner_set
                }
                res = scan_repo(
                    repo=args.repo,
                    lens=args.lens,
                    limit=args.limit,
                    include_up_to_date=args.include_up_to_date,
                    min_lens_version=args.min_lens_version,
                    state_dir=state_dir,
                    paths=args.paths,
                    history_depth=args.history_depth,
                    precomputed_blobs=filtered_blobs,
                    snapshot=args.snapshot,
                )
                res["owners"] = scoped_owners
                res["unmatched_owners"] = unmatched_owners
                res["warnings"] = list(res.get("warnings", [])) + owner_warnings
            else:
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
