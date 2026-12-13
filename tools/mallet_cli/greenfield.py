"""Greenfield negative-space discovery engine and anti-vibes proposal lifecycle (`mallet greenfield`)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .ambition_policy import is_north_star_quantified
from .campaign import add_milestone, init_campaign, list_campaigns
from .git_audit import (
    _display_path,
    atomic_write_json,
    ensure_contained_path,
    list_snapshot_blobs,
    load_config,
    resolve_repo_root,
    resolve_snapshot,
    resolve_state_dir,
    run_git,
    state_lock,
    utc_now_iso,
    validate_run_id,
)
from .research_dedup import add_research_entry
from .research_parser import load_all_entries

GREENFIELD_ARCHETYPES: tuple[str, ...] = (
    "new-workflow",
    "ecosystem-bridge",
    "compounding-primitive",
    "observability-feedback",
    "interactive-surface",
    "migration-onboarding",
    "adversarial-simulation",
)

VALID_PROPOSAL_STATUSES: tuple[str, ...] = (
    "proposed",
    "promoted_to_campaign",
    "rejected_dead_end",
)

_MAX_README_BYTES = 64 * 1024
_SLUG_RE = re.compile(r"[^a-z0-9]+")

_ARCHETYPE_PROFILES: dict[str, dict[str, Any]] = {
    "new-workflow": {
        "path_prefixes": ("skills/", "workflows/", "playbooks/", "recipes/", "examples/", "templates/"),
        "path_keywords": ("workflow", "playbook", "pipeline", "recipe", "runbook"),
        "readme_keywords": ("workflow", "end-to-end", "playbook", "pipeline"),
        "why_absent": "No end-to-end multi-step workflow, template, or example recipe surface was detected in tracked files.",
        "suggested_probe": "Interview top user tasks in README/issues and prototype a 1-command end-to-end workflow that collapses 3+ manual steps.",
        "example_slug": "end-to-end-workflow",
        "default_lens": "architecture",
    },
    "ecosystem-bridge": {
        "path_prefixes": ("integrations/", "plugins/", "adapters/", "connectors/", "bridges/", "extensions/"),
        "path_keywords": ("mcp", "lsp", "webhook", "plugin", "adapter", "connector", "github-action", "vscode", "gitlab"),
        "readme_keywords": ("integration", "plugin", "mcp", "webhook", "github action", "ide"),
        "why_absent": "No external tool bridge, plugin adapter, or ecosystem integration layer was detected.",
        "suggested_probe": "Identify the adjacent tool users already run alongside this repo (CI, IDE, issue tracker, MCP) and build a minimal bidirectional adapter.",
        "example_slug": "ecosystem-adapter",
        "default_lens": "architecture",
    },
    "compounding-primitive": {
        "path_prefixes": ("schemas/", "sdk/", "primitives/", "generators/", "macros/", "dsl/", "contracts/"),
        "path_keywords": ("schema", "contract", "generator", "scaffold", "primitive", "sdk"),
        "readme_keywords": ("schema", "sdk", "primitive", "composable", "contract"),
        "why_absent": "No reusable schema, contract, generator, or compounding SDK primitive was detected.",
        "suggested_probe": "Find the highest-friction repeated boilerplate across the repo and extract a single typed, schema-backed primitive that compounds across features.",
        "example_slug": "compounding-primitive",
        "default_lens": "architecture",
    },
    "observability-feedback": {
        "path_prefixes": ("telemetry/", "metrics/", "observability/", "benchmarks/", "dashboards/", "monitoring/"),
        "path_keywords": ("telemetry", "metric", "tracing", "otel", "prometheus", "grafana", "benchmark", "profiler", "report", "status"),
        "readme_keywords": ("telemetry", "observability", "metrics", "tracing", "benchmark", "dashboard"),
        "why_absent": "No structured telemetry, benchmark feedback loop, or operational observability surface was detected.",
        "suggested_probe": "Add a zero-overhead structured event/metric emitter and summary report so regressions and user friction become measurable in < 1 minute.",
        "example_slug": "observability-loop",
        "default_lens": "efficiency",
    },
    "interactive-surface": {
        "path_prefixes": ("ui/", "web/", "gui/", "tui/", "frontend/", "dashboard/", "app/"),
        "path_keywords": ("tui", "wizard", "interactive", "repl", "dashboard", "viewer", "playground", ".tsx", ".jsx", ".svelte", ".vue"),
        "readme_keywords": ("interactive", "tui", "web ui", "dashboard", "playground", "wizard", "repl"),
        "why_absent": "No interactive TUI, web dashboard, REPL, or guided wizard surface was detected.",
        "suggested_probe": "Build a minimal interactive inspector or guided setup wizard (stdlib/zero-dep TUI or static HTML report) for the most opaque state in the repo.",
        "example_slug": "interactive-inspector",
        "default_lens": "a11y-ux",
    },
    "migration-onboarding": {
        "path_prefixes": ("migrations/", "codemods/", "onboarding/", "bootstrap/"),
        "path_keywords": ("migrat", "onboard", "bootstrap", "codemod", "upgrade", "doctor", "quickstart", "getting-started", "init"),
        "readme_keywords": ("quickstart", "getting started", "migration", "onboarding", "upgrade guide", "doctor"),
        "why_absent": "No automated onboarding wizard, environment doctor, or version migration/codemod utility was detected.",
        "suggested_probe": "Time a cold-start setup from scratch and ship a single-command doctor/bootstrap check that diagnoses missing prerequisites in < 5 seconds.",
        "example_slug": "zero-friction-onboarding",
        "default_lens": "reliability",
    },
    "adversarial-simulation": {
        "path_prefixes": ("fuzz/", "chaos/", "simulations/", "redteam/", "adversarial/", "stress/"),
        "path_keywords": ("fuzz", "chaos", "simulat", "adversar", "redteam", "red-team", "mutation", "property", "fault", "loadtest", "stress"),
        "readme_keywords": ("fuzz", "chaos", "property-based", "adversarial", "mutation testing", "fault injection"),
        "why_absent": "No adversarial fuzzing, fault-injection, chaos simulation, or property-based test harness was detected.",
        "suggested_probe": "Write a deterministic seeded fuzz/property harness targeting the highest-risk parser or state machine to expose crash and invariant bugs.",
        "example_slug": "adversarial-harness",
        "default_lens": "fuzz-pbt",
    },
}


def _greenfield_dir(repo: Path, state_dir: Path | None = None) -> Path:
    return resolve_state_dir(repo, state_dir) / "greenfield"


def _proposal_path(repo: Path, opportunity_id: str, state_dir: Path | None = None) -> Path:
    clean_id = validate_run_id(opportunity_id)
    gdir = _greenfield_dir(repo, state_dir=state_dir)
    return ensure_contained_path(gdir, gdir / f"{clean_id}.json")


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Greenfield proposal '{field_name}' must be a non-empty string.")
    return value.strip()


def _to_research_slug(opportunity_id: str) -> str:
    slug = _SLUG_RE.sub("-", opportunity_id.strip().lower()).strip("-")
    return slug or "proposal"


def _is_git_repo(root: Path) -> bool:
    if (root / ".git").exists():
        return True
    proc = run_git(root, ["rev-parse", "--is-inside-work-tree"], check=False)
    return proc.returncode == 0 and proc.stdout.strip().lower() == "true"


def _list_repo_files(root: Path, snapshot: str) -> list[str]:
    if _is_git_repo(root):
        blobs = list_snapshot_blobs(root, snapshot=snapshot)
        return sorted(blobs.keys())
    files: list[str] = []
    skip_dirs = {".git", ".mallet", "node_modules", ".venv", "venv", "__pycache__"}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in skip_dirs for part in path.relative_to(root).parts):
            continue
        files.append(rel)
    return files


def _read_readme_text(root: Path, tracked_files: list[str], snapshot: str) -> str:
    readme_rel = next((f for f in tracked_files if f.lower() in ("readme.md", "readme.rst", "readme.txt", "readme")), None)
    if readme_rel is None:
        return ""
    if snapshot == "head" and _is_git_repo(root):
        proc = run_git(root, ["show", f"HEAD:{readme_rel}"], check=False)
        if proc.returncode == 0:
            return proc.stdout[:_MAX_README_BYTES]
    full = root / readme_rel
    if full.is_file():
        try:
            return full.read_text(encoding="utf-8", errors="replace")[:_MAX_README_BYTES]
        except OSError:
            return ""
    return ""


def _detect_archetype_signals(tracked_files: list[str], readme_text: str) -> dict[str, list[str]]:
    lower_files = [(f, f.lower()) for f in tracked_files]
    lower_readme = readme_text.lower()
    signals: dict[str, list[str]] = {}

    for archetype in GREENFIELD_ARCHETYPES:
        profile = _ARCHETYPE_PROFILES[archetype]
        found: list[str] = []
        seen: set[str] = set()

        def _add(sig: str) -> None:
            if sig not in seen and len(found) < 8:
                seen.add(sig)
                found.append(sig)

        prefixes: tuple[str, ...] = profile["path_prefixes"]
        path_keywords: tuple[str, ...] = profile["path_keywords"]
        readme_keywords: tuple[str, ...] = profile["readme_keywords"]

        for orig, low in lower_files:
            if any(low.startswith(pref) or f"/{pref}" in low for pref in prefixes):
                _add(f"path:{orig}")
            elif any(kw in low for kw in path_keywords):
                _add(f"file:{orig}")
            if len(found) >= 8:
                break

        if lower_readme and len(found) < 8:
            for kw in readme_keywords:
                if kw in lower_readme:
                    _add(f"readme:{kw}")
                if len(found) >= 8:
                    break

        signals[archetype] = found

    return signals


def _collect_active_dead_ends(root: Path, resolved_state: Path) -> list[dict[str, Any]]:
    dead_ends: list[dict[str, Any]] = []
    for _path, entry in load_all_entries(root, state_dir=resolved_state):
        entry_id = str(entry.get("id", "")).strip()
        domain = str(entry.get("domain") or (entry_id.split("/", 1)[0] if "/" in entry_id else "")).strip().lower()
        for item in entry.get("dead_ends", []):
            if not isinstance(item, dict):
                continue
            if str(item.get("status", "active")).strip().lower() != "active":
                continue
            dead_ends.append(
                {
                    "entry_id": entry_id,
                    "domain": domain,
                    "approach": str(item.get("approach", "")),
                    "reason": str(item.get("reason", "")),
                }
            )
    dead_ends.sort(key=lambda d: (0 if d["domain"] == "greenfield" else 1, d["entry_id"], d["approach"]))
    return dead_ends


def _build_example_spike_cmd(archetype: str, profile: dict[str, Any]) -> str:
    slug = profile["example_slug"]
    lens = profile["default_lens"]
    return (
        f"mallet greenfield propose --id {slug} "
        f"--title \"<1-sentence capability>\" --archetype {archetype} "
        f"--why-absent \"<evidence of gap>\" --orthogonal-to \"<existing features>\" "
        f"--hypothesis \"<quantified user value>\" --spike \"<1-PR falsifiable spike>\" "
        f"--kill-criteria \"<clear stop condition>\" --lens {lens}"
    )


def scan_greenfield(
    repo: Path | None = None,
    state_dir: Path | None = None,
    snapshot: str = "head",
) -> dict[str, Any]:
    """Deterministically profile repository negative space across the 7 greenfield archetypes."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    cfg = load_config(root, state_dir=resolved_state)
    resolved_snapshot = resolve_snapshot(snapshot, cfg)

    tracked_files = _list_repo_files(root, snapshot=resolved_snapshot)
    readme_text = _read_readme_text(root, tracked_files, snapshot=resolved_snapshot)
    archetype_signals = _detect_archetype_signals(tracked_files, readme_text)

    present_archetypes = [a for a in GREENFIELD_ARCHETYPES if archetype_signals[a]]
    absent_archetypes = [a for a in GREENFIELD_ARCHETYPES if not archetype_signals[a]]

    campaigns = list_campaigns(repo=root, state_dir=resolved_state)
    existing_proposals_res = list_greenfield_proposals(repo=root, state_dir=resolved_state)
    existing_proposals = existing_proposals_res["proposals"]
    avoid_dead_ends = _collect_active_dead_ends(root, resolved_state)

    opportunities: list[dict[str, Any]] = []
    for archetype in absent_archetypes:
        profile = _ARCHETYPE_PROFILES[archetype]
        opportunities.append(
            {
                "archetype": archetype,
                "priority": "high",
                "why_absent": profile["why_absent"],
                "suggested_probe": profile["suggested_probe"],
                "example_spike_cmd": _build_example_spike_cmd(archetype, profile),
            }
        )

    if len(opportunities) < 3:
        sparse = sorted(
            present_archetypes,
            key=lambda a: (len(archetype_signals[a]), GREENFIELD_ARCHETYPES.index(a)),
        )
        for archetype in sparse:
            if len(opportunities) >= 3:
                break
            profile = _ARCHETYPE_PROFILES[archetype]
            sig_count = len(archetype_signals[archetype])
            opportunities.append(
                {
                    "archetype": archetype,
                    "priority": "medium",
                    "why_absent": (
                        f"Only {sig_count} signal(s) detected for '{archetype}'; "
                        "orthogonal capability expansion remains largely unexplored."
                    ),
                    "suggested_probe": profile["suggested_probe"],
                    "example_spike_cmd": _build_example_spike_cmd(archetype, profile),
                }
            )

    return {
        "repo": str(root),
        "snapshot": resolved_snapshot,
        "tracked_file_count": len(tracked_files),
        "readme_present": bool(readme_text),
        "campaigns_summary": {
            "total": len(campaigns),
            "active": sum(1 for c in campaigns if c.get("status") == "active"),
            "completed": sum(1 for c in campaigns if c.get("status") == "completed"),
        },
        "present_archetypes": present_archetypes,
        "absent_archetypes": absent_archetypes,
        "archetype_signals": archetype_signals,
        "negative_space_opportunities": opportunities,
        "existing_proposals_count": len(existing_proposals),
        "existing_proposals": existing_proposals,
        "avoid_dead_ends": avoid_dead_ends,
    }


def _load_existing_proposal(path: Path, clean_id: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Greenfield proposal not found: {clean_id}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"Corrupted greenfield proposal '{clean_id}': {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"Corrupted greenfield proposal '{clean_id}': expected JSON object.")
    return raw


def propose_greenfield(
    opportunity_id: str,
    title: str,
    archetype: str,
    why_absent: str,
    orthogonal_to: str,
    user_value_hypothesis: str,
    validation_spike: str,
    kill_criteria: str,
    target_lenses: list[str] | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Create a new anti-vibes greenfield proposal under <state_dir>/greenfield/<opportunity_id>.json."""
    clean_id = validate_run_id(opportunity_id)
    if not isinstance(archetype, str) or archetype not in GREENFIELD_ARCHETYPES:
        raise ValueError(f"archetype must be one of {GREENFIELD_ARCHETYPES}, got {archetype!r}")

    clean_title = _require_non_empty_str(title, "title")
    clean_why_absent = _require_non_empty_str(why_absent, "why_absent")
    clean_orthogonal_to = _require_non_empty_str(orthogonal_to, "orthogonal_to")
    clean_hypothesis = _require_non_empty_str(user_value_hypothesis, "user_value_hypothesis")
    clean_spike = _require_non_empty_str(validation_spike, "validation_spike")
    clean_kill = _require_non_empty_str(kill_criteria, "kill_criteria")

    if target_lenses is not None and not isinstance(target_lenses, list):
        raise ValueError("target_lenses must be a list of non-empty strings or None.")
    clean_lenses = list(
        dict.fromkeys(x.strip() for x in (target_lenses or []) if isinstance(x, str) and x.strip())
    )

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _proposal_path(root, clean_id, state_dir=resolved_state)

    with state_lock(resolved_state, "greenfield"):
        if path.is_file():
            raise ValueError(f"Greenfield proposal already exists for opportunity_id '{clean_id}': {path}")
        now = utc_now_iso()
        doc: dict[str, Any] = {
            "version": MALLET_VERSION,
            "opportunity_id": clean_id,
            "title": clean_title,
            "archetype": archetype,
            "status": "proposed",
            "why_absent": clean_why_absent,
            "orthogonal_to": clean_orthogonal_to,
            "user_value_hypothesis": clean_hypothesis,
            "validation_spike": clean_spike,
            "kill_criteria": clean_kill,
            "target_lenses": clean_lenses,
            "promoted_campaign_id": None,
            "rejection_reason": None,
            "dead_end_research_id": None,
            "created_at": now,
            "updated_at": now,
        }
        atomic_write_json(path, doc)

    return {
        "ok": True,
        "opportunity_id": clean_id,
        "path": _display_path(path, root),
        "proposal": doc,
    }


def list_greenfield_proposals(
    repo: Path | None = None,
    state_dir: Path | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """List persisted greenfield proposals, optionally filtered by status."""
    if status is not None and status not in VALID_PROPOSAL_STATUSES:
        raise ValueError(f"status must be one of {VALID_PROPOSAL_STATUSES}, got {status!r}")
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    gdir = _greenfield_dir(root, state_dir=resolved_state)

    proposals: list[dict[str, Any]] = []
    if gdir.is_dir():
        for path in sorted(gdir.glob("*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, OSError):
                continue
            if (
                not isinstance(doc, dict)
                or not isinstance(doc.get("opportunity_id"), str)
                or not doc["opportunity_id"].strip()
            ):
                continue
            if status is not None and doc.get("status", "proposed") != status:
                continue
            proposals.append(doc)

    return {
        "repo": str(root),
        "status_filter": status,
        "count": len(proposals),
        "proposals": proposals,
    }


def _derive_quantified_north_star(hypothesis: str, spike: str) -> str:
    hyp = hypothesis.strip()
    spk = spike.strip()
    if is_north_star_quantified(hyp):
        return hyp
    if is_north_star_quantified(spk):
        return f"{hyp} — spike target: {spk}"
    return f"{hyp} (>= 1 validated greenfield spike meeting kill criteria)"


def promote_greenfield_proposal(
    opportunity_id: str,
    campaign_id: str | None = None,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Promote a greenfield proposal into a breakthrough repo-scoped campaign with an initial spike milestone."""
    clean_id = validate_run_id(opportunity_id)
    default_cid = f"camp-gf-{clean_id}"[:128]
    cid = validate_run_id(campaign_id if campaign_id is not None else default_cid)

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _proposal_path(root, clean_id, state_dir=resolved_state)

    with state_lock(resolved_state, "greenfield"):
        doc = _load_existing_proposal(path, clean_id)
        raw_status = doc.get("status", "proposed")
        current_status = raw_status.strip() if isinstance(raw_status, str) else repr(raw_status)
        if current_status != "proposed":
            raise ValueError(
                f"INVALID_TRANSITION: cannot promote greenfield proposal '{clean_id}' "
                f"from status '{current_status}' (expected 'proposed')."
            )

        lenses = [x for x in doc.get("target_lenses", []) if isinstance(x, str) and x.strip()]
        if not lenses:
            lenses = [_ARCHETYPE_PROFILES.get(doc.get("archetype", ""), {}).get("default_lens", "architecture")]

        north_star = _derive_quantified_north_star(
            str(doc.get("user_value_hypothesis", "")),
            str(doc.get("validation_spike", "")),
        )
        camp_res = init_campaign(
            campaign_id=cid,
            title=str(doc["title"]),
            area=f"greenfield/{doc['archetype']}",
            north_star=north_star,
            impact_tier="breakthrough",
            blast_radius="repo",
            lenses=lenses,
            repo=root,
            state_dir=resolved_state,
        )
        ms_res = add_milestone(
            campaign_id=cid,
            title=f"Validation spike: {doc['validation_spike']}",
            lens=lenses[0],
            repo=root,
            state_dir=resolved_state,
        )

        doc["status"] = "promoted_to_campaign"
        doc["promoted_campaign_id"] = cid
        doc["updated_at"] = utc_now_iso()
        atomic_write_json(path, doc)

    return {
        "ok": True,
        "opportunity_id": clean_id,
        "campaign_id": cid,
        "path": _display_path(path, root),
        "proposal": doc,
        "campaign": camp_res["campaign"],
        "initial_milestone": ms_res["milestone"],
    }


def reject_greenfield_proposal(
    opportunity_id: str,
    reason: str,
    repo: Path | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Reject a greenfield proposal and log a research dead end so future agents do not re-propose it."""
    clean_id = validate_run_id(opportunity_id)
    clean_reason = _require_non_empty_str(reason, "reason")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    path = _proposal_path(root, clean_id, state_dir=resolved_state)

    with state_lock(resolved_state, "greenfield"):
        doc = _load_existing_proposal(path, clean_id)
        raw_status = doc.get("status", "proposed")
        current_status = raw_status.strip() if isinstance(raw_status, str) else repr(raw_status)
        if current_status != "proposed":
            raise ValueError(
                f"INVALID_TRANSITION: cannot reject greenfield proposal '{clean_id}' "
                f"from status '{current_status}' (expected 'proposed')."
            )

        research_id = f"greenfield/{_to_research_slug(clean_id)}"
        research_res = add_research_entry(
            entry_id=research_id,
            repo=root,
            title=f"Greenfield dead end: {doc['title']}",
            summary=f"Rejected greenfield proposal ({doc['archetype']}): {doc['user_value_hypothesis']}",
            tags=["greenfield", str(doc["archetype"])],
            dead_end=f"greenfield/{clean_id}: {doc['title']} — {doc['validation_spike']}",
            dead_end_reason=clean_reason,
            allow_similar=True,
            state_dir=resolved_state,
        )

        doc["status"] = "rejected_dead_end"
        doc["rejection_reason"] = clean_reason
        doc["dead_end_research_id"] = research_res["id"]
        doc["updated_at"] = utc_now_iso()
        atomic_write_json(path, doc)

    return {
        "ok": True,
        "opportunity_id": clean_id,
        "path": _display_path(path, root),
        "proposal": doc,
        "research_entry_id": research_res["id"],
        "research_path": research_res["path"],
    }
