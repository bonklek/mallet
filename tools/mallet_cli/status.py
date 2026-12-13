"""Cross-lens health, snapshot/version/dependency-consistent coverage, and yield status dashboard (`mallet status`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .campaign import list_campaigns
from .experiment_ledger import list_experiments
from .git_audit import (
    GitError,
    _extract_manifest_files,
    _parse_lens_version,
    batch_read_git_blobs,
    is_ignored,
    list_snapshot_blobs,
    load_config,
    load_ignore_patterns,
    resolve_repo_root,
    resolve_snapshot,
    resolve_state_dir,
    run_git,
    scan_repo,
)
from .issue_validator import check_issue_budget
from .research_dedup import check_stale_dead_ends, load_all_entries


def _load_all_manifests(repo: Path, state_dir: Path) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}

    audits_dir = state_dir / "audits"
    if audits_dir.is_dir():
        for mf in sorted(audits_dir.glob("*.json")):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError, UnicodeDecodeError):
                continue
            if isinstance(data, dict) and isinstance(data.get("lens"), str) and data["lens"].strip():
                key = str(data.get("run_id") or mf.stem)
                found[key] = data

    ls_proc = run_git(repo, ["ls-tree", "-r", "-z", "HEAD", "--", ".mallet/audits"], check=False)
    if ls_proc.returncode == 0 and ls_proc.stdout:
        rel_to_sha: list[tuple[str, str]] = []
        for entry in ls_proc.stdout.split("\0"):
            if not entry or "\t" not in entry:
                continue
            meta, rel = entry.split("\t", 1)
            parts = meta.split()
            if len(parts) >= 3 and parts[1] == "blob" and rel.endswith(".json"):
                rel_to_sha.append((rel, parts[2]))
        if rel_to_sha:
            blob_map = batch_read_git_blobs(repo, [sha for _, sha in rel_to_sha])
            for rel, sha in sorted(rel_to_sha):
                raw_bytes = blob_map.get(sha)
                if not raw_bytes:
                    continue
                try:
                    data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict) and isinstance(data.get("lens"), str) and data["lens"].strip():
                    key = str(data.get("run_id") or Path(rel).stem)
                    found.setdefault(key, data)

    manifests = list(found.values())
    manifests.sort(
        key=lambda m: (
            str(m.get("created_at", "")),
            _parse_lens_version(m.get("lens_version", 1)),
            str(m.get("run_id", "")),
        )
    )
    return manifests


def collect_status(
    repo: Path | None = None,
    state_dir: Path | None = None,
    max_age_days: int = 90,
    forge_json: Path | None = None,
    precomputed_stale: dict[str, Any] | None = None,
    min_lens_version: int | None = None,
    snapshot: str | None = None,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    resolved_snapshot = resolve_snapshot(snapshot, cfg)
    resolved_min_lv = (
        _parse_lens_version(min_lens_version)
        if min_lens_version is not None
        else _parse_lens_version(cfg.get("min_lens_version", 1))
    )

    # Current snapshot blobs (non-ignored); handle unborn HEAD (0 commits) gracefully
    ignore_patterns = load_ignore_patterns(root, state_dir=resolved_state)
    try:
        raw_blobs = list_snapshot_blobs(root, snapshot=resolved_snapshot, ignore_patterns=ignore_patterns)
    except GitError:
        raw_blobs = {}
    live_blobs = {p: sha for p, sha in raw_blobs.items() if not is_ignored(p, ignore_patterns)}
    total_tracked_files = len(live_blobs)

    # 1. Per-lens freshness coverage aligned 1:1 with `scan_repo`
    manifests = _load_all_manifests(root, resolved_state)
    lenses_meta: dict[str, dict[str, Any]] = {}
    for m in manifests:
        lens = str(m.get("lens") or "unknown")
        bucket = lenses_meta.setdefault(
            lens,
            {"runs": 0, "recorded_paths": set(), "max_lens_version": 1, "last_run_at": ""},
        )
        bucket["runs"] += 1
        bucket["recorded_paths"].update(_extract_manifest_files(m).keys())
        lv = _parse_lens_version(m.get("lens_version", 1))
        if lv > bucket["max_lens_version"]:
            bucket["max_lens_version"] = lv
        created = str(m.get("created_at", ""))
        if created > bucket["last_run_at"]:
            bucket["last_run_at"] = created

    lens_summary: dict[str, dict[str, Any]] = {}
    all_up_to_date: set[str] = set()
    for lens, meta in sorted(lenses_meta.items()):
        scan = scan_repo(
            repo=root,
            lens=lens,
            include_up_to_date=True,
            min_lens_version=resolved_min_lv,
            state_dir=resolved_state,
            history_depth=0,
            precomputed_blobs=raw_blobs,
            precomputed_churn={},
            snapshot=resolved_snapshot,
        )
        s = scan["summary"]
        up_files = [item["path"] for item in scan.get("up_to_date_files", [])]
        all_up_to_date.update(up_files)
        up_count = len(up_files)
        stale_lv_count = s["stale_lens_version"]
        stale_dep_count = s["stale_dependency"]
        modified_count = s["modified_since_audit"]
        needs_repeat = modified_count + stale_lv_count + stale_dep_count
        stale_or_deleted = max(0, len(meta["recorded_paths"]) - up_count)
        cov_pct = round((up_count / total_tracked_files) * 100.0, 2) if total_tracked_files > 0 else 0.0
        lens_summary[lens] = {
            "runs": meta["runs"],
            "total_tracked_files": total_tracked_files,
            "up_to_date_files": up_count,
            "covered_files": up_count,
            "stale_lens_version_files": stale_lv_count,
            "stale_dependency_files": stale_dep_count,
            "stale_or_deleted_files": stale_or_deleted,
            "needs_repeat_files": needs_repeat,
            "coverage_pct": cov_pct,
            "max_lens_version": meta["max_lens_version"],
            "last_run_at": meta["last_run_at"],
        }

    # 2. Research entries & dead ends
    entries = load_all_entries(root, state_dir=resolved_state)
    total_evidence = sum(
        len(e["evidence"]) for _, e in entries if isinstance(e.get("evidence"), list)
    )
    total_dead_ends = sum(
        len(e["dead_ends"]) for _, e in entries if isinstance(e.get("dead_ends"), list)
    )
    active_dead_ends = sum(
        1
        for _, e in entries
        if isinstance(e.get("dead_ends"), list)
        for de in e["dead_ends"]
        if isinstance(de, dict) and de.get("status", "active") == "active"
    )
    stale_report = (
        precomputed_stale
        if precomputed_stale is not None
        else check_stale_dead_ends(repo=root, max_age_days=max_age_days, state_dir=resolved_state)
    )

    # 3. Active verifier locks
    locks_dir = resolved_state / "locks"
    lock_runs: list[str] = []
    if locks_dir.is_dir():
        for lf in sorted(locks_dir.glob("*.json")):
            try:
                ldata = json.loads(lf.read_text(encoding="utf-8"))
                lock_runs.append(str(ldata.get("run_id") or lf.stem) if isinstance(ldata, dict) else lf.stem)
            except (json.JSONDecodeError, OSError, UnicodeDecodeError):
                lock_runs.append(lf.stem)

    # 4. Issue budget (supports live --forge-json snapshot)
    budget = check_issue_budget(repo=root, state_dir=resolved_state, forge_json=forge_json)

    # 5. Active experiment ledgers & campaigns
    experiments = list_experiments(repo=root, state_dir=resolved_state)
    all_campaigns = list_campaigns(repo=root, state_dir=resolved_state)
    active_campaigns = [c for c in all_campaigns if c.get("status", "active") == "active"]

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "initialized": resolved_state.is_dir(),
        "snapshot": resolved_snapshot,
        "min_lens_version": resolved_min_lv,
        "audits": {
            "total_runs": len(manifests),
            "total_tracked_files": total_tracked_files,
            "unique_covered_files": len(all_up_to_date),
            "by_lens": lens_summary,
        },
        "research": {
            "entries": len(entries),
            "evidence_items": total_evidence,
            "dead_ends_total": total_dead_ends,
            "dead_ends_active": active_dead_ends,
            "dead_ends_stale": stale_report["stale_count"],
        },
        "locks": {
            "active_count": len(lock_runs),
            "run_ids": lock_runs,
        },
        "experiments": {
            "active_count": len(experiments),
            "runs": experiments,
        },
        "campaigns": {
            "active_count": len(active_campaigns),
            "total_count": len(all_campaigns),
            "runs": all_campaigns,
        },
        "issues": {
            "open_count": budget["open_count"],
            "max_open": budget["max_open"],
            "remaining": budget["remaining"],
            "budget_status": budget["status"],
        },
    }
