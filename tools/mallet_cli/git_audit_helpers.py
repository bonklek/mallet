"""Cohesive config, trailer/note history, scoring, and snapshot validation helpers for git_audit."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from . import DEFAULT_NOTES_REF, MALLET_VERSION
from .audit_manifests import (
    _extract_manifest_files,
    _parse_inline_files_trailer,
    _parse_lens_version,
    _record_audit_entries,
    load_manifest,
    parse_trailers,
)
from .git_snapshot import (
    EMPTY_BLOB_SHA,
    _batch_hash_object,
    _match_pattern,
    list_snapshot_blobs,
    list_tracked_blobs,
    resolve_state_dir,
    run_git,
)

DEFAULT_IGNORE_PATTERNS: list[str] = [
    ".mallet/**",
    ".git/**",
    "**/node_modules/**",
    "node_modules/**",
    "**/vendor/**",
    "vendor/**",
    "**/dist/**",
    "dist/**",
    "**/build/**",
    "**/target/**",
    "**/__pycache__/**",
    "**/*.pb.go",
    "**/*_generated.*",
    "**/*.generated.*",
    "**/*.lock",
    "**/package-lock.json",
    "**/yarn.lock",
    "**/pnpm-lock.yaml",
    "**/Cargo.lock",
    "**/poetry.lock",
    "**/uv.lock",
    "**/*.min.js",
    "**/*.min.css",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.gif",
    "**/*.ico",
    "**/*.pdf",
    "**/*.wasm",
]

DEFAULT_CONFIG: dict[str, Any] = {
    "version": MALLET_VERSION,
    "ignore_patterns": DEFAULT_IGNORE_PATTERNS,
    "priority_paths": [],
    "max_open_issues": 15,
    "default_mode": "pr",
    "default_snapshot": "head",
    "notes_ref": DEFAULT_NOTES_REF,
}


def load_config(repo: Path, state_dir: Path | None = None) -> dict[str, Any]:
    mallet_dir = resolve_state_dir(repo, state_dir)
    config_path = mallet_dir / "config.json"
    if not config_path.is_file():
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return dict(DEFAULT_CONFIG)
    merged = dict(DEFAULT_CONFIG)
    merged.update(data)
    if "default_ambition" not in data and isinstance(data.get("ambition"), str) and data["ambition"].strip():
        merged["default_ambition"] = data["ambition"].strip()
    return merged


def load_ignore_patterns(repo: Path, state_dir: Path | None = None) -> list[str]:
    cfg = load_config(repo, state_dir=state_dir)
    patterns = list(cfg.get("ignore_patterns", DEFAULT_IGNORE_PATTERNS))
    extra_globs = cfg.get("ignore_globs")
    if isinstance(extra_globs, list):
        patterns.extend(str(g) for g in extra_globs if g)
    ignore_file = repo / ".malletignore"
    if ignore_file.is_file():
        for raw_line in ignore_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            patterns.append(line)
    return patterns


def _collect_commit_trailer_audits(
    repo: Path,
    target_lens: str,
    resolved_state: Path,
    history_depth: int,
    audited_by_path: dict[str, dict[str, Any]],
    audited_by_blob: dict[str, list[dict[str, Any]]],
    runs: list[dict[str, Any]],
    seen_run_ids: set[str],
    record_from_manifest: Callable[..., None],
) -> None:
    """Walk bounded git commit history for Mallet-* trailers and record matching audits."""
    if history_depth == 0:
        return
    log_args = ["log", "--format=%H%x1f%(trailers:only,unfold)%x1e"]
    if history_depth > 0:
        log_args.extend(["-n", str(history_depth)])
    proc = run_git(repo, log_args, check=False)
    if proc.returncode != 0 or not proc.stdout:
        return

    for record in proc.stdout.split("\x1e"):
        record = record.strip()
        if not record or "\x1f" not in record:
            continue
        commit_sha, trailers_raw = record.split("\x1f", 1)
        commit_sha = commit_sha.strip()
        if not trailers_raw.strip():
            continue
        trailers = parse_trailers(trailers_raw)
        lenses = [v.lower() for v in trailers.get("mallet-lens", [])]
        if target_lens not in lenses:
            continue

        run_id = (trailers.get("mallet-run-id") or [None])[0]
        trailer_lv = _parse_lens_version((trailers.get("mallet-lens-version") or [1])[0])
        manifest_paths = trailers.get("mallet-audited-manifest", [])
        inline_files = _parse_inline_files_trailer(trailers.get("mallet-audited-files", []))

        loaded_count = 0
        for mpath in manifest_paths:
            manifest = load_manifest(repo, mpath, commit_sha=commit_sha, state_dir=resolved_state)
            if manifest is None:
                continue
            if str(manifest.get("lens", "")).lower() not in ("", target_lens):
                continue
            mfiles = _extract_manifest_files(manifest)
            record_from_manifest(
                manifest,
                mfiles,
                commit_sha=commit_sha,
                run_id=run_id or manifest.get("run_id"),
                manifest_path=mpath,
                source="commit-trailer",
                default_lv=trailer_lv,
            )
            loaded_count += len(mfiles)

        if inline_files:
            _record_audit_entries(
                audited_by_path,
                audited_by_blob,
                inline_files,
                commit_sha=commit_sha,
                run_id=run_id,
                manifest_path=None,
                source="commit-inline-trailer",
                lens_version=trailer_lv,
            )
            loaded_count += len(inline_files)

        if not (isinstance(run_id, str) and run_id in seen_run_ids):
            if isinstance(run_id, str) and run_id:
                seen_run_ids.add(run_id)
            runs.append(
                {
                    "run_id": run_id,
                    "commit_sha": commit_sha,
                    "manifests": manifest_paths,
                    "files_loaded": loaded_count,
                    "source": "commit-trailer",
                }
            )


def _collect_git_note_audits(
    repo: Path,
    target_lens: str,
    resolved_notes_ref: str,
    resolved_state: Path,
    runs: list[dict[str, Any]],
    record_from_manifest: Callable[..., None],
) -> None:
    """Read optional git notes under refs/notes/mallet and record matching audits."""
    notes_list = run_git(repo, ["notes", f"--ref={resolved_notes_ref}", "list"], check=False)
    if notes_list.returncode != 0 or not notes_list.stdout.strip():
        return

    commit_order: dict[str, int] = {}
    log_shas = run_git(repo, ["rev-list", "HEAD"], check=False)
    if log_shas.returncode == 0:
        for idx, sha in enumerate(log_shas.stdout.splitlines()):
            commit_order[sha.strip()] = idx

    note_pairs: list[tuple[int, str, str]] = []
    for line in notes_list.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) == 2:
            note_blob, target_commit = parts
            note_pairs.append((commit_order.get(target_commit, 10**9), note_blob, target_commit))
    note_pairs.sort(key=lambda item: item[0])

    for _, note_blob, target_commit in note_pairs:
        note_show = run_git(repo, ["show", note_blob], check=False)
        if note_show.returncode != 0 or not note_show.stdout.strip():
            continue
        note_text = note_show.stdout.strip()
        note_trailers = parse_trailers(note_text)
        note_lenses = [v.lower() for v in note_trailers.get("mallet-lens", [])]

        note_json: dict[str, Any] | None = None
        if note_text.startswith("{"):
            try:
                parsed = json.loads(note_text)
                if isinstance(parsed, dict):
                    note_json = parsed
            except json.JSONDecodeError:
                note_json = None

        if note_json is not None:
            if str(note_json.get("lens", "")).lower() != target_lens:
                continue
            run_id = note_json.get("run_id")
            mfiles = _extract_manifest_files(note_json)
            manifest_path = note_json.get("manifest")
            if not mfiles and isinstance(manifest_path, str):
                manifest = load_manifest(repo, manifest_path, commit_sha=target_commit, state_dir=resolved_state)
                if manifest:
                    mfiles = _extract_manifest_files(manifest)
            record_from_manifest(
                note_json,
                mfiles,
                commit_sha=target_commit,
                run_id=run_id,
                manifest_path=manifest_path,
                source="git-note",
            )
            runs.append(
                {
                    "run_id": run_id,
                    "commit_sha": target_commit,
                    "manifests": [manifest_path] if manifest_path else [],
                    "files_loaded": len(mfiles),
                    "source": "git-note",
                }
            )
        elif target_lens in note_lenses:
            run_id = (note_trailers.get("mallet-run-id") or [None])[0]
            manifest_paths = note_trailers.get("mallet-audited-manifest", [])
            loaded_count = 0
            for mpath in manifest_paths:
                manifest = load_manifest(repo, mpath, commit_sha=target_commit, state_dir=resolved_state)
                if manifest is None:
                    continue
                mfiles = _extract_manifest_files(manifest)
                record_from_manifest(
                    manifest,
                    mfiles,
                    commit_sha=target_commit,
                    run_id=run_id or manifest.get("run_id"),
                    manifest_path=mpath,
                    source="git-note",
                )
                loaded_count += len(mfiles)
            runs.append(
                {
                    "run_id": run_id,
                    "commit_sha": target_commit,
                    "manifests": manifest_paths,
                    "files_loaded": loaded_count,
                    "source": "git-note",
                }
            )


def _score_file(
    path: str,
    status: str,
    churn: int,
    priority_paths: list[str],
    extra_reason: str | None = None,
) -> tuple[int, str]:
    base_weights = {
        "modified_since_audit": 100,
        "stale_lens_version": 80,
        "stale_dependency": 70,
        "never_audited": 50,
        "renamed_since_audit": 10,
    }
    score = base_weights.get(status, 0)
    reasons = [extra_reason or status]

    if priority_paths and any(_match_pattern(path, pat) for pat in priority_paths):
        score += 50
        reasons.append("priority_path")

    if churn > 0:
        churn_boost = min(churn * 5, 50)
        score += churn_boost
        reasons.append(f"churn_90d={churn}")

    return score, ", ".join(reasons)


def _find_moved_source(
    cur_sha: str,
    audited_by_blob: dict[str, list[dict[str, Any]]],
    current_head_blobs: dict[str, str],
) -> dict[str, Any] | None:
    """Return a prior audit entry only if the file is non-empty and its prior path no longer exists in HEAD."""
    if cur_sha == EMPTY_BLOB_SHA:
        return None
    candidates = audited_by_blob.get(cur_sha, [])
    for entry in candidates:
        prior_path = entry.get("path")
        if isinstance(prior_path, str) and prior_path not in current_head_blobs:
            return entry
    return None


def _resolve_record_paths(root: Path, files: list[str]) -> list[str]:
    """Validate and normalize repo-relative file paths for record_audit."""
    resolved_paths: list[str] = []
    for raw_path in files:
        candidate = Path(raw_path)
        abs_path = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
        try:
            rel_path = abs_path.relative_to(root).as_posix()
        except ValueError as exc:
            raise ValueError(f"File is outside repository root {root}: {raw_path}") from exc
        if rel_path not in resolved_paths:
            resolved_paths.append(rel_path)
    return resolved_paths


def _resolve_record_blobs(
    root: Path,
    resolved_paths: list[str],
    resolved_snapshot: str,
) -> tuple[dict[str, str], dict[str, str]]:
    """Return (file_blobs, snapshot_blobs) for record_audit under fail-closed head or worktree mode."""
    file_blobs: dict[str, str] = {}
    if resolved_snapshot == "head":
        snapshot_blobs = list_tracked_blobs(root, ref="HEAD")
        missing_in_head = [p for p in resolved_paths if p not in snapshot_blobs]
        if missing_in_head:
            raise FileNotFoundError(
                f"Audited file is not in HEAD (use --snapshot worktree for uncommitted files): {', '.join(missing_in_head)}"
            )
        deleted_on_disk = [p for p in resolved_paths if not (root / p).is_file()]
        if deleted_on_disk:
            raise ValueError(
                f"Audited file has uncommitted deletion on disk in --snapshot head mode "
                f"(commit changes or use --snapshot worktree): {', '.join(deleted_on_disk)}"
            )
        worktree_hashes = _batch_hash_object(root, resolved_paths)
        dirty_files = [p for p in resolved_paths if worktree_hashes[p] != snapshot_blobs[p]]
        if dirty_files:
            raise ValueError(
                f"Audited file has uncommitted edits in --snapshot head mode "
                f"(commit changes first or use --snapshot worktree): {', '.join(dirty_files)}"
            )
        for rel_path in resolved_paths:
            file_blobs[rel_path] = snapshot_blobs[rel_path]
        return file_blobs, snapshot_blobs

    for rel_path in resolved_paths:
        if not (root / rel_path).is_file():
            raise FileNotFoundError(f"Audited file does not exist: {rel_path}")
    file_blobs = _batch_hash_object(root, resolved_paths)
    snapshot_blobs = list_snapshot_blobs(root, snapshot="worktree")
    return file_blobs, snapshot_blobs
