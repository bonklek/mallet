"""CLI command dispatchers for verify-lock, experiment, campaign, and issue subcommands."""

from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path
from typing import Any

from .campaign import (
    add_milestone,
    close_campaign,
    get_campaign_status,
    init_campaign,
    list_campaigns,
    update_milestone,
)
from .cli_renderers import (
    _render_campaign_text,
    _render_experiment_close_text,
    _render_experiment_diff_text,
    _render_experiment_init_text,
    _render_experiment_list_text,
    _render_experiment_record_text,
    _render_experiment_status_text,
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
)
from .experiment_ledger import (
    close_experiment,
    compare_islands,
    get_experiment_status,
    init_experiment,
    list_experiments,
    record_experiment,
    summarize_experiment,
)
from .issue_validator import (
    check_issue_budget,
    claim_issue,
    create_issue,
    list_issues,
    release_issue,
    validate_issue,
)
from .verifier_guard import (
    check_all_locks,
    check_lock,
    compare_benchmarks,
    create_lock,
    parse_sidecar_specs,
    run_locked_verifier,
)


def _emit(data: dict[str, Any], fmt: str, text_renderer: Any) -> None:
    if fmt == "json":
        print(json.dumps(data, indent=2))
    else:
        print(text_renderer(data))


def dispatch_ops_command(args: argparse.Namespace, state_dir: Path | None = None) -> int | None:
    """Dispatch verify-lock, experiment, campaign, and issue CLI commands; return exit code or None."""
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
            raw_sidecars = getattr(args, "sidecars", None)
            if raw_sidecars:
                create_lock_kwargs["sidecars"] = parse_sidecar_specs(raw_sidecars)
            res = create_lock(**create_lock_kwargs)
            _emit(res, args.format, _render_lock_create_text)
            return 0

        if args.lock_cmd == "check":
            raw_sidecars = getattr(args, "sidecars", None)
            check_kwargs: dict[str, Any] = {
                "lockfile": args.lockfile,
                "repo": args.repo,
                "allow_missing_baseline": args.allow_missing_baseline,
            }
            if raw_sidecars:
                check_kwargs["sidecars"] = parse_sidecar_specs(raw_sidecars)
            res = check_lock(**check_kwargs)
            _emit(res, args.format, _render_lock_check_text)
            return 0 if res["ok"] else 2

        if args.lock_cmd == "compare":
            res = compare_benchmarks(
                baseline_path=args.baseline,
                candidate_path=args.candidate,
                min_runs=args.min_runs,
                min_effect_pct=args.min_effect_pct,
                direction=args.direction,
                sample_kind=getattr(args, "sample_kind", "repeated_runs"),
            )
            _emit(res, args.format, _render_lock_compare_text)
            return 0 if res["ok"] else 2

        if args.lock_cmd == "run":
            run_kwargs: dict[str, Any] = {
                "lockfile": args.lockfile,
                "command": args.verifier_command,
                "repo": args.repo,
                "timeout": args.timeout,
                "allow_missing_baseline": args.allow_missing_baseline,
            }
            if args.verifier_args:
                run_kwargs["extra_args"] = args.verifier_args
            raw_sidecars = getattr(args, "sidecars", None)
            if raw_sidecars:
                run_kwargs["sidecars"] = parse_sidecar_specs(raw_sidecars)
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
                failed_gates=args.failed_gates,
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
            res = list_issues(
                repo=args.repo,
                state_dir=state_dir,
                forge_json=args.forge_json,
                prs_json=args.prs_json,
            )
            _emit(res, args.format, _render_issue_list_text)
            return 0

        if args.issue_cmd == "create":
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

    return None
