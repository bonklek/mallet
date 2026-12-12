"""Research ID normalization, tokenization, entry loading, indexing, similarity matching, and watched-file snapshotting."""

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
