"""One-command repository kickoff collapsing init, doctor, graph, resources, autocritique, portfolio, and next (`mallet kickoff`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .autocritique import generate_autocritique_dossier
from .doctor import run_doctor
from .git_audit import (
    GitError,
    init_repo,
    resolve_repo_root,
    resolve_snapshot,
    resolve_state_dir,
)
from .next_action import compute_next_action
from .orchestrator_templates import apply_goal_template
from .portfolio import allocate_portfolio
from .repo_graph import build_repo_graph
from .resources import match_repo_resources


def run_kickoff(
    repo: Path | None = None,
    *,
    ambition: str | None = None,
    strategy: str | None = None,
    snapshot: str = "head",
    goal_template: str | None = None,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Run one-command onboarding and orientation without dirtying the target repository."""
    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    resolved_snapshot = resolve_snapshot(snapshot)

    # 1. Auto-initialize Mallet state if config.json does not exist yet
    config_path = resolved_state / "config.json"
    initialized = False
    if not config_path.is_file():
        init_repo(
            repo=root,
            state_dir=resolved_state,
            detect=True,
            ambition=ambition,
            snapshot=resolved_snapshot,
        )
        initialized = True

    # 2. Pre-flight doctor checks
    doc = run_doctor(repo=root, state_dir=resolved_state)
    doctor_summary = {
        "ok": bool(doc.get("ok")),
        "failed_checks": [
            str(chk.get("name", "unknown"))
            for chk in doc.get("checks", [])
            if isinstance(chk, dict) and not chk.get("ok")
        ],
    }

    # 3. Build / refresh AST repository knowledge graph
    graph = build_repo_graph(root, state_dir=resolved_state, write=True)
    repo_graph_summary = {
        "file_count": int(graph.get("file_count", 0)),
        "edge_count": int(graph.get("edge_count", 0)),
    }

    # 4. Match curated cross-domain resource packs (top 3)
    res_match = match_repo_resources(root, state_dir=resolved_state)
    top_resources = [
        {
            "pack_id": p["pack_id"],
            "title": p["title"],
            "recommended_skills": list(p.get("recommended_skills", [])),
        }
        for p in res_match.get("matched_packs", [])[:3]
    ]

    # 5. Strategic autocritique with source-test coupling separated (top 3 areas)
    try:
        dossier = generate_autocritique_dossier(
            repo=root,
            state_dir=resolved_state,
            snapshot=resolved_snapshot,
            ambition=ambition,
            strategy=strategy,
            separate_test_coupling=True,
        )
        top_areas = list(dossier.get("candidate_areas", []))[:3]
    except Exception:
        top_areas = []

    # 6. Portfolio controller + next action (safe for minimal / non-git repos)
    portfolio = allocate_portfolio(
        root,
        ambition=ambition,
        strategy=strategy,
        state_dir=resolved_state,
    )
    try:
        next_act = compute_next_action(
            repo=root,
            ambition=ambition,
            strategy=strategy,
            snapshot=resolved_snapshot,
            state_dir=resolved_state,
        )
    except (GitError, ValueError, FileNotFoundError) as exc:
        next_act = {
            "action": "bootstrap_repo",
            "lens": None,
            "reason": str(exc),
            "targets": [],
            "recommended_command": "mallet doctor --repo .",
        }

    goal_summary: dict[str, Any] | None = None
    if goal_template:
        applied = apply_goal_template(root, goal_template, state_dir=resolved_state)
        goal_summary = {
            "goal_id": str(applied.get("goal_id", "")),
            "template_id": str(applied.get("template_id", goal_template)),
            "status": str(applied.get("status", "active")),
            "max_cycles": int(applied.get("max_cycles", 6)),
            "criteria_count": len(applied.get("success_criteria") or []),
        }

    result: dict[str, Any] = {
        "repo": str(root),
        "state_dir": str(resolved_state),
        "initialized": initialized,
        "doctor": doctor_summary,
        "repo_graph": repo_graph_summary,
        "top_resources": top_resources,
        "top_areas": top_areas,
        "portfolio": portfolio,
        "next_action": next_act,
    }
    if goal_summary is not None:
        result["goal"] = goal_summary
    return result
