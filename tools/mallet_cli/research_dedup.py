"""Remispec-inspired non-duplicated research registry with conflict-free sharded storage, atomic locked writes, aliases, and stale dead-end checks."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_audit import (
    _display_path,
    _match_pattern,
    atomic_write_json,
    ensure_contained_path,
    load_ignore_patterns,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
)
from .redact import redact_text
from .research_parser import (
    VALID_DEAD_END_STATUSES,
    VALID_STATUSES,
    _ID_PART_RE,
    _PRUNE_DIRS,
    _STOPWORDS,
    _TOKEN_RE,
    _build_invalidated_when,
    _current_head_sha,
    _entry_text_blob,
    _enumerate_non_ignored_files,
    _expand_watched_glob,
    _parse_iso_utc,
    _snapshot_watched_file_hashes,
    entry_path_for_id,
    find_similar_entries,
    load_all_entries,
    normalize_id,
    reindex_research,
    research_dir,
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

        if wildcard_mode:
            if q_tags and not (q_tags & entry_tags):
                continue
            item: dict[str, Any] = {
                "id": entry.get("id"),
                "domain": entry_domain,
                "title": title,
                "status": entry_status,
                "score": 1.0,
                "matched_on": ["all"],
                "aliases": aliases,
                "applicability_tags": entry.get("applicability_tags", []),
                "evidence_count": len(entry.get("evidence", [])),
                "dead_ends_count": len(entry.get("dead_ends", [])),
                "summary": summary,
                "updated_at": entry.get("updated_at", ""),
                "path": _display_path(path, root),
            }
            if dead_ends_only:
                item["active_dead_ends"] = [
                    {
                        "approach": de.get("approach", ""),
                        "reason": de.get("reason", ""),
                        "tested_at_commit": de.get("tested_at_commit", ""),
                    }
                    for de in active_dead_ends
                ]
            matches.append(item)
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
            item = {
                "id": entry.get("id"),
                "domain": entry_domain,
                "title": title,
                "status": entry_status,
                "score": round(score, 4),
                "matched_on": matched_on,
                "aliases": aliases,
                "applicability_tags": entry.get("applicability_tags", []),
                "evidence_count": len(entry.get("evidence", [])),
                "dead_ends_count": len(entry.get("dead_ends", [])),
                "summary": summary,
                "updated_at": entry.get("updated_at", ""),
                "path": _display_path(path, root),
            }
            if dead_ends_only:
                item["active_dead_ends"] = [
                    {
                        "approach": de.get("approach", ""),
                        "reason": de.get("reason", ""),
                        "tested_at_commit": de.get("tested_at_commit", ""),
                    }
                    for de in active_dead_ends
                ]
            matches.append(item)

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


def add_research_entry(
    entry_id: str,
    repo: Path | None = None,
    title: str | None = None,
    summary: str | None = None,
    tags: list[str] | None = None,
    aliases: list[str] | None = None,
    status: str | None = None,
    evidence: str | None = None,
    source: str | None = None,
    commit_sha: str | None = None,
    dead_end: str | None = None,
    dead_end_reason: str | None = None,
    watch_files: list[str] | None = None,
    invalidated_when: str | None = None,
    dead_end_status: str = "active",
    lens: str | None = None,
    supersedes: str | None = None,
    linked_issues: list[str] | None = None,
    allow_similar: bool = False,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    canonical_id, domain, slug = normalize_id(entry_id)

    if status is not None and status not in VALID_STATUSES:
        raise ValueError(f"Invalid status {status!r}; expected one of {VALID_STATUSES}")
    if dead_end_status not in VALID_DEAD_END_STATUSES:
        raise ValueError(f"Invalid dead_end_status {dead_end_status!r}; expected one of {VALID_DEAD_END_STATUSES}")
    if dead_end and not dead_end_reason:
        raise ValueError("--reason is required when recording a --dead-end.")

    redaction_counts: dict[str, int] = {}
    if summary is not None:
        summary, f_sum = redact_text(summary)
        for item in f_sum:
            redaction_counts[item["kind"]] = redaction_counts.get(item["kind"], 0) + int(item["count"])
    if evidence is not None:
        evidence, f_ev = redact_text(evidence)
        for item in f_ev:
            redaction_counts[item["kind"]] = redaction_counts.get(item["kind"], 0) + int(item["count"])
    if dead_end_reason is not None:
        dead_end_reason, f_de = redact_text(dead_end_reason)
        for item in f_de:
            redaction_counts[item["kind"]] = redaction_counts.get(item["kind"], 0) + int(item["count"])
    redactions = [
        {"kind": kind, "count": count}
        for kind, count in sorted(redaction_counts.items())
        if count > 0
    ]

    with state_lock(resolved_state, "research"):
        existing_path: Path | None = None
        existing_data: dict[str, Any] | None = None
        for path, entry in load_all_entries(root, state_dir=resolved_state):
            if str(entry.get("id", "")).lower() == canonical_id:
                existing_path = path
                existing_data = entry
                break

        now = utc_now_iso()
        tested_commit = commit_sha or _current_head_sha(root)

        if existing_data is not None and existing_path is not None:
            action = "updated"
            data = dict(existing_data)
            data.setdefault("aliases", [])
            if title:
                data["title"] = title
            if summary:
                data["summary"] = summary
            if status:
                data["status"] = status
            if supersedes is not None:
                data["supersedes"] = supersedes

            if tags:
                data["applicability_tags"] = list(
                    dict.fromkeys([*data.get("applicability_tags", []), *[t.strip().lower() for t in tags if t.strip()]])
                )
            if aliases:
                data["aliases"] = list(
                    dict.fromkeys([*data.get("aliases", []), *[a.strip().lower() for a in aliases if a.strip()]])
                )
            if linked_issues:
                data["linked_issues"] = list(dict.fromkeys([*data.get("linked_issues", []), *linked_issues]))
            if source:
                data["sources"] = list(dict.fromkeys([*data.get("sources", []), source]))

            evidence_added = False
            if evidence:
                ev_list = list(data.get("evidence", []))
                if not any(isinstance(e, dict) and e.get("summary") == evidence for e in ev_list):
                    ev_item: dict[str, Any] = {"added_at": now, "summary": evidence}
                    if source:
                        ev_item["source"] = source
                    if commit_sha:
                        ev_item["commit_sha"] = commit_sha
                    ev_list.append(ev_item)
                    evidence_added = True
                data["evidence"] = ev_list

            dead_end_added = False
            if dead_end:
                de_list = list(data.get("dead_ends", []))
                if not any(
                    isinstance(d, dict) and d.get("approach") == dead_end and d.get("reason") == dead_end_reason
                    for d in de_list
                ):
                    de_item: dict[str, Any] = {
                        "added_at": now,
                        "approach": dead_end,
                        "reason": dead_end_reason,
                        "tested_at_commit": tested_commit,
                        "invalidated_when": _build_invalidated_when(watch_files, invalidated_when),
                        "status": dead_end_status,
                    }
                    if watch_files:
                        de_item["watched_file_hashes"] = _snapshot_watched_file_hashes(
                            root, watch_files, state_dir=resolved_state
                        )
                    if commit_sha:
                        de_item["commit_sha"] = commit_sha
                    if lens:
                        de_item["lens"] = lens
                    de_list.append(de_item)
                    dead_end_added = True
                data["dead_ends"] = de_list

            data["updated_at"] = now
            ensure_contained_path(research_dir(root, state_dir=resolved_state), existing_path)
            atomic_write_json(existing_path, data)

            result: dict[str, Any] = {
                "ok": True,
                "action": action,
                "id": canonical_id,
                "path": _display_path(existing_path, root),
                "evidence_added": evidence_added,
                "dead_end_added": dead_end_added,
                "entry": data,
            }
            if redactions:
                result["redactions"] = redactions
            return result

        if not title:
            raise ValueError(f"Creating a new research entry '{canonical_id}' requires --title.")

        similar = find_similar_entries(
            root, canonical_id, title=title, tags=tags, aliases=aliases, state_dir=resolved_state
        )
        if similar and not allow_similar:
            return {
                "ok": False,
                "action": "duplicate_blocked",
                "id": canonical_id,
                "message": (
                    "Potential duplicate research entry detected. Update the existing canonical "
                    "entry (append evidence/dead_ends) instead of creating a duplicate, or pass --allow-similar."
                ),
                "similar_entries": similar,
            }

        clean_tags = list(dict.fromkeys([t.strip().lower() for t in (tags or []) if t.strip()]))
        clean_aliases = list(dict.fromkeys([a.strip().lower() for a in (aliases or []) if a.strip()]))
        ev_list: list[dict[str, Any]] = []
        if evidence:
            ev_item = {"added_at": now, "summary": evidence}
            if source:
                ev_item["source"] = source
            if commit_sha:
                ev_item["commit_sha"] = commit_sha
            ev_list.append(ev_item)

        de_list: list[dict[str, Any]] = []
        if dead_end:
            de_item = {
                "added_at": now,
                "approach": dead_end,
                "reason": dead_end_reason,
                "tested_at_commit": tested_commit,
                "invalidated_when": _build_invalidated_when(watch_files, invalidated_when),
                "status": dead_end_status,
            }
            if watch_files:
                de_item["watched_file_hashes"] = _snapshot_watched_file_hashes(
                    root, watch_files, state_dir=resolved_state
                )
            if commit_sha:
                de_item["commit_sha"] = commit_sha
            if lens:
                de_item["lens"] = lens
            de_list.append(de_item)

        data = {
            "version": MALLET_VERSION,
            "id": canonical_id,
            "domain": domain,
            "slug": slug,
            "title": title,
            "status": status or "active",
            "summary": summary or "",
            "applicability_tags": clean_tags,
            "aliases": clean_aliases,
            "sources": [source] if source else [],
            "evidence": ev_list,
            "dead_ends": de_list,
            "supersedes": supersedes,
            "linked_issues": list(dict.fromkeys(linked_issues or [])),
            "created_at": now,
            "updated_at": now,
        }

        target_path = ensure_contained_path(
            research_dir(root, state_dir=resolved_state),
            entry_path_for_id(root, canonical_id, state_dir=resolved_state),
        )
        atomic_write_json(target_path, data)

        result = {
            "ok": True,
            "action": "created",
            "id": canonical_id,
            "path": _display_path(target_path, root),
            "entry": data,
        }
        if redactions:
            result["redactions"] = redactions
        return result


def check_research_file(
    file_path: Path,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    target = file_path.resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Research file not found: {file_path}")

    errors: list[str] = []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"ok": False, "path": str(target), "errors": [f"Invalid JSON: {exc}"], "similar_entries": []}

    if not isinstance(data, dict):
        return {
            "ok": False,
            "path": str(target),
            "errors": ["Research JSON must be a top-level object."],
            "similar_entries": [],
        }

    required = ["id", "title", "status", "summary", "applicability_tags", "evidence", "dead_ends"]
    for key in required:
        if key not in data:
            errors.append(f"Missing required field: {key}")

    entry_id = str(data.get("id", ""))
    if entry_id:
        try:
            normalize_id(entry_id)
        except ValueError as exc:
            errors.append(str(exc))

    if data.get("status") not in VALID_STATUSES:
        errors.append(f"Invalid status: {data.get('status')!r}")

    similar = find_similar_entries(
        root,
        entry_id=entry_id,
        title=str(data.get("title", "")),
        tags=data.get("applicability_tags", []) if isinstance(data.get("applicability_tags"), list) else [],
        aliases=data.get("aliases", []) if isinstance(data.get("aliases"), list) else [],
        state_dir=state_dir,
    )

    return {
        "ok": len(errors) == 0 and len(similar) == 0,
        "path": str(target),
        "id": entry_id,
        "errors": errors,
        "similar_entries": similar,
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


def update_dead_end(
    entry_id: str,
    index: int,
    status: str,
    note: str | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Atomically transition a dead_end's status (active|stale|revisited) under state_lock."""
    canonical_id, _, _ = normalize_id(entry_id)
    if status not in VALID_DEAD_END_STATUSES:
        raise ValueError(f"Invalid dead-end status {status!r}; expected one of {VALID_DEAD_END_STATUSES}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "research"):
        target_path: Path | None = None
        target_data: dict[str, Any] | None = None
        for path, entry in load_all_entries(root, state_dir=resolved_state):
            if str(entry.get("id", "")).lower() == canonical_id:
                target_path = path
                target_data = entry
                break

        if target_path is None or target_data is None:
            raise FileNotFoundError(f"Research entry not found: {canonical_id}")

        de_list = target_data.get("dead_ends")
        if not isinstance(de_list, list) or index < 0 or index >= len(de_list):
            raise ValueError(
                f"dead_end index {index} out of range for '{canonical_id}' (count={len(de_list) if isinstance(de_list, list) else 0})"
            )

        now = utc_now_iso()
        de_item = dict(de_list[index])
        de_item["status"] = status
        de_item["updated_at"] = now
        if note is not None:
            de_item["note"] = note
        de_list[index] = de_item
        target_data["updated_at"] = now
        ensure_contained_path(research_dir(root, state_dir=resolved_state), target_path)
        atomic_write_json(target_path, target_data)

    return {
        "ok": True,
        "id": canonical_id,
        "path": _display_path(target_path, root),
        "index": index,
        "dead_end": de_item,
    }
