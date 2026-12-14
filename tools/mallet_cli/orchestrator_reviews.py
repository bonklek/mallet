"""Persistent digest-bound Review Queue for thin-orchestrator swarms (`<state_dir>/orchestrator/reviews.json`)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

from . import MALLET_VERSION
from .git_audit import (
    atomic_write_json,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)

VALID_REVIEW_STATUSES: tuple[str, ...] = (
    "pending",
    "in_review",
    "approved",
    "changes_requested",
)
VALID_REVIEW_VERDICTS: tuple[str, ...] = ("approved", "changes_requested")
_SLUG_SAFE_RE = re.compile(r"[^a-z0-9_-]+")


def _reviews_path(resolved_state: Path) -> Path:
    return resolved_state / "orchestrator" / "reviews.json"


def _empty_doc() -> dict[str, Any]:
    return {
        "version": MALLET_VERSION,
        "repo": ".",
        "updated_at": utc_now_iso(),
        "reviews": [],
    }


def _load_reviews_doc(resolved_state: Path) -> dict[str, Any]:
    path = _reviews_path(resolved_state)
    if not path.is_file():
        return _empty_doc()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError):
        return _empty_doc()
    if not isinstance(raw, dict) or not isinstance(raw.get("reviews"), list):
        return _empty_doc()
    raw["reviews"] = [r for r in raw["reviews"] if isinstance(r, dict)]
    raw["repo"] = "."
    return raw


def _normalize_paths(assigned_paths: list[str]) -> list[str]:
    if not isinstance(assigned_paths, list):
        raise ValueError("assigned_paths must be a list of path strings.")
    cleaned: set[str] = set()
    for raw in assigned_paths:
        if not isinstance(raw, str):
            raise ValueError(f"assigned_paths entries must be strings, got {raw!r}")
        norm = raw.strip().replace("\\", "/")
        if norm.startswith("./"):
            norm = norm[2:]
        norm = norm.rstrip("/")
        if norm:
            cleaned.add(norm)
    return sorted(cleaned)


def _make_review_id(
    worker_id: str,
    norm_paths: list[str],
    artifact_digest: str,
    existing_ids: set[str],
) -> str:
    slug = _SLUG_SAFE_RE.sub("-", worker_id.lower()).strip("-") or "worker"
    slug = slug[:24]
    seed = f"{worker_id}|{','.join(norm_paths)}|{artifact_digest}"
    short_hash = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8]
    base_id = f"rev-{slug}-{short_hash}"
    if base_id not in existing_ids:
        return base_id
    suffix = 2
    while f"{base_id}-{suffix}" in existing_ids:
        suffix += 1
    return f"{base_id}-{suffix}"


VALID_STATIC_VERDICTS: tuple[str, ...] = ("", "safe", "unsafe")


def _validate_receipt_fields(
    execution_scope: str,
    static_verdict: str,
    execution_receipt: Optional[dict[str, Any]],
) -> tuple[str, str, Optional[dict[str, Any]]]:
    if not isinstance(execution_scope, str):
        raise ValueError("execution_scope must be a string.")
    if not isinstance(static_verdict, str) or static_verdict.strip() not in VALID_STATIC_VERDICTS:
        raise ValueError(f"static_verdict must be one of {VALID_STATIC_VERDICTS}, got {static_verdict!r}")
    if execution_receipt is not None and not isinstance(execution_receipt, dict):
        raise ValueError("execution_receipt must be a dict or None.")
    return (
        execution_scope.strip(),
        static_verdict.strip(),
        dict(execution_receipt) if execution_receipt is not None else None,
    )


def enqueue_review(
    repo: Path | str | None = None,
    worker_id: str = "",
    assigned_paths: list[str] | None = None,
    artifact_digest: str = "",
    campaign_id: str = "",
    milestone_index: Optional[int] = None,
    execution_scope: str = "",
    static_verdict: str = "",
    execution_receipt: Optional[dict[str, Any]] = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Create or idempotently return a digest-bound review entry in reviews.json."""
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ValueError("worker_id must be a non-empty string.")
    if not isinstance(artifact_digest, str):
        raise ValueError("artifact_digest must be a string.")
    if not isinstance(campaign_id, str):
        raise ValueError("campaign_id must be a string.")
    if milestone_index is not None and (
        isinstance(milestone_index, bool) or not isinstance(milestone_index, int) or milestone_index < 0
    ):
        raise ValueError(f"milestone_index must be a non-negative integer or None, got {milestone_index!r}")
    clean_scope, clean_static, clean_receipt = _validate_receipt_fields(
        execution_scope, static_verdict, execution_receipt
    )

    clean_worker = worker_id.strip()
    norm_paths = _normalize_paths(list(assigned_paths or []))
    clean_digest = artifact_digest.strip()
    clean_campaign = campaign_id.strip()

    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "orchestrator-reviews"):
        doc = _load_reviews_doc(resolved_state)
        reviews: list[dict[str, Any]] = doc["reviews"]

        # Idempotent return when an identical active (pending/in_review) entry already exists
        for item in reviews:
            if (
                item.get("worker_id") == clean_worker
                and list(item.get("assigned_paths") or []) == norm_paths
                and str(item.get("artifact_digest") or "") == clean_digest
                and item.get("status") in ("pending", "in_review")
            ):
                return dict(item)

        prior_review_id: Optional[str] = None
        for item in reversed(reviews):
            if (
                item.get("worker_id") == clean_worker
                and list(item.get("assigned_paths") or []) == norm_paths
                and item.get("status") in ("changes_requested", "approved")
            ):
                prior_review_id = str(item.get("review_id") or "") or None
                break

        existing_ids = {str(item.get("review_id", "")) for item in reviews}
        now = utc_now_iso()
        entry: dict[str, Any] = {
            "review_id": _make_review_id(clean_worker, norm_paths, clean_digest, existing_ids),
            "status": "pending",
            "worker_id": clean_worker,
            "assigned_paths": norm_paths,
            "artifact_digest": clean_digest,
            "campaign_id": clean_campaign,
            "milestone_index": milestone_index,
            "supersedes_review_id": prior_review_id,
            "reviewer_id": None,
            "verdict": None,
            "notes": "",
            "execution_scope": clean_scope,
            "static_verdict": clean_static,
            "execution_receipt": clean_receipt,
            "created_at": now,
            "updated_at": now,
        }
        reviews.append(entry)
        doc["repo"] = "."
        doc["updated_at"] = now
        atomic_write_json(_reviews_path(resolved_state), doc)
        return dict(entry)


def list_reviews(
    repo: Path | str | None = None,
    status: Optional[str] = None,
    current_only: bool = False,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Return persistent review queue counts, next_pending, and optional status-filtered list."""
    if status is not None and status not in VALID_REVIEW_STATUSES:
        raise ValueError(f"status must be one of {VALID_REVIEW_STATUSES}, got {status!r}")

    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    doc = _load_reviews_doc(resolved_state)
    all_reviews: list[dict[str, Any]] = [dict(r) for r in doc["reviews"]]

    counts = {st: 0 for st in VALID_REVIEW_STATUSES}
    next_pending: Optional[dict[str, Any]] = None
    for item in all_reviews:
        st = str(item.get("status", "pending"))
        if st in counts:
            counts[st] += 1
        if st == "pending" and next_pending is None:
            next_pending = dict(item)

    pool = all_reviews
    if current_only:
        superseded_ids = {
            str(r.get("supersedes_review_id") or "")
            for r in all_reviews
            if r.get("supersedes_review_id")
        }
        latest_idx: dict[tuple[str, tuple[str, ...]], int] = {}
        for idx, r in enumerate(all_reviews):
            if str(r.get("review_id") or "") in superseded_ids:
                continue
            key = (str(r.get("worker_id") or ""), tuple(r.get("assigned_paths") or []))
            latest_idx[key] = idx
        keep_indices = set(latest_idx.values())
        pool = [r for idx, r in enumerate(all_reviews) if idx in keep_indices]

    filtered = [r for r in pool if status is None or r.get("status") == status]
    return {
        "repo": ".",
        "total": len(all_reviews),
        "current_only": bool(current_only),
        "pending_count": counts["pending"],
        "in_review_count": counts["in_review"],
        "approved_count": counts["approved"],
        "changes_requested_count": counts["changes_requested"],
        "next_pending": next_pending,
        "reviews": filtered,
    }


def next_pending_review(
    repo: Path | str | None = None,
    state_dir: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Return the oldest pending review (never returning in_review or terminal reviews)."""
    summary = list_reviews(repo=repo, status=None, state_dir=state_dir)
    return summary["next_pending"]


def claim_review(
    repo: Path | str | None = None,
    review_id: str = "",
    reviewer_id: str = "",
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Transition a pending review to in_review and bind reviewer_id atomically."""
    if not isinstance(review_id, str) or not review_id.strip():
        raise ValueError("review_id must be a non-empty string.")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        raise ValueError("reviewer_id must be a non-empty string.")

    clean_rid = review_id.strip()
    clean_reviewer = reviewer_id.strip()
    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "orchestrator-reviews"):
        doc = _load_reviews_doc(resolved_state)
        for item in doc["reviews"]:
            if item.get("review_id") != clean_rid:
                continue
            cur_status = str(item.get("status", ""))
            if cur_status == "in_review" and item.get("reviewer_id") == clean_reviewer:
                return dict(item)
            if cur_status != "pending":
                raise ValueError(
                    f"Review '{clean_rid}' has status '{cur_status}' and cannot be claimed."
                )
            now = utc_now_iso()
            item["status"] = "in_review"
            item["reviewer_id"] = clean_reviewer
            item["updated_at"] = now
            doc["repo"] = "."
            doc["updated_at"] = now
            atomic_write_json(_reviews_path(resolved_state), doc)
            return dict(item)

    raise ValueError(f"Unknown review_id: {clean_rid!r}")


def record_review_verdict(
    repo: Path | str | None = None,
    review_id: str = "",
    reviewer_id: str = "",
    verdict: str = "",
    artifact_digest: str = "",
    notes: str = "",
    execution_scope: str = "",
    static_verdict: str = "",
    execution_receipt: Optional[dict[str, Any]] = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Record a digest-verified verdict ('approved' or 'changes_requested') atomically."""
    if not isinstance(review_id, str) or not review_id.strip():
        raise ValueError("review_id must be a non-empty string.")
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        raise ValueError("reviewer_id must be a non-empty string.")
    if verdict not in VALID_REVIEW_VERDICTS:
        raise ValueError(f"verdict must be one of {VALID_REVIEW_VERDICTS}, got {verdict!r}")
    if not isinstance(artifact_digest, str):
        raise ValueError("artifact_digest must be a string.")
    if not isinstance(notes, str):
        raise ValueError("notes must be a string.")
    clean_scope, clean_static, clean_receipt = _validate_receipt_fields(
        execution_scope, static_verdict, execution_receipt
    )

    clean_rid = review_id.strip()
    clean_reviewer = reviewer_id.strip()
    clean_digest = artifact_digest.strip()
    clean_notes = notes.strip()
    root = resolve_repo_root(Path(repo) if repo is not None else Path("."), require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    with state_lock(resolved_state, "orchestrator-reviews"):
        doc = _load_reviews_doc(resolved_state)
        for item in doc["reviews"]:
            if item.get("review_id") != clean_rid:
                continue
            recorded_digest = str(item.get("artifact_digest") or "").strip()
            if clean_digest and recorded_digest and clean_digest != recorded_digest:
                raise ValueError(
                    f"Artifact digest mismatch for review '{clean_rid}': "
                    f"expected {recorded_digest!r}, got {clean_digest!r}."
                )
            now = utc_now_iso()
            if clean_digest and not recorded_digest:
                item["artifact_digest"] = clean_digest
            item["status"] = verdict
            item["verdict"] = verdict
            item["reviewer_id"] = clean_reviewer
            item["notes"] = clean_notes
            item["execution_scope"] = clean_scope if clean_scope else str(item.get("execution_scope", ""))
            item["static_verdict"] = clean_static if clean_static else str(item.get("static_verdict", ""))
            item["execution_receipt"] = clean_receipt if clean_receipt is not None else item.get("execution_receipt")
            item["updated_at"] = now
            doc["repo"] = "."
            doc["updated_at"] = now
            atomic_write_json(_reviews_path(resolved_state), doc)
            return dict(item)

    raise ValueError(f"Unknown review_id: {clean_rid!r}")


def render_reviews_text(summary: dict[str, Any]) -> str:
    """Render a compact text summary of the persistent review queue."""
    lines = [
        f"Mallet Review Queue: total={summary.get('total', 0)} "
        f"(pending={summary.get('pending_count', 0)}, "
        f"in_review={summary.get('in_review_count', 0)}, "
        f"approved={summary.get('approved_count', 0)}, "
        f"changes_requested={summary.get('changes_requested_count', 0)})"
    ]
    for item in summary.get("reviews") or []:
        paths_disp = ", ".join(item.get("assigned_paths") or []) or "(none)"
        reviewer = item.get("reviewer_id") or "-"
        lines.append(
            f"  - {item.get('review_id')} [{item.get('status')}] "
            f"worker={item.get('worker_id')} reviewer={reviewer} paths={paths_disp}"
        )
    return "\n".join(lines)
