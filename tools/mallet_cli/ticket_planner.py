"""Pure-planning ticket engine (`mallet plan`): zero code edits, tracker-agnostic ticket drafts."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .autocritique import generate_autocritique_dossier
from .git_audit import (
    atomic_write_json,
    ensure_contained_path,
    load_config,
    resolve_repo_root,
    resolve_state_dir,
    scan_uncovered_files,
    state_lock,
    utc_now_iso,
    validate_run_id,
)
from .trackers import (
    SUPPORTED_TRACKERS,
    detect_repo_trackers,
    format_ticket_for_tracker,
    publish_ticket,
)

_PRIORITY_BY_TIER: dict[str, str] = {"breakthrough": "P0", "major": "P1", "incremental": "P2"}


def _plans_dir(resolved_state: Path) -> Path:
    return resolved_state / "plans"


def _plan_path(resolved_state: Path, plan_id: str) -> Path:
    clean_id = validate_run_id(plan_id)
    pdir = _plans_dir(resolved_state)
    return ensure_contained_path(pdir, pdir / f"{clean_id}.json")


def _ticket_fingerprint(lens: str, affected_paths: list[str], title: str) -> str:
    norm = sorted({p.replace("\\", "/").strip().lstrip("./") for p in affected_paths if p and p.strip()})
    seed = f"{lens.strip().lower()}|{','.join(norm)}|{title.strip().lower()}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _load_json_dict(path: Path) -> dict[str, Any] | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def _collect_existing_fingerprints_and_open_count(resolved_state: Path) -> tuple[set[str], int]:
    fingerprints: set[str] = set()
    open_issues = 0
    issues_dir = resolved_state / "issues"
    if issues_dir.is_dir():
        for path in sorted(issues_dir.glob("*.json")):
            doc = _load_json_dict(path)
            if doc is None:
                continue
            fp = str(doc.get("fingerprint") or "").strip()
            if fp:
                fingerprints.add(fp)
            else:
                ap = [str(p) for p in (doc.get("affected_paths") or doc.get("paths") or []) if isinstance(p, str)]
                title = str(doc.get("title") or "")
                if title:
                    fingerprints.add(_ticket_fingerprint(str(doc.get("lens") or "general"), ap, title))
            if str(doc.get("status", "open")).lower() not in ("closed", "resolved", "done"):
                open_issues += 1

    pdir = _plans_dir(resolved_state)
    if pdir.is_dir():
        for path in sorted(pdir.glob("*.json")):
            doc = _load_json_dict(path)
            if doc is None:
                continue
            for t in doc.get("tickets") or []:
                if isinstance(t, dict) and str(t.get("fingerprint") or "").strip():
                    fingerprints.add(str(t["fingerprint"]).strip())
    return fingerprints, open_issues


def _default_verify_cmd(dossier: dict[str, Any]) -> str:
    stack = dossier.get("stack") or {}
    for item in stack.get("detected_oracles") or stack.get("verification_commands") or []:
        if isinstance(item, str) and item.strip():
            return item.strip()
        if isinstance(item, dict) and str(item.get("command") or "").strip():
            return str(item["command"]).strip()
    return "python3 -m unittest discover -s tests"


def _synthesize_candidates(
    root: Path,
    resolved_state: Path,
    dossier: dict[str, Any],
    target_lenses: list[str],
    paths: list[str] | None,
    snapshot: str,
    max_tickets: int,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    default_cmd = _default_verify_cmd(dossier)

    for area in dossier.get("candidate_areas") or []:
        if not isinstance(area, dict):
            continue
        area_lenses = [str(x).strip() for x in (area.get("lenses") or area.get("recommended_lenses") or []) if x]
        chosen_lens = next((ln for ln in area_lenses if ln in target_lenses), area_lenses[0] if area_lenses else target_lenses[0])
        raw_paths = area.get("target_paths") or area.get("paths") or area.get("files") or []
        affected = [str(p).replace("\\", "/").lstrip("./") for p in raw_paths if isinstance(p, str) and p.strip()][:8]
        title = str(area.get("title") or area.get("area") or f"Improve {chosen_lens} in {affected[0] if affected else 'repo'}").strip()
        tier = str(area.get("impact_tier") or "major").strip()
        blast = str(area.get("blast_radius") or "subsystem").strip()
        rationale = str(area.get("rationale") or area.get("north_star") or area.get("evidence") or f"High-leverage {chosen_lens} opportunity identified by autocritique.").strip()
        candidates.append({
            "title": title[:120],
            "lens": chosen_lens,
            "impact_tier": tier if tier in _PRIORITY_BY_TIER else "major",
            "blast_radius": blast if blast in ("repo", "subsystem", "file") else "subsystem",
            "affected_paths": affected,
            "problem_statement": rationale[:500],
            "verification_command": str(area.get("verify_cmd") or default_cmd).strip(),
        })

    for lens_name in target_lenses:
        try:
            scan = scan_uncovered_files(
                repo=root, lens=lens_name, paths=paths, state_dir=resolved_state,
                limit=max_tickets * 3, snapshot=snapshot,
            )
        except Exception:
            continue
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in scan.get("files") or []:
            rel = str(item.get("path") or "").replace("\\", "/").lstrip("./")
            if rel:
                grouped.setdefault(Path(rel).parent.as_posix(), []).append(item)
        for parent, items in grouped.items():
            affected = [str(it["path"]).replace("\\", "/").lstrip("./") for it in items[:6]]
            reasons = sorted({str(it.get("status") or "never_audited") for it in items})
            scope_label = parent if parent != "." else affected[0]
            candidates.append({
                "title": f"[{lens_name}] Audit & harden {scope_label}"[:120],
                "lens": lens_name,
                "impact_tier": "major" if len(affected) > 1 else "incremental",
                "blast_radius": "subsystem" if len(affected) > 1 else "file",
                "affected_paths": affected,
                "problem_statement": f"{len(affected)} file(s) under {scope_label} require {lens_name} audit ({', '.join(reasons)}).",
                "verification_command": default_cmd,
            })
    return candidates


def generate_ticket_plan(
    repo: Path | None = None,
    *,
    lenses: list[str] | None = None,
    paths: list[str] | None = None,
    ambition: str = "high",
    max_tickets: int = 5,
    tracker: str = "auto",
    snapshot: str = "head",
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate a read-only, deduplicated, tracker-formatted ticket plan (zero repo code edits)."""
    if isinstance(max_tickets, bool) or not isinstance(max_tickets, int) or max_tickets < 1:
        raise ValueError(f"max_tickets must be an integer >= 1, got {max_tickets!r}")
    if tracker not in SUPPORTED_TRACKERS:
        raise ValueError(f"tracker must be one of {SUPPORTED_TRACKERS}, got {tracker!r}")
    if snapshot not in ("head", "worktree"):
        raise ValueError(f"snapshot must be 'head' or 'worktree', got {snapshot!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    detection = detect_repo_trackers(root, config=cfg)
    resolved_tracker = str(detection["recommended"]) if tracker == "auto" else tracker

    dossier = generate_autocritique_dossier(
        repo=root, state_dir=resolved_state, snapshot=snapshot,
        paths=paths, max_areas=max_tickets, ambition=ambition,
    )
    clean_lenses = [ln.strip() for ln in (lenses or []) if isinstance(ln, str) and ln.strip()]
    if not clean_lenses:
        rec = dossier.get("stack", {}).get("recommended_lenses") or ["bugs"]
        clean_lenses = [str(ln) for ln in rec[:3]]

    existing_fps, open_count = _collect_existing_fingerprints_and_open_count(resolved_state)
    max_open_raw = (cfg.get("issues") or {}).get("max_open")
    remaining_budget: int | None = None
    if isinstance(max_open_raw, int) and not isinstance(max_open_raw, bool) and max_open_raw >= 0:
        remaining_budget = max(0, max_open_raw - open_count)

    candidates = _synthesize_candidates(root, resolved_state, dossier, clean_lenses, paths, snapshot, max_tickets)
    seen_fps = set(existing_fps)
    tickets: list[dict[str, Any]] = []
    skipped_duplicates = 0
    budget_capped = 0

    for cand in candidates:
        fp = _ticket_fingerprint(cand["lens"], cand["affected_paths"], cand["title"])
        if fp in seen_fps:
            skipped_duplicates += 1
            continue
        if remaining_budget is not None and len(tickets) >= remaining_budget:
            budget_capped += 1
            continue
        if len(tickets) >= max_tickets:
            break
        seen_fps.add(fp)
        ticket_base: dict[str, Any] = {
            "ticket_id": f"tkt-{fp[:10]}",
            "fingerprint": fp,
            "title": cand["title"],
            "lens": cand["lens"],
            "priority": _PRIORITY_BY_TIER.get(cand["impact_tier"], "P2"),
            "impact_tier": cand["impact_tier"],
            "blast_radius": cand["blast_radius"],
            "affected_paths": cand["affected_paths"],
            "problem_statement": cand["problem_statement"],
            "acceptance_criteria": [
                f"Address {cand['lens']} risks across affected_paths with regression tests.",
                f"Verification command passes cleanly: {cand['verification_command']}",
                "Zero unrelated file edits outside affected_paths.",
            ],
            "verification_command": cand["verification_command"],
            "non_goals": [
                "Do not refactor unrelated subsystems outside affected_paths.",
                "Do not relax existing tests or locked verification criteria.",
            ],
            "status": "draft",
            "published_at": None,
            "external_ref": None,
        }
        ticket_base["tracker_payload"] = format_ticket_for_tracker(ticket_base, resolved_tracker, config=cfg)
        tickets.append(ticket_base)

    now = utc_now_iso()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    digest_seed = f"{stamp}|{resolved_tracker}|{','.join(t['fingerprint'] for t in tickets)}|{len(existing_fps)}"
    plan_id = f"plan-{stamp}-{hashlib.sha256(digest_seed.encode('utf-8')).hexdigest()[:6]}"
    plan: dict[str, Any] = {
        "version": MALLET_VERSION, "plan_id": plan_id, "repo": ".", "execution_mode": "plan_only",
        "tracker": resolved_tracker, "requested_tracker": tracker, "ambition": ambition,
        "snapshot": snapshot, "lenses": clean_lenses, "paths": [p for p in (paths or []) if p],
        "created_at": now, "updated_at": now, "tickets": tickets,
        "skipped_duplicates": skipped_duplicates, "budget_capped": budget_capped,
        "tracker_detection": detection,
    }
    with state_lock(resolved_state, "ticket-plans"):
        atomic_write_json(_plan_path(resolved_state, plan_id), plan)
    return plan


def publish_ticket_plan(
    repo: Path | None = None,
    *,
    plan_id: str,
    tracker: str | None = None,
    apply: bool = False,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Dry-run or idempotently publish draft tickets from a saved plan to the selected tracker."""
    if tracker is not None and tracker not in SUPPORTED_TRACKERS:
        raise ValueError(f"tracker must be one of {SUPPORTED_TRACKERS}, got {tracker!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    ppath = _plan_path(resolved_state, plan_id)

    with state_lock(resolved_state, "ticket-plans"):
        if not ppath.is_file():
            raise FileNotFoundError(f"Ticket plan not found: {plan_id}")
        plan = json.loads(ppath.read_text(encoding="utf-8"))
        chosen = tracker if tracker is not None else str(plan.get("tracker") or "local-json")
        if chosen == "auto":
            chosen = str(detect_repo_trackers(root, config=cfg)["recommended"])

        results: list[dict[str, Any]] = []
        published_count = dry_run_count = skipped_published = error_count = 0
        dirty = False

        for ticket in plan.get("tickets") or []:
            if not isinstance(ticket, dict):
                continue
            tid = str(ticket.get("ticket_id") or "")
            if ticket.get("status") == "published":
                skipped_published += 1
                results.append({"ticket_id": tid, "status": "skipped_already_published", "external_ref": ticket.get("external_ref")})
                continue
            pub = publish_ticket(root, ticket, chosen, config=cfg, dry_run=not apply, state_dir=resolved_state)
            pstatus = str(pub.get("status") or "error")
            if not apply:
                dry_run_count += 1
            elif pstatus in {"published", "ready_for_mcp"}:
                published_count += 1
                ticket["status"] = "published"
                ticket["published_at"] = utc_now_iso()
                ticket["external_ref"] = pub.get("external_ref") or pub.get("path") or pub.get("mcp_tool") or f"{chosen}:{tid}"
                dirty = True
            else:
                error_count += 1
            results.append({"ticket_id": tid, **pub})

        if dirty:
            plan["updated_at"] = utc_now_iso()
            atomic_write_json(ppath, plan)

    return {
        "plan_id": str(plan.get("plan_id") or plan_id), "repo": ".", "execution_mode": "plan_only",
        "tracker": chosen, "apply": apply, "dry_run": not apply, "published_count": published_count,
        "dry_run_count": dry_run_count, "skipped_already_published": skipped_published,
        "error_count": error_count, "results": results,
    }


def list_ticket_plans(repo: Path | None = None, *, state_dir: Path | None = None) -> dict[str, Any]:
    """List saved ticket plans under <state_dir>/plans/."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    pdir = _plans_dir(resolved_state)
    items: list[dict[str, Any]] = []
    if pdir.is_dir():
        for path in sorted(pdir.glob("*.json")):
            doc = _load_json_dict(path)
            if doc is None or not doc.get("plan_id"):
                continue
            tlist = [t for t in (doc.get("tickets") or []) if isinstance(t, dict)]
            pub_cnt = sum(1 for t in tlist if t.get("status") == "published")
            items.append({
                "plan_id": doc["plan_id"], "tracker": doc.get("tracker", "local-json"),
                "execution_mode": doc.get("execution_mode", "plan_only"), "created_at": doc.get("created_at"),
                "ticket_count": len(tlist), "published_count": pub_cnt, "draft_count": len(tlist) - pub_cnt,
                "skipped_duplicates": int(doc.get("skipped_duplicates", 0)),
                "budget_capped": int(doc.get("budget_capped", 0)),
            })
    return {"repo": ".", "count": len(items), "plans": items}


def render_ticket_plan_text(plan: dict[str, Any]) -> str:
    tickets = plan.get("tickets") or []
    lines = [
        f"Mallet Ticket Plan: {plan.get('plan_id')} [mode={plan.get('execution_mode', 'plan_only')}]",
        f"Tracker: {plan.get('tracker')} | Tickets: {len(tickets)} | "
        f"Skipped dupes: {plan.get('skipped_duplicates', 0)} | Budget capped: {plan.get('budget_capped', 0)}",
    ]
    for t in tickets:
        paths_s = ", ".join(t.get("affected_paths") or []) or "(repo)"
        lines.append(f"  - [{t.get('priority')}] {t.get('ticket_id')} ({t.get('lens')}) {t.get('title')} :: {paths_s}")
    return "\n".join(lines)


def render_ticket_plan_markdown(plan: dict[str, Any]) -> str:
    tickets = plan.get("tickets") or []
    lines = [
        f"# Mallet Ticket Plan `{plan.get('plan_id')}`", "",
        f"- **Execution Mode:** `{plan.get('execution_mode', 'plan_only')}` (zero code edits)",
        f"- **Tracker:** `{plan.get('tracker')}`",
        f"- **Tickets:** {len(tickets)} (skipped duplicates: {plan.get('skipped_duplicates', 0)}, budget capped: {plan.get('budget_capped', 0)})", "",
    ]
    for t in tickets:
        lines.append(f"## [{t.get('priority')}] {t.get('title')} (`{t.get('ticket_id')}`)")
        lines.append(f"- **Lens:** `{t.get('lens')}` | **Impact:** `{t.get('impact_tier')}` | **Blast Radius:** `{t.get('blast_radius')}` | **Status:** `{t.get('status')}`")
        lines.append(f"- **Paths:** {', '.join(f'`{p}`' for p in (t.get('affected_paths') or [])) or '(repo)'}")
        lines.append(f"- **Problem:** {t.get('problem_statement')}")
        lines.append(f"- **Verify:** `{t.get('verification_command')}`")
        lines.append("")
    return "\n".join(lines).rstrip()


def _render_plan_detect_text(data: dict[str, Any]) -> str:
    lines = [f"Mallet Tracker Detection: recommended={data.get('recommended')} (configured={data.get('configured') or 'none'})"]
    for item in data.get("detected") or []:
        lines.append(f"  - {item.get('adapter')} [{item.get('confidence')}]: {item.get('evidence')}")
    return "\n".join(lines)


def _render_plan_publish_text(data: dict[str, Any]) -> str:
    mode = "APPLY" if data.get("apply") else "DRY-RUN"
    lines = [
        f"Mallet Plan Publish [{mode}]: {data.get('plan_id')} -> tracker={data.get('tracker')}",
        f"Published: {data.get('published_count', 0)} | Dry-run: {data.get('dry_run_count', 0)} | "
        f"Skipped (already published): {data.get('skipped_already_published', 0)} | Errors: {data.get('error_count', 0)}",
    ]
    for r in data.get("results") or []:
        lines.append(f"  - {r.get('ticket_id')}: {r.get('status')} ({r.get('external_ref') or r.get('mcp_tool') or '-'})")
    return "\n".join(lines)


def _render_plan_list_text(data: dict[str, Any]) -> str:
    lines = [f"Mallet Ticket Plans: {data.get('count', 0)}"]
    for p in data.get("plans") or []:
        lines.append(f"  - {p.get('plan_id')} [{p.get('tracker')}] tickets={p.get('ticket_count')} (published={p.get('published_count')}, draft={p.get('draft_count')})")
    return "\n".join(lines)


def handle_plan_cli(args: Any, sd: Path | None, emit_fn: Any) -> int:
    """Dispatch `mallet plan detect|generate|publish|list` CLI subcommands."""
    if args.plan_cmd == "detect":
        root = resolve_repo_root(args.repo, require_git=False)
        cfg = load_config(root, state_dir=resolve_state_dir(root, sd))
        emit_fn(detect_repo_trackers(root, config=cfg), args.format, _render_plan_detect_text)
        return 0
    if args.plan_cmd == "generate":
        res = generate_ticket_plan(
            repo=args.repo, lenses=args.lenses or None, paths=args.paths or None,
            ambition=args.ambition, max_tickets=args.max_tickets, tracker=args.tracker,
            snapshot=args.snapshot, state_dir=sd,
        )
        if args.format == "markdown":
            print(render_ticket_plan_markdown(res))
        else:
            emit_fn(res, args.format, render_ticket_plan_text)
        return 0
    if args.plan_cmd == "publish":
        res = publish_ticket_plan(
            repo=args.repo, plan_id=args.plan_id, tracker=args.tracker,
            apply=bool(args.apply and not args.dry_run), state_dir=sd,
        )
        emit_fn(res, args.format, _render_plan_publish_text)
        return 1 if res.get("error_count", 0) > 0 else 0
    emit_fn(list_ticket_plans(repo=args.repo, state_dir=sd), args.format, _render_plan_list_text)
    return 0
