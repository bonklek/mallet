"""Cohesive helpers for `mallet next` (scoping, claimable filtering, episodic warnings, compounding triggers)."""

from __future__ import annotations

import inspect
import json
import math
from pathlib import Path
from typing import Any

from .ambition_policy import meets_blast_radius_floor, meets_impact_floor
from .campaign import list_campaigns
from .codeowners import resolve_owner_scope
from .git_audit import (
    _all_contract_patterns,
    _matches_path_scope,
    is_ignored,
    list_snapshot_blobs,
    load_ignore_patterns,
)
from .issue_validator import list_issues
from .meta_compounding import measure_compounding


def _attach_episodic_warnings(
    payload: dict[str, Any],
    *,
    root: Path,
    state_dir: Path,
    target_paths: list[str],
) -> dict[str, Any]:
    """Attach up to 5 CoALA episodic failure warnings overlapping `target_paths` (best-effort)."""
    clean_paths = [p for p in target_paths if isinstance(p, str) and p.strip()]
    if not clean_paths:
        return payload
    try:
        from .episodic_memory import query_episodic_warnings

        matches = query_episodic_warnings(repo=root, paths=clean_paths, state_dir=state_dir)
    except Exception:
        matches = []
    if matches:
        payload["episodic_warnings"] = list(matches[:5])
    return payload


def _find_claimable_issues(
    root: Path,
    state_dir: Path,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    paths: list[str] | None = None,
    allowed_files: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Delegate claimable queue discovery to `issue_validator.list_issues` with optional `--path` scoping."""
    sig = inspect.signature(list_issues)
    kwargs: dict[str, Any] = {
        "repo": root,
        "state_dir": state_dir,
        "forge_json": forge_json,
        "prs_json": prs_json,
    }
    scoped_paths = [p for p in (paths or []) if p.strip()]
    if "paths" in sig.parameters and scoped_paths:
        kwargs["paths"] = scoped_paths

    queue = list_issues(**kwargs)
    raw_claimable = list(queue.get("claimable", []))

    claimable: list[dict[str, Any]] = []
    for item in raw_claimable:
        scope_files = list(item.get("scope_files") or [])
        if scoped_paths:
            if not scope_files or not any(_matches_path_scope(sf, scoped_paths) for sf in scope_files):
                continue
        if allowed_files is not None:
            if not scope_files or not any(sf in allowed_files for sf in scope_files):
                continue

        target = str(item.get("path") or "")
        if item.get("source") == "forge":
            num = item.get("number")
            cmd = f"gh issue edit {num} --add-assignee @me" if num else f"gh issue view {target}"
        else:
            cmd = f"mallet issue claim {target} --worker <worker-id>"

        claimable.append(
            {
                "source": item.get("source", "local"),
                "target": target,
                "lens": item.get("lens") or None,
                "priority": item.get("priority") or "",
                "impact_tier": str(item.get("impact_tier") or "").lower(),
                "queue_state": item.get("queue_state"),
                "scope_files": scope_files,
                "command": cmd,
            }
        )
    return claimable


def _filter_claimable_by_policy(
    claimable: list[dict[str, Any]],
    policy: dict[str, Any],
) -> list[dict[str, Any]]:
    if policy["min_impact_tier"] == "incremental" and policy["min_blast_radius"] == "file":
        return claimable
    return [
        c
        for c in claimable
        if (
            meets_impact_floor(c.get("impact_tier"), policy["min_impact_tier"])
            or (c.get("priority") == "P0" and policy["min_impact_tier"] != "breakthrough")
        )
        and meets_blast_radius_floor(c.get("blast_radius"), policy["min_blast_radius"])
    ]


def _parse_lens_queue(lens: str | None, lenses: str | None, cfg: dict[str, Any]) -> list[str]:
    if isinstance(lenses, str) and lenses:
        parsed = [item.strip() for item in lenses.split(",") if item.strip()]
        if parsed:
            return list(dict.fromkeys(parsed))
    if isinstance(lens, str) and lens.strip():
        return [lens.strip()]
    cfg_lenses = cfg.get("lenses") if isinstance(cfg, dict) else None
    if isinstance(cfg_lenses, list):
        parsed = [item.strip() for item in cfg_lenses if isinstance(item, str) and item.strip()]
        if parsed:
            return list(dict.fromkeys(parsed))
    return ["bug-audit"]


def _experiment_needs_escalation(exp: dict[str, Any], state_dir: Path) -> bool:
    """Return True only if experiment is active AND genuinely plateaued across active islands."""
    if str(exp.get("status", "active")).strip().lower() != "active":
        return False
    if not exp.get("plateau_triggered"):
        return False
    if str(exp.get("recommended_escalation", "continue")) == "continue":
        return False
    run_id = exp.get("run_id")
    if isinstance(run_id, str) and run_id:
        ledger_file = state_dir / "experiments" / f"{run_id}.json"
        if ledger_file.is_file():
            try:
                ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
                if not isinstance(ledger, dict):
                    return True
                if str(ledger.get("status", "active")).strip().lower() != "active":
                    return False
                islands = ledger.get("islands")
                if isinstance(islands, dict) and len(islands) > 1:
                    if any(
                        isinstance(isl, dict) and isl.get("recommended_escalation") == "continue"
                        for isl in islands.values()
                    ):
                        return False
            except (json.JSONDecodeError, OSError):
                pass
    return True


def _is_greenfield_campaign(camp: dict[str, Any]) -> bool:
    lenses = camp.get("lenses") or []
    if isinstance(lenses, list) and any(isinstance(x, str) and x.strip().lower() == "greenfield" for x in lenses):
        return True
    cid = str(camp.get("campaign_id") or "").lower()
    return "greenfield" in cid


def _completed_exploitation_since_greenfield(root: Path, state_dir: Path) -> int:
    completed = list_campaigns(repo=root, state_dir=state_dir, status_filter="completed")
    if not completed:
        return 0
    ordered = sorted(
        completed,
        key=lambda c: str(c.get("closed_at") or c.get("updated_at") or ""),
        reverse=True,
    )
    count = 0
    for camp in ordered:
        if _is_greenfield_campaign(camp):
            break
        count += 1
    return count


def _safe_finite_ratio(policy: dict[str, Any], key: str) -> float:
    raw = policy.get(key, 0.0)
    if not isinstance(raw, bool) and isinstance(raw, (int, float)) and math.isfinite(float(raw)):
        return float(raw)
    return 0.0


def _resolve_owner_and_path_scope(
    *,
    root: Path,
    resolved_state: Path,
    cfg: dict[str, Any],
    resolved_snapshot: str,
    paths: list[str] | None,
    scoped_paths: list[str],
    scoped_owners: list[str],
    snap_flag: str,
    warnings: list[str],
) -> tuple[dict[str, str] | None, list[str], list[str], set[str] | None, str | None]:
    """Resolve owner/path snapshot blobs, unmatched selectors, and optional early-stop reason."""
    shared_blobs: dict[str, str] | None = None
    unmatched_paths: list[str] = []
    unmatched_owners: list[str] = []
    effective_owner_set: set[str] | None = None

    if scoped_owners:
        ignore_patterns = load_ignore_patterns(root, state_dir=resolved_state)
        all_snapshot_blobs = list_snapshot_blobs(
            root,
            snapshot=resolved_snapshot,
            paths=None,
            ignore_patterns=ignore_patterns,
            contract_patterns=_all_contract_patterns(cfg),
        )
        non_ignored_tracked = sorted(
            rel for rel in all_snapshot_blobs.keys() if not is_ignored(rel, ignore_patterns)
        )
        owner_file_set, unmatched_owners, owner_warnings = resolve_owner_scope(
            root, scoped_owners, non_ignored_tracked
        )
        warnings.extend(owner_warnings)
        if scoped_paths:
            unmatched_paths = [
                p for p in scoped_paths if not any(_matches_path_scope(rel, [p]) for rel in all_snapshot_blobs)
            ]
            if unmatched_paths:
                warnings.append(f"No files matched path selector(s): {', '.join(unmatched_paths)}")
            effective_owner_set = {
                rel for rel in owner_file_set if _matches_path_scope(rel, scoped_paths)
            }
            if owner_file_set and not unmatched_paths and not effective_owner_set:
                warnings.append(
                    f"No files matched intersection of owner(s) ({', '.join(scoped_owners)}) "
                    f"and path(s) ({', '.join(scoped_paths)})"
                )
        else:
            effective_owner_set = owner_file_set

        if not effective_owner_set:
            status_cmd = f"mallet status{snap_flag}"
            if unmatched_owners and not owner_file_set:
                stop_reason = (
                    f"No files matched selected owner(s): {', '.join(unmatched_owners)} "
                    f"(check CODEOWNERS / --owner selector; '{status_cmd}' shows full-repository coverage)."
                )
            else:
                stop_reason = (
                    f"No files matched intersection of owner(s) ({', '.join(scoped_owners)}) "
                    f"and path(s) ({', '.join(scoped_paths)}) "
                    f"('{status_cmd}' shows full-repository coverage)."
                )
            return None, unmatched_paths, unmatched_owners, effective_owner_set, stop_reason

        shared_blobs = {
            rel: sha for rel, sha in all_snapshot_blobs.items() if rel in effective_owner_set
        }
    elif scoped_paths:
        shared_blobs = list_snapshot_blobs(
            root,
            snapshot=resolved_snapshot,
            paths=paths,
            ignore_patterns=load_ignore_patterns(root, state_dir=resolved_state),
            contract_patterns=_all_contract_patterns(cfg),
        )
        unmatched_paths = [
            p for p in scoped_paths if not any(_matches_path_scope(rel, [p]) for rel in shared_blobs)
        ]
        if unmatched_paths:
            warnings.append(f"No files matched path selector(s): {', '.join(unmatched_paths)}")

    return shared_blobs, unmatched_paths, unmatched_owners, effective_owner_set, None


def _check_meta_compounding_trigger(
    *,
    root: Path,
    resolved_state: Path,
    policy: dict[str, Any],
    measure_fn: Any = None,
) -> tuple[float, dict[str, Any]] | None:
    """Return (comp_ratio, meta_payload) if compounding_ratio > 0 and trajectory == diminishing_returns."""
    comp_ratio = _safe_finite_ratio(policy, "compounding_ratio")
    if comp_ratio <= 0.0:
        return None
    if list_campaigns(repo=root, state_dir=resolved_state, status_filter="active"):
        return None
    fn = measure_fn if callable(measure_fn) else measure_compounding
    try:
        meta_report = fn(repo=root, state_dir=resolved_state)
    except Exception:
        return None
    if not isinstance(meta_report, dict):
        return None
    accel = (
        meta_report.get("acceleration")
        if isinstance(meta_report.get("acceleration"), dict)
        else meta_report
    )
    traj = str(accel.get("trajectory") or "")
    if traj != "diminishing_returns":
        return None
    return comp_ratio, {
        "trajectory": traj,
        "throughput_delta_pct": accel.get("throughput_delta_pct"),
        "rework_delta_pct": accel.get("rework_delta_pct"),
    }


def _select_active_campaign_milestone(
    *,
    root: Path,
    resolved_state: Path,
    policy: dict[str, Any],
    matched_scoped: list[str],
    effective_owner_set: set[str] | None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]] | None:
    """Find the first qualifying active campaign with a pending milestone overlapping scope."""
    for camp in list_campaigns(repo=root, state_dir=resolved_state, status_filter="active"):
        if not meets_impact_floor(camp.get("impact_tier"), policy["min_impact_tier"]):
            continue
        if not meets_blast_radius_floor(camp.get("blast_radius"), policy["min_blast_radius"]):
            continue
        camp_targets = [t for t in (camp.get("target_paths") or []) if isinstance(t, str) and t.strip()]
        if effective_owner_set is not None and camp_targets:
            if not any(_matches_path_scope(f, camp_targets) for f in effective_owner_set):
                continue
        elif matched_scoped and camp_targets:
            overlaps = any(
                _matches_path_scope(ct.rstrip("/"), matched_scoped)
                or _matches_path_scope(sp.rstrip("/"), camp_targets)
                for ct in camp_targets
                for sp in matched_scoped
            )
            if not overlaps:
                continue
        ms = camp.get("next_milestone")
        if isinstance(ms, dict):
            return camp, ms, camp_targets
    return None


def _count_consecutive_file_audits(resolved_state: Path) -> int:
    audits_dir = resolved_state / "audits"
    if not audits_dir.is_dir():
        return 0
    count = 0
    manifests = sorted(audits_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for mf in manifests:
        try:
            mdoc = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(mdoc, dict) and mdoc.get("scope_type", "file") == "file":
            count += 1
        else:
            break
    return count
