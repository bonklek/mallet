"""Deterministic Dual-Mode next-action router (`mallet next`) delegating to `list_issues`, severity-aware dead ends, and lens rotation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .ambition_policy import (
    VALID_AMBITIONS,
    VALID_STRATEGIES,
    explain_ambition_policy,
)
from .autocritique import generate_autocritique_dossier
from .campaign import list_campaigns
from .experiment_ledger import list_experiments
from .git_audit import (
    _all_contract_patterns,
    _parse_lens_version,
    compute_git_churn_90d,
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
)
from .meta_compounding import measure_compounding
from .next_action_helpers import (
    _attach_episodic_warnings,
    _check_meta_compounding_trigger,
    _completed_exploitation_since_greenfield,
    _count_consecutive_file_audits,
    _experiment_needs_escalation,
    _filter_claimable_by_policy,
    _find_claimable_issues,
    _is_greenfield_campaign,
    _parse_lens_queue,
    _resolve_owner_and_path_scope,
    _safe_finite_ratio,
    _select_active_campaign_milestone,
)
from .research_dedup import check_stale_dead_ends

VALID_NEXT_MODES = ("hybrid", "pr", "issue-only")


def _detect_last_audit_snapshot(resolved_state: Path) -> str | None:
    """Return the snapshot mode ('head'|'worktree') of the most recent audit manifest, if any."""
    audits_dir = resolved_state / "audits"
    if not audits_dir.is_dir():
        return None
    best_key: tuple[str, float, str] | None = None
    best_snap: str | None = None
    for path in audits_dir.glob("*.json"):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, OSError):
            continue
        if not isinstance(raw, dict):
            continue
        snap = raw.get("snapshot")
        if snap not in ("head", "worktree"):
            continue
        ts = str(raw.get("created_at") or raw.get("timestamp") or "")
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        key = (ts, mtime, path.name)
        if best_key is None or key > best_key:
            best_key = key
            best_snap = str(snap)
    return best_snap


def _finalize_next_result(
    res: dict[str, Any],
    effective_snapshot: str,
    last_audit_snapshot: str | None,
) -> dict[str, Any]:
    res["effective_snapshot"] = effective_snapshot
    if last_audit_snapshot is not None:
        res["last_audit_snapshot"] = last_audit_snapshot
        if last_audit_snapshot != effective_snapshot:
            warn_msg = (
                f"Effective snapshot '{effective_snapshot}' differs from last audit snapshot "
                f"'{last_audit_snapshot}'; pass --snapshot {last_audit_snapshot} or set "
                "default_snapshot in .mallet/config.json."
            )
            res["snapshot_warning"] = warn_msg
            warns = list(res.get("warnings") or [])
            if warn_msg not in warns:
                warns.append(warn_msg)
            res["warnings"] = warns
    return res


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
    allowed_lenses: list[str] | None = None,
    exclude_split: str | None = None,
    exclude_paths: set[str] | None = None,
) -> dict[str, Any]:
    if mode not in VALID_NEXT_MODES:
        raise ValueError(f"Unsupported mode {mode!r}; expected one of {VALID_NEXT_MODES}")
    if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or max_age_days < 0:
        raise ValueError(f"max_age_days must be an integer >= 0, got {max_age_days!r}")
    root = resolve_repo_root(repo, require_git=True)
    resolved_state = resolve_state_dir(root, state_dir)
    raw_cfg = load_config(root, state_dir=resolved_state)
    cfg: dict[str, Any] = raw_cfg if isinstance(raw_cfg, dict) else {}
    resolved_snapshot = resolve_snapshot(snapshot, cfg)
    last_audit_snapshot = _detect_last_audit_snapshot(resolved_state)
    res = _compute_next_action_body(
        lens, lenses, mode, paths, owners, forge_json, prs_json,
        root, resolved_state, cfg, resolved_snapshot, max_age_days,
        min_lens_version, ambition, strategy, allowed_lenses, exclude_split, exclude_paths,
    )
    return _finalize_next_result(res, resolved_snapshot, last_audit_snapshot)


determine_next_action = compute_next_action


def _compute_next_action_body(
    lens: str | None, lenses: str | None, mode: str, paths: list[str] | None,
    owners: list[str] | None, forge_json: Path | None, prs_json: Path | None,
    root: Path, resolved_state: Path, cfg: dict[str, Any], resolved_snapshot: str,
    max_age_days: int, min_lens_version: int | None, ambition: str | None,
    strategy: str | None, allowed_lenses: list[str] | None,
    exclude_split: str | None = None, exclude_paths: set[str] | None = None,
) -> dict[str, Any]:

    scoped_paths = [p.strip() for p in (paths or []) if isinstance(p, str) and p.strip()]
    clean_allowed_lenses: list[str] = []
    for raw_item in (allowed_lenses or []):
        if not isinstance(raw_item, str):
            continue
        for part in raw_item.split(","):
            tok = part.strip()
            if tok and tok not in clean_allowed_lenses:
                clean_allowed_lenses.append(tok)
    explicit_scope_pinned = bool(clean_allowed_lenses)
    explained = explain_ambition_policy(
        cfg,
        cli_ambition=ambition,
        cli_strategy=strategy,
        paths=scoped_paths or None,
    )
    policy = explained["effective_policy"]
    matched_path_policy = explained["matched_path_policy"]
    resolved_ambition = policy["tier"]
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
    if clean_allowed_lenses:
        if clean_lens and clean_lens in clean_allowed_lenses:
            lens_queue = [clean_lens] + [x for x in clean_allowed_lenses if x != clean_lens]
        else:
            lens_queue = list(clean_allowed_lenses)
    elif not clean_lens and not clean_lenses and prioritized_lenses and (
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

    # 1. Active experiment plateau escalations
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
        item for item in stale.get("stale_dead_ends", []) if str(item.get("severity", "high")).lower() == "high"
    ]
    soft_stale = [
        item for item in stale.get("stale_dead_ends", []) if str(item.get("severity", "high")).lower() != "high"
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

    scoped_owners = list(dict.fromkeys(o.strip() for o in (owners or []) if isinstance(o, str) and o.strip()))
    snap_flag = f" --snapshot {resolved_snapshot}" if resolved_snapshot != "head" else ""
    unmatched_paths: list[str] = []
    unmatched_owners: list[str] = []

    def _scope_meta(**extra: Any) -> dict[str, Any]:
        meta: dict[str, Any] = {
            "scoped_paths": scoped_paths,
            "unmatched_paths": unmatched_paths,
            "scoped_owners": scoped_owners,
            "unmatched_owners": unmatched_owners,
            "allowed_lenses": clean_allowed_lenses,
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
        res: dict[str, Any] = {
            "action": "stop",
            "lens": primary_lens,
            "mode": mode,
            "reason": reason,
            "targets": [],
            "recommended_command": f"mallet status{snap_flag}",
            "warnings": warnings,
            "details": _scope_meta(
                checked_lenses=checked,
                scope_complete_only=scope_complete_only,
                recommended_command_scope="repository",
                **(extra_details or {}),
            ),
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

    shared_blobs, unmatched_paths, unmatched_owners, effective_owner_set, scope_stop = (
        _resolve_owner_and_path_scope(
            root=root,
            resolved_state=resolved_state,
            cfg=cfg,
            resolved_snapshot=resolved_snapshot,
            paths=paths,
            scoped_paths=scoped_paths,
            scoped_owners=scoped_owners,
            snap_flag=snap_flag,
            warnings=warnings,
        )
    )
    if scope_stop is not None:
        return _stop_action(scope_stop, checked=lens_queue, scope_complete_only=False)

    # 2b. Campaign execution when ambition policy requires campaigns (bypassed when explicit scope pinned)
    if policy["require_campaign"] and not explicit_scope_pinned:
        if scoped_paths and len(unmatched_paths) == len(scoped_paths):
            status_cmd = f"mallet status{snap_flag}"
            return _stop_action(
                f"No files matched selected path(s): {', '.join(unmatched_paths)} "
                f"(check --path selector; '{status_cmd}' shows full-repository coverage).",
                checked=lens_queue,
                scope_complete_only=False,
            )
        matched_scoped = [p for p in scoped_paths if p not in unmatched_paths]
        selected_camp = _select_active_campaign_milestone(
            root=root,
            resolved_state=resolved_state,
            policy=policy,
            matched_scoped=matched_scoped,
            effective_owner_set=effective_owner_set,
        )
        if selected_camp is not None:
            camp, ms, camp_targets = selected_camp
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
    if mode in ("pr", "hybrid"):
        claimable = _find_claimable_issues(
            root,
            resolved_state,
            forge_json=forge_json,
            prs_json=prs_json,
            paths=paths,
            allowed_files=effective_owner_set,
        )
        selected_claimable = _filter_claimable_by_policy(claimable, policy) if claimable else []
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
    exp_ratio = _safe_finite_ratio(policy, "exploration_ratio")
    if not explicit_scope_pinned and bool(policy.get("allow_greenfield", False)) and exp_ratio > 0.0:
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

    # 3a2. Meta-compounding auto-routing on diminishing returns
    meta_trigger = (
        None
        if explicit_scope_pinned
        else _check_meta_compounding_trigger(
            root=root,
            resolved_state=resolved_state,
            policy=policy,
            measure_fn=measure_compounding,
        )
    )
    if meta_trigger is not None:
        comp_ratio, meta_payload = meta_trigger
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
                f"Diminishing returns detected (trajectory={meta_payload['trajectory']}, "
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

    # 3b. Campaign requirement OR anti-drift auto-ratchet -> strategic autocritique
    auto_ratchet_triggered = False
    consecutive_file_audits = 0
    max_inc = policy.get("max_consecutive_incremental")
    if (
        not policy["require_campaign"]
        and isinstance(max_inc, int)
        and not isinstance(max_inc, bool)
        and max_inc >= 0
    ):
        consecutive_file_audits = _count_consecutive_file_audits(resolved_state)
        if consecutive_file_audits >= max_inc and not list_campaigns(
            repo=root, state_dir=resolved_state, status_filter="active"
        ):
            auto_ratchet_triggered = True

    if (policy["require_campaign"] or auto_ratchet_triggered) and not explicit_scope_pinned:
        matched_scoped = [p for p in scoped_paths if p not in unmatched_paths]
        target_paths_flag = " --target-paths " + " ".join(matched_scoped) if matched_scoped else ""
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
    raw_min_churn = policy.get("min_churn_90d", 0)
    min_churn = (
        raw_min_churn
        if (
            not explicit_scope_pinned
            and isinstance(raw_min_churn, int)
            and not isinstance(raw_min_churn, bool)
            and raw_min_churn > 0
        )
        else 0
    )
    excluded_heldout_count = 0
    for candidate_lens in lens_queue:
        checked_lenses.append(candidate_lens)
        scan = scan_repo(
            repo=root, lens=candidate_lens, paths=paths, min_lens_version=resolved_min_lv,
            state_dir=resolved_state, precomputed_blobs=shared_blobs, precomputed_churn=shared_churn,
            snapshot=resolved_snapshot, exclude_split=exclude_split, exclude_paths=exclude_paths,
        )
        excluded_heldout_count = scan.get("excluded_heldout_count", 0)
        last_summary = scan["summary"]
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
                    "action": "audit_files", "lens": candidate_lens,
                    "mode": mode if (budget["ok"] or mode == "pr") else "pr",
                    "ambition": resolved_ambition, "ambition_policy": policy,
                    "excluded_heldout_count": excluded_heldout_count,
                    "reason": (
                        f"{len(candidates)} actionable file(s) for lens '{candidate_lens}' "
                        f"(top: {candidates[0]['path']} [{candidates[0]['status']}])."
                    ),
                    "targets": top_targets, "recommended_command": cmd, "warnings": warnings,
                    "details": _scope_meta(
                        summary=scan["summary"], checked_lenses=checked_lenses,
                        filtered_by_open_prs=len(scan["files"]) - len(candidates) - filtered_by_churn,
                        filtered_by_min_churn=filtered_by_churn,
                    ),
                },
                root=root, state_dir=resolved_state, target_paths=top_targets,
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
    stop_res = _stop_action(
        stop_reason, checked=checked_lenses,
        scope_complete_only=bool(scoped_paths or scoped_owners) and not no_files_matched,
        include_policy=False, extra_details={"summary": last_summary},
    )
    stop_res["excluded_heldout_count"] = excluded_heldout_count
    return stop_res
