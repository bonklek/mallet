"""Per-seed completion receipts for resumable eval batches with evaluator-version guards."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Optional

from .git_audit import (
    atomic_write_json,
    ensure_contained_path,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
    validate_run_id,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def _receipts_path(resolved_state: Path, batch_id: str) -> Path:
    clean_id = validate_run_id(batch_id)
    base = resolved_state / "evals" / "receipts"
    return ensure_contained_path(base, base / f"{clean_id}.json")


def _require_non_empty(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value.strip()


def _validate_seed(seed: Any) -> int:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f"seed must be an integer, got {seed!r}")
    return seed


def _receipt_key(candidate_digest: str, split_name: str, seed: int) -> str:
    return f"{candidate_digest}|{split_name}|{seed}"


def record_seed_receipt(
    repo: Path | str,
    batch_id: str,
    candidate_digest: str,
    split_name: str,
    seed: int,
    input_digest: str,
    evaluator_digest: str,
    artifact_path: Path | str,
    artifact_digest: Optional[str] = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Store a verified per-seed completion receipt bound to input, evaluator, and artifact digests."""
    clean_id = validate_run_id(batch_id)
    cand = _require_non_empty(candidate_digest, "candidate_digest")
    split = _require_non_empty(split_name, "split_name")
    clean_seed = _validate_seed(seed)
    inp = _require_non_empty(input_digest, "input_digest")
    evl = _require_non_empty(evaluator_digest, "evaluator_digest")

    art_path = Path(artifact_path)
    if not art_path.is_file():
        raise FileNotFoundError(f"Artifact file not found for receipt: {art_path}")
    live_digest = _sha256_file(art_path)
    if artifact_digest is not None:
        expected = _require_non_empty(artifact_digest, "artifact_digest")
        if expected != live_digest:
            raise ValueError(
                f"Artifact digest mismatch for seed {clean_seed}: expected {expected}, got {live_digest}"
            )

    root = resolve_repo_root(Path(repo), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _receipts_path(resolved_state, clean_id)
    key = _receipt_key(cand, split, clean_seed)

    with state_lock(resolved_state, "eval-receipts"):
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8"))
            receipts: dict[str, Any] = dict(doc.get("receipts") or {})
        else:
            doc = {"version": 1, "batch_id": clean_id, "receipts": {}}
            receipts = {}

        entry: dict[str, Any] = {
            "candidate_digest": cand,
            "split_name": split,
            "seed": clean_seed,
            "input_digest": inp,
            "evaluator_digest": evl,
            "artifact_digest": live_digest,
            "recorded_at": utc_now_iso(),
        }
        receipts[key] = entry
        doc["receipts"] = receipts
        doc["updated_at"] = utc_now_iso()
        atomic_write_json(path, doc)

    return {"ok": True, "batch_id": clean_id, "receipt": entry}


def plan_batch_resume(
    repo: Path | str,
    batch_id: str,
    candidate_digest: str,
    split_name: str,
    seeds: list[int],
    input_digest: str,
    evaluator_digest: str,
    artifact_paths_by_seed: Optional[Mapping[int, Path | str]] = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Classify seeds using live artifacts, and refuse mixed evaluator versions.

    A receipt alone is not an artifact. Missing or unmapped artifact paths
    are missing work even when the corresponding receipt still exists.
    """
    clean_id = validate_run_id(batch_id)
    cand = _require_non_empty(candidate_digest, "candidate_digest")
    split = _require_non_empty(split_name, "split_name")
    inp = _require_non_empty(input_digest, "input_digest")
    evl = _require_non_empty(evaluator_digest, "evaluator_digest")
    if not isinstance(seeds, list) or not seeds:
        raise ValueError("seeds must be a non-empty list of integers.")
    clean_seeds = [_validate_seed(s) for s in seeds]

    root = resolve_repo_root(Path(repo), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _receipts_path(resolved_state, clean_id)
    receipts: dict[str, Any] = {}
    if path.is_file():
        doc = json.loads(path.read_text(encoding="utf-8"))
        receipts = dict(doc.get("receipts") or {})

    # Refuse pooling results from different evaluator versions
    evaluator_mismatches: list[dict[str, Any]] = []
    for rec in receipts.values():
        if (
            isinstance(rec, dict)
            and rec.get("candidate_digest") == cand
            and rec.get("split_name") == split
            and rec.get("evaluator_digest") != evl
        ):
            evaluator_mismatches.append(
                {
                    "seed": rec.get("seed"),
                    "recorded_evaluator_digest": rec.get("evaluator_digest"),
                    "expected_evaluator_digest": evl,
                }
            )

    if evaluator_mismatches:
        return {
            "ok": False,
            "batch_id": clean_id,
            "candidate_digest": cand,
            "split_name": split,
            "input_digest": inp,
            "evaluator_digest": evl,
            "completed_seeds": [],
            "revalidate_seeds": [],
            "missing_seeds": clean_seeds,
            "evaluator_mismatches": evaluator_mismatches,
            "requires_new_comparison": True,
        }

    completed: list[int] = []
    revalidate: list[int] = []
    missing: list[int] = []
    paths_map = artifact_paths_by_seed or {}

    for seed in clean_seeds:
        key = _receipt_key(cand, split, seed)
        rec = receipts.get(key)
        art_raw = paths_map.get(seed)
        art_path = Path(art_raw) if art_raw is not None else None
        if art_path is None or not art_path.is_file():
            missing.append(seed)
            continue

        if isinstance(rec, dict) and rec.get("input_digest") == inp and rec.get("evaluator_digest") == evl:
            if _sha256_file(art_path) != rec.get("artifact_digest"):
                revalidate.append(seed)
            else:
                completed.append(seed)
        else:
            revalidate.append(seed)

    return {
        "ok": True,
        "batch_id": clean_id,
        "candidate_digest": cand,
        "split_name": split,
        "input_digest": inp,
        "evaluator_digest": evl,
        "completed_seeds": completed,
        "revalidate_seeds": revalidate,
        "missing_seeds": missing,
        "evaluator_mismatches": [],
        "requires_new_comparison": False,
    }
