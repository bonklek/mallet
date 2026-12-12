"""Remispec-inspired non-duplicated research registry with conflict-free sharded storage, atomic locked writes, aliases, and stale dead-end checks."""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .redact import redact_text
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

_PRUNE_DIRS = frozenset(
    {
        ".git",
        ".mallet",
        "node_modules",
        ".venv",
        "venv",
        "target",
        "vendor",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        "dist",
        "build",
    }
)

_ID_PART_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "when",
        "where",
        "what",
        "have",
        "not",
        "are",
        "was",
        "were",
        "use",
        "using",
        "via",
    }
)
VALID_STATUSES = ("active", "superseded", "rejected", "applied")
VALID_DEAD_END_STATUSES = ("active", "stale", "revisited")


def normalize_id(entry_id: str) -> tuple[str, str, str]:
    cleaned = entry_id.strip().lower()
    if "/" not in cleaned:
        raise ValueError(f"Research ID must follow 'domain/slug' format, got: {entry_id!r}")
    parts = cleaned.split("/")
    if len(parts) != 2:
        raise ValueError(f"Research ID must have exactly one '/', got: {entry_id!r}")
    domain, slug = parts
    if not _ID_PART_RE.match(domain) or not _ID_PART_RE.match(slug):
        raise ValueError(
            f"Domain and slug must match [a-z0-9][a-z0-9-]*, got: {entry_id!r}"
        )
    return f"{domain}/{slug}", domain, slug


def tokenize(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS}


def research_dir(repo: Path, state_dir: Path | None = None) -> Path:
    return resolve_state_dir(repo, state_dir) / "research"


def entry_path_for_id(repo: Path, entry_id: str, state_dir: Path | None = None) -> Path:
    _, domain, slug = normalize_id(entry_id)
    return research_dir(repo, state_dir=state_dir) / domain / f"{slug}.json"


def load_all_entries(repo: Path, state_dir: Path | None = None) -> list[tuple[Path, dict[str, Any]]]:
    """Load both sharded <domain>/<slug>.json and legacy flat *.json entries (skipping INDEX.json)."""
    base = research_dir(repo, state_dir=state_dir)
    if not base.is_dir():
        return []
    entries: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(base.rglob("*.json")):
        if path.name == "INDEX.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            entries.append((path, data))
    return entries


def reindex_research(repo: Path | None = None, state_dir: Path | None = None) -> dict[str, Any]:
    """Deterministically rebuild <state_dir>/research/INDEX.json on demand."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    base = research_dir(root, state_dir=resolved_state)
    base.mkdir(parents=True, exist_ok=True)

    with state_lock(resolved_state, "research"):
        entries = load_all_entries(root, state_dir=resolved_state)
        index_items: list[dict[str, Any]] = []
        alias_map: dict[str, str] = {}
        for path, entry in entries:
            entry_id = str(entry.get("id", ""))
            aliases = sorted({str(a).strip().lower() for a in entry.get("aliases", []) if str(a).strip()})
            for alias in aliases:
                alias_map[alias] = entry_id
            index_items.append(
                {
                    "id": entry_id,
                    "title": entry.get("title", ""),
                    "status": entry.get("status", "active"),
                    "aliases": aliases,
                    "applicability_tags": sorted(str(t) for t in entry.get("applicability_tags", [])),
                    "evidence_count": len(entry.get("evidence", [])),
                    "dead_ends_count": len(entry.get("dead_ends", [])),
                    "path": path.relative_to(base).as_posix(),
                    "updated_at": entry.get("updated_at", ""),
                }
            )

        index_payload = {
            "version": MALLET_VERSION,
            "entry_count": len(index_items),
            "aliases": dict(sorted(alias_map.items())),
            "entries": sorted(index_items, key=lambda x: x["id"]),
        }
        index_path = base / "INDEX.json"
        atomic_write_json(index_path, index_payload)

    return {
        "ok": True,
        "index_path": _display_path(index_path, root),
        "entry_count": len(index_items),
        "alias_count": len(alias_map),
    }


def _entry_text_blob(entry: dict[str, Any]) -> str:
    parts = [
        str(entry.get("id", "")),
        str(entry.get("title", "")),
        str(entry.get("summary", "")),
        " ".join(str(t) for t in entry.get("applicability_tags", [])),
        " ".join(str(a) for a in entry.get("aliases", [])),
    ]
    for ev in entry.get("evidence", []):
        if isinstance(ev, dict):
            parts.append(str(ev.get("summary", "")))
    for de in entry.get("dead_ends", []):
        if isinstance(de, dict):
            parts.append(str(de.get("approach", "")))
            parts.append(str(de.get("reason", "")))
    return " ".join(parts)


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


def find_similar_entries(
    repo: Path,
    entry_id: str,
    title: str = "",
    tags: list[str] | None = None,
    aliases: list[str] | None = None,
    state_dir: Path | None = None,
) -> list[dict[str, Any]]:
    canonical_id = entry_id.strip().lower()
    cand_title_tokens = tokenize(title)
    cand_tags = {t.strip().lower() for t in (tags or []) if t.strip()}
    cand_aliases = {a.strip().lower() for a in (aliases or []) if a.strip()}
    cand_ids = {canonical_id, *cand_aliases}

    similar: list[dict[str, Any]] = []
    for path, entry in load_all_entries(repo, state_dir=state_dir):
        existing_id = str(entry.get("id", "")).lower()
        if existing_id == canonical_id:
            continue

        reasons: list[str] = []
        existing_title = str(entry.get("title", ""))
        existing_tags = {str(t).lower() for t in entry.get("applicability_tags", [])}
        existing_aliases = {str(a).strip().lower() for a in entry.get("aliases", []) if str(a).strip()}
        existing_ids = {existing_id, *existing_aliases}

        alias_hits = cand_ids & existing_ids
        if alias_hits:
            reasons.append(f"alias_match({','.join(sorted(alias_hits))})")

        if title and existing_title:
            seq_ratio = difflib.SequenceMatcher(None, title.lower(), existing_title.lower()).ratio()
            ex_tokens = tokenize(existing_title)
            union = cand_title_tokens | ex_tokens
            tok_jaccard = (len(cand_title_tokens & ex_tokens) / len(union)) if union else 0.0
            if seq_ratio >= 0.72 or tok_jaccard >= 0.6:
                reasons.append(f"title_similarity({max(seq_ratio, tok_jaccard):.2f})")

        if cand_tags and existing_tags:
            shared = cand_tags & existing_tags
            tag_jaccard = len(shared) / len(cand_tags | existing_tags)
            if len(shared) >= 2 and tag_jaccard >= 0.5:
                reasons.append(f"tag_overlap({','.join(sorted(shared))})")

        if reasons:
            similar.append(
                {
                    "id": entry.get("id"),
                    "title": existing_title,
                    "path": _display_path(path, repo),
                    "reasons": reasons,
                }
            )
    return similar


def _current_head_sha(repo: Path) -> str:
    proc = run_git(repo, ["rev-parse", "HEAD"], check=False)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _build_invalidated_when(
    watch_files: list[str] | None,
    invalidated_when: str | None,
) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    if watch_files:
        obj["files_changed"] = list(dict.fromkeys(w.strip() for w in watch_files if w.strip()))
    if invalidated_when:
        obj["condition"] = invalidated_when.strip()
    if not obj:
        obj["condition"] = "manual review"
    return obj


def _enumerate_non_ignored_files(repo: Path, state_dir: Path | None = None) -> list[str]:
    """Enumerate git-tracked + non-ignored untracked files, filtered by .mallet/config.json ignore_patterns."""
    ignore_patterns = load_ignore_patterns(repo, state_dir=state_dir)
    is_git = run_git(repo, ["rev-parse", "--is-inside-work-tree"], check=False).returncode == 0
    candidates: set[str] = set()

    if is_git:
        tracked = run_git(repo, ["ls-files", "-z"], check=False)
        if tracked.returncode == 0:
            for item in tracked.stdout.split("\0"):
                if item:
                    candidates.add(item)
        untracked = run_git(repo, ["ls-files", "--others", "--exclude-standard", "-z"], check=False)
        if untracked.returncode == 0:
            for item in untracked.stdout.split("\0"):
                if item:
                    candidates.add(item)
    else:
        for dirpath, dirnames, filenames in os.walk(repo):
            dirnames[:] = sorted(d for d in dirnames if d not in _PRUNE_DIRS)
            for fname in filenames:
                full = Path(dirpath) / fname
                try:
                    candidates.add(full.relative_to(repo).as_posix())
                except ValueError:
                    continue

    result: list[str] = []
    for rel in sorted(candidates):
        parts = Path(rel).parts
        if any(p in _PRUNE_DIRS for p in parts[:-1]):
            continue
        if any(_match_pattern(rel, ig) for ig in ignore_patterns):
            continue
        if (repo / rel).is_file():
            result.append(rel)
    return result


def _expand_watched_glob(
    repo: Path,
    pattern: str,
    *,
    state_dir: Path | None = None,
    candidate_files: list[str] | None = None,
) -> list[str]:
    norm = pattern.strip()
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm:
        return []
    files = candidate_files if candidate_files is not None else _enumerate_non_ignored_files(repo, state_dir=state_dir)
    return [rel for rel in files if _match_pattern(rel, norm)]


def _snapshot_watched_file_hashes(
    repo: Path,
    watch_files: list[str] | None,
    state_dir: Path | None = None,
) -> dict[str, str]:
    """Snapshot current SHA-256 (or 'missing') of each watched file for shallow-clone-resilient invalidation."""
    if not watch_files:
        return {}
    snapshots: dict[str, str] = {}
    candidate_files: list[str] | None = None
    for raw in watch_files:
        norm = raw.strip()
        while norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        if any(ch in norm for ch in "*?["):
            if candidate_files is None:
                candidate_files = _enumerate_non_ignored_files(repo, state_dir=state_dir)
            for rel in _expand_watched_glob(repo, norm, state_dir=state_dir, candidate_files=candidate_files):
                target = repo / rel
                if target.is_file():
                    snapshots[rel] = hashlib.sha256(target.read_bytes()).hexdigest()
        else:
            target = ensure_contained_path(repo, repo / norm)
            if target.is_file():
                snapshots[norm] = hashlib.sha256(target.read_bytes()).hexdigest()
            else:
                snapshots[norm] = "missing"
    return snapshots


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

        target_path = entry_path_for_id(root, canonical_id, state_dir=resolved_state)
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


def _parse_iso_utc(raw: str) -> dt.datetime | None:
    if not raw:
        return None
    try:
        norm = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except ValueError:
        return None


def check_stale_dead_ends(
    repo: Path | None = None,
    max_age_days: int = 90,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Flag dead_ends[] whose watched files changed since tested_at_commit, whose commit is unreachable, or whose age exceeds max_age_days."""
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

            added_dt = _parse_iso_utc(str(de.get("added_at", "")))
            if added_dt is not None and max_age_days >= 0:
                age_days = (now - added_dt).days
                if age_days > max_age_days:
                    reasons.append(f"age_exceeded({age_days}d>{max_age_days}d)")

            if reasons:
                if changed_matches:
                    primary_reason = "watched_files_changed"
                    severity = "high"
                elif commit_unreachable:
                    primary_reason = "commit_unreachable"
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
        atomic_write_json(target_path, target_data)

    return {
        "ok": True,
        "id": canonical_id,
        "path": _display_path(target_path, root),
        "index": index,
        "dead_end": de_item,
    }
