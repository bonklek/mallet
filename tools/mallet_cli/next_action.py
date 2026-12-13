"""Deterministic Dual-Mode next-action router (`mallet next`) delegating to `list_issues`, severity-aware dead ends, and lens rotation."""

from __future__ import annotations

import inspect
import json
import math
from pathlib import Path
from typing import Any

from .ambition_policy import (
    VALID_AMBITIONS,
    VALID_STRATEGIES,
    explain_ambition_policy,
    meets_blast_radius_floor,
    meets_impact_floor,
)
from .autocritique import generate_autocritique_dossier
from .campaign import list_campaigns
from .codeowners import resolve_owner_scope
from .experiment_ledger import list_experiments
from .git_audit import (
    _all_contract_patterns,
    _matches_path_scope,
    _parse_lens_version,
    compute_git_churn_90d,
    is_ignored,
    list_snapshot_blobs,
    load_config,
    load_ignore_patterns,
    resolve_repo_root,
    resolve_snapshot,
    resolve_state_dir,
    scan_repo,
)
from .issue_validator import (
    _extract_pr_files,
    _load_prs_json,
    check_issue_budget,
    list_issues,
)
from .meta_compounding import measure_compounding
from .research_dedup import check_stale_dead_ends

VALID_NEXT_MODES = ("hybrid", "pr", "issue-only")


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
                        isinstance(isl, dict)
                        and isl.get("recommended_escalation") == "continue"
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


def compute_next_action(
    lens: str | None = None,
    lenses: str | None = None,
    mode: str = "hybrid",
    paths: list[str] | None = None,
    owners: list[str] | None = None,
    forge_json: Path | None = None,
    prs_json: Path | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
    max_age_days: int = 90,
    min_lens_version: int | None = None,
    snapshot: str | None = None,
    ambition: str | None = None,
    strategy: str | None = None,
) -> dict[str, Any]:
    if mode not in VALID_NEXT_MODES:
        raise ValueError(f"Unsupported mode {mode!r}; expected one of {VALID_NEXT_MODES}")
    if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or max_age_days < 0:
        raise ValueError(f"max_age_days must be an integer >= 0, got {max_age_days!r}")

    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)
    raw_cfg = load_config(root, state_dir=resolved_state)
    cfg: dict[str, Any] = raw_cfg if isinstance(raw_cfg, dict) else {}
    scoped_paths_early = [p.strip() for p in (paths or []) if isinstance(p, str) and p.strip()]
    explained = explain_ambition_policy(
        cfg,
        cli_ambition=ambition,
        cli_strategy=strategy,
        paths=scoped_paths_early or None,
    )
    policy = explained["effective_policy"]
    matched_path_policy = explained["matched_path_policy"]
    resolved_ambition = policy["tier"]
    resolved_snapshot = resolve_snapshot(snapshot, cfg)
    resolved_min_lv = (
        _parse_lens_version(min_lens_version)
        if min_lens_version is not None
        else _parse_lens_version(cfg.get("min_lens_version", 1))
    )
    clean_lens = lens.strip() if isinstance(lens, str) else ""
    clean_lenses = [x.strip() for x in lenses.split(",") if x.strip()] if isinstance(lenses, str) else []
    prioritized_lenses = [
        x.strip() for x in (policy.get("prioritize_lenses") or []) if isinstance(x, str) and x.strip()
    ]
    if not clean_lens and not clean_lenses and prioritized_lenses and (
        not cfg.get("default_lenses")
        or strategy is not None
        or matched_path_policy is not None
        or (ambition is not None and resolved_ambition in ("conservative", "high", "moonshot"))
    ):
        lens_queue = list(dict.fromkeys(prioritized_lenses))
    else:
        lens_queue = _parse_lens_queue(lens, lenses, cfg)
    primary_lens = lens_queue[0]
    warnings: list[str] = []

    # 1. Active experiment plateau escalations (ignoring closed/archived or sibling-progressing experiments)
    for exp in list_experiments(repo=root, state_dir=resolved_state):
        if _experiment_needs_escalation(exp, resolved_state):
            esc = str(exp.get("recommended_escalation", "tier1_prior_art"))
            run_id = str(exp["run_id"])
            action = "stop" if esc == "tier3_stop_and_log" else "escalate_experiment"
            return {
                "action": action,
                "lens": "metric-grind",
                "mode": mode,
                "reason": f"Active experiment '{run_id}' hit plateau ({esc}).",
                "targets": [run_id],
                "recommended_command": f"mallet experiment status --run-id {run_id}",
                "warnings": warnings,
                "details": exp,
            }

    # 2. High-severity stale dead_ends[] only; attach soft warnings without hijacking real work
    stale = check_stale_dead_ends(repo=root, max_age_days=max_age_days, state_dir=resolved_state)
    high_stale = [
        item
        for item in stale.get("stale_dead_ends", [])
        if str(item.get("severity", "high")).lower() == "high"
    ]
    soft_stale = [
        item
        for item in stale.get("stale_dead_ends", [])
        if str(item.get("severity", "high")).lower() != "high"
    ]
    for item in soft_stale:
        warnings.append(
            f"soft stale dead_end {item['id']}[{item['dead_end_index']}]: {', '.join(item.get('reasons', []))}"
        )

    if high_stale:
        first = high_stale[0]
        return {
            "action": "revisit_dead_ends",
            "lens": "prior-art",
            "mode": mode,
            "reason": f"{len(high_stale)} high-severity stale dead_end(s) invalidated by watched file changes.",
            "targets": [f"{item['id']}[{item['dead_end_index']}]" for item in high_stale[:5]],
            "recommended_command": (
                f"mallet research update-dead-end {first['id']} "
                f"--index {first['dead_end_index']} --status revisited"
            ),
            "warnings": warnings,
            "details": stale,
        }

    scoped_paths = scoped_paths_early
    scoped_owners = list(dict.fromkeys(o.strip() for o in (owners or []) if isinstance(o, str) and o.strip()))
    snap_flag = f" --snapshot {resolved_snapshot}" if resolved_snapshot != "head" else ""
    shared_blobs: dict[str, str] | None = None
    unmatched_paths: list[str] = []
    unmatched_owners: list[str] = []
    effective_owner_set: set[str] | None = None

    def _scope_meta(**extra: Any) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "scoped_paths": scoped_paths,
            "unmatched_paths": unmatched_paths,
            "scoped_owners": scoped_owners,
            "unmatched_owners": unmatched_owners,
        }
        meta.update(extra)
        return meta

    def _stop_action(
        reason: str,
        *,
        checked: list[str],
        scope_complete_only: bool,
        include_policy: bool = True,
        extra_details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        status_cmd = f"mallet status{snap_flag}"
        details = _scope_meta(
            checked_lenses=checked,
            scope_complete_only=scope_complete_only,
            recommended_command_scope="repository",
            **(extra_details or {}),
        )
        res: dict[str, Any] = {
            "action": "stop",
            "lens": primary_lens,
            "mode": mode,
            "reason": reason,
            "targets": [],
            "recommended_command": status_cmd,
            "warnings": warnings,
            "details": details,
        }
        if include_policy:
            res["ambition"] = resolved_ambition
            res["ambition_policy"] = policy
        return res

    def _greenfield_action(
        reason: str,
        *,
        trigger: str,
        completed_exploitation: int = 0,
        cadence_threshold: int | None = None,
    ) -> dict[str, Any]:
        return {
            "action": "run_greenfield_discovery",
            "lens": "greenfield",
            "mode": mode,
            "ambition": resolved_ambition,
            "strategy": policy["strategy"],
            "matched_path_policy": matched_path_policy,
            "ambition_policy": policy,
            "reason": reason,
            "targets": ["skills/mallet-greenfield/SKILL.md"],
            "recommended_command": "mallet greenfield scan --repo .",
            "warnings": warnings,
            "details": _scope_meta(
                skill="skills/mallet-greenfield/SKILL.md",
                trigger=trigger,
                allow_greenfield=bool(policy.get("allow_greenfield", False)),
                exploration_ratio=policy.get("exploration_ratio", 0.0),
                completed_exploitation_campaigns=completed_exploitation,
                cadence_threshold=cadence_threshold,
            ),
        }

    # 2a. Explicit --lens greenfield or --lens compounding/meta routes directly to strategic discovery
    if clean_lens == "greenfield":
        return _greenfield_action(
            "Explicit greenfield lens requested; scan negative space and propose orthogonal workflows.",
            trigger="explicit_lens",
        )
    if clean_lens in ("compounding", "meta", "meta-compounding"):
        return {
            "action": "run_meta_compounding",
            "lens": "compounding",
            "mode": mode,
            "ambition": resolved_ambition,
            "strategy": policy["strategy"],
            "matched_path_policy": matched_path_policy,
            "ambition_policy": policy,
            "reason": (
                "Explicit meta-compounding lens requested; measure dQ/dt acceleration, rework rate, "
                "and invest in the highest-multiplier substrate upgrade."
            ),
            "targets": ["skills/mallet-compounding/SKILL.md"],
            "recommended_command": "mallet meta measure --repo .",
            "warnings": warnings,
            "details": _scope_meta(
                skill="skills/mallet-compounding/SKILL.md",
                trigger="explicit_lens",
                compounding_ratio=policy.get("compounding_ratio", 0.0),
            ),
        }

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
                warnings.append(
                    f"No files matched path selector(s): {', '.join(unmatched_paths)}"
                )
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
            return _stop_action(stop_reason, checked=lens_queue, scope_complete_only=False)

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
            warnings.append(
                f"No files matched path selector(s): {', '.join(unmatched_paths)}"
            )

    # 2b. Campaign execution when ambition policy requires campaigns (`high` / `moonshot` / custom)
    if policy["require_campaign"]:
        if scoped_paths and len(unmatched_paths) == len(scoped_paths):
            status_cmd = f"mallet status{snap_flag}"
            return _stop_action(
                f"No files matched selected path(s): {', '.join(unmatched_paths)} "
                f"(check --path selector; '{status_cmd}' shows full-repository coverage).",
                checked=lens_queue,
                scope_complete_only=False,
            )
        active_campaigns = list_campaigns(repo=root, state_dir=resolved_state, status_filter="active")
        matched_scoped = [p for p in scoped_paths if p not in unmatched_paths]
        for camp in active_campaigns:
            if not meets_impact_floor(camp.get("impact_tier"), policy["min_impact_tier"]):
                continue
            if not meets_blast_radius_floor(camp.get("blast_radius"), policy["min_blast_radius"]):
                continue
            camp_targets = [t for t in (camp.get("target_paths") or []) if isinstance(t, str) and t.strip()]
            if effective_owner_set is not None and camp_targets:
                if not any(_matches_path_scope(f, camp_targets) for f in effective_owner_set):
                    continue
            elif matched_scoped and camp_targets:
                # Only advance a scoped campaign if its target_paths overlap the caller's --path scope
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
                cid = camp["campaign_id"]
                return _attach_episodic_warnings(
                    {
                        "action": "advance_campaign",
                        "lens": ms.get("lens") or primary_lens,
                        "mode": mode,
                        "ambition": resolved_ambition,
                        "ambition_policy": policy,
                        "reason": (
                            f"Active campaign '{cid}' ({camp['impact_tier']}/{camp['blast_radius']}) has pending milestone "
                            f"#{ms['index']}: {ms['title']}."
                        ),
                        "targets": [cid],
                        "recommended_command": f"mallet campaign status --campaign-id {cid}",
                        "warnings": warnings,
                        "details": _scope_meta(
                            campaign_id=cid,
                            title=camp["title"],
                            area=camp["area"],
                            north_star=camp["north_star"],
                            milestone=ms,
                        ),
                    },
                    root=root,
                    state_dir=resolved_state,
                    target_paths=camp_targets,
                )

    open_pr_files: set[str] = set()
    if prs_json is not None:
        for pr in _load_prs_json(prs_json):
            open_pr_files.update(_extract_pr_files(pr))

    # 3. Dual-Mode Execution Priority: in pr/hybrid mode, claim open claimable issues BEFORE scanning
    claimable: list[dict[str, Any]] = []
    if mode in ("pr", "hybrid"):
        claimable = _find_claimable_issues(
            root,
            resolved_state,
            forge_json=forge_json,
            prs_json=prs_json,
            paths=paths,
            allowed_files=effective_owner_set,
        )
        if claimable:
            if policy["min_impact_tier"] != "incremental" or policy["min_blast_radius"] != "file":
                high_impact = [
                    c
                    for c in claimable
                    if (
                        meets_impact_floor(c.get("impact_tier"), policy["min_impact_tier"])
                        or (c.get("priority") == "P0" and policy["min_impact_tier"] != "breakthrough")
                    )
                    and meets_blast_radius_floor(c.get("blast_radius"), policy["min_blast_radius"])
                ]
                selected_claimable = high_impact
            else:
                selected_claimable = claimable
            if selected_claimable:
                top = selected_claimable[0]
                issue_paths = list(top.get("scope_files") or []) + [
                    item["target"] for item in selected_claimable[:5]
                ]
                return _attach_episodic_warnings(
                    {
                        "action": "claim_issue",
                        "lens": top["lens"] or primary_lens,
                        "mode": mode,
                        "ambition": resolved_ambition,
                        "ambition_policy": policy,
                        "reason": f"{len(selected_claimable)} open claimable issue(s) available; execute before generating new work.",
                        "targets": [item["target"] for item in selected_claimable[:5]],
                        "recommended_command": top["command"],
                        "warnings": warnings,
                        "details": {"claimable_count": len(selected_claimable), "top_issue": top},
                    },
                    root=root,
                    state_dir=resolved_state,
                    target_paths=issue_paths,
                )

    # 3a. Exploration Dial: route to greenfield discovery when cadence is met and no active campaign exists
    raw_exp_ratio = policy.get("exploration_ratio", 0.0)
    exp_ratio = (
        float(raw_exp_ratio)
        if (
            not isinstance(raw_exp_ratio, bool)
            and isinstance(raw_exp_ratio, (int, float))
            and math.isfinite(float(raw_exp_ratio))
        )
        else 0.0
    )
    if bool(policy.get("allow_greenfield", False)) and exp_ratio > 0.0:
        if not list_campaigns(repo=root, state_dir=resolved_state, status_filter="active"):
            cadence = max(1, round(1.0 / exp_ratio) - 1)
            completed_exploitation = _completed_exploitation_since_greenfield(root, resolved_state)
            if completed_exploitation >= cadence:
                return _greenfield_action(
                    (
                        f"Exploration dial triggered ({completed_exploitation} completed exploitation "
                        f"campaign(s) since last greenfield >= cadence {cadence} for exploration_ratio={exp_ratio}); "
                        "scan negative space for orthogonal greenfield opportunities."
                    ),
                    trigger="exploration_dial",
                    completed_exploitation=completed_exploitation,
                    cadence_threshold=cadence,
                )

    # 3a2. Meta-compounding auto-routing: when compounding_ratio > 0, no active campaign exists,
    #      and trajectory == diminishing_returns, route to run_meta_compounding
    raw_comp_ratio = policy.get("compounding_ratio", 0.0)
    comp_ratio = (
        float(raw_comp_ratio)
        if (
            not isinstance(raw_comp_ratio, bool)
            and isinstance(raw_comp_ratio, (int, float))
            and math.isfinite(float(raw_comp_ratio))
        )
        else 0.0
    )
    if comp_ratio > 0.0 and not list_campaigns(repo=root, state_dir=resolved_state, status_filter="active"):
        try:
            meta_report = measure_compounding(repo=root, state_dir=resolved_state)
        except Exception:
            meta_report = None
        if isinstance(meta_report, dict):
            accel = (
                meta_report.get("acceleration")
                if isinstance(meta_report.get("acceleration"), dict)
                else meta_report
            )
            traj = str(accel.get("trajectory") or "")
            if traj == "diminishing_returns":
                meta_payload = {
                    "trajectory": traj,
                    "throughput_delta_pct": accel.get("throughput_delta_pct"),
                    "rework_delta_pct": accel.get("rework_delta_pct"),
                }
                return {
                    "action": "run_meta_compounding",
                    "lens": "compounding",
                    "mode": mode,
                    "ambition": resolved_ambition,
                    "strategy": policy["strategy"],
                    "matched_path_policy": matched_path_policy,
                    "ambition_policy": policy,
                    "meta_compounding": meta_payload,
                    "reason": (
                        f"Diminishing returns detected (trajectory={traj}, "
                        f"rework_delta_pct={meta_payload['rework_delta_pct']}) while "
                        f"compounding_ratio={comp_ratio} > 0; invest in second-order substrate upgrades."
                    ),
                    "targets": ["skills/mallet-compounding/SKILL.md"],
                    "recommended_command": "mallet meta measure --repo .",
                    "warnings": warnings,
                    "details": _scope_meta(
                        skill="skills/mallet-compounding/SKILL.md",
                        trigger="diminishing_returns",
                        compounding_ratio=comp_ratio,
                        meta_compounding=meta_payload,
                    ),
                }

    # 3b. When ambition policy requires campaigns (`high` / `moonshot` / custom) OR anti-drift auto-ratchet triggers:
    auto_ratchet_triggered = False
    consecutive_file_audits = 0
    max_inc = policy.get("max_consecutive_incremental")
    if (
        not policy["require_campaign"]
        and isinstance(max_inc, int)
        and not isinstance(max_inc, bool)
        and max_inc >= 0
    ):
        audits_dir = resolved_state / "audits"
        if audits_dir.is_dir():
            manifests = sorted(audits_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for mf in manifests:
                try:
                    mdoc = json.loads(mf.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(mdoc, dict) and mdoc.get("scope_type", "file") == "file":
                    consecutive_file_audits += 1
                else:
                    break
        if consecutive_file_audits >= max_inc and not list_campaigns(
            repo=root, state_dir=resolved_state, status_filter="active"
        ):
            auto_ratchet_triggered = True

    if policy["require_campaign"] or auto_ratchet_triggered:
        matched_scoped = [p for p in scoped_paths if p not in unmatched_paths]
        target_paths_flag = (
            " --target-paths " + " ".join(matched_scoped) if matched_scoped else ""
        )
        dossier = generate_autocritique_dossier(
            repo=root,
            state_dir=resolved_state,
            snapshot=resolved_snapshot,
            paths=matched_scoped or None,
            owners=scoped_owners or None,
            max_areas=3,
            ambition=resolved_ambition,
            strategy=policy["strategy"],
        )
        reason_msg = (
            f"Anti-drift auto-ratchet triggered ({consecutive_file_audits} consecutive file-level audits >= "
            f"max_consecutive_incremental={max_inc}); zoom out to strategic autocritique (AREAS)."
            if auto_ratchet_triggered
            else (
                f"Ambition policy (tier={resolved_ambition}, strategy={policy['strategy']}, "
                f"min_impact={policy['min_impact_tier']}, min_blast_radius={policy['min_blast_radius']}) "
                "requires a qualifying campaign or issue; run strategic autocritique (AREAS) and initialize a campaign."
            )
        )
        return {
            "action": "run_autocritique",
            "lens": "autocritique",
            "mode": mode,
            "ambition": resolved_ambition,
            "strategy": policy["strategy"],
            "matched_path_policy": matched_path_policy,
            "ambition_policy": policy,
            "reason": reason_msg,
            "targets": ["skills/mallet-autocritique/SKILL.md"],
            "recommended_command": (
                "mallet campaign init --campaign-id <id> --title <title> --area <area> --north-star <metric>"
                f"{target_paths_flag}"
            ),
            "warnings": warnings,
            "details": _scope_meta(
                skill="skills/mallet-autocritique/SKILL.md",
                campaign_skill="skills/mallet-campaign/SKILL.md",
                auto_ratchet_triggered=auto_ratchet_triggered,
                consecutive_file_audits=consecutive_file_audits,
                matched_path_policy=matched_path_policy,
                strategic_dossier={
                    "summary": dossier["summary"],
                    "stack": dossier["stack"],
                    "top_subsystems": dossier["top_subsystems"][:3],
                    "cochange_clusters": dossier["cochange_clusters"][:3],
                    "candidate_areas": dossier["candidate_areas"][:3],
                },
            ),
        }

    # 4. Issue budget cap check (for issue-only generation mode)
    budget = check_issue_budget(repo=root, state_dir=resolved_state, forge_json=forge_json)
    if mode == "issue-only" and not budget["ok"]:
        return {
            "action": "issue_cap_reached",
            "lens": primary_lens,
            "mode": mode,
            "reason": (
                f"Open issue cap reached ({budget['open_count']}/{budget['max_open']}); "
                "halt work-generation or flip to PR execution mode."
            ),
            "targets": [],
            "recommended_command": f"mallet next --lens {primary_lens} --mode pr{snap_flag}",
            "warnings": warnings,
            "details": budget,
        }

    # 5. Scan across lens rotation queue (compute blobs + 90d churn ONCE across all lenses)
    checked_lenses: list[str] = []
    last_summary: dict[str, Any] = {}
    if shared_blobs is None:
        shared_blobs = list_snapshot_blobs(
            root,
            snapshot=resolved_snapshot,
            paths=paths,
            ignore_patterns=load_ignore_patterns(root, state_dir=resolved_state),
            contract_patterns=_all_contract_patterns(cfg),
        )
    shared_churn = compute_git_churn_90d(root)
    for candidate_lens in lens_queue:
        checked_lenses.append(candidate_lens)
        scan = scan_repo(
            repo=root,
            lens=candidate_lens,
            paths=paths,
            min_lens_version=resolved_min_lv,
            state_dir=resolved_state,
            precomputed_blobs=shared_blobs,
            precomputed_churn=shared_churn,
            snapshot=resolved_snapshot,
        )
        last_summary = scan["summary"]
        raw_min_churn = policy.get("min_churn_90d", 0)
        min_churn = (
            raw_min_churn
            if (isinstance(raw_min_churn, int) and not isinstance(raw_min_churn, bool) and raw_min_churn > 0)
            else 0
        )
        candidates = [item for item in scan["files"] if item["path"] not in open_pr_files]
        filtered_by_churn = 0
        if min_churn > 0:
            kept: list[dict[str, Any]] = []
            for item in candidates:
                if item.get("status") == "never_audited" and shared_churn.get(item["path"], 0) < min_churn:
                    filtered_by_churn += 1
                    continue
                kept.append(item)
            candidates = kept
        if candidates:
            top_targets = [item["path"] for item in candidates[:5]]
            path_flags = " ".join(f"--path {p}" for p in scoped_paths)
            owner_flags = " ".join(f"--owner {o}" for o in scoped_owners)
            lv_flag = f" --min-lens-version {resolved_min_lv}" if resolved_min_lv > 1 else ""
            extra_flags = " ".join(f for f in (path_flags, owner_flags) if f)
            cmd = f"mallet scan --lens {candidate_lens}{lv_flag}{snap_flag}" + (f" {extra_flags}" if extra_flags else "")
            return _attach_episodic_warnings(
                {
                    "action": "audit_files",
                    "lens": candidate_lens,
                    "mode": mode if (budget["ok"] or mode == "pr") else "pr",
                    "ambition": resolved_ambition,
                    "ambition_policy": policy,
                    "reason": (
                        f"{len(candidates)} actionable file(s) for lens '{candidate_lens}' "
                        f"(top: {candidates[0]['path']} [{candidates[0]['status']}])."
                    ),
                    "targets": top_targets,
                    "recommended_command": cmd,
                    "warnings": warnings,
                    "details": _scope_meta(
                        summary=scan["summary"],
                        checked_lenses=checked_lenses,
                        filtered_by_open_prs=len(scan["files"]) - len(candidates) - filtered_by_churn,
                        filtered_by_min_churn=filtered_by_churn,
                    ),
                },
                root=root,
                state_dir=resolved_state,
                target_paths=top_targets,
            )

    status_cmd = f"mallet status{snap_flag}"
    no_files_matched = bool(scoped_paths) and last_summary.get("total_tracked", 0) == 0
    if no_files_matched:
        stop_reason = (
            f"No files matched selected path(s): {', '.join(unmatched_paths or scoped_paths)} "
            f"(check --path selector; '{status_cmd}' shows full-repository coverage)."
        )
    elif scoped_paths:
        stop_reason = (
            f"All files in selected path(s) {', '.join(scoped_paths)} across lens(es) "
            f"{', '.join(checked_lenses)} are up_to_date or covered by open PRs "
            f"(repository-wide work may remain; '{status_cmd}' shows full-repository coverage)."
        )
    else:
        stop_reason = (
            f"All tracked files across lens(es) {', '.join(checked_lenses)} "
            "are up_to_date or covered by open PRs."
        )
    return _stop_action(
        stop_reason,
        checked=checked_lenses,
        scope_complete_only=bool(scoped_paths or scoped_owners) and not no_files_matched,
        include_policy=False,
        extra_details={"summary": last_summary},
    )
