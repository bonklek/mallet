"""Reusable Goal Contract templates and append-only goal history (`mallet goal template|history`)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import MALLET_VERSION
from .git_audit import resolve_repo_root, resolve_state_dir, state_lock, utc_now_iso

VALID_HISTORY_EVENTS: tuple[str, ...] = (
    "replaced",
    "satisfied",
    "max_cycles",
    "stalled",
    "closed",
)

GOAL_TEMPLATES: dict[str, dict[str, Any]] = {
    "sub-700-loc": {
        "template_id": "sub-700-loc",
        "title": "Sub-700 LOC Module Decomposition",
        "default_goal_id": "goal-sub-700-loc",
        "objective": "Keep every Python module under 700 LOC with zero dropped tests or regressions.",
        "tags": ["loc-reduction", "architecture"],
        "criteria": [
            {
                "id": "max-file-loc-700",
                "description": "Every Python source file under tools/ is <= 700 LOC",
                "check_cmd": (
                    "python3 -c 'import pathlib,sys; "
                    "big=[str(p) for p in pathlib.Path(\"tools\").rglob(\"*.py\") "
                    "if len(p.read_text(encoding=\"utf-8\").splitlines())>700]; "
                    "sys.exit(1 if big else 0)'"
                ),
            },
            {
                "id": "tests-green",
                "description": "Unit test suite passes cleanly",
                "check_cmd": "python3 -m unittest discover -s tests -p 'test_*.py'",
            },
        ],
    },
    "visual-docs": {
        "template_id": "visual-docs",
        "title": "Visual-First Docs & Zero Prose Debt",
        "default_goal_id": "goal-visual-docs",
        "objective": "Enforce visual-first README standards and zero prose-audit issues across core docs.",
        "tags": ["prose-audit", "readme-explainer", "visual-explainer"],
        "criteria": [
            {
                "id": "readme-visual-gate",
                "description": "README passes visual-first quickstart and diagram oracle",
                "check_cmd": (
                    "python3 templates/lenses/readme_visual_oracle.py README.md "
                    "--require-quickstart --min-visuals 2 --fail-on-issues"
                ),
            },
            {
                "id": "prose-zero-issues",
                "description": "Core README and AGENTS docs have zero prose-audit issues",
                "check_cmd": (
                    "python3 templates/lenses/prose_audit_oracle.py README.md AGENTS.md "
                    "--fail-on-issues"
                ),
            },
        ],
    },
    "ci-and-locks": {
        "template_id": "ci-and-locks",
        "title": "CI Readiness, Verifier Locks & Playbooks",
        "default_goal_id": "goal-ci-and-locks",
        "objective": "Keep repository doctor checks, SHA-256 verifier locks, and registered playbooks green.",
        "tags": ["ci-perf", "security", "reliability"],
        "criteria": [
            {
                "id": "doctor-ok",
                "description": "mallet doctor passes all readiness checks",
                "check_cmd": "python3 tools/mallet.py doctor --repo .",
            },
            {
                "id": "locks-intact",
                "description": "All active SHA-256 verifier locks are intact",
                "check_cmd": "python3 tools/mallet.py verify-lock check-all --repo .",
            },
            {
                "id": "playbooks-pass",
                "description": "All registered procedural playbooks pass self-verification",
                "check_cmd": "python3 tools/mallet.py playbook verify --repo .",
            },
        ],
    },
    "coverage-hardening": {
        "template_id": "coverage-hardening",
        "title": "Test Coverage & Repo Hygiene Hardening",
        "default_goal_id": "goal-coverage-hardening",
        "objective": "Harden regression test coverage and enforce zero repository hygiene violations.",
        "tags": ["bug-audit", "mutation-test", "reliability"],
        "criteria": [
            {
                "id": "tests-green",
                "description": "All unit tests pass cleanly",
                "check_cmd": "python3 -m unittest discover -s tests -p 'test_*.py'",
            },
            {
                "id": "repo-hygiene-clean",
                "description": "Repository hygiene oracles report zero findings",
                "check_cmd": "python3 templates/lenses/repo_hygiene_oracles.py --repo . --check all",
            },
        ],
    },
    "mutation-gate": {
        "template_id": "mutation-gate",
        "title": "AST Mutation-Testing Gate & Playbooks",
        "default_goal_id": "goal-mutation-gate",
        "objective": "Keep AST mutation kill rate >= 75% on core logic and keep all registered playbooks green.",
        "tags": ["mutation-test", "reliability", "security"],
        "criteria": [
            {
                "id": "mutation-score-75",
                "description": "Mutation oracle kill rate >= 0.75 on target module",
                "check_cmd": (
                    "python3 templates/lenses/mutation_oracle.py "
                    "--target tools/mallet_cli/redact.py "
                    "--test-cmd \"python3 -m unittest tests/test_redact.py\" "
                    "--fail-below 0.75 --repo ."
                ),
            },
            {
                "id": "playbooks-pass",
                "description": "All registered procedural playbooks pass self-verification",
                "check_cmd": "python3 tools/mallet.py playbook verify --repo .",
            },
        ],
    },
    "code-golf": {
        "template_id": "code-golf",
        "title": "Code Golf Byte-Budget & Locked Verifier Gate",
        "default_goal_id": "goal-code-golf",
        "objective": "Minimize target solution UTF-8 byte count under locked correctness tests.",
        "tags": ["code-golf", "metric-grind", "size-mem-grind"],
        "criteria": [
            {
                "id": "golf-byte-budget",
                "description": "Solution passes locked tests and meets exact byte budget",
                "check_cmd": (
                    "python3 tools/mallet.py golf score solution.py "
                    "--test-cmd \"python3 test_solution.py\" --max-bytes 200 --repo ."
                ),
            },
            {
                "id": "locks-intact",
                "description": "All active SHA-256 verifier locks remain intact",
                "check_cmd": "python3 tools/mallet.py verify-lock check-all --repo .",
            },
        ],
    },
    "meta-eval-gate": {
        "template_id": "meta-eval-gate",
        "title": "Meta-Eval Anti-Gaming & Playbook Gate",
        "default_goal_id": "goal-meta-eval-gate",
        "objective": "Enforce per-kind eval anti-gaming invariants and keep all registered procedural playbooks green.",
        "tags": ["eval-grind", "meta-eval", "reliability"],
        "criteria": [
            {
                "id": "eval-suites-valid",
                "description": "All registered eval suites pass per-kind anti-gaming validation",
                "check_cmd": "python3 tools/mallet.py eval validate --repo .",
            },
            {
                "id": "playbooks-pass",
                "description": "All registered procedural playbooks pass self-verification",
                "check_cmd": "python3 tools/mallet.py playbook verify --repo .",
            },
        ],
    },
}


def _goal_history_path(resolved_state: Path) -> Path:
    return resolved_state / "orchestrator" / "goal-history.jsonl"


def list_goal_templates() -> dict[str, Any]:
    """Return all built-in reusable Goal Contract templates."""
    items = [
        {
            "template_id": tpl["template_id"],
            "title": tpl["title"],
            "default_goal_id": tpl["default_goal_id"],
            "objective": tpl["objective"],
            "tags": list(tpl["tags"]),
            "criteria": [dict(c) for c in tpl["criteria"]],
        }
        for _, tpl in sorted(GOAL_TEMPLATES.items())
    ]
    return {"count": len(items), "templates": items}


def apply_goal_template(
    repo: Path | None,
    template_id: str,
    goal_id: str | None = None,
    max_cycles: int = 6,
    max_stalled_cycles: int = 3,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Instantiate a built-in Goal Contract template via `orchestrator.set_goal`."""
    if not isinstance(template_id, str) or template_id.strip() not in GOAL_TEMPLATES:
        valid = ", ".join(sorted(GOAL_TEMPLATES.keys()))
        raise ValueError(f"Unknown goal template {template_id!r}; expected one of: {valid}")
    tpl = GOAL_TEMPLATES[template_id.strip()]
    from .orchestrator import set_goal

    doc = set_goal(
        repo=repo,
        goal_id=goal_id or str(tpl["default_goal_id"]),
        objective=str(tpl["objective"]),
        criteria=[dict(c) for c in tpl["criteria"]],
        max_cycles=max_cycles,
        max_stalled_cycles=max_stalled_cycles,
        state_dir=state_dir,
    )
    return {**doc, "template_id": tpl["template_id"]}


def append_goal_history(
    repo: Path | None,
    goal_payload: dict[str, Any],
    event: str,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Append one portable Goal Contract lifecycle record to <state_dir>/orchestrator/goal-history.jsonl."""
    if not isinstance(event, str) or not event.strip():
        raise ValueError("event must be a non-empty string.")
    if not isinstance(goal_payload, dict) or not goal_payload.get("goal_id"):
        raise ValueError("goal_payload must be a goal dict containing 'goal_id'.")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    crit_raw = goal_payload.get("success_criteria")
    crit_list = crit_raw if isinstance(crit_raw, list) else []
    passed = sum(1 for c in crit_list if isinstance(c, dict) and c.get("passed"))

    record: dict[str, Any] = {
        "version": MALLET_VERSION,
        "repo": ".",
        "event": event.strip(),
        "recorded_at": utc_now_iso(),
        "goal_id": str(goal_payload.get("goal_id", "")),
        "objective": str(goal_payload.get("objective", "")),
        "status": str(goal_payload.get("status", "")),
        "stop_reason": goal_payload.get("stop_reason"),
        "cycles_completed": int(goal_payload.get("cycles_completed") or 0),
        "max_cycles": int(goal_payload.get("max_cycles") or 0),
        "stalled_cycles": int(goal_payload.get("stalled_cycles") or 0),
        "criteria_passed": passed,
        "criteria_total": len(crit_list),
        "close_reason": goal_payload.get("close_reason"),
    }

    hist_path = _goal_history_path(resolved_state)
    with state_lock(resolved_state, "orchestrator-goal-history"):
        hist_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, sort_keys=True) + "\n"
        with hist_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
    return record


def get_goal_history(
    repo: Path | None = None,
    limit: int = 20,
    state_dir: Path | None = None,
) -> dict[str, Any]:
    """Read append-only goal lifecycle history (newest first), resilient to missing/corrupt lines."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError(f"limit must be an integer >= 1, got {limit!r}")

    root = resolve_repo_root(repo, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)
    hist_path = _goal_history_path(resolved_state)

    records: list[dict[str, Any]] = []
    if hist_path.is_file():
        try:
            raw_text = hist_path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            raw_text = ""
        for raw_line in raw_text.splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                parsed = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and parsed.get("goal_id"):
                records.append(parsed)

    recent = list(reversed(records))[:limit]
    return {
        "repo": ".",
        "total_events": len(records),
        "count": len(recent),
        "limit": limit,
        "events": recent,
    }


def render_goal_templates_text(data: dict[str, Any]) -> str:
    items = data.get("templates") or []
    lines = [f"Mallet Goal Templates ({len(items)}):"]
    for tpl in items:
        tags = ", ".join(tpl.get("tags") or [])
        lines.append(
            f"  - {tpl['template_id']}: {tpl['title']} "
            f"(default_id={tpl['default_goal_id']}, criteria={len(tpl.get('criteria') or [])}, tags={tags})"
        )
    return "\n".join(lines)


def render_goal_history_text(data: dict[str, Any]) -> str:
    events = data.get("events") or []
    if not events:
        return "Mallet Goal History: 0 event(s)."
    lines = [f"Mallet Goal History ({data.get('count', len(events))}/{data.get('total_events', len(events))} event(s)):"]
    for ev in events:
        lines.append(
            f"  - [{ev.get('event')}] {ev.get('goal_id')} status={ev.get('status')} "
            f"cycles={ev.get('cycles_completed')}/{ev.get('max_cycles')} "
            f"criteria={ev.get('criteria_passed')}/{ev.get('criteria_total')} ({ev.get('recorded_at')})"
        )
    return "\n".join(lines)
