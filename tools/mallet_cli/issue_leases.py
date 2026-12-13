"""Multiplayer issue claim-lease management, deterministic claimable queue listing, and open-issue budget gate."""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .git_audit import (
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    state_lock,
    utc_now_iso,
)
from .issue_parser import (
    _IMPACT_TIER_ORDER,
    _MD_CLAIM_RE,
    _PRIORITY_ORDER,
    _QUEUE_STATE_ORDER,
    _classify_queue_state,
    _extract_forge_issue_fields,
    _extract_from_json,
    _extract_from_markdown,
    _extract_scalar_str,
    _extract_scope_files,
    _find_pr_collisions,
    _find_pr_collisions_from_list,
    _load_forge_issues,
    _load_prs_json,
    _normalize_scope_path,
    _parse_iso_utc,
    _read_claim_and_scope,
    _scope_matches_paths,
    _write_claim,
)


def _lease_response(
    ok: bool,
    status: str,
    target: Path,
    worker: str,
    **extra: Any,
) -> dict[str, Any]:
    res: dict[str, Any] = {
        "ok": ok,
        "status": status,
        "path": str(target),
        "worker": worker,
    }
    res.update(extra)
    return res


def _issue_lock_path(issue_path: Path) -> Path:
    key = hashlib.sha256(str(issue_path.resolve()).encode("utf-8")).hexdigest()[:24]
    lock_dir = Path(tempfile.gettempdir()) / "mallet-issue-locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    return lock_dir / f"{key}.lock"


@contextlib.contextmanager
def _issue_lock(
    issue_path: Path,
    timeout_s: float = 5.0,
    stale_after_s: float = 30.0,
) -> Iterator[None]:
    """Cross-thread/cross-process atomic O_CREAT|O_EXCL per-issue lock with stale-lock recovery."""
    lock_file = _issue_lock_path(issue_path)
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            finally:
                os.close(fd)
            break
        except FileExistsError:
            try:
                age = time.time() - lock_file.stat().st_mtime
                if age > stale_after_s:
                    lock_file.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out acquiring issue lock for {issue_path}: {lock_file}")
            time.sleep(0.01)

    try:
        yield
    finally:
        lock_file.unlink(missing_ok=True)


def _resolve_issue_target(issue_file: Path, repo: Path | None, state_dir: Path | None) -> tuple[Path, Path]:
    target = issue_file.resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Issue file not found: {issue_file}")
    root = resolve_repo_root(repo, require_git=False)
    return target, resolve_state_dir(root, state_dir)


def claim_issue(
    issue_file: Path,
    worker: str,
    lease_minutes: int = 60,
    prs_json: Path | None = None,
    force_expired: bool = False,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    norm_worker = worker.strip()
    if not norm_worker:
        raise ValueError("--worker ID must be non-empty.")
    if lease_minutes < 1:
        raise ValueError("--lease-minutes must be >= 1.")

    target, resolved_state = _resolve_issue_target(issue_file, repo, state_dir)

    with state_lock(resolved_state, "issues"), _issue_lock(target):
        fmt, container, existing_claim, scope_files = _read_claim_and_scope(target)

        if fmt == "json" and isinstance(container, dict):
            raw_status = str(container.get("status") or "open").strip().lower()
            top_pr_url = str(container.get("pr_url") or "").strip() or None
        elif fmt == "markdown" and isinstance(container, str):
            md_fields = _extract_from_markdown(container)
            raw_status = _extract_scalar_str(md_fields.get("status")).lower() or "open"
            top_pr_url = None
        else:
            raw_status = "open"
            top_pr_url = None

        current_state = _classify_queue_state(raw_status, existing_claim, top_pr_url=top_pr_url)
        if current_state == "closed":
            return _lease_response(False, "ISSUE_CLOSED", target, norm_worker, claim=existing_claim)
        if current_state == "pr_linked":
            return _lease_response(False, "ALREADY_PR_LINKED", target, norm_worker, claim=existing_claim)

        pr_collisions = _find_pr_collisions(scope_files, prs_json)
        if pr_collisions:
            return _lease_response(False, "OPEN_PR_COLLISION", target, norm_worker, pr_collisions=pr_collisions)

        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        history: list[dict[str, Any]] = []
        if isinstance(existing_claim, dict):
            if isinstance(existing_claim.get("claim_history"), list):
                history = list(existing_claim["claim_history"])
            if existing_claim.get("claimed_by"):
                holder = str(existing_claim["claimed_by"]).strip()
                expires_dt = _parse_iso_utc(existing_claim.get("lease_expires_at"))
                is_expired = expires_dt is None or expires_dt <= now
                # Active unexpired leases held by another worker ALWAYS fail with LEASE_HELD
                if holder != norm_worker and not is_expired:
                    return _lease_response(False, "LEASE_HELD", target, norm_worker, claim=existing_claim)
                if holder != norm_worker and is_expired:
                    history.append(
                        {
                            "claimed_by": holder,
                            "claimed_at": existing_claim.get("claimed_at"),
                            "lease_expires_at": existing_claim.get("lease_expires_at"),
                            "expired_reclaimed_by": norm_worker,
                            "reclaimed_at": now.isoformat().replace("+00:00", "Z"),
                            "force_expired": bool(force_expired),
                        }
                    )

        expires_at = (now + dt.timedelta(minutes=lease_minutes)).isoformat().replace("+00:00", "Z")
        new_claim: dict[str, Any] = {
            "claimed_by": norm_worker,
            "claimed_at": now.isoformat().replace("+00:00", "Z"),
            "lease_expires_at": expires_at,
            "pr_url": None,
        }
        if history:
            new_claim["claim_history"] = history
        _write_claim(target, fmt, container, new_claim)

    return _lease_response(True, "CLAIMED", target, norm_worker, format=fmt, claim=new_claim)


def release_issue(
    issue_file: Path,
    worker: str,
    pr_url: str | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    norm_worker = worker.strip()
    if not norm_worker:
        raise ValueError("--worker ID must be non-empty.")

    norm_pr_url = pr_url.strip() if (pr_url and pr_url.strip()) else None
    target, resolved_state = _resolve_issue_target(issue_file, repo, state_dir)

    with state_lock(resolved_state, "issues"), _issue_lock(target):
        fmt, container, existing_claim, _ = _read_claim_and_scope(target)

        history: list[dict[str, Any]] = []
        prior_entry: dict[str, Any] | None = None
        if isinstance(existing_claim, dict):
            if isinstance(existing_claim.get("claim_history"), list):
                history = list(existing_claim["claim_history"])
            if existing_claim.get("claimed_by"):
                holder = str(existing_claim["claimed_by"]).strip()
                if holder != norm_worker:
                    return _lease_response(False, "LEASE_HELD_BY_OTHER", target, norm_worker, claim=existing_claim)
                prior_entry = {
                    "claimed_by": holder,
                    "claimed_at": existing_claim.get("claimed_at"),
                    "lease_expires_at": existing_claim.get("lease_expires_at"),
                }

        released_at = utc_now_iso()
        if prior_entry is not None:
            prior_entry["released_at"] = released_at
            prior_entry["released_by"] = norm_worker
            if norm_pr_url:
                prior_entry["pr_url"] = norm_pr_url
            history.append(prior_entry)

        released_claim: dict[str, Any] = {
            "claimed_by": None,
            "claimed_at": None,
            "lease_expires_at": None,
            "released_by": norm_worker,
            "released_at": released_at,
            "pr_url": norm_pr_url,
            "claim_history": history,
        }
        _write_claim(target, fmt, container, released_claim)

    return {
        "ok": True,
        "status": "RELEASED",
        "format": fmt,
        "path": str(target),
        "worker": norm_worker,
        "pr_url": norm_pr_url,
        "released_at": released_at,
        "claim": released_claim,
    }


def _inspect_local_issue(
    path: Path,
    root: Path,
    prs: list[dict[str, Any]],
    now: dt.datetime,
) -> dict[str, Any]:
    try:
        fmt, container, claim, scope_files = _read_claim_and_scope(path)
    except Exception:
        fmt, container, claim, scope_files = "unknown", {}, None, set()

    if fmt == "json" and isinstance(container, dict):
        fields = _extract_from_json(container)
        raw_status = str(container.get("status") or fields.get("status") or "open").strip().lower()
        top_pr_url = str(container.get("pr_url") or "").strip() or None
        title = str(container.get("title") or fields.get("title") or path.stem)
        priority = str(container.get("priority") or fields.get("priority") or "").strip().upper()
    elif fmt == "markdown" and isinstance(container, str):
        fields = _extract_from_markdown(container)
        raw_status = _extract_scalar_str(fields.get("status")).lower() or "open"
        top_pr_url = None
        title = _extract_scalar_str(fields.get("title")) or path.stem
        priority = _extract_scalar_str(fields.get("priority")).upper()
    else:
        fields = {}
        raw_status = "open"
        top_pr_url = None
        title = path.stem
        priority = ""

    queue_state = _classify_queue_state(raw_status, claim, top_pr_url=top_pr_url, now=now)
    pr_collisions = _find_pr_collisions_from_list(scope_files, prs)
    open_pr_collision = bool(pr_collisions)
    claimable = queue_state in ("unclaimed", "lease_expired") and not open_pr_collision

    try:
        rel_path = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        rel_path = str(path.resolve())

    claimed_by = (
        str(claim["claimed_by"]).strip()
        if isinstance(claim, dict) and claim.get("claimed_by") and str(claim["claimed_by"]).strip()
        else None
    )
    pr_url = (
        str(claim["pr_url"]).strip()
        if isinstance(claim, dict) and claim.get("pr_url") and str(claim["pr_url"]).strip()
        else top_pr_url
    )

    return {
        "source": "local",
        "path": rel_path,
        "abs_path": str(path.resolve()),
        "format": fmt,
        "title": title,
        "lens": _extract_scalar_str(fields.get("lens")),
        "priority": priority,
        "impact_tier": _extract_scalar_str(fields.get("impact_tier")).lower() or None,
        "blast_radius": _extract_scalar_str(fields.get("blast_radius")).lower() or None,
        "expected_reward": _extract_scalar_str(fields.get("expected_reward")) or None,
        "campaign_id": _extract_scalar_str(fields.get("campaign_id")) or None,
        "fingerprint": _extract_scalar_str(fields.get("fingerprint")),
        "scope_files": sorted(scope_files),
        "issue_status": raw_status,
        "queue_state": queue_state,
        "claimable": claimable,
        "open_pr_collision": open_pr_collision,
        "pr_collisions": pr_collisions,
        "claimed_by": claimed_by,
        "lease_expires_at": claim.get("lease_expires_at") if isinstance(claim, dict) else None,
        "pr_url": pr_url,
    }


def _inspect_forge_issue(
    item: dict[str, Any],
    prs: list[dict[str, Any]],
    now: dt.datetime,
) -> dict[str, Any]:
    ref = str(item.get("url") or f"forge#{item.get('number', '?')}")
    body = str(item.get("body") or "")
    fields = _extract_forge_issue_fields(item)
    scope_files = _extract_scope_files(fields.get("scope"))

    claim: dict[str, Any] | None = item.get("claim") if isinstance(item.get("claim"), dict) else None
    if claim is None and body:
        m = _MD_CLAIM_RE.search(body)
        if m:
            try:
                parsed = json.loads(m.group(1))
                if isinstance(parsed, dict):
                    claim = parsed
            except json.JSONDecodeError:
                claim = None

    raw_status = str(item.get("state") or item.get("status") or "open").strip().lower()
    top_pr_url = str(item.get("pr_url") or "").strip() or None
    queue_state = _classify_queue_state(raw_status, claim, top_pr_url=top_pr_url, now=now)
    pr_collisions = _find_pr_collisions_from_list(scope_files, prs)
    open_pr_collision = bool(pr_collisions)
    claimable = queue_state in ("unclaimed", "lease_expired") and not open_pr_collision

    claimed_by = (
        str(claim["claimed_by"]).strip()
        if isinstance(claim, dict) and claim.get("claimed_by") and str(claim["claimed_by"]).strip()
        else None
    )
    pr_url = (
        str(claim["pr_url"]).strip()
        if isinstance(claim, dict) and claim.get("pr_url") and str(claim["pr_url"]).strip()
        else top_pr_url
    )

    return {
        "source": "forge",
        "tracker": str(item.get("tracker") or "github"),
        "path": ref,
        "abs_path": None,
        "number": item.get("number"),
        "format": "forge",
        "title": str(item.get("title") or ref),
        "lens": _extract_scalar_str(fields.get("lens")),
        "priority": _extract_scalar_str(fields.get("priority")).upper()
        or str(item.get("priority") or "").strip().upper(),
        "impact_tier": _extract_scalar_str(fields.get("impact_tier")).lower()
        or str(item.get("impact_tier") or "").strip().lower()
        or None,
        "blast_radius": _extract_scalar_str(fields.get("blast_radius")).lower() or None,
        "expected_reward": _extract_scalar_str(fields.get("expected_reward")) or None,
        "campaign_id": _extract_scalar_str(fields.get("campaign_id")) or None,
        "fingerprint": _extract_scalar_str(fields.get("fingerprint")),
        "scope_files": sorted(scope_files),
        "issue_status": raw_status,
        "queue_state": queue_state,
        "claimable": claimable,
        "open_pr_collision": open_pr_collision,
        "pr_collisions": pr_collisions,
        "claimed_by": claimed_by,
        "lease_expires_at": claim.get("lease_expires_at") if isinstance(claim, dict) else None,
        "pr_url": pr_url,
    }


def list_issues(
    repo: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    paths: list[str] | None = None,
    issues_dir: Path | None = None,
) -> dict[str, Any]:
    """Classify local and forge issues into a deterministic claimable queue."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    prs = _load_prs_json(prs_json) if prs_json is not None else []
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    items: list[dict[str, Any]] = []
    target_dir = issues_dir.resolve() if issues_dir is not None else (resolved_state / "issues")
    if target_dir.is_dir():
        for candidate in sorted(target_dir.rglob("*")):
            if not candidate.is_file() or candidate.suffix.lower() not in (".md", ".markdown", ".json"):
                continue
            items.append(_inspect_local_issue(candidate, root=root, prs=prs, now=now))

    if forge_json is not None:
        for forge_item in _load_forge_issues(forge_json):
            items.append(_inspect_forge_issue(forge_item, prs=prs, now=now))

    if paths:
        norm_paths = [p for raw in paths if (p := _normalize_scope_path(raw))]
        if norm_paths:
            items = [it for it in items if _scope_matches_paths(it.get("scope_files", []), norm_paths)]

    items.sort(
        key=lambda x: (
            0 if x["claimable"] else 1,
            _QUEUE_STATE_ORDER.get(x["queue_state"], 99),
            _IMPACT_TIER_ORDER.get(str(x.get("impact_tier") or "").lower(), 3),
            _PRIORITY_ORDER.get(x["priority"].lower(), 99),
            x["path"],
        )
    )

    counts = {state: 0 for state in _QUEUE_STATE_ORDER}
    for item in items:
        counts[item["queue_state"]] = counts.get(item["queue_state"], 0) + 1

    claimable = [item for item in items if item["claimable"]]
    open_count = sum(1 for item in items if item["queue_state"] not in ("closed", "pr_linked"))

    return {
        "repo": str(root),
        "total_count": len(items),
        "open_count": open_count,
        "claimable_count": len(claimable),
        "counts": counts,
        "claimable": claimable,
        "issues": items,
    }


def check_issue_budget(
    repo: Path | None = None,
    max_open: int | None = None,
    open_count: int | None = None,
    issues_dir: Path | None = None,
    state_dir: Path | None = None,
    forge_json: Path | None = None,
) -> dict[str, Any]:
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)

    resolved_max = max_open if max_open is not None else int(cfg.get("max_open_issues", 15))
    if resolved_max < 0:
        raise ValueError("max_open must be >= 0.")

    excluded_count = 0
    if open_count is not None:
        resolved_open = open_count
        source = "explicit"
    elif forge_json is not None:
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        forge_items = _load_forge_issues(forge_json)
        inspected = [_inspect_forge_issue(it, prs=[], now=now) for it in forge_items]
        resolved_open = sum(1 for it in inspected if it["queue_state"] not in ("closed", "pr_linked"))
        excluded_count = len(inspected) - resolved_open
        source = f"forge_json:{forge_json.resolve()}"
    else:
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        target_dir = issues_dir.resolve() if issues_dir is not None else (resolved_state / "issues")
        resolved_open = 0
        if target_dir.is_dir():
            for p in sorted(target_dir.rglob("*")):
                if not p.is_file() or p.suffix.lower() not in (".md", ".markdown", ".json"):
                    continue
                info = _inspect_local_issue(p, root=root, prs=[], now=now)
                if info["queue_state"] in ("closed", "pr_linked"):
                    excluded_count += 1
                else:
                    resolved_open += 1
        source = str(target_dir)

    cap_reached = resolved_open >= resolved_max
    return {
        "ok": not cap_reached,
        "status": "ISSUE_CAP_REACHED" if cap_reached else "OK",
        "open_count": resolved_open,
        "excluded_count": excluded_count,
        "max_open": resolved_max,
        "remaining": max(0, resolved_max - resolved_open),
        "source": source,
    }
