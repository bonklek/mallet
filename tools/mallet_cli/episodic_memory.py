"""CoALA episodic failure memory distillation and path-triggered warning lookup (`mallet meta distill-failures`)."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .git_audit import (
    atomic_write_text,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
)
from .research_parser import load_all_entries

VALID_EPISODE_SOURCES: tuple[str, ...] = (
    "git_revert",
    "experiment_failure",
    "research_dead_end",
)

_COMMIT_MARKER = "---MALLET-EP-COMMIT---"
_FILES_MARKER = "---MALLET-EP-FILES---"
_REVERT_OR_FIXUP_RE = re.compile(
    r"^(?:revert\b|fixup!|revert(?:\([^)]*\))?[!:\s]|fixup(?:\([^)]*\))?[!:\s])",
    re.IGNORECASE,
)
_FAILED_EXPERIMENT_STATUSES: frozenset[str] = frozenset(
    {"discard", "discarded", "fail", "failed", "crash", "crashed", "error", "reverted"}
)


def _episodic_path(resolved_state: Path) -> Path:
    return resolved_state / "meta" / "episodic.jsonl"


def _normalize_rel(raw: str) -> str:
    norm = raw.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.strip("/")


def _normalize_path_list(raw: Any) -> list[str]:
    items: list[str] = []
    if isinstance(raw, str):
        norm = _normalize_rel(raw)
        if norm:
            items.append(norm)
    elif isinstance(raw, list):
        for elem in raw:
            if isinstance(elem, str):
                norm = _normalize_rel(elem)
                if norm:
                    items.append(norm)
    return list(dict.fromkeys(items))


def _deterministic_id(source: str, unique_key: str) -> str:
    digest = hashlib.sha256(f"{source}:{unique_key}".encode("utf-8")).hexdigest()[:12]
    prefix = source.split("_", 1)[0][:4]
    return f"ep-{prefix}-{digest}"


def _mine_git_reverts(root: Path, limit_commits: int, recorded_at: str) -> list[dict[str, Any]]:
    fmt = f"{_COMMIT_MARKER}%n%H%n%s%n{_FILES_MARKER}"
    proc = run_git(
        root,
        ["log", f"-n{limit_commits}", "--name-only", f"--pretty=format:{fmt}"],
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    episodes: list[dict[str, Any]] = []
    for raw_block in proc.stdout.split(_COMMIT_MARKER):
        block = raw_block.lstrip("\r\n")
        if not block.strip() or _FILES_MARKER not in block:
            continue
        meta_part, files_part = block.split(_FILES_MARKER, 1)
        meta_lines = meta_part.splitlines()
        if len(meta_lines) < 2:
            continue
        sha = meta_lines[0].strip()
        subject = meta_lines[1].strip()
        if not sha or not subject or not _REVERT_OR_FIXUP_RE.match(subject):
            continue
        raw_files = [ln.strip() for ln in files_part.splitlines() if ln.strip()]
        trigger_paths = _normalize_path_list(raw_files)
        non_meta = [p for p in trigger_paths if not p.startswith(".mallet/")]
        if non_meta:
            trigger_paths = non_meta
        short_sha = sha[:12]
        episodes.append(
            {
                "version": 1,
                "id": _deterministic_id("git_revert", sha),
                "source": "git_revert",
                "recorded_at": recorded_at,
                "summary": subject,
                "lesson": f"Prior revert/fixup ({short_sha}): {subject}",
                "trigger_paths": trigger_paths,
                "source_ref": short_sha,
            }
        )
    return episodes


def _mine_experiment_failures(resolved_state: Path, recorded_at: str) -> list[dict[str, Any]]:
    exp_dir = resolved_state / "experiments"
    if not exp_dir.is_dir():
        return []

    episodes: list[dict[str, Any]] = []
    for path in sorted(exp_dir.glob("*.jsonl")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        run_id = path.stem
        for line_no, raw_line in enumerate(text.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            status = str(row.get("status", "")).strip().lower()
            if status not in _FAILED_EXPERIMENT_STATUSES:
                continue
            hypothesis = str(row.get("hypothesis") or row.get("notes") or f"Failed experiment row #{line_no}").strip()
            reason = str(row.get("reason") or row.get("notes") or f"status={status}").strip()
            iteration = row.get("iteration", line_no)
            trigger_paths: list[str] = []
            for key in ("trigger_paths", "files", "changed_files", "paths", "scope"):
                trigger_paths.extend(_normalize_path_list(row.get(key)))
            trigger_paths = list(dict.fromkeys(trigger_paths))
            unique_key = f"{run_id}:{iteration}:{status}:{hypothesis}"
            episodes.append(
                {
                    "version": 1,
                    "id": _deterministic_id("experiment_failure", unique_key),
                    "source": "experiment_failure",
                    "recorded_at": recorded_at,
                    "summary": f"{run_id}: {hypothesis}",
                    "lesson": f"Discarded/failed experiment ({run_id}#{iteration}, {status}): {hypothesis} — {reason}",
                    "trigger_paths": trigger_paths,
                    "source_ref": f"{run_id}#{iteration}",
                }
            )
    return episodes


def _mine_research_dead_ends(root: Path, resolved_state: Path, recorded_at: str) -> list[dict[str, Any]]:
    episodes: list[dict[str, Any]] = []
    for _path, entry in load_all_entries(root, state_dir=resolved_state):
        if not isinstance(entry, dict):
            continue
        entry_id = str(entry.get("id", "")).strip()
        if not entry_id:
            continue
        entry_watch = _normalize_path_list(entry.get("watch_files"))
        dead_ends = entry.get("dead_ends")
        if not isinstance(dead_ends, list):
            continue
        for item in dead_ends:
            if not isinstance(item, dict):
                continue
            if str(item.get("status", "active")).strip().lower() != "active":
                continue
            approach = str(item.get("approach", "")).strip()
            if not approach:
                continue
            reason = str(item.get("reason", "")).strip() or "logged dead end"
            item_watch = _normalize_path_list(item.get("watch_files"))
            inv_when = item.get("invalidated_when")
            if isinstance(inv_when, dict):
                item_watch.extend(_normalize_path_list(inv_when.get("files_changed")))
            watched_hashes = item.get("watched_file_hashes")
            if isinstance(watched_hashes, dict):
                item_watch.extend(_normalize_path_list(list(watched_hashes.keys())))
            trigger_paths = list(dict.fromkeys(item_watch + entry_watch))
            episodes.append(
                {
                    "version": 1,
                    "id": _deterministic_id("research_dead_end", f"{entry_id}:{approach}"),
                    "source": "research_dead_end",
                    "recorded_at": recorded_at,
                    "summary": approach,
                    "lesson": f"Avoid dead end ({entry_id}): {approach} — {reason}",
                    "trigger_paths": trigger_paths,
                    "source_ref": entry_id,
                }
            )
    return episodes


def load_episodic_episodes(
    repo: Path | None = None,
    *,
    state_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Read distilled episodic memory entries from `<state_dir>/meta/episodic.jsonl`, skipping corrupt lines."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    ep_path = _episodic_path(resolved_state)
    if not ep_path.is_file():
        return []
    try:
        raw_text = ep_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []

    episodes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        ep_id = obj.get("id")
        if not isinstance(ep_id, str) or not ep_id.strip() or ep_id in seen_ids:
            continue
        seen_ids.add(ep_id)
        episodes.append(obj)
    return episodes


def distill_episodic_failures(
    repo: Path | None = None,
    *,
    limit_commits: int = 100,
    state_dir: Path | None = None,
    write: bool = True,
) -> dict[str, Any]:
    """Mine git reverts/fixups, failed experiments, and active research dead ends into episodic memory."""
    if isinstance(limit_commits, bool) or not isinstance(limit_commits, int) or limit_commits < 1:
        raise ValueError(f"limit_commits must be an integer >= 1, got {limit_commits!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    now = utc_now_iso()

    mined: list[dict[str, Any]] = []
    mined.extend(_mine_git_reverts(root, limit_commits=limit_commits, recorded_at=now))
    mined.extend(_mine_experiment_failures(resolved_state, recorded_at=now))
    mined.extend(_mine_research_dead_ends(root, resolved_state, recorded_at=now))

    def _merge_and_optionally_write() -> tuple[list[dict[str, Any]], int]:
        existing = load_episodic_episodes(root, state_dir=resolved_state)
        by_id: dict[str, dict[str, Any]] = {str(ep["id"]): ep for ep in existing}
        added = 0
        for ep in mined:
            ep_id = str(ep["id"])
            if ep_id not in by_id:
                by_id[ep_id] = ep
                added += 1
        merged = list(by_id.values())
        if write:
            ep_path = _episodic_path(resolved_state)
            ep_path.parent.mkdir(parents=True, exist_ok=True)
            body = "".join(json.dumps(ep, separators=(",", ":")) + "\n" for ep in merged)
            atomic_write_text(ep_path, body)
        return merged, added

    if write:
        with state_lock(resolved_state, "episodic-memory"):
            merged, added_count = _merge_and_optionally_write()
    else:
        merged, added_count = _merge_and_optionally_write()

    by_source = {src: 0 for src in VALID_EPISODE_SOURCES}
    for ep in merged:
        src = str(ep.get("source", ""))
        if src in by_source:
            by_source[src] += 1

    return {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "total_episodes": len(merged),
        "added_episodes": added_count,
        "by_source": by_source,
        "episodes": merged,
    }


def _path_matches_trigger(target_path: str, trigger: str) -> bool:
    norm_target = _normalize_rel(target_path)
    norm_trigger = _normalize_rel(trigger)
    if not norm_target or not norm_trigger:
        return False
    if norm_target == norm_trigger:
        return True
    if fnmatch.fnmatchcase(norm_target, norm_trigger):
        return True
    if "**/" in norm_trigger:
        collapsed = norm_trigger.replace("**/", "")
        if fnmatch.fnmatchcase(norm_target, collapsed):
            return True
    if norm_target.startswith(norm_trigger + "/") or norm_trigger.startswith(norm_target + "/"):
        return True
    return False


def query_episodic_warnings(
    repo: Path | None = None,
    *,
    paths: list[str],
    state_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Return distilled episodic warnings whose trigger_paths overlap any path in `paths`."""
    clean_paths = _normalize_path_list(paths)
    if not clean_paths:
        return []

    episodes = load_episodic_episodes(repo, state_dir=state_dir)
    if not episodes:
        return []

    matched: list[dict[str, Any]] = []
    for ep in episodes:
        triggers = ep.get("trigger_paths")
        if not isinstance(triggers, list) or not triggers:
            continue
        if any(
            isinstance(trig, str) and _path_matches_trigger(tp, trig)
            for tp in clean_paths
            for trig in triggers
        ):
            matched.append(ep)
    return matched
