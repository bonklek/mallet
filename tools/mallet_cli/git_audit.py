"""Git-backed audit provenance, tree-state-first discovery, churn-weighted scanning, and manifest recording."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

from . import DEFAULT_NOTES_REF, MALLET_VERSION
from .audit_manifests import (
    _TRAILER_RE,
    _all_contract_patterns,
    _applicable_contract_rules,
    _collect_tree_state_manifests,
    _extract_manifest_files,
    _matching_contracts_for_file,
    _parse_inline_files_trailer,
    _parse_lens_version,
    _portable_manifest_ref,
    _record_audit_entries,
    _slugify,
    _stale_contracts_for_file,
    compact_audits,
    load_manifest,
    parse_trailers,
)
from .git_audit_helpers import (
    DEFAULT_CONFIG,
    DEFAULT_IGNORE_PATTERNS,
    _collect_commit_trailer_audits,
    _collect_git_note_audits,
    _find_moved_source,
    _resolve_record_blobs,
    _resolve_record_paths,
    _score_file,
    load_config,
    load_ignore_patterns,
)
from .git_snapshot import (
    EMPTY_BLOB_SHA,
    GitError,
    VALID_SNAPSHOTS,
    _RUN_ID_RE,
    _batch_hash_object,
    _display_path,
    _match_pattern,
    _matches_path_scope,
    _strip_dot_slash,
    atomic_write_json,
    atomic_write_text,
    batch_read_git_blobs,
    compute_git_churn_90d,
    ensure_contained_path,
    is_ignored,
    list_snapshot_blobs,
    list_tracked_blobs,
    resolve_repo_root,
    resolve_snapshot,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
    validate_run_id,
)

def init_repo(
    repo: Path | None = None,
    state_dir: Path | None = None,
    detect: bool = False,
    ambition: str | None = None,
    snapshot: str = "head",
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    mallet_dir = resolve_state_dir(root, state_dir)
    created_dirs: list[str] = []
    for sub in ("audits", "research", "locks", "issues", "experiments", "campaigns"):
        path = mallet_dir / sub
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
            created_dirs.append(_display_path(path, root))
        else:
            path.mkdir(parents=True, exist_ok=True)

    detected_stack: dict[str, Any] | None = None
    if detect:
        from .autocritique import _detect_stack_and_oracles

        ignore_patterns = load_ignore_patterns(root, state_dir=mallet_dir)
        blobs = list_snapshot_blobs(root, snapshot=snapshot, ignore_patterns=ignore_patterns)
        tracked_files = sorted(
            rel for rel in blobs.keys() if not is_ignored(rel, ignore_patterns)
        )
        detected_stack = _detect_stack_and_oracles(root, tracked_files, mallet_dir)

    config_path = mallet_dir / "config.json"
    config_created = not config_path.exists()
    config_updated = False
    if config_created or detect or ambition is not None:
        cfg = dict(DEFAULT_CONFIG) if config_created else load_config(root, state_dir=mallet_dir)
        if detected_stack is not None:
            cfg["default_lenses"] = list(detected_stack["recommended_lenses"])
            cfg["detected_stack"] = detected_stack
        if ambition is not None:
            cfg["default_ambition"] = ambition
        atomic_write_json(config_path, cfg)
        config_updated = not config_created

    res: dict[str, Any] = {
        "repo": str(root),
        "state_dir": str(mallet_dir),
        "created_dirs": created_dirs,
        "config_path": _display_path(config_path, root),
        "config_created": config_created,
        "config_updated": config_updated,
    }
    if detected_stack is not None:
        res["detected_stack"] = detected_stack
        res["recommended_lenses"] = list(detected_stack["recommended_lenses"])
    return res


def _normalize_flow(flow: str | None) -> str | None:
    if flow is None:
        return None
    if not isinstance(flow, str):
        raise ValueError(f"flow must be a string or None, got {flow!r}")
    clean = flow.strip()
    return clean if clean else None


def _manifest_matches_flow(manifest_doc: dict[str, Any], target_flow: str | None) -> bool:
    raw = manifest_doc.get("flow")
    mflow = raw.strip() if isinstance(raw, str) and raw.strip() else None
    if mflow is None:
        return True
    if target_flow is None:
        return False
    return mflow == target_flow


def collect_audit_history(
    repo: Path,
    lens: str,
    notes_ref: str | None = None,
    state_dir: Path | None = None,
    history_depth: int = 200,
    flow: str | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Return (latest_audit_by_path, audits_by_blob, prior_runs) for the given lens and optional flow."""
    resolved_state = resolve_state_dir(repo, state_dir)
    cfg = load_config(repo, state_dir=resolved_state)
    resolved_notes_ref = notes_ref or cfg.get("notes_ref", DEFAULT_NOTES_REF)
    target_lens = lens.strip().lower()
    target_flow = _normalize_flow(flow)

    audited_by_path: dict[str, dict[str, Any]] = {}
    audited_by_blob: dict[str, list[dict[str, Any]]] = {}
    runs: list[dict[str, Any]] = []
    seen_run_ids: set[str] = set()

    def _record_from_manifest(
        manifest_doc: dict[str, Any],
        mfiles: dict[str, str],
        *,
        commit_sha: str | None,
        run_id: Any,
        manifest_path: str | None,
        source: str,
        default_lv: int = 1,
    ) -> None:
        if not _manifest_matches_flow(manifest_doc, target_flow):
            return
        _record_audit_entries(
            audited_by_path,
            audited_by_blob,
            mfiles,
            commit_sha=commit_sha,
            run_id=run_id,
            manifest_path=manifest_path,
            source=source,
            lens_version=_parse_lens_version(manifest_doc.get("lens_version", default_lv)),
            scope_type=str(manifest_doc.get("scope_type", "file")),
            created_at=str(manifest_doc.get("created_at", "")),
            contract_blobs=manifest_doc.get("contract_blobs"),
        )

    # 1. Tree-state-first discovery (HEAD/.mallet/audits/*.json & state_dir/audits/*.json)
    for mpath, manifest, source in _collect_tree_state_manifests(repo, target_lens, resolved_state):
        if not _manifest_matches_flow(manifest, target_flow):
            continue
        mfiles = _extract_manifest_files(manifest)
        run_id = manifest.get("run_id")
        if isinstance(run_id, str) and run_id:
            seen_run_ids.add(run_id)
        _record_from_manifest(
            manifest, mfiles, commit_sha=manifest.get("head_commit") or None,
            run_id=run_id, manifest_path=mpath, source=source,
        )
        runs.append(
            {
                "run_id": run_id,
                "commit_sha": manifest.get("head_commit") or None,
                "manifests": [mpath],
                "files_loaded": len(mfiles),
                "source": source,
            }
        )

    # 2. Bounded git commit history walk for Mallet-* trailers (skipped when history_depth == 0)
    _collect_commit_trailer_audits(
        repo,
        target_lens,
        resolved_state,
        history_depth,
        audited_by_path,
        audited_by_blob,
        runs,
        seen_run_ids,
        _record_from_manifest,
    )

    # 3. Optional git notes under refs/notes/mallet
    _collect_git_note_audits(
        repo,
        target_lens,
        resolved_notes_ref,
        resolved_state,
        runs,
        _record_from_manifest,
    )

    return audited_by_path, audited_by_blob, runs


def _resolve_excluded_paths(
    root: Path,
    exclude_split: str | None = None,
    exclude_paths: set[str] | None = None,
    state_dir: Path | None = None,
) -> set[str]:
    """Resolve explicit exclude_paths and optional --exclude-split '<split_id>:<part>' into repo-relative paths."""
    excluded: set[str] = {
        p.strip().lstrip("./")
        for p in (exclude_paths or set())
        if isinstance(p, str) and p.strip()
    }
    if exclude_split and isinstance(exclude_split, str) and exclude_split.strip():
        from .eval_splits import load_split_paths

        excluded.update(load_split_paths(root, exclude_split.strip(), state_dir=state_dir))
    return excluded


def scan_repo(
    repo: Path | None,
    lens: str,
    limit: int | None = None,
    include_up_to_date: bool = False,
    min_lens_version: int = 1,
    state_dir: Path | None = None,
    paths: list[str] | None = None,
    history_depth: int = 200,
    precomputed_blobs: dict[str, str] | None = None,
    precomputed_churn: dict[str, int] | None = None,
    snapshot: str | None = None,
    flow: str | None = None,
    exclude_split: str | None = None,
    exclude_paths: set[str] | None = None,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    resolved_snapshot = resolve_snapshot(snapshot, cfg)
    target_flow = _normalize_flow(flow)
    patterns = load_ignore_patterns(root, state_dir=resolved_state)
    priority_paths = [str(p) for p in cfg.get("priority_paths", []) if p]
    contract_rules = _applicable_contract_rules(cfg, lens)
    all_blobs = (
        precomputed_blobs
        if precomputed_blobs is not None
        else list_snapshot_blobs(
            root,
            snapshot=resolved_snapshot,
            paths=paths,
            ignore_patterns=patterns,
            contract_patterns=_all_contract_patterns(cfg, lens=lens),
        )
    )
    churn_map = precomputed_churn if precomputed_churn is not None else compute_git_churn_90d(root)

    audited_by_path, audited_by_blob, prior_runs = collect_audit_history(
        root, lens=lens, state_dir=resolved_state, history_depth=history_depth, flow=target_flow
    )

    scoped_paths = [p for p in (paths or []) if p.strip()]
    actionable_items: list[dict[str, Any]] = []
    up_to_date: list[dict[str, Any]] = []
    modified_clusters: dict[str, list[str]] = {}
    counts = {
        "modified_since_audit": 0,
        "stale_lens_version": 0,
        "stale_dependency": 0,
        "never_audited": 0,
        "renamed_since_audit": 0,
    }
    ignored_count = 0
    excluded_heldout_count = 0
    total_in_scope = 0
    heldout_paths = _resolve_excluded_paths(root, exclude_split, exclude_paths, resolved_state)

    for path in sorted(all_blobs.keys()):
        if scoped_paths and not _matches_path_scope(path, scoped_paths):
            continue
        if heldout_paths and path in heldout_paths:
            excluded_heldout_count += 1
            continue
        total_in_scope += 1
        if is_ignored(path, patterns):
            ignored_count += 1
            continue
        cur_sha = all_blobs[path]
        churn = churn_map.get(path, 0)
        prev = audited_by_path.get(path)

        def _actionable(
            st: str,
            sc: int,
            rsn: str,
            prior: dict[str, Any] | None = None,
            prior_lv: int | None = None,
            **extra: Any,
        ) -> dict[str, Any]:
            rec: dict[str, Any] = {
                "path": path,
                "status": st,
                "current_blob_sha": cur_sha,
                "audited_blob_sha": prior["blob_sha"] if prior is not None else None,
                "audited_lens_version": prior_lv,
                "last_audit_run_id": prior.get("run_id") if prior is not None else None,
                "last_audit_commit": prior.get("commit_sha") if prior is not None else None,
                "priority_score": sc,
                "priority_reason": rsn,
            }
            rec.update(extra)
            return rec

        if prev is not None:
            prev_lv = _parse_lens_version(prev.get("lens_version", 1))
            if prev["blob_sha"] != cur_sha:
                status = "modified_since_audit"
                score, reason = _score_file(path, status, churn, priority_paths)
                counts[status] += 1
                parent_dir = Path(path).parent.as_posix()
                modified_clusters.setdefault(parent_dir, []).append(path)
                actionable_items.append(_actionable(status, score, reason, prev, prev_lv))
            elif prev_lv < min_lens_version:
                status = "stale_lens_version"
                score, reason = _score_file(path, status, churn, priority_paths)
                counts[status] += 1
                actionable_items.append(
                    _actionable(status, score, reason, prev, prev_lv, required_lens_version=min_lens_version)
                )
            else:
                stale_contracts = _stale_contracts_for_file(path, prev, contract_rules, all_blobs)
                if stale_contracts:
                    status = "stale_dependency"
                    changed_names = ",".join(c["contract"] for c in stale_contracts)
                    score, reason = _score_file(
                        path, status, churn, priority_paths, extra_reason=f"stale_dependency({changed_names})"
                    )
                    counts[status] += 1
                    actionable_items.append(
                        _actionable(status, score, reason, prev, prev_lv, stale_contracts=stale_contracts)
                    )
                else:
                    up_to_date.append(
                        {
                            "path": path,
                            "status": "up_to_date",
                            "current_blob_sha": cur_sha,
                            "audited_blob_sha": prev["blob_sha"],
                            "audited_lens_version": prev_lv,
                            "last_audit_run_id": prev.get("run_id"),
                            "last_audit_commit": prev.get("commit_sha"),
                        }
                    )
            continue

        # Path not previously audited — only classify as rename if non-empty and old path is gone from HEAD
        renamed = _find_moved_source(cur_sha, audited_by_blob, all_blobs)
        if renamed is not None:
            prev_lv = _parse_lens_version(renamed.get("lens_version", 1))
            status = "stale_lens_version" if prev_lv < min_lens_version else "renamed_since_audit"
            score, reason = _score_file(path, status, churn, priority_paths)
            counts[status] += 1
            extra_kw: dict[str, Any] = {"previous_path": renamed.get("path")}
            if status == "stale_lens_version":
                extra_kw["required_lens_version"] = min_lens_version
            actionable_items.append(_actionable(status, score, reason, renamed, prev_lv, **extra_kw))
        else:
            status = "never_audited"
            score, reason = _score_file(path, status, churn, priority_paths)
            counts[status] += 1
            actionable_items.append(_actionable(status, score, reason))

    actionable_items.sort(key=lambda item: (-item["priority_score"], item["path"]))
    prioritized = actionable_items[:limit] if (limit is not None and limit >= 0) else actionable_items

    clusters = [
        {"directory": d, "count": len(flist), "files": sorted(flist)}
        for d, flist in sorted(modified_clusters.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]

    result: dict[str, Any] = {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "lens": lens,
        "flow": target_flow,
        "snapshot": resolved_snapshot,
        "min_lens_version": min_lens_version,
        "path_filters": scoped_paths,
        "history_depth": history_depth,
        "excluded_heldout_count": excluded_heldout_count,
        "summary": {
            "total_tracked": total_in_scope,
            "ignored": ignored_count,
            "excluded_heldout_count": excluded_heldout_count,
            "modified_since_audit": counts["modified_since_audit"],
            "stale_lens_version": counts["stale_lens_version"],
            "stale_dependency": counts["stale_dependency"],
            "never_audited": counts["never_audited"],
            "renamed_since_audit": counts["renamed_since_audit"],
            "up_to_date": len(up_to_date),
            "actionable": len(actionable_items),
            "prior_audit_runs": len(prior_runs),
        },
        "clusters": clusters,
        "files": prioritized,
    }
    if include_up_to_date:
        result["up_to_date_files"] = up_to_date
    return result


scan_uncovered_files = scan_repo


def record_audit(
    repo: Path | None,
    lens: str,
    files: list[str],
    mode: str = "pr",
    run_id: str | None = None,
    scope: list[str] | None = None,
    findings_summary: str | None = None,
    lens_version: int = 1,
    scope_type: str = "file",
    state_dir: Path | None = None,
    snapshot: str | None = None,
    flow: str | None = None,
) -> dict[str, Any]:
    if mode not in ("pr", "issue", "hybrid", "note"):
        raise ValueError(f"Unsupported mode: {mode!r}. Expected one of pr, issue, hybrid, note.")
    clean_flow = _normalize_flow(flow)
    effective_scope_type = "flow" if (clean_flow is not None and scope_type == "file") else scope_type
    if effective_scope_type not in ("file", "subsystem", "flow"):
        raise ValueError(
            f"Unsupported scope_type: {effective_scope_type!r}. Expected 'file', 'subsystem', or 'flow'."
        )
    if lens_version < 1:
        raise ValueError("lens_version must be >= 1.")
    if not files:
        raise ValueError("At least one file path must be provided to record-audit.")

    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    resolved_snapshot = resolve_snapshot(snapshot, cfg)
    audits_dir = resolved_state / "audits"
    audits_dir.mkdir(parents=True, exist_ok=True)

    resolved_run_id = validate_run_id(
        run_id or f"{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d')}-{_slugify(lens)}-{uuid.uuid4().hex[:6]}"
    )

    head_proc = run_git(root, ["rev-parse", "HEAD"], check=False)
    head_commit = head_proc.stdout.strip() if head_proc.returncode == 0 else ""

    resolved_paths = _resolve_record_paths(root, files)
    file_blobs, snapshot_blobs = _resolve_record_blobs(root, resolved_paths, resolved_snapshot)

    # Capture opt-in contract_dependencies blob snapshots for any audited dependent files
    contract_rules = _applicable_contract_rules(cfg, lens)
    contract_blobs: dict[str, str] = {}
    if contract_rules:
        for rel_path in resolved_paths:
            matched_c, _ = _matching_contracts_for_file(rel_path, contract_rules, snapshot_blobs)
            contract_blobs.update(matched_c)

    manifest_abs = ensure_contained_path(audits_dir, audits_dir / f"{resolved_run_id}.json")
    manifest_ref = _portable_manifest_ref(manifest_abs, root, resolved_state)

    manifest: dict[str, Any] = {
        "version": MALLET_VERSION,
        "run_id": resolved_run_id,
        "lens": lens,
        "lens_version": lens_version,
        "scope_type": effective_scope_type,
        "mode": mode,
        "snapshot": resolved_snapshot,
        "created_at": utc_now_iso(),
        "head_commit": head_commit,
        "files": dict(sorted(file_blobs.items())),
    }
    if clean_flow is not None:
        manifest["flow"] = clean_flow
    if contract_blobs:
        manifest["contract_blobs"] = dict(sorted(contract_blobs.items()))
    if scope:
        manifest["scope"] = scope
    if findings_summary:
        manifest["findings_summary"] = findings_summary

    with state_lock(resolved_state, "audits"):
        atomic_write_json(manifest_abs, manifest)

    trailers = [
        ("Mallet-Version", str(MALLET_VERSION)),
        ("Mallet-Lens", lens),
        ("Mallet-Lens-Version", str(lens_version)),
        ("Mallet-Run-Id", resolved_run_id),
        ("Mallet-Audited-Manifest", manifest_ref),
        ("Mallet-Mode", mode),
    ]
    trailers_text = "\n".join(f"{k}: {v}" for k, v in trailers)

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "run_id": resolved_run_id,
        "lens": lens,
        "lens_version": lens_version,
        "scope_type": effective_scope_type,
        "flow": clean_flow,
        "mode": mode,
        "snapshot": resolved_snapshot,
        "manifest_path": manifest_ref,
        "manifest_abs": str(manifest_abs),
        "files_recorded": len(file_blobs),
        "files": manifest["files"],
        "contract_blobs": contract_blobs,
        "trailers": dict(trailers),
        "trailers_text": trailers_text,
    }


record_audit_manifest = record_audit
scan_uncovered_files = scan_repo


def collect_audit_status(
    repo: Path | None,
    *,
    lens: str,
    flow: str | None = None,
    state_dir: Path | None = None,
    snapshot: str | None = None,
    min_lens_version: int = 1,
) -> dict[str, Any]:
    """Return flow-aware audit coverage summary for a lens."""
    scan = scan_repo(
        repo=repo,
        lens=lens,
        include_up_to_date=True,
        min_lens_version=min_lens_version,
        state_dir=state_dir,
        history_depth=0,
        snapshot=snapshot,
        flow=flow,
    )
    return {
        "repo": scan["repo"],
        "lens": lens,
        "flow": scan["flow"],
        "snapshot": scan["snapshot"],
        "summary": scan["summary"],
        "up_to_date_files": [item["path"] for item in scan.get("up_to_date_files", [])],
        "actionable_files": [item["path"] for item in scan.get("files", [])],
    }
