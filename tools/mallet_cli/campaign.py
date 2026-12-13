"""High-ambition campaign and milestone manager (`mallet campaign`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .ambition_policy import (
    is_north_star_quantified,
    meets_blast_radius_floor,
    meets_impact_floor,
    resolve_ambition_policy,
)
from .git_audit import (
    _display_path,
    atomic_write_json,
    ensure_contained_path,
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
    validate_run_id,
)

VALID_IMPACT_TIERS = ("breakthrough", "major", "incremental")
VALID_BLAST_RADII = ("repo", "subsystem", "file")
VALID_CAMPAIGN_STATUSES = ("active", "completed", "archived")
VALID_MILESTONE_STATUSES = ("pending", "in_progress", "done", "skipped")


def _campaigns_dir(repo: Path, state_dir: Path | None = None) -> Path:
    return resolve_state_dir(repo, state_dir) / "campaigns"


def _campaign_path(repo: Path, campaign_id: str, state_dir: Path | None = None) -> Path:
    clean_id = validate_run_id(campaign_id)
    cdir = _campaigns_dir(repo, state_dir=state_dir)
    return ensure_contained_path(cdir, cdir / f"{clean_id}.json")


def _summarize_campaign(doc: dict[str, Any]) -> dict[str, Any]:
    raw_milestones = doc.get("milestones", [])
    milestones = raw_milestones if isinstance(raw_milestones, list) else []
    total = len(milestones)
    completed = sum(1 for m in milestones if isinstance(m, dict) and m.get("status") in ("done", "skipped"))
    next_ms = next(
        (m for m in milestones if isinstance(m, dict) and m.get("status") in ("in_progress", "pending")),
        None,
    )
    pct = round((completed / total) * 100.0, 2) if total > 0 else 0.0
    return {
        "campaign_id": doc["campaign_id"],
        "title": doc["title"],
        "area": doc["area"],
        "north_star": doc["north_star"],
        "impact_tier": doc["impact_tier"],
        "blast_radius": doc["blast_radius"],
        "status": doc.get("status", "active"),
        "lenses": doc.get("lenses", []),
        "target_paths": doc.get("target_paths", []),
        "total_milestones": total,
        "completed_milestones": completed,
        "progress_pct": pct,
        "next_milestone": next_ms,
        "closed_at": doc.get("closed_at"),
        "close_reason": doc.get("close_reason"),
        "updated_at": doc.get("updated_at"),
    }


def init_campaign(
    campaign_id: str,
    title: str,
    area: str,
    north_star: str,
    impact_tier: str = "major",
    blast_radius: str = "subsystem",
    lenses: list[str] | None = None,
    target_paths: list[str] | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    clean_id = validate_run_id(campaign_id)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Campaign --title must be non-empty.")
    if not isinstance(area, str) or not area.strip():
        raise ValueError("Campaign --area must be non-empty.")
    if not isinstance(north_star, str) or not north_star.strip():
        raise ValueError("Campaign --north-star must be non-empty.")
    if impact_tier not in VALID_IMPACT_TIERS:
        raise ValueError(f"impact_tier must be one of {VALID_IMPACT_TIERS}, got {impact_tier!r}")
    if blast_radius not in VALID_BLAST_RADII:
        raise ValueError(f"blast_radius must be one of {VALID_BLAST_RADII}, got {blast_radius!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    policy = resolve_ambition_policy(cfg, paths=target_paths or None)
    if policy["require_quantified_north_star"] and not is_north_star_quantified(north_star):
        raise ValueError(
            "NORTH_STAR_NOT_QUANTIFIED: active ambition policy "
            f"(tier={policy['tier']}) requires a measurable numeric/comparative/zero target in --north-star; "
            f"got {north_star!r}"
        )
    if not meets_impact_floor(impact_tier, policy["min_impact_tier"]):
        raise ValueError(
            "CAMPAIGN_IMPACT_TOO_LOW: active ambition policy "
            f"(tier={policy['tier']}) requires impact_tier >= '{policy['min_impact_tier']}', "
            f"got {impact_tier!r}"
        )
    if not meets_blast_radius_floor(blast_radius, policy["min_blast_radius"]):
        raise ValueError(
            "CAMPAIGN_BLAST_RADIUS_TOO_NARROW: active ambition policy "
            f"(tier={policy['tier']}) requires blast_radius >= '{policy['min_blast_radius']}', "
            f"got {blast_radius!r}"
        )
    path = _campaign_path(root, clean_id, state_dir=resolved_state)

    with state_lock(resolved_state, "campaigns"):
        if path.is_file():
            raise ValueError(f"Campaign already exists for campaign_id '{clean_id}': {path}")
        now = utc_now_iso()
        doc: dict[str, Any] = {
            "version": MALLET_VERSION,
            "campaign_id": clean_id,
            "title": title.strip(),
            "area": area.strip(),
            "north_star": north_star.strip(),
            "impact_tier": impact_tier,
            "blast_radius": blast_radius,
            "status": "active",
            "lenses": list(dict.fromkeys(x.strip() for x in (lenses or []) if isinstance(x, str) and x.strip())),
            "target_paths": list(dict.fromkeys(x.strip() for x in (target_paths or []) if isinstance(x, str) and x.strip())),
            "milestones": [],
            "closed_at": None,
            "close_reason": None,
            "created_at": now,
            "updated_at": now,
        }
        atomic_write_json(path, doc)

    return {
        "ok": True,
        "campaign_id": clean_id,
        "path": _display_path(path, root),
        "campaign": doc,
    }


def _resolve_campaign_target(
    campaign_id: str,
    repo: Path | None,
    state_dir: Path | None,
) -> tuple[str, Path, Path, Path]:
    clean_id = validate_run_id(campaign_id)
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _campaign_path(root, clean_id, state_dir=resolved_state)
    return clean_id, root, resolved_state, path


def _load_existing_campaign(path: Path, clean_id: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Campaign not found: {clean_id}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Corrupted campaign file for '{clean_id}': expected JSON object.")
    milestones = raw.get("milestones")
    if milestones is not None and not isinstance(milestones, list):
        raise ValueError(f"Corrupted campaign file for '{clean_id}': 'milestones' must be a list.")
    return raw


def _campaign_ok(clean_id: str, path: Path, root: Path, **extra: Any) -> dict[str, Any]:
    res: dict[str, Any] = {"ok": True, "campaign_id": clean_id, "path": _display_path(path, root)}
    res.update(extra)
    return res


def add_milestone(
    campaign_id: str,
    title: str,
    lens: str,
    verify_cmd: str | None = None,
    issue_ref: str | None = None,
    status: str = "pending",
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    if not title.strip():
        raise ValueError("Milestone --title must be non-empty.")
    if not lens.strip():
        raise ValueError("Milestone --lens must be non-empty.")
    if status not in VALID_MILESTONE_STATUSES:
        raise ValueError(f"Milestone status must be one of {VALID_MILESTONE_STATUSES}, got {status!r}")

    clean_id, root, resolved_state, path = _resolve_campaign_target(campaign_id, repo, state_dir)
    with state_lock(resolved_state, "campaigns"):
        doc = _load_existing_campaign(path, clean_id)
        if doc.get("status", "active") != "active":
            raise ValueError(f"Cannot add milestones to closed campaign '{clean_id}' (status={doc.get('status')}).")
        milestones = doc.setdefault("milestones", [])
        now = utc_now_iso()
        ms: dict[str, Any] = {
            "index": len(milestones),
            "title": title.strip(),
            "lens": lens.strip(),
            "status": status,
            "verify_cmd": verify_cmd.strip() if (verify_cmd and verify_cmd.strip()) else None,
            "issue_ref": issue_ref.strip() if (issue_ref and issue_ref.strip()) else None,
            "pr_url": None,
            "outcome": None,
            "created_at": now,
            "updated_at": now,
        }
        milestones.append(ms)
        if lens.strip() not in doc.get("lenses", []):
            doc.setdefault("lenses", []).append(lens.strip())
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    return _campaign_ok(clean_id, path, root, milestone=ms, summary=_summarize_campaign(doc))


def update_milestone(
    campaign_id: str,
    index: int,
    status: str,
    pr_url: str | None = None,
    outcome: str | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    if isinstance(index, bool) or not isinstance(index, int):
        raise ValueError(f"Milestone index must be a non-negative integer, got {index!r}")
    if status not in VALID_MILESTONE_STATUSES:
        raise ValueError(f"Milestone status must be one of {VALID_MILESTONE_STATUSES}, got {status!r}")

    clean_id, root, resolved_state, path = _resolve_campaign_target(campaign_id, repo, state_dir)
    with state_lock(resolved_state, "campaigns"):
        doc = _load_existing_campaign(path, clean_id)
        if doc.get("status", "active") != "active":
            raise ValueError(
                f"Cannot update milestones on closed campaign '{clean_id}' (status={doc.get('status')})."
            )
        milestones = doc.get("milestones", [])
        if index < 0 or index >= len(milestones):
            raise ValueError(f"Milestone index {index} out of range for campaign '{clean_id}' (count={len(milestones)}).")
        now = utc_now_iso()
        ms = dict(milestones[index])
        ms["status"] = status
        if pr_url is not None:
            ms["pr_url"] = pr_url.strip() or None
        if outcome is not None:
            ms["outcome"] = outcome.strip() or None
        ms["updated_at"] = now
        milestones[index] = ms
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    return _campaign_ok(clean_id, path, root, milestone=ms, summary=_summarize_campaign(doc))


def get_campaign_status(
    campaign_id: str,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    clean_id, root, _resolved_state, path = _resolve_campaign_target(campaign_id, repo, state_dir)
    doc = _load_existing_campaign(path, clean_id)
    summary = _summarize_campaign(doc)
    summary["ok"] = True
    summary["path"] = _display_path(path, root)
    summary["milestones"] = doc.get("milestones", [])
    return summary


def list_campaigns(
    repo: Path | None = None,
    state_dir: Path | None = None,
    status_filter: str | None = None,
) -> list[dict[str, Any]]:
    if status_filter is not None and status_filter not in VALID_CAMPAIGN_STATUSES:
        raise ValueError(f"status_filter must be one of {VALID_CAMPAIGN_STATUSES}, got {status_filter!r}")
    root = resolve_repo_root(repo, require_git=False)
    cdir = _campaigns_dir(root, state_dir=state_dir)
    if not cdir.is_dir():
        return []
    results: list[dict[str, Any]] = []
    for path in sorted(cdir.glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(doc, dict) or not doc.get("campaign_id"):
            continue
        if status_filter is not None and doc.get("status", "active") != status_filter:
            continue
        try:
            summary = _summarize_campaign(doc)
        except (KeyError, TypeError, ValueError):
            continue
        summary["path"] = _display_path(path, root)
        results.append(summary)
    return results


def close_campaign(
    campaign_id: str,
    status: str = "completed",
    reason: str | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    if status not in ("completed", "archived"):
        raise ValueError(f"Close status must be 'completed' or 'archived', got {status!r}")

    clean_id, root, resolved_state, path = _resolve_campaign_target(campaign_id, repo, state_dir)
    with state_lock(resolved_state, "campaigns"):
        doc = _load_existing_campaign(path, clean_id)
        now = utc_now_iso()
        doc["status"] = status
        doc["closed_at"] = now
        doc["close_reason"] = reason.strip() if (reason and reason.strip()) else None
        doc["updated_at"] = now
        atomic_write_json(path, doc)

    return _campaign_ok(
        clean_id, path, root, status=status, closed_at=doc["closed_at"], close_reason=doc["close_reason"]
    )
