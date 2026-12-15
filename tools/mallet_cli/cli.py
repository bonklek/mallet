"""Command-line interface for mallet."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .autocritique import generate_autocritique_dossier
from .cli_compounding import dispatch_compounding_command
from .cli_ops import dispatch_ops_command
from .cli_parser import _add_common_state_args, _add_policy_knob_args, _parse_bool_flag, build_parser
from .doctor import run_doctor
from .git_audit import GitError, compact_audits, init_repo, record_audit, scan_repo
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


def _emit(data: dict[str, Any], fmt: str, text_renderer: Any) -> None:
    if fmt == "json":
        print(json.dumps(data, indent=2))
    else:
        print(text_renderer(data))


from .cli_renderers import (
    _render_ambition_text,
    _render_audit_compact_text,
    _render_autocritique_text,
    _render_doctor_text,
    _render_init_text,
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

        compounding_rc = dispatch_compounding_command(args, state_dir=state_dir)
        if compounding_rc is not None:
            return compounding_rc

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
            req_flow = getattr(args, "flow", None)
            if req_flow and str(req_flow).strip():
                clean_flow = str(req_flow).strip()
                res["flow"] = clean_flow
                audits = res.get("audits") or {}
                by_lens = audits.get("by_lens") or {}
                all_up: set[str] = set()
                for lens_name, info in by_lens.items():
                    sc = scan_repo(
                        repo=args.repo,
                        lens=lens_name,
                        include_up_to_date=True,
                        min_lens_version=args.min_lens_version or 1,
                        state_dir=state_dir,
                        history_depth=0,
                        snapshot=args.snapshot,
                        flow=clean_flow,
                    )
                    up_files = [item["path"] for item in sc.get("up_to_date_files", [])]
                    all_up.update(up_files)
                    total = int(info.get("total_tracked_files", 0))
                    info["up_to_date_files"] = len(up_files)
                    info["covered_files"] = len(up_files)
                    info["coverage_pct"] = round((len(up_files) / total) * 100.0, 2) if total > 0 else 0.0
                audits["unique_covered_files"] = len(all_up)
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
            merged_paths = list(args.paths or []) + list(getattr(args, "paths_multi", None) or [])
            res = compute_next_action(
                lens=args.lens,
                lenses=args.lenses,
                mode=args.mode,
                paths=merged_paths or None,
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
                allowed_lenses=getattr(args, "allowed_lenses", None),
                exclude_split=getattr(args, "exclude_split", None),
            )

            def _render_next_with_warnings(d: dict[str, Any]) -> str:
                base = _render_next_text(d)
                sw = d.get("snapshot_warning")
                return f"{base}\n  Warning: {sw}" if sw else base

            _emit(res, args.format, _render_next_with_warnings)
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
                    flow=getattr(args, "flow", None),
                    exclude_split=getattr(args, "exclude_split", None),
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
                    flow=getattr(args, "flow", None),
                    exclude_split=getattr(args, "exclude_split", None),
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
                flow=getattr(args, "flow", None),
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

        ops_rc = dispatch_ops_command(args, state_dir=state_dir)
        if ops_rc is not None:
            return ops_rc

    except (GitError, ValueError, FileNotFoundError) as exc:
        print(f"mallet error: {exc}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
