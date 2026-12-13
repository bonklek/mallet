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
from .research_index import (  # noqa: F401
    check_stale_dead_ends,
    lookup_research,
)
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

            def _make_ev_item() -> dict[str, Any]:
                ev_item: dict[str, Any] = {"added_at": now, "summary": evidence}
                if source:
                    ev_item["source"] = source
                if commit_sha:
                    ev_item["commit_sha"] = commit_sha
                return ev_item

            def _make_de_item() -> dict[str, Any]:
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
                return de_item

            evidence_added = False
            if evidence:
                ev_list = list(data.get("evidence", []))
                if not any(isinstance(e, dict) and e.get("summary") == evidence for e in ev_list):
                    ev_list.append(_make_ev_item())
                    evidence_added = True
                data["evidence"] = ev_list

            dead_end_added = False
            if dead_end:
                de_list = list(data.get("dead_ends", []))
                if not any(
                    isinstance(d, dict) and d.get("approach") == dead_end and d.get("reason") == dead_end_reason
                    for d in de_list
                ):
                    de_list.append(_make_de_item())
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
            ev_list.append(
                {
                    "added_at": now,
                    "summary": evidence,
                    **({"source": source} if source else {}),
                    **({"commit_sha": commit_sha} if commit_sha else {}),
                }
            )

        de_list: list[dict[str, Any]] = []
        if dead_end:
            de_list.append(
                {
                    "added_at": now,
                    "approach": dead_end,
                    "reason": dead_end_reason,
                    "tested_at_commit": tested_commit,
                    "invalidated_when": _build_invalidated_when(watch_files, invalidated_when),
                    "status": dead_end_status,
                    **(
                        {"watched_file_hashes": _snapshot_watched_file_hashes(root, watch_files, state_dir=resolved_state)}
                        if watch_files
                        else {}
                    ),
                    **({"commit_sha": commit_sha} if commit_sha else {}),
                    **({"lens": lens} if lens else {}),
                }
            )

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
