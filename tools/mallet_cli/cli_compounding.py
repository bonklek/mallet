"""CLI command dispatchers for compounding, greenfield, graph, playbook, evolve, resources, kickoff, and ambition."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _emit(data: dict[str, Any], fmt: str, text_renderer: Any) -> None:
    if fmt == "json":
        print(json.dumps(data, indent=2))
    else:
        print(text_renderer(data))


def _resolve_state_dir(args: argparse.Namespace) -> Path | None:
    sub_sd = getattr(args, "state_dir", None)
    if sub_sd is not None:
        return sub_sd
    return getattr(args, "global_state_dir", None)


def _policy_knob_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "tier": args.tier,
        "strategy": args.strategy,
        "min_impact_tier": args.min_impact,
        "min_blast_radius": args.min_blast_radius,
        "require_campaign": args.require_campaign,
        "require_quantified_north_star": args.require_quantified_north_star,
        "allow_breaking_refactor": args.allow_breaking_refactor,
        "allow_public_api_break": args.allow_public_api_break,
        "allow_schema_migration": args.allow_schema_migration,
        "allow_new_dependencies": args.allow_new_dependencies,
        "allow_greenfield": args.allow_greenfield,
        "exploration_ratio": args.exploration_ratio,
        "compounding_ratio": args.compounding_ratio,
        "max_files_per_pr": args.max_files_per_pr,
        "required_gates": args.required_gates,
        "min_churn_90d": args.min_churn,
        "min_file_loc": args.min_file_loc,
        "prioritize_lenses": args.prioritize_lenses,
        "plateau_escalation_after": args.plateau_escalation_after,
        "max_consecutive_incremental": args.max_consecutive_incremental,
    }


def dispatch_compounding_command(
    args: argparse.Namespace,
    state_dir: Path | None = None,
) -> int | None:
    """Dispatch compounding/control-plane CLI commands; return exit code or None if unhandled."""
    sd = state_dir if state_dir is not None else _resolve_state_dir(args)

    if args.command == "ambition":
        from .ambition_policy import (
            AMBITION_PRESETS,
            explain_ambition_policy,
            remove_path_policy,
            set_ambition_policy,
            set_path_policy,
        )
        from .cli_renderers import _render_ambition_text
        from .git_audit import load_config, resolve_repo_root, resolve_state_dir

        if args.amb_cmd in ("show", "explain"):
            root = resolve_repo_root(args.repo, require_git=False)
            resolved_state = resolve_state_dir(root, sd)
            cfg = load_config(root, state_dir=resolved_state)
            explained = explain_ambition_policy(
                cfg,
                cli_ambition=args.ambition,
                cli_strategy=args.strategy,
                paths=args.path or None,
            )
            res: dict[str, Any] = {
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
                state_dir=sd,
                reset_overrides=args.reset_overrides,
                **_policy_knob_kwargs(args),
            )
            _emit(res, args.format, _render_ambition_text)
            return 0
        if args.amb_cmd == "set-path":
            res = set_path_policy(
                pattern=args.pattern,
                repo=args.repo,
                state_dir=sd,
                **_policy_knob_kwargs(args),
            )
            _emit(res, args.format, _render_ambition_text)
            return 0
        if args.amb_cmd == "rm-path":
            res = remove_path_policy(pattern=args.pattern, repo=args.repo, state_dir=sd)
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
            res = scan_greenfield(repo=args.repo, state_dir=sd, snapshot=args.snapshot)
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
                state_dir=sd,
            )
            _emit(res, args.format, _render_greenfield_text)
            return 0
        if args.gf_cmd == "list":
            res = list_greenfield_proposals(repo=args.repo, state_dir=sd, status=args.status)
            _emit(res, args.format, _render_greenfield_text)
            return 0
        if args.gf_cmd == "promote":
            res = promote_greenfield_proposal(
                opportunity_id=args.opportunity_id,
                campaign_id=args.campaign_id,
                repo=args.repo,
                state_dir=sd,
            )
            _emit(res, args.format, _render_greenfield_text)
            return 0
        if args.gf_cmd == "reject":
            res = reject_greenfield_proposal(
                opportunity_id=args.opportunity_id,
                reason=args.reason,
                repo=args.repo,
                state_dir=sd,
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
                state_dir=sd,
                window_commits=args.window_commits,
                rework_window_hours=args.rework_window_hours,
            )
            _emit(res, args.format, _render_meta_measure_text)
            return 0
        if args.meta_cmd == "record":
            import inspect

            rec_kwargs: dict[str, Any] = {
                "repo": args.repo, "campaign_id": args.campaign_id, "lens": args.lens,
                "verified_win": args.verified_win, "first_pass": args.first_pass,
                "wall_clock_sec": args.wall_clock_sec, "verify_sec": args.verify_sec,
                "attempts": args.attempts, "rework_within_48h": args.rework,
                "tokens_used": args.tokens_used, "substrate_hits": args.substrate_hits,
                "milestone_index": args.milestone_index, "notes": args.notes, "state_dir": sd,
            }
            sig_params = inspect.signature(record_telemetry_event).parameters
            for key, val in (("outcome", args.outcome), ("review_revisions", args.review_revisions), ("ci_attempts", args.ci_attempts)):
                if val is not None and key in sig_params:
                    rec_kwargs[key] = val
            res = record_telemetry_event(**rec_kwargs)
            _emit(res, args.format, _render_meta_record_text)
            return 0
        if args.meta_cmd == "compare":
            res = compare_compounding(
                repo=args.repo,
                before_ref=args.before_ref,
                after_ref=args.after_ref,
                window_commits=args.window_commits,
                rework_window_hours=args.rework_window_hours,
                state_dir=sd,
            )
            _emit(res, args.format, _render_meta_compare_text)
            return 0
        if args.meta_cmd == "distill-failures":
            from .cli_renderers import _render_meta_distill_failures_text
            from .episodic_memory import distill_episodic_failures

            res = distill_episodic_failures(
                repo=args.repo,
                limit_commits=args.limit_commits,
                state_dir=sd,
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
                state_dir=sd,
            )
            _emit(res, args.format, _render_meta_allocate_text)
            return 0

    if args.command == "graph":
        from .cli_renderers import _render_graph_text
        from .repo_graph import build_repo_graph, compute_graph_impact, pack_graph_context

        if args.graph_cmd == "build":
            res = build_repo_graph(repo=args.repo, state_dir=sd, write=True)
            _emit(res, args.format, _render_graph_text)
            return 0
        if args.graph_cmd == "impact":
            res = compute_graph_impact(
                repo=args.repo,
                files=args.files,
                max_depth=args.max_depth,
                state_dir=sd,
            )
            _emit(res, args.format, _render_graph_text)
            return 0
        if args.graph_cmd == "context":
            import inspect

            ctx_kw: dict[str, Any] = {"repo": args.repo, "target": args.target, "budget_lines": args.budget_lines, "state_dir": sd}
            if getattr(args, "exclude_split", None):
                sig = inspect.signature(pack_graph_context).parameters
                if "exclude_split" in sig:
                    ctx_kw["exclude_split"] = args.exclude_split
                elif "exclude_paths" in sig:
                    from .eval_splits import load_split_paths

                    ctx_kw["exclude_paths"] = load_split_paths(args.repo or Path("."), args.exclude_split, state_dir=sd)
            res = pack_graph_context(**ctx_kw)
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
                state_dir=sd,
            )
            _emit(res, args.format, _render_playbook_text)
            return 0
        if args.playbook_cmd == "list":
            items = list_playbooks(
                repo=args.repo,
                status=args.status,
                path=args.path,
                state_dir=sd,
            )
            res = {"count": len(items), "playbooks": items}
            _emit(res, args.format, _render_playbook_text)
            return 0
        if args.playbook_cmd == "run":
            res = run_playbook(
                repo=args.repo,
                playbook_id=args.playbook_id,
                timeout=args.timeout,
                state_dir=sd,
            )
            _emit(res, args.format, _render_playbook_text)
            return 0 if res.get("ok", False) else 1
        if args.playbook_cmd == "verify":
            res = verify_playbooks(
                repo=args.repo,
                playbook_id=args.playbook_id,
                timeout=args.timeout,
                state_dir=sd,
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
                state_dir=sd,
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
                state_dir=sd,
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
                state_dir=sd,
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
            state_dir=sd,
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
                state_dir=sd,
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
                state_dir=sd,
            )
            _emit(res, args.format, _render_evolve_text)
            return 0
        if args.evolve_cmd == "frontier":
            res = get_pareto_frontier(repo=args.repo, run_id=args.run_id, state_dir=sd)
            _emit(res, args.format, _render_evolve_text)
            return 0
        if args.evolve_cmd == "reflect":
            res = reflect_on_traces(repo=args.repo, run_id=args.run_id, state_dir=sd)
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
                state_dir=sd,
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
            res = match_repo_resources(repo=args.repo, state_dir=sd)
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
            goal_template=args.goal_template,
            state_dir=sd,
        )
        _emit(res, args.format, _render_kickoff_text)
        return 0

    if args.command == "pulse":
        from .cli_renderers import _render_pulse_text
        from .orchestrator import compute_pulse

        res = compute_pulse(
            repo=args.repo, ambition=args.ambition, strategy=args.strategy,
            max_active_workers=args.max_active_workers, state_dir=sd,
        )
        def _render_pulse_with_hint(d: dict[str, Any]) -> str:
            txt = _render_pulse_text(d)
            if int(d.get("pending_reviews", 0)) > 0:
                txt += "\nHint: run 'mallet roster review-queue' to inspect pending review(s)."
            return txt
        _emit(res, args.format, _render_pulse_with_hint)
        return 0

    if args.command == "roster":
        from .cli_renderers import _render_roster_text
        from .orchestrator import (
            heartbeat_worker,
            list_workers,
            register_worker,
            retire_worker,
        )

        if args.roster_cmd == "register":
            res = register_worker(
                repo=args.repo, worker_id=args.worker_id, role=args.role,
                objective_area=args.objective_area, assigned_paths=args.assigned_paths,
                metric_watch=args.metric_watch, retirement_threshold=args.retirement_threshold,
                campaign_id=args.campaign_id, milestone_index=args.milestone_index, state_dir=sd,
            )
            _emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd == "heartbeat":
            res = heartbeat_worker(
                repo=args.repo, worker_id=args.worker_id, made_progress=args.progress,
                metric_delta=args.metric_delta, summary=args.summary,
                artifact_digest=args.artifact_digest, state_dir=sd,
            )
            _emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd == "list":
            workers = list_workers(repo=args.repo, status=args.status, state_dir=sd)
            res = {"count": len(workers), "status": args.status, "workers": workers}
            _emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd == "retire":
            res = retire_worker(repo=args.repo, worker_id=args.worker_id, reason=args.reason, state_dir=sd)
            _emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd in ("review-queue", "review-claim", "review-verdict"):
            from .orchestrator_reviews import claim_review, list_reviews, record_review_verdict, render_reviews_text

            if args.roster_cmd == "review-queue":
                res = list_reviews(repo=args.repo, status=args.status, current_only=args.current_only, state_dir=sd)
                _emit(res, args.format, render_reviews_text)
                return 0
            if args.roster_cmd == "review-claim":
                res = claim_review(repo=args.repo, review_id=args.review_id, reviewer_id=args.reviewer_id, state_dir=sd)
                _emit(res, args.format, lambda d: f"Claimed review {d['review_id']} -> in_review (reviewer={d['reviewer_id']})")
                return 0
            receipt: dict[str, Any] | None = None
            if args.receipt_digest or args.row_count is not None:
                receipt = {}
                if args.receipt_digest:
                    receipt["command_digest"] = args.receipt_digest.strip()
                if args.row_count is not None:
                    receipt["row_count"] = args.row_count
            res = record_review_verdict(
                repo=args.repo, review_id=args.review_id, reviewer_id=args.reviewer_id,
                verdict=args.verdict, artifact_digest=args.artifact_digest, notes=args.notes,
                execution_scope=args.execution_scope, static_verdict=args.static_verdict,
                execution_receipt=receipt, state_dir=sd,
            )
            _emit(res, args.format, lambda d: f"Recorded verdict {d['verdict']} on {d['review_id']} (reviewer={d['reviewer_id']})")
            return 0

    if args.command == "goal":
        from .cli_renderers import _render_goal_text
        from .orchestrator import check_goal, close_goal, get_goal_status, set_goal
        from .orchestrator_lifecycle import amend_goal, parse_criterion_specs, pause_goal, resume_goal

        if args.goal_cmd == "set":
            res = set_goal(
                repo=args.repo,
                goal_id=args.goal_id,
                objective=args.objective,
                criteria=parse_criterion_specs(args.criteria or []),
                max_cycles=args.max_cycles,
                max_stalled_cycles=args.max_stalled_cycles,
                state_dir=sd,
            )
            _emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "status":
            goal = get_goal_status(repo=args.repo, state_dir=sd)
            res = goal if goal is not None else {"status": "none", "goal": None}
            _emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "check":
            res = check_goal(
                repo=args.repo, advance_cycle=args.advance_cycle,
                made_progress=args.progress, timeout=args.timeout, state_dir=sd,
            )
            _emit(res, args.format, _render_goal_text)
            if args.require_satisfied and res.get("status") != "satisfied":
                return 1
            return 0
        if args.goal_cmd == "close":
            res = close_goal(repo=args.repo, reason=args.reason, state_dir=sd)
            _emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "pause":
            res = pause_goal(repo=args.repo, reason=args.reason, state_dir=sd)
            _emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "resume":
            res = resume_goal(repo=args.repo, state_dir=sd)
            _emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "amend":
            res = amend_goal(
                repo=args.repo,
                add_criteria=parse_criterion_specs(args.criteria or []),
                max_cycles=args.max_cycles,
                state_dir=sd,
            )
            _emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "template":
            from .orchestrator_templates import (
                apply_goal_template,
                list_goal_templates,
                render_goal_templates_text,
            )

            if args.goal_template_cmd == "list":
                res = list_goal_templates()
                _emit(res, args.format, render_goal_templates_text)
                return 0
            if args.goal_template_cmd == "apply":
                res = apply_goal_template(
                    repo=args.repo,
                    template_id=args.template,
                    goal_id=args.goal_id,
                    max_cycles=args.max_cycles,
                    max_stalled_cycles=args.max_stalled_cycles,
                    state_dir=sd,
                )
                _emit(res, args.format, _render_goal_text)
                return 0
        if args.goal_cmd == "history":
            from .orchestrator_templates import get_goal_history, render_goal_history_text

            res = get_goal_history(repo=args.repo, limit=args.limit, state_dir=sd)
            _emit(res, args.format, render_goal_history_text)
            return 0
        if args.goal_cmd == "step":
            from .orchestrator_step import build_orchestrator_step, render_orchestrator_step_text

            res = build_orchestrator_step(
                repo=args.repo,
                check=args.check,
                advance_cycle=args.advance_cycle,
                progress=args.progress,
                max_workers=args.max_workers,
                state_dir=sd,
            )
            _emit(res, args.format, render_orchestrator_step_text)
            return 0

    if args.command == "dashboard":
        from .dashboard import (
            build_mission_control_data,
            render_step_summary_markdown,
            write_mission_control_dashboard,
        )
        from .git_audit import resolve_repo_root, resolve_state_dir

        repo_arg = args.repo if args.repo is not None else Path(".")
        if args.format == "markdown":
            data = build_mission_control_data(repo_arg, state_dir=sd)
            md_text = render_step_summary_markdown(data)
            if args.markdown_output is not None:
                args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
                args.markdown_output.write_text(md_text, encoding="utf-8")
            print(md_text)
            return 0
        if args.output is not None:
            out_path = args.output
        else:
            root = resolve_repo_root(repo_arg, require_git=False)
            out_path = resolve_state_dir(root, sd) / "dashboard.html"
        res = write_mission_control_dashboard(repo_arg, out_path, state_dir=sd)

        def _render_dashboard_text(d: dict[str, Any]) -> str:
            return (
                f"Mission Control Dashboard: {d['output']} ({d['bytes']} bytes)\n"
                f"Goal: {d.get('goal_id') or 'none'} [{d.get('goal_status')}] | "
                f"Workers: {d.get('active_workers', 0)} active, {d.get('retired_workers', 0)} retired | "
                f"Phase: {d.get('phase')} | Locks OK: {d.get('locks_ok')}"
            )

        _emit(res, args.format, _render_dashboard_text)
        return 0

    if args.command == "plan":
        from .ticket_planner import handle_plan_cli

        return handle_plan_cli(args, sd, _emit)

    if args.command == "golf":
        from .code_golf import handle_golf_command

        return handle_golf_command(args, getattr(args, "repo", None), sd)

    if args.command == "eval":
        from .eval_cli import handle_eval_command

        return handle_eval_command(args, getattr(args, "repo", None), sd)

    return None
