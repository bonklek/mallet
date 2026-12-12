"""Cross-lens health, provenance coverage, and yield status dashboard (`mallet status`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .git_audit import (
    _extract_manifest_files,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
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
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(data, dict):
                key = str(data.get("run_id") or mf.stem)
                found[key] = data

    ls_proc = run_git(repo, ["ls-tree", "-r", "--name-only", "HEAD", "--", ".mallet/audits"], check=False)
    if ls_proc.returncode == 0 and ls_proc.stdout.strip():
        for rel in sorted(ls_proc.stdout.splitlines()):
            rel = rel.strip()
            if not rel.endswith(".json"):
                continue
            show_proc = run_git(repo, ["show", f"HEAD:{rel}"], check=False)
            if show_proc.returncode != 0 or not show_proc.stdout.strip():
                continue
            try:
                data = json.loads(show_proc.stdout)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                key = str(data.get("run_id") or Path(rel).stem)
                found.setdefault(key, data)

    return list(found.values())


def collect_status(
    repo: Path | None = None,
    state_dir: Path | None = None,
    max_age_days: int = 90,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    # 1. Per-lens audit coverage
    manifests = _load_all_manifests(root, resolved_state)
    lenses: dict[str, dict[str, Any]] = {}
    all_covered_files: set[str] = set()
    for m in manifests:
        lens = str(m.get("lens") or "unknown")
        mfiles = _extract_manifest_files(m)
        bucket = lenses.setdefault(
            lens,
            {"runs": 0, "covered_files": set(), "max_lens_version": 1, "last_run_at": ""},
        )
        bucket["runs"] += 1
        bucket["covered_files"].update(mfiles.keys())
        all_covered_files.update(mfiles.keys())
        lv = int(m.get("lens_version", 1)) if str(m.get("lens_version", "1")).isdigit() else 1
        if lv > bucket["max_lens_version"]:
            bucket["max_lens_version"] = lv
        created = str(m.get("created_at", ""))
        if created > bucket["last_run_at"]:
            bucket["last_run_at"] = created

    lens_summary = {
        lens: {
            "runs": info["runs"],
            "covered_files": len(info["covered_files"]),
            "max_lens_version": info["max_lens_version"],
            "last_run_at": info["last_run_at"],
        }
        for lens, info in sorted(lenses.items())
    }

    # 2. Research entries & dead ends
    entries = load_all_entries(root, state_dir=resolved_state)
    total_evidence = sum(len(e.get("evidence", [])) for _, e in entries)
    total_dead_ends = sum(len(e.get("dead_ends", [])) for _, e in entries)
    active_dead_ends = sum(
        1
        for _, e in entries
        for de in e.get("dead_ends", [])
        if isinstance(de, dict) and de.get("status", "active") == "active"
    )
    stale_report = check_stale_dead_ends(repo=root, max_age_days=max_age_days, state_dir=resolved_state)

    # 3. Active verifier locks
    locks_dir = resolved_state / "locks"
    lock_runs: list[str] = []
    if locks_dir.is_dir():
        for lf in sorted(locks_dir.glob("*.json")):
            try:
                ldata = json.loads(lf.read_text(encoding="utf-8"))
                lock_runs.append(str(ldata.get("run_id") or lf.stem))
            except (json.JSONDecodeError, OSError):
                lock_runs.append(lf.stem)

    # 4. Issue budget
    budget = check_issue_budget(repo=root, state_dir=resolved_state)

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "initialized": resolved_state.is_dir(),
        "audits": {
            "total_runs": len(manifests),
            "unique_covered_files": len(all_covered_files),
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
        "issues": {
            "open_count": budget["open_count"],
            "max_open": budget["max_open"],
            "remaining": budget["remaining"],
            "budget_status": budget["status"],
        },
    }
