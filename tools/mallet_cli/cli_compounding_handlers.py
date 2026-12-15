"""Extended compounding CLI subcommand handlers (`evolve`, `resources`, `kickoff`, `pulse`, `roster`, `goal`, `dashboard`, `plan`, `golf`, `eval`)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Callable


def dispatch_compounding_extended(
    args: argparse.Namespace,
    *,
    sd: Path | None,
    emit: Callable[[dict[str, Any], str, Any], None],
) -> int | None:
    """Handle extended compounding subcommands; return exit code or None if unhandled."""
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
            emit(res, args.format, _render_evolve_text)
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
            emit(res, args.format, _render_evolve_text)
            return 0
        if args.evolve_cmd == "frontier":
            res = get_pareto_frontier(repo=args.repo, run_id=args.run_id, state_dir=sd)
            emit(res, args.format, _render_evolve_text)
            return 0
        if args.evolve_cmd == "reflect":
            res = reflect_on_traces(repo=args.repo, run_id=args.run_id, state_dir=sd)
            emit(res, args.format, _render_evolve_text)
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
            emit(res, args.format, _render_evolve_text)
            return 0

    if args.command == "resources":
        from .cli_renderers import _render_resources_text
        from .resources import get_resource_pack, list_resource_packs, match_repo_resources

        if args.resources_cmd == "list":
            packs = list_resource_packs(domain=args.domain)
            res = {"count": len(packs), "domain": args.domain, "packs": packs}
            emit(res, args.format, _render_resources_text)
            return 0
        if args.resources_cmd == "match":
            res = match_repo_resources(repo=args.repo, state_dir=sd)
            emit(res, args.format, _render_resources_text)
            return 0
        if args.resources_cmd == "show":
            res = get_resource_pack(pack_id=args.pack_id)
            emit(res, args.format, _render_resources_text)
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
        emit(res, args.format, _render_kickoff_text)
        return 0

    if args.command == "pulse":
        from .cli_renderers import _render_pulse_text
        from .orchestrator import compute_pulse

        res = compute_pulse(
            repo=args.repo,
            ambition=args.ambition,
            strategy=args.strategy,
            max_active_workers=args.max_active_workers,
            state_dir=sd,
        )

        def _render_pulse_with_hint(d: dict[str, Any]) -> str:
            txt = _render_pulse_text(d)
            if int(d.get("pending_reviews", 0)) > 0:
                txt += "\nHint: run 'mallet roster review-queue' to inspect pending review(s)."
            return txt

        emit(res, args.format, _render_pulse_with_hint)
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
                repo=args.repo,
                worker_id=args.worker_id,
                role=args.role,
                objective_area=args.objective_area,
                assigned_paths=args.assigned_paths,
                metric_watch=args.metric_watch,
                retirement_threshold=args.retirement_threshold,
                campaign_id=args.campaign_id,
                milestone_index=args.milestone_index,
                state_dir=sd,
            )
            emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd == "heartbeat":
            res = heartbeat_worker(
                repo=args.repo,
                worker_id=args.worker_id,
                made_progress=args.progress,
                metric_delta=args.metric_delta,
                summary=args.summary,
                artifact_digest=args.artifact_digest,
                state_dir=sd,
            )
            emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd == "list":
            workers = list_workers(repo=args.repo, status=args.status, state_dir=sd)
            res = {"count": len(workers), "status": args.status, "workers": workers}
            emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd == "retire":
            res = retire_worker(repo=args.repo, worker_id=args.worker_id, reason=args.reason, state_dir=sd)
            emit(res, args.format, _render_roster_text)
            return 0
        if args.roster_cmd in ("review-queue", "review-claim", "review-verdict"):
            from .orchestrator_reviews import claim_review, list_reviews, record_review_verdict, render_reviews_text

            if args.roster_cmd == "review-queue":
                res = list_reviews(repo=args.repo, status=args.status, current_only=args.current_only, state_dir=sd)
                emit(res, args.format, render_reviews_text)
                return 0
            if args.roster_cmd == "review-claim":
                res = claim_review(repo=args.repo, review_id=args.review_id, reviewer_id=args.reviewer_id, state_dir=sd)
                emit(res, args.format, lambda d: f"Claimed review {d['review_id']} -> in_review (reviewer={d['reviewer_id']})")
                return 0
            receipt: dict[str, Any] | None = None
            if args.receipt_digest or args.row_count is not None:
                receipt = {}
                if args.receipt_digest:
                    receipt["command_digest"] = args.receipt_digest.strip()
                if args.row_count is not None:
                    receipt["row_count"] = args.row_count
            res = record_review_verdict(
                repo=args.repo,
                review_id=args.review_id,
                reviewer_id=args.reviewer_id,
                verdict=args.verdict,
                artifact_digest=args.artifact_digest,
                notes=args.notes,
                execution_scope=args.execution_scope,
                static_verdict=args.static_verdict,
                execution_receipt=receipt,
                state_dir=sd,
            )
            emit(res, args.format, lambda d: f"Recorded verdict {d['verdict']} on {d['review_id']} (reviewer={d['reviewer_id']})")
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
            emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "status":
            goal = get_goal_status(repo=args.repo, state_dir=sd)
            res = goal if goal is not None else {"status": "none", "goal": None}
            emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "check":
            res = check_goal(
                repo=args.repo,
                advance_cycle=args.advance_cycle,
                made_progress=args.progress,
                timeout=args.timeout,
                state_dir=sd,
            )
            emit(res, args.format, _render_goal_text)
            if args.require_satisfied and res.get("status") != "satisfied":
                return 1
            return 0
        if args.goal_cmd == "close":
            res = close_goal(repo=args.repo, reason=args.reason, state_dir=sd)
            emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "pause":
            res = pause_goal(repo=args.repo, reason=args.reason, state_dir=sd)
            emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "resume":
            res = resume_goal(repo=args.repo, state_dir=sd)
            emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "amend":
            res = amend_goal(
                repo=args.repo,
                add_criteria=parse_criterion_specs(args.criteria or []),
                max_cycles=args.max_cycles,
                state_dir=sd,
            )
            emit(res, args.format, _render_goal_text)
            return 0
        if args.goal_cmd == "template":
            from .orchestrator_templates import (
                apply_goal_template,
                list_goal_templates,
                render_goal_templates_text,
            )

            if args.goal_template_cmd == "list":
                res = list_goal_templates()
                emit(res, args.format, render_goal_templates_text)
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
                emit(res, args.format, _render_goal_text)
                return 0
        if args.goal_cmd == "history":
            from .orchestrator_templates import get_goal_history, render_goal_history_text

            res = get_goal_history(repo=args.repo, limit=args.limit, state_dir=sd)
            emit(res, args.format, render_goal_history_text)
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
            emit(res, args.format, render_orchestrator_step_text)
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

        emit(res, args.format, _render_dashboard_text)
        return 0

    if args.command == "plan":
        from .ticket_planner import handle_plan_cli

        return handle_plan_cli(args, sd, emit)

    if args.command == "golf":
        from .code_golf import handle_golf_command

        return handle_golf_command(args, getattr(args, "repo", None), sd)

    if args.command == "eval":
        from .eval_cli import handle_eval_command

        return handle_eval_command(args, getattr(args, "repo", None), sd)

    return None
