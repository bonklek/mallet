"""Path normalization and disjoint-ownership conflict guard for elastic swarm workers."""

from __future__ import annotations

import posixpath
from typing import Any, Optional

READ_ONLY_ROLES: frozenset[str] = frozenset({"verifier-reviewer"})


def normalize_assigned_path(raw: str) -> str:
    """Normalize a worker-assigned repo-relative path to canonical POSIX form.

    Returns ``""`` for empty/whitespace-only input, or ``"."`` for repo root.
    """
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return ""
    cleaned = cleaned.lstrip("/")
    if not cleaned:
        return "."
    norm = posixpath.normpath(cleaned)
    if norm in ("", "."):
        return "."
    return norm.rstrip("/") or "."


def paths_overlap(path_a: str, path_b: str) -> bool:
    """Return True if two normalized repo-relative paths are equal or one contains the other."""
    a = normalize_assigned_path(path_a)
    b = normalize_assigned_path(path_b)
    if not a or not b:
        return False
    if a == b or a == "." or b == ".":
        return True
    if a.startswith(b + "/") or b.startswith(a + "/"):
        return True
    return False


def find_active_path_conflict(
    workers: list[dict[str, Any]],
    candidate_worker_id: str,
    candidate_role: str,
    assigned_paths: list[str],
) -> Optional[dict[str, str]]:
    """Return the first active writer path conflict, or None if ownership is disjoint.

    Read-only roles (``READ_ONLY_ROLES``) never conflict with writers or each other.
    """
    if not isinstance(candidate_role, str) or candidate_role.strip() in READ_ONLY_ROLES:
        return None
    clean_candidate_id = str(candidate_worker_id or "").strip()
    candidate_norm = [
        (raw, norm)
        for raw in (assigned_paths or [])
        if isinstance(raw, str) and (norm := normalize_assigned_path(raw))
    ]
    if not candidate_norm:
        return None

    for worker in workers or []:
        if not isinstance(worker, dict):
            continue
        if str(worker.get("status", "")).strip() != "active":
            continue
        owner_id = str(worker.get("worker_id", "")).strip()
        if owner_id == clean_candidate_id:
            continue
        owner_role = str(worker.get("role", "")).strip()
        if owner_role in READ_ONLY_ROLES:
            continue
        owner_paths = worker.get("assigned_paths")
        if not isinstance(owner_paths, list):
            continue
        for cand_raw, cand_norm in candidate_norm:
            for owner_raw in owner_paths:
                if not isinstance(owner_raw, str):
                    continue
                if paths_overlap(cand_norm, owner_raw):
                    return {
                        "conflict_worker_id": owner_id,
                        "conflict_role": owner_role,
                        "candidate_path": normalize_assigned_path(cand_raw),
                        "owner_path": normalize_assigned_path(owner_raw),
                    }
    return None
