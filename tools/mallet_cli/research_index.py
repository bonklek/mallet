"""Research lookup scoring and stale dead-end evaluation helpers."""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
from typing import Any

from .git_audit import (
    _display_path,
    _match_pattern,
    ensure_contained_path,
    resolve_repo_root,
    run_git,
)
from .research_parser import (
    VALID_STATUSES,
    _entry_text_blob,
    _enumerate_non_ignored_files,
    _expand_watched_glob,
    _parse_iso_utc,
    load_all_entries,
    tokenize,
)


def lookup_research(
    query: str = "",
    repo: Path | None = None,
    tags: list[str] | None = None,
    limit: int = 10,
    state_dir: Path | None = None,
    list_all: bool = False,
    domain: str | None = None,
    status: str | None = None,
    dead_ends_only: bool = False,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    entries = load_all_entries(root, state_dir=state_dir)
    q_lower = query.strip().lower()
    q_tokens = tokenize(query)
    q_tags = {t.strip().lower() for t in (tags or []) if t.strip()}
    filter_domain = domain.strip().lower() if (domain and domain.strip()) else None
    filter_status = status.strip().lower() if (status and status.strip()) else None
    if filter_status is not None and filter_status not in VALID_STATUSES:
        raise ValueError(f"Invalid status {status!r}; expected one of {VALID_STATUSES}")
    wildcard_mode = list_all or q_lower in ("", "*")
    if not wildcard_mode and not q_tokens and not q_tags and not any(ch.isalnum() for ch in q_lower):
        return {
            "repo": str(root),
            "query": query,
            "filters": {
                "domain": filter_domain,
                "status": filter_status,
                "dead_ends_only": dead_ends_only,
            },
            "total_entries": len(entries),
            "match_count": 0,
            "matches": [],
        }

    matches: list[dict[str, Any]] = []
    for path, entry in entries:
        entry_id = str(entry.get("id", "")).lower()
        entry_domain = str(
            entry.get("domain") or (entry_id.split("/", 1)[0] if "/" in entry_id else "")
        ).strip().lower()
        entry_status = str(entry.get("status", "active")).strip().lower()

        if filter_domain is not None and entry_domain != filter_domain:
            continue
        if filter_status is not None and entry_status != filter_status:
            continue

        active_dead_ends = [
            de
            for de in entry.get("dead_ends", [])
            if isinstance(de, dict) and str(de.get("status", "active")).strip().lower() == "active"
        ]
        if dead_ends_only and not active_dead_ends:
            continue

        aliases = [str(a).strip().lower() for a in entry.get("aliases", []) if str(a).strip()]
        title = str(entry.get("title", ""))
        summary = str(entry.get("summary", ""))
        entry_tags = {str(t).lower() for t in entry.get("applicability_tags", [])}

        def _build_match(match_score: float, match_reasons: list[str]) -> dict[str, Any]:
            rec: dict[str, Any] = {
                "id": entry.get("id"),
                "domain": entry_domain,
                "title": title,
                "status": entry_status,
                "score": match_score,
                "matched_on": match_reasons,
                "aliases": aliases,
                "applicability_tags": entry.get("applicability_tags", []),
                "evidence_count": len(entry.get("evidence", [])),
                "dead_ends_count": len(entry.get("dead_ends", [])),
                "summary": summary,
                "updated_at": entry.get("updated_at", ""),
                "path": _display_path(path, root),
            }
            if dead_ends_only:
                rec["active_dead_ends"] = [
                    {
                        "approach": de.get("approach", ""),
                        "reason": de.get("reason", ""),
                        "tested_at_commit": de.get("tested_at_commit", ""),
                    }
                    for de in active_dead_ends
                ]
            return rec

        if wildcard_mode:
            if q_tags and not (q_tags & entry_tags):
                continue
            matches.append(_build_match(1.0, ["all"]))
            continue

        entry_tokens = tokenize(_entry_text_blob(entry))
        score = 0.0
        matched_on: list[str] = []

        if q_lower == entry_id:
            score += 1.0
            matched_on.append("exact_id")
        elif q_lower in aliases:
            score += 0.95
            matched_on.append("exact_alias")
        elif q_lower in entry_id or any(q_lower in a for a in aliases):
            score += 0.65
            matched_on.append("id_or_alias_substring")

        if q_lower in title.lower():
            score += 0.5
            matched_on.append("title_substring")
        elif q_lower in summary.lower():
            score += 0.35
            matched_on.append("summary_substring")

        if q_tokens and entry_tokens:
            overlap = q_tokens & entry_tokens
            if overlap:
                score += 0.6 * (len(overlap) / len(q_tokens))
                matched_on.append("keywords")

        if q_tags and entry_tags:
            tag_overlap = q_tags & entry_tags
            if tag_overlap:
                score += 0.5 * (len(tag_overlap) / len(q_tags))
                matched_on.append("tags")

        if score > 0:
            matches.append(_build_match(round(score, 4), matched_on))

    if wildcard_mode:
        matches.sort(key=lambda item: (item.get("updated_at", ""), item["id"]), reverse=True)
    else:
        matches.sort(key=lambda item: (-item["score"], item["id"]))

    if limit > 0 and not list_all:
        matches = matches[:limit]

    return {
        "repo": str(root),
        "query": query,
        "filters": {
            "domain": filter_domain,
            "status": filter_status,
            "dead_ends_only": dead_ends_only,
        },
        "total_entries": len(entries),
        "match_count": len(matches),
        "matches": matches,
    }


def check_stale_dead_ends(
    repo: Path | None = None,
    max_age_days: int = 90,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Flag dead_ends[] whose watched files changed since tested_at_commit, whose commit is unreachable, or whose age exceeds max_age_days."""
    if max_age_days < 0:
        raise ValueError(f"max_age_days must be >= 0, got {max_age_days!r}")
    root = resolve_repo_root(repo, require_git=False)
    entries = load_all_entries(root, state_dir=state_dir)
    now = dt.datetime.now(dt.timezone.utc)
    commit_reachable_cache: dict[str, bool] = {}
    diff_cache: dict[str, list[str]] = {}
    candidate_files_cache: list[str] | None = None
    stale_items: list[dict[str, Any]] = []

    for path, entry in entries:
        entry_id = str(entry.get("id", ""))
        for idx, de in enumerate(entry.get("dead_ends", [])):
            if not isinstance(de, dict):
                continue
            de_status = str(de.get("status", "active"))
            if de_status == "revisited":
                continue

            reasons: list[str] = []
            changed_matches: list[str] = []
            commit_unreachable = False
            path_outside = False
            invalid_timestamp = False

            tested_commit = str(de.get("tested_at_commit") or de.get("commit_sha") or "").strip()
            inv = de.get("invalidated_when")
            watched: list[str] = []
            if isinstance(inv, dict) and isinstance(inv.get("files_changed"), list):
                watched = [str(f) for f in inv["files_changed"] if f]
            watched_hashes = de.get("watched_file_hashes")

            if isinstance(watched_hashes, dict):
                norm_watched_hashes: dict[str, str] = {}
                for rel_path, expected_sha in watched_hashes.items():
                    norm_rel = str(rel_path).strip()
                    while norm_rel.startswith("./"):
                        norm_rel = norm_rel[2:]
                    norm_watched_hashes[norm_rel] = str(expected_sha)
                    try:
                        target = ensure_contained_path(root, root / norm_rel)
                    except ValueError:
                        path_outside = True
                        reasons.append(f"path_outside_repo({norm_rel})")
                        continue
                    current_sha = (
                        hashlib.sha256(target.read_bytes()).hexdigest()
                        if target.is_file()
                        else "missing"
                    )
                    if current_sha != str(expected_sha):
                        changed_matches.append(norm_rel)

                # Re-expand any glob patterns in files_changed (respecting ignores) to catch newly added files
                for w in watched:
                    norm_w = w.strip()
                    while norm_w.startswith("./"):
                        norm_w = norm_w[2:]
                    if not norm_w or not any(ch in norm_w for ch in "*?["):
                        continue
                    if candidate_files_cache is None:
                        candidate_files_cache = _enumerate_non_ignored_files(root, state_dir=state_dir)
                    for rel in _expand_watched_glob(
                        root, norm_w, state_dir=state_dir, candidate_files=candidate_files_cache
                    ):
                        if rel not in norm_watched_hashes:
                            changed_matches.append(rel)

                if changed_matches:
                    reasons.append(f"watched_files_changed({','.join(sorted(set(changed_matches)))})")
            elif tested_commit and watched:
                if tested_commit not in commit_reachable_cache:
                    cat_proc = run_git(root, ["cat-file", "-e", f"{tested_commit}^{{commit}}"], check=False)
                    commit_reachable_cache[tested_commit] = cat_proc.returncode == 0

                if not commit_reachable_cache[tested_commit]:
                    commit_unreachable = True
                    reasons.append("commit_unreachable")
                else:
                    if tested_commit not in diff_cache:
                        proc = run_git(root, ["diff", "--name-only", "-z", f"{tested_commit}..HEAD"], check=False)
                        diff_cache[tested_commit] = (
                            [item for item in proc.stdout.split("\0") if item]
                            if proc.returncode == 0
                            else []
                        )
                    changed_files = diff_cache[tested_commit]
                    for cf in changed_files:
                        if any(cf == w or _match_pattern(cf, w) for w in watched):
                            changed_matches.append(cf)
                    if changed_matches:
                        reasons.append(f"watched_files_changed({','.join(sorted(set(changed_matches)))})")

            raw_added_at = str(de.get("added_at", "")).strip()
            added_dt = _parse_iso_utc(raw_added_at)
            if raw_added_at and added_dt is None:
                invalid_timestamp = True
                reasons.append(f"invalid_timestamp({raw_added_at})")
            elif added_dt is not None:
                delta = now - added_dt
                age_days = delta.days
                if (max_age_days == 0 and delta.total_seconds() > 0) or age_days > max_age_days:
                    reasons.append(f"age_exceeded({age_days}d>{max_age_days}d)")

            if reasons:
                if path_outside:
                    primary_reason = "path_outside_repo"
                    severity = "high"
                elif changed_matches:
                    primary_reason = "watched_files_changed"
                    severity = "high"
                elif commit_unreachable:
                    primary_reason = "commit_unreachable"
                    severity = "warning"
                elif invalid_timestamp:
                    primary_reason = "invalid_timestamp"
                    severity = "warning"
                else:
                    primary_reason = "age_exceeded"
                    severity = "warning"

                stale_items.append(
                    {
                        "id": entry_id,
                        "path": _display_path(path, root),
                        "dead_end_index": idx,
                        "approach": de.get("approach", ""),
                        "tested_at_commit": tested_commit,
                        "changed_files": sorted(set(changed_matches)),
                        "reason": primary_reason,
                        "severity": severity,
                        "reasons": reasons,
                    }
                )

    high_count = sum(1 for item in stale_items if item["severity"] == "high")
    warning_count = sum(1 for item in stale_items if item["severity"] == "warning")

    return {
        "ok": len(stale_items) == 0,
        "repo": str(root),
        "max_age_days": max_age_days,
        "stale_count": len(stale_items),
        "high_severity_count": high_count,
        "warning_count": warning_count,
        "stale_dead_ends": stale_items,
    }
