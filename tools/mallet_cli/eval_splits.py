"""Deterministic train/val/test eval splitter, leakage guard, and split-aware path loader."""

from __future__ import annotations

import glob as globlib
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from .git_audit import (
    atomic_write_json,
    ensure_contained_path,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
    validate_run_id,
)
from .verifier_guard import check_lock, create_lock

VALID_SPLIT_NAMES: tuple[str, ...] = ("train", "val", "test")
_WHITESPACE_RE = re.compile(r"\s+")


def _splits_dir(resolved_state: Path) -> Path:
    return resolved_state / "evals" / "splits"


def _split_manifest_path(resolved_state: Path, split_id: str) -> Path:
    clean_id = validate_run_id(split_id)
    base = _splits_dir(resolved_state)
    return ensure_contained_path(base, base / f"{clean_id}.json")


def _norm_rel(raw: str) -> str:
    norm = raw.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.strip("/")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _norm_sha256_text(text: str) -> str:
    collapsed = _WHITESPACE_RE.sub(" ", text).strip().lower()
    return hashlib.sha256(collapsed.encode("utf-8")).hexdigest()


def _expand_input_files(root: Path, input_paths: list[str]) -> list[Path]:
    if not isinstance(input_paths, list) or not input_paths:
        raise ValueError("input_paths must be a non-empty list of repo-relative paths or globs.")
    matched: list[Path] = []
    seen: set[str] = set()
    for raw in input_paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"Invalid input path: {raw!r}")
        pat = raw.strip()
        if pat.startswith("/") or ".." in Path(pat).parts:
            raise ValueError(f"Input path must be repo-relative without '..': {raw!r}")
        candidates: list[Path] = []
        if any(ch in pat for ch in ("*", "?", "[")):
            for hit in sorted(globlib.glob(str(root / pat), recursive=True)):
                p = Path(hit)
                if p.is_file():
                    candidates.append(p)
        else:
            p = root / pat
            if p.is_dir():
                candidates.extend(sorted(c for c in p.rglob("*") if c.is_file()))
            elif p.is_file():
                candidates.append(p)
            else:
                raise FileNotFoundError(f"Input path not found: {raw}")
        for cand in candidates:
            resolved = ensure_contained_path(root, cand)
            rel = resolved.relative_to(root).as_posix()
            if rel not in seen:
                seen.add(rel)
                matched.append(resolved)
    if not matched:
        raise ValueError("No files matched input_paths.")
    return sorted(matched, key=lambda p: p.relative_to(root).as_posix())


def _extract_items(
    root: Path,
    files: list[Path],
    stratify_by: str,
) -> tuple[str, list[dict[str, str]]]:
    if len(files) == 1 and files[0].suffix.lower() == ".jsonl":
        rel = files[0].relative_to(root).as_posix()
        items: list[dict[str, str]] = []
        raw_text = files[0].read_text(encoding="utf-8")
        for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at {rel}:{line_no}: {exc.msg}") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"Expected JSON object at {rel}:{line_no}.")
            item_key = str(obj.get("id") or f"{rel}#L{line_no}").strip()
            stratum = str(obj.get(stratify_by, "")) if stratify_by else ""
            canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"))
            items.append(
                {
                    "key": item_key,
                    "path": rel,
                    "sha256": _sha256_bytes(canonical.encode("utf-8")),
                    "norm_sha256": _norm_sha256_text(canonical),
                    "stratum": stratum,
                }
            )
        if not items:
            raise ValueError(f"JSONL file contains no items: {rel}")
        return "jsonl", items

    items = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        raw_bytes = path.read_bytes()
        text = raw_bytes.decode("utf-8", errors="replace")
        stratum = path.parent.relative_to(root).as_posix() if stratify_by == "dir" else ""
        items.append(
            {
                "key": rel,
                "path": rel,
                "sha256": _sha256_bytes(raw_bytes),
                "norm_sha256": _norm_sha256_text(text),
                "stratum": stratum,
            }
        )
    return "files", items


def _allocate_counts(n: int, ratios: tuple[int, int, int]) -> tuple[int, int, int]:
    total_r = sum(ratios)
    exact = [(n * r) / total_r for r in ratios]
    counts = [int(x) for x in exact]
    remainder = n - sum(counts)
    order = sorted(range(3), key=lambda idx: (-(exact[idx] - counts[idx]), idx))
    for idx in order[:remainder]:
        counts[idx] += 1
    return counts[0], counts[1], counts[2]


def _assign_deterministic_splits(
    items: list[dict[str, str]],
    seed: int,
    ratios: tuple[int, int, int],
    stratify_by: str,
) -> dict[str, list[dict[str, str]]]:
    def _rank_key(item: dict[str, str]) -> str:
        raw = f"{seed}:{item['sha256']}:{item['key']}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    groups: dict[str, list[dict[str, str]]] = {}
    for item in items:
        gkey = item["stratum"] if stratify_by else "__all__"
        groups.setdefault(gkey, []).append(item)

    splits: dict[str, list[dict[str, str]]] = {"train": [], "val": [], "test": []}
    for gkey in sorted(groups.keys()):
        ordered = sorted(groups[gkey], key=_rank_key)
        n_train, n_val, _n_test = _allocate_counts(len(ordered), ratios)
        splits["train"].extend(ordered[:n_train])
        splits["val"].extend(ordered[n_train : n_train + n_val])
        splits["test"].extend(ordered[n_train + n_val :])

    for name in VALID_SPLIT_NAMES:
        splits[name].sort(key=lambda it: it["key"])
    return splits


def create_eval_split(
    repo: Path,
    split_id: str,
    input_paths: list[str],
    seed: int = 42,
    ratios: tuple[int, int, int] = (60, 20, 20),
    stratify_by: str = "",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a deterministic split; a split ID binds one immutable partition."""
    clean_id = validate_run_id(split_id)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f"seed must be an integer, got {seed!r}")
    if (
        not isinstance(ratios, (tuple, list))
        or len(ratios) != 3
        or any(isinstance(r, bool) or not isinstance(r, int) or r < 0 for r in ratios)
        or sum(ratios) <= 0
    ):
        raise ValueError(f"ratios must be a 3-tuple of non-negative ints summing > 0, got {ratios!r}")
    ratio_tuple = (int(ratios[0]), int(ratios[1]), int(ratios[2]))
    clean_strat = stratify_by.strip() if isinstance(stratify_by, str) else ""

    root = resolve_repo_root(Path(repo), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    files = _expand_input_files(root, input_paths)
    mode, items = _extract_items(root, files, clean_strat)
    splits = _assign_deterministic_splits(items, seed, ratio_tuple, clean_strat)

    manifest: dict[str, Any] = {
        "version": 1,
        "split_id": clean_id,
        "repo": ".",
        "mode": mode,
        "seed": seed,
        "ratios": list(ratio_tuple),
        "stratify_by": clean_strat,
        "created_at": utc_now_iso(),
        "splits": splits,
        "test_lock_id": None,
    }

    manifest_path = _split_manifest_path(resolved_state, clean_id)
    with state_lock(resolved_state, "eval-splits"):
        if manifest_path.is_file():
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            identity_fields = ("version", "split_id", "repo", "mode", "seed", "ratios", "stratify_by", "splits")
            if not isinstance(existing, dict) or any(existing.get(key) != manifest[key] for key in identity_fields):
                raise ValueError(f"Split '{clean_id}' already identifies a different partition; choose a new split ID.")
            # Retain the original timestamp and test lock. A repeat must not
            # rewrite the manifest whose bytes were locked or recorded.
            manifest = existing
        else:
            evals_path = _split_evaluations_path(resolved_state, clean_id)
            lock_path = resolved_state / "locks" / f"eval-split-{clean_id}-test.lock.json"
            if evals_path.exists() or lock_path.exists():
                raise ValueError(f"Split '{clean_id}' has orphaned evidence; choose a new split ID.")
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(manifest_path, manifest)

    return {
        **manifest,
        "counts": {name: len(splits[name]) for name in VALID_SPLIT_NAMES},
    }


def load_split_paths(
    repo: Path,
    split_spec: str,
    state_dir: Optional[Path] = None,
) -> set[str]:
    """Parse '<split-id>:<split-name>' (default 'test') and return normalized repo-relative paths."""
    if not isinstance(split_spec, str) or not split_spec.strip():
        return set()
    raw = split_spec.strip()
    if ":" in raw:
        split_id, split_name = raw.split(":", 1)
    else:
        split_id, split_name = raw, "test"
    split_id = validate_run_id(split_id.strip())
    split_name = split_name.strip() or "test"
    if split_name not in VALID_SPLIT_NAMES:
        raise ValueError(f"split_name must be one of {VALID_SPLIT_NAMES}, got {split_name!r}")

    root = resolve_repo_root(Path(repo), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    manifest_path = _split_manifest_path(resolved_state, split_id)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Eval split manifest not found: {split_id}")

    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = (doc.get("splits") or {}).get(split_name) or []
    result: set[str] = set()
    for item in entries:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            norm = _norm_rel(item["path"])
            if norm:
                result.add(norm)
        elif isinstance(item, str):
            norm = _norm_rel(item)
            if norm:
                result.add(norm)
    return result


def _live_item_hashes(root: Path, mode: str, item: dict[str, Any]) -> tuple[str, str]:
    sha = str(item.get("sha256", ""))
    norm_sha = str(item.get("norm_sha256", ""))
    if mode == "files" and isinstance(item.get("path"), str):
        p = root / item["path"]
        if p.is_file():
            raw = p.read_bytes()
            sha = _sha256_bytes(raw)
            norm_sha = _norm_sha256_text(raw.decode("utf-8", errors="replace"))
    return sha, norm_sha


def _jsonl_input_drift(root: Path, items: list[dict[str, Any]], stratify_by: str) -> str | None:
    """Compare the current JSONL row inventory to the immutable split snapshot."""
    paths = {item.get("path") for item in items if isinstance(item.get("path"), str)}
    if len(paths) != 1 or any(not isinstance(item.get("path"), str) for item in items):
        return "JSONL split does not identify one dataset file."
    try:
        source = ensure_contained_path(root, root / next(iter(paths)))
        mode, live = _extract_items(root, [source], stratify_by)
    except (OSError, ValueError):
        return "JSONL split dataset is missing or unreadable."

    def inventory(rows: list[dict[str, Any]]) -> Counter[str]:
        fields = ("key", "path", "sha256", "norm_sha256", "stratum")
        return Counter(json.dumps({field: row.get(field) for field in fields}, sort_keys=True) for row in rows)

    if mode != "jsonl" or inventory(live) != inventory(items):
        return "JSONL dataset differs from its split manifest; choose a new split ID for changed inputs."
    return None


def check_eval_splits(
    repo: Path,
    split_id: str,
    lock_test: bool = False,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Check leakage and existing test locks; optionally create the initial test lock."""
    clean_id = validate_run_id(split_id)
    root = resolve_repo_root(Path(repo), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    manifest_path = _split_manifest_path(resolved_state, clean_id)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Eval split manifest not found: {clean_id}")

    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    mode = str(doc.get("mode", "files"))
    splits = doc.get("splits") or {}
    train_items = [it for it in (splits.get("train") or []) if isinstance(it, dict)]
    val_items = [it for it in (splits.get("val") or []) if isinstance(it, dict)]
    test_items = [it for it in (splits.get("test") or []) if isinstance(it, dict)]

    if mode == "jsonl":
        input_drift = _jsonl_input_drift(root, train_items + val_items + test_items, str(doc.get("stratify_by") or ""))
        if input_drift:
            # Stored row hashes no longer describe live input. Do not report
            # them as a clean holdout or create a new test-lock baseline.
            return {
                "ok": False,
                "split_id": clean_id,
                "counts": {"train": len(train_items), "val": len(val_items), "test": len(test_items)},
                "exact_overlaps": [],
                "near_duplicate_leaks": [],
                "input_drift": input_drift,
                "test_lock_ok": None,
                "test_lock_id": doc.get("test_lock_id"),
            }

    dev_items = [("train", it) for it in train_items] + [("val", it) for it in val_items]

    dev_keys: dict[str, str] = {}
    dev_shas: dict[str, tuple[str, str]] = {}
    dev_norms: dict[str, tuple[str, str]] = {}
    for split_lbl, it in dev_items:
        key = str(it.get("key", ""))
        sha, norm_sha = _live_item_hashes(root, mode, it)
        if key:
            dev_keys[key] = split_lbl
        if sha:
            dev_shas[sha] = (split_lbl, key)
        if norm_sha:
            dev_norms[norm_sha] = (split_lbl, key)

    exact_overlaps: list[dict[str, str]] = []
    near_duplicate_leaks: list[dict[str, str]] = []
    for it in test_items:
        t_key = str(it.get("key", ""))
        t_sha, t_norm = _live_item_hashes(root, mode, it)
        is_exact = False
        if t_key and t_key in dev_keys:
            exact_overlaps.append({"kind": "key_overlap", "test_key": t_key, "dev_split": dev_keys[t_key], "dev_key": t_key})
            is_exact = True
        if t_sha and t_sha in dev_shas:
            dev_split, dev_key = dev_shas[t_sha]
            exact_overlaps.append({"kind": "sha256_overlap", "test_key": t_key, "dev_split": dev_split, "dev_key": dev_key})
            is_exact = True
        if not is_exact and t_norm and t_norm in dev_norms:
            dev_split, dev_key = dev_norms[t_norm]
            near_duplicate_leaks.append({"kind": "near_duplicate", "test_key": t_key, "dev_split": dev_split, "dev_key": dev_key})

    test_lock_ok: Optional[bool] = None
    test_lock_id: Optional[str] = doc.get("test_lock_id")
    lock_id = f"eval-split-{clean_id}-test"
    lock_path = resolved_state / "locks" / f"{lock_id}.lock.json"
    # A previously sealed holdout must not become an unlocked pass or be
    # silently re-baselined when its expected lock is missing.
    if test_lock_id is not None and (test_lock_id != lock_id or not lock_path.is_file()):
        test_lock_ok = False
    elif lock_test or lock_path.is_file():
        lock_files: list[str] = []
        sidecars: dict[str, Path] = {}
        try:
            rel_manifest = manifest_path.resolve().relative_to(root.resolve()).as_posix()
            lock_files.append(rel_manifest)
        except ValueError:
            sidecars["split_manifest"] = manifest_path.resolve()
        for it in test_items:
            p_str = _norm_rel(str(it.get("path", "")))
            if p_str and (root / p_str).is_file() and p_str not in lock_files:
                lock_files.append(p_str)
        if lock_path.is_file():
            chk = check_lock(
                lockfile=lock_path,
                repo=root,
                allow_missing_baseline=True,
                sidecars=sidecars or None,
            )
            test_lock_ok = bool(chk.get("ok", False))
            test_lock_id = lock_id
        else:
            if not lock_files:
                raise ValueError("Cannot lock test split: no repo-relative test files or in-repo manifest found.")
            doc["test_lock_id"] = lock_id
            with state_lock(resolved_state, "eval-splits"):
                atomic_write_json(manifest_path, doc)
            create_lock(
                run_id=lock_id,
                files=lock_files,
                repo=root,
                state_dir=resolved_state,
                sidecars=sidecars or None,
            )
            chk = check_lock(
                lockfile=lock_path,
                repo=root,
                allow_missing_baseline=True,
                sidecars=sidecars or None,
            )
            test_lock_ok = bool(chk.get("ok", False))
            test_lock_id = lock_id

    ok = (len(exact_overlaps) == 0) and (len(near_duplicate_leaks) == 0) and (test_lock_ok is not False)
    return {
        "ok": ok,
        "split_id": clean_id,
        "counts": {"train": len(train_items), "val": len(val_items), "test": len(test_items)},
        "exact_overlaps": exact_overlaps,
        "near_duplicate_leaks": near_duplicate_leaks,
        "input_drift": None,
        "test_lock_ok": test_lock_ok,
        "test_lock_id": test_lock_id,
    }


def _split_evaluations_path(resolved_state: Path, split_id: str) -> Path:
    clean_id = validate_run_id(split_id)
    base = _splits_dir(resolved_state)
    return ensure_contained_path(base, base / f"{clean_id}.evaluations.json")


def _summarize_split_events(
    clean_id: str, split_name: str, events: list[dict[str, Any]]
) -> dict[str, Any]:
    scoped = [ev for ev in events if ev.get("split_name") == split_name]
    distinct: list[str] = []
    seen: set[str] = set()
    replays_count = 0
    branches: list[str] = []
    seen_branches: set[str] = set()
    for ev in scoped:
        digest = str(ev.get("candidate_digest", ""))
        if digest in seen:
            replays_count += 1
        elif digest:
            seen.add(digest)
            distinct.append(digest)
        br = ev.get("branch")
        if isinstance(br, str) and br and br not in seen_branches:
            seen_branches.add(br)
            branches.append(br)

    reuse_warning = split_name == "test" and len(distinct) > 1
    warning_message = (
        f"Test split '{clean_id}' was evaluated against {len(distinct)} distinct candidates "
        f"({replays_count} replay(s)); treat subsequent results as exploratory."
        if reuse_warning
        else None
    )
    return {
        "ok": True,
        "split_id": clean_id,
        "split_name": split_name,
        "distinct_candidates_count": len(distinct),
        "distinct_candidates": distinct,
        "replays_count": replays_count,
        "total_evaluations": len(scoped),
        "branches": branches,
        "reuse_warning": reuse_warning,
        "warning_message": warning_message,
    }


def record_split_evaluation(
    repo: Path,
    split_id: str,
    candidate_digest: str,
    split_name: str = "test",
    branch: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Persistently record a candidate digest evaluation against a split across restarts/branches."""
    if split_name not in VALID_SPLIT_NAMES:
        raise ValueError(f"split_name must be one of {VALID_SPLIT_NAMES}, got {split_name!r}")
    if not isinstance(candidate_digest, str) or not candidate_digest.strip():
        raise ValueError("candidate_digest must be a non-empty string.")
    clean_digest = candidate_digest.strip()
    clean_branch = branch.strip() if isinstance(branch, str) and branch.strip() else None

    clean_id = validate_run_id(split_id)
    root = resolve_repo_root(Path(repo), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    manifest_path = _split_manifest_path(resolved_state, clean_id)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Eval split manifest not found: {clean_id}")

    evals_path = _split_evaluations_path(resolved_state, clean_id)
    with state_lock(resolved_state, "eval-splits"):
        if evals_path.is_file():
            doc = json.loads(evals_path.read_text(encoding="utf-8"))
            events = list(doc.get("events") or [])
        else:
            doc = {"version": 1, "split_id": clean_id, "events": []}
            events = []

        prior_digests = {
            str(ev.get("candidate_digest", ""))
            for ev in events
            if ev.get("split_name") == split_name
        }
        is_replay = clean_digest in prior_digests
        events.append(
            {
                "candidate_digest": clean_digest,
                "split_name": split_name,
                "branch": clean_branch,
                "is_replay": is_replay,
                "recorded_at": utc_now_iso(),
            }
        )
        doc["events"] = events
        doc["updated_at"] = utc_now_iso()
        atomic_write_json(evals_path, doc)

    summary = _summarize_split_events(clean_id, split_name, events)
    return {
        **summary,
        "candidate_digest": clean_digest,
        "is_replay": is_replay,
    }


def get_split_reuse_report(
    repo: Path,
    split_id: str,
    split_name: str = "test",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Report distinct candidates, replays, branches, and reuse warning for a split."""
    if split_name not in VALID_SPLIT_NAMES:
        raise ValueError(f"split_name must be one of {VALID_SPLIT_NAMES}, got {split_name!r}")
    clean_id = validate_run_id(split_id)
    root = resolve_repo_root(Path(repo), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    manifest_path = _split_manifest_path(resolved_state, clean_id)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Eval split manifest not found: {clean_id}")

    evals_path = _split_evaluations_path(resolved_state, clean_id)
    if not evals_path.is_file():
        return _summarize_split_events(clean_id, split_name, [])
    doc = json.loads(evals_path.read_text(encoding="utf-8"))
    return _summarize_split_events(clean_id, split_name, list(doc.get("events") or []))
