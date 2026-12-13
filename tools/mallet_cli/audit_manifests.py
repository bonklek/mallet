"""Audit manifest loading, tree-state discovery, contract-dependency helpers, and compaction."""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_snapshot import (
    _display_path,
    _match_pattern,
    _strip_dot_slash,
    atomic_write_json,
    batch_read_git_blobs,
    ensure_contained_path,
    list_tracked_blobs,
    resolve_repo_root,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
    validate_run_id,
)

_TRAILER_RE = re.compile(r"^([A-Za-z0-9-]+)\s*:\s*(.*)$")


def parse_trailers(text: str) -> dict[str, list[str]]:
    trailers: dict[str, list[str]] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _TRAILER_RE.match(line)
        if not m:
            continue
        key = m.group(1).lower()
        val = m.group(2).strip()
        trailers.setdefault(key, []).append(val)
    return trailers


def _extract_manifest_files(data: dict[str, Any]) -> dict[str, str]:
    raw_files = data.get("files")
    if not isinstance(raw_files, dict):
        return {}
    result: dict[str, str] = {}
    for path, val in raw_files.items():
        if isinstance(val, str) and val:
            result[path] = val
        elif isinstance(val, dict) and isinstance(val.get("blob_sha"), str):
            result[path] = val["blob_sha"]
    return result


def _all_contract_patterns(cfg: dict[str, Any], lens: str | None = None) -> list[str]:
    """Return declared contract path/glob patterns from config (optionally filtered by lens)."""
    raw = cfg.get("contract_dependencies")
    if not isinstance(raw, list):
        return []
    patterns: list[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        if lens is not None:
            raw_lenses = entry.get("lenses")
            if isinstance(raw_lenses, list) and raw_lenses and lens not in raw_lenses:
                continue
        for c in entry.get("contracts") or []:
            if isinstance(c, str) and c.strip():
                patterns.append(c.strip())
    return patterns


def _portable_manifest_ref(manifest_abs: Path, root: Path, state_dir: Path) -> str:
    """Return repo-relative path when inside repo, else portable state://audits/<file> (never an absolute home path)."""
    resolved_manifest = manifest_abs.resolve()
    resolved_root = root.resolve()
    if resolved_manifest.is_relative_to(resolved_root):
        return resolved_manifest.relative_to(resolved_root).as_posix()
    resolved_state = state_dir.resolve()
    if resolved_manifest.is_relative_to(resolved_state):
        return "state://" + resolved_manifest.relative_to(resolved_state).as_posix()
    return f"state://audits/{resolved_manifest.name}"


def load_manifest(
    repo: Path,
    manifest_path: str,
    commit_sha: str | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any] | None:
    stripped = manifest_path.strip()
    if not stripped:
        return None
    resolved_repo = repo.resolve()
    resolved_state = resolve_state_dir(resolved_repo, state_dir)

    if stripped.startswith("state://"):
        rel_in_state = stripped[len("state://"):].replace("\\", "/").lstrip("/")
        if not rel_in_state:
            return None
        try:
            disk_path = ensure_contained_path(resolved_state, resolved_state / rel_in_state)
        except ValueError:
            return None
        if disk_path.is_file():
            try:
                parsed = json.loads(disk_path.read_text(encoding="utf-8"))
                return parsed if isinstance(parsed, dict) else None
            except (json.JSONDecodeError, OSError):
                return None
        return None

    rel = _strip_dot_slash(stripped.replace("\\", "/"))
    if commit_sha and not Path(rel).is_absolute() and ".." not in Path(rel).parts:
        proc = run_git(repo, ["show", f"{commit_sha}:{rel}"], check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                parsed = json.loads(proc.stdout)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass

    candidates: list[Path] = []
    raw_path = Path(stripped)
    if raw_path.is_absolute():
        for base in (resolved_repo, resolved_state):
            try:
                candidates.append(ensure_contained_path(base, raw_path))
                break
            except ValueError:
                continue
    else:
        try:
            candidates.append(ensure_contained_path(resolved_repo, resolved_repo / rel))
        except ValueError:
            pass
        if state_dir is not None and Path(rel).name:
            try:
                candidates.append(
                    ensure_contained_path(resolved_state / "audits", resolved_state / "audits" / Path(rel).name)
                )
            except ValueError:
                pass

    for disk_path in candidates:
        if disk_path.is_file():
            try:
                parsed = json.loads(disk_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    return parsed
            except (json.JSONDecodeError, OSError):
                continue
    return None


def _parse_inline_files_trailer(values: list[str]) -> dict[str, str]:
    files: dict[str, str] = {}
    for val in values:
        for item in val.split(","):
            item = item.strip()
            if "=" in item:
                path, sha = item.split("=", 1)
                if path.strip() and sha.strip():
                    files[path.strip()] = sha.strip()
    return files


def _parse_lens_version(value: Any) -> int:
    try:
        v = int(value)
        return v if v >= 1 else 1
    except (TypeError, ValueError):
        return 1


def _record_audit_entries(
    audited_by_path: dict[str, dict[str, Any]],
    audited_by_blob: dict[str, list[dict[str, Any]]],
    files: dict[str, str],
    commit_sha: str | None,
    run_id: str | None,
    manifest_path: str | None,
    source: str,
    lens_version: int = 1,
    scope_type: str = "file",
    created_at: str = "",
    contract_blobs: dict[str, str] | None = None,
) -> None:
    clean_contracts = (
        {str(k): str(v) for k, v in contract_blobs.items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(contract_blobs, dict)
        else {}
    )
    for path, blob_sha in files.items():
        entry = {
            "path": path,
            "blob_sha": blob_sha,
            "commit_sha": commit_sha,
            "run_id": run_id,
            "manifest": manifest_path,
            "source": source,
            "lens_version": lens_version,
            "scope_type": scope_type,
            "created_at": created_at,
            "contract_blobs": clean_contracts,
        }
        existing = audited_by_path.get(path)
        if existing is None or (
            created_at
            and (created_at, lens_version)
            > (existing.get("created_at", ""), _parse_lens_version(existing.get("lens_version", 1)))
        ):
            audited_by_path[path] = entry
        blob_entries = audited_by_blob.setdefault(blob_sha, [])
        if not any(e["path"] == path for e in blob_entries):
            blob_entries.append(entry)


def _collect_tree_state_manifests(
    repo: Path,
    target_lens: str,
    state_dir: Path,
) -> list[tuple[str, dict[str, Any], str]]:
    """Load manifests from state_dir/audits/ and HEAD:.mallet/audits/ via single batched git cat-file."""
    found: dict[str, tuple[str, dict[str, Any], str]] = {}

    audits_dir = state_dir / "audits"
    if audits_dir.is_dir():
        for mf in sorted(audits_dir.glob("*.json")):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            if str(data.get("lens", "")).strip().lower() != target_lens:
                continue
            key = str(data.get("run_id") or mf.stem)
            found[key] = (_display_path(mf, repo), data, "state-dir")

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
                if not isinstance(data, dict):
                    continue
                if str(data.get("lens", "")).strip().lower() != target_lens:
                    continue
                key = str(data.get("run_id") or Path(rel).stem)
                if key not in found:
                    found[key] = (rel, data, "head-tree")

    ordered = list(found.values())
    ordered.sort(
        key=lambda item: (
            str(item[1].get("created_at", "")),
            _parse_lens_version(item[1].get("lens_version", 1)),
            str(item[1].get("run_id", "")),
        ),
        reverse=True,
    )
    return ordered


def _applicable_contract_rules(cfg: dict[str, Any], lens: str) -> list[dict[str, Any]]:
    raw_rules = cfg.get("contract_dependencies")
    if not isinstance(raw_rules, list):
        return []
    target_lens = lens.strip().lower()
    applicable: list[dict[str, Any]] = []
    for rule in raw_rules:
        if not isinstance(rule, dict):
            continue
        contracts = rule.get("contracts")
        dependents = rule.get("dependents")
        if not isinstance(contracts, list) or not isinstance(dependents, list):
            continue
        rule_lenses = rule.get("lenses")
        if isinstance(rule_lenses, list) and rule_lenses:
            if target_lens not in {str(x).strip().lower() for x in rule_lenses if str(x).strip()}:
                continue
        applicable.append(
            {
                "name": str(rule.get("name") or "contract"),
                "contracts": [str(c) for c in contracts if str(c).strip()],
                "dependents": [str(d) for d in dependents if str(d).strip()],
            }
        )
    return applicable


def _matching_contracts_for_file(
    rel_path: str,
    rules: list[dict[str, Any]],
    snapshot_blobs: dict[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Return ({contract_path: blob_sha}, contract_patterns) for all rules where rel_path is a dependent."""
    matched_patterns: list[str] = []
    for rule in rules:
        if any(_match_pattern(rel_path, dep) for dep in rule["dependents"]):
            matched_patterns.extend(rule["contracts"])
    if not matched_patterns:
        return {}, []
    contracts: dict[str, str] = {}
    for c_path, sha in snapshot_blobs.items():
        if any(_match_pattern(c_path, pat) for pat in matched_patterns):
            contracts[c_path] = sha
    return contracts, matched_patterns


def _stale_contracts_for_file(
    rel_path: str,
    audited_entry: dict[str, Any],
    rules: list[dict[str, Any]],
    current_blobs: dict[str, str],
) -> list[dict[str, str]]:
    if not rules:
        return []
    current_contracts, matched_patterns = _matching_contracts_for_file(rel_path, rules, current_blobs)
    if not matched_patterns:
        return []
    recorded_all = audited_entry.get("contract_blobs") or {}
    recorded_relevant = {
        c_path: sha
        for c_path, sha in recorded_all.items()
        if any(_match_pattern(c_path, pat) for pat in matched_patterns)
    }
    stale: list[dict[str, str]] = []
    for c_path in sorted(set(current_contracts.keys()) | set(recorded_relevant.keys())):
        cur_sha = current_contracts.get(c_path)
        rec_sha = recorded_relevant.get(c_path)
        if cur_sha is None and rec_sha is not None:
            stale.append({"contract": c_path, "reason": "deleted"})
        elif cur_sha is not None and rec_sha is None:
            stale.append({"contract": c_path, "reason": "added"})
        elif cur_sha != rec_sha:
            stale.append({"contract": c_path, "reason": "modified"})
    return stale


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "audit"


def compact_audits(
    repo: Path | None,
    lens: str,
    state_dir: Path | None = None,
    dry_run: bool = False,
    prune_deleted: bool = False,
) -> dict[str, Any]:
    """Roll up per-lens manifests partitioned by lens_version (never inflating v1 files to v2) with optional dead-path pruning."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    audits_dir = resolved_state / "audits"
    target_lens = lens.strip().lower()

    if not audits_dir.is_dir():
        return {
            "ok": True,
            "compacted": False,
            "dry_run": dry_run,
            "prune_deleted": prune_deleted,
            "lens": lens,
            "source_manifests": 0,
            "removed_manifests": [],
            "output_manifest": None,
            "output_manifests": [],
            "files_count": 0,
            "pruned_deleted_count": 0,
        }

    head_blobs = list_tracked_blobs(root, ref="HEAD") if prune_deleted else None

    with state_lock(resolved_state, "audits"):
        matched: list[tuple[Path, dict[str, Any]]] = []
        for mf in sorted(audits_dir.glob("*.json")):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(data, dict) and str(data.get("lens", "")).strip().lower() == target_lens:
                matched.append((mf, data))

        if len(matched) == 0 or (len(matched) == 1 and not prune_deleted):
            return {
                "ok": True,
                "compacted": False,
                "dry_run": dry_run,
                "prune_deleted": prune_deleted,
                "lens": lens,
                "source_manifests": len(matched),
                "removed_manifests": [],
                "output_manifest": _display_path(matched[0][0], root) if matched else None,
                "output_manifests": [_display_path(matched[0][0], root)] if matched else [],
                "files_count": len(_extract_manifest_files(matched[0][1])) if matched else 0,
                "pruned_deleted_count": 0,
            }

        # Sort oldest -> newest so the most recent audit per path always wins (never drop a newer lower-version blob audit)
        matched.sort(key=lambda item: (str(item[1].get("created_at", "")), _parse_lens_version(item[1].get("lens_version", 1)), str(item[1].get("run_id", ""))))

        latest_per_path: dict[str, dict[str, Any]] = {}
        for _, data in matched:
            lv = _parse_lens_version(data.get("lens_version", 1))
            created = str(data.get("created_at", ""))
            st = "subsystem" if data.get("scope_type") == "subsystem" else "file"
            md = data.get("mode") if isinstance(data.get("mode"), str) and data["mode"] in ("pr", "issue", "hybrid", "note") else "pr"
            raw_contracts = data.get("contract_blobs")
            clean_contracts = (
                {str(k): str(v) for k, v in raw_contracts.items() if isinstance(k, str) and isinstance(v, str)}
                if isinstance(raw_contracts, dict)
                else {}
            )
            for fpath, sha in _extract_manifest_files(data).items():
                prev = latest_per_path.get(fpath)
                if prev is None or (created, lv) >= (prev["created_at"], prev["lens_version"]):
                    latest_per_path[fpath] = {
                        "blob_sha": sha,
                        "lens_version": lv,
                        "created_at": created,
                        "scope_type": st,
                        "mode": md,
                        "contract_blobs": clean_contracts,
                    }

        head_proc = run_git(root, ["rev-parse", "HEAD"], check=False)
        head_commit = head_proc.stdout.strip() if head_proc.returncode == 0 else ""
        date_prefix = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")

        # Group each path into the lens_version bucket of its most recent audit
        by_version: dict[int, dict[str, dict[str, Any]]] = {}
        pruned_deleted_count = 0
        for fpath, info in latest_per_path.items():
            if head_blobs is not None and fpath not in head_blobs:
                pruned_deleted_count += 1
                continue
            by_version.setdefault(info["lens_version"], {})[fpath] = info

        # Idempotency check: if existing manifests already match the exact per-lens_version buckets with 0 pruned paths, do not churn filenames
        if pruned_deleted_count == 0 and len(matched) == len(by_version):
            existing_by_lv: dict[int, tuple[Path, dict[str, Any]]] = {}
            unique_lvs = True
            for mp, mdata in matched:
                mlv = _parse_lens_version(mdata.get("lens_version", 1))
                if mlv in existing_by_lv:
                    unique_lvs = False
                    break
                existing_by_lv[mlv] = (mp, mdata)
            if unique_lvs and set(existing_by_lv.keys()) == set(by_version.keys()):
                already_minimal = True
                for lv, bucket_paths in by_version.items():
                    _mp, mdata = existing_by_lv[lv]
                    expected_files = {fp: inf["blob_sha"] for fp, inf in sorted(bucket_paths.items())}
                    if _extract_manifest_files(mdata) != expected_files:
                        already_minimal = False
                        break
                if already_minimal:
                    ordered_existing = [
                        _display_path(existing_by_lv[lv][0], root)
                        for lv in sorted(existing_by_lv.keys(), reverse=True)
                    ]
                    return {
                        "ok": True,
                        "compacted": False,
                        "dry_run": dry_run,
                        "prune_deleted": prune_deleted,
                        "lens": lens,
                        "source_manifests": len(matched),
                        "removed_manifests": [],
                        "output_manifest": ordered_existing[0] if ordered_existing else None,
                        "output_manifests": ordered_existing,
                        "files_count": sum(len(b) for b in by_version.values()),
                        "pruned_deleted_count": 0,
                        "max_lens_version": max(by_version.keys()) if by_version else 1,
                    }

        output_specs: list[tuple[Path, dict[str, Any]]] = []
        total_files = 0
        max_lv = max(by_version.keys()) if by_version else 1

        for lv in sorted(by_version.keys(), reverse=True):
            bucket_paths = by_version[lv]
            if not bucket_paths:
                continue
            filtered = {fpath: info["blob_sha"] for fpath, info in sorted(bucket_paths.items())}
            bucket_created_at = max((info["created_at"] for info in bucket_paths.values() if info["created_at"]), default=utc_now_iso())
            scope_type = "subsystem" if any(info["scope_type"] == "subsystem" for info in bucket_paths.values()) else "file"
            newest_info = max(bucket_paths.values(), key=lambda i: i["created_at"])
            mode = newest_info["mode"]
            merged_contracts: dict[str, str] = {}
            for info in sorted(bucket_paths.values(), key=lambda i: i["created_at"]):
                for c_path, c_sha in (info.get("contract_blobs") or {}).items():
                    merged_contracts[c_path] = c_sha

            total_files += len(filtered)
            compact_run_id = validate_run_id(
                f"{date_prefix}-{_slugify(lens)}-v{lv}-compact-{uuid.uuid4().hex[:6]}"
            )
            out_path = ensure_contained_path(audits_dir, audits_dir / f"{compact_run_id}.json")
            consolidated: dict[str, Any] = {
                "version": MALLET_VERSION,
                "run_id": compact_run_id,
                "lens": lens,
                "lens_version": lv,
                "scope_type": scope_type,
                "mode": mode,
                "created_at": bucket_created_at,
                "head_commit": head_commit,
                "files": filtered,
            }
            if merged_contracts:
                consolidated["contract_blobs"] = dict(sorted(merged_contracts.items()))
            output_specs.append((out_path, consolidated))

        removed_paths = [_display_path(p, root) for p, _ in matched]
        out_displays = [_display_path(p, root) for p, _ in output_specs]
        if not dry_run:
            written_resolved = {p.resolve() for p, _ in output_specs}
            for out_path, payload in output_specs:
                atomic_write_json(out_path, payload)
            for old_path, _ in matched:
                if old_path.resolve() not in written_resolved:
                    old_path.unlink(missing_ok=True)

    return {
        "ok": True,
        "compacted": True,
        "dry_run": dry_run,
        "prune_deleted": prune_deleted,
        "lens": lens,
        "source_manifests": len(matched),
        "removed_manifests": removed_paths,
        "output_manifest": out_displays[0] if out_displays else None,
        "output_manifests": out_displays,
        "files_count": total_files,
        "pruned_deleted_count": pruned_deleted_count,
        "max_lens_version": max_lv,
    }
