"""Self-contained, zero-CDN, WCAG-accessible interactive Mission Control HTML dashboard."""

from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Any, Optional

from . import MALLET_VERSION
from .evolve import get_pareto_frontier
from .git_audit import (
    atomic_write_text,
    resolve_repo_root,
    resolve_state_dir,
    utc_now_iso,
)
from .orchestrator import compute_pulse, get_goal_status, list_workers
from .playbooks import list_playbooks
from .redact import redact_text
from .verifier_guard import check_all_locks


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _load_goal_history_safe(root: Path, resolved_state: Path, limit: int = 12) -> list[dict[str, Any]]:
    try:
        from .orchestrator_templates import get_goal_history  # type: ignore[import-not-found]

        hist = get_goal_history(root, limit=limit, state_dir=resolved_state)
        if isinstance(hist, dict) and isinstance(hist.get("events"), list):
            return [h for h in hist["events"] if isinstance(h, dict)]
        if isinstance(hist, list):
            return [h for h in hist if isinstance(h, dict)]
    except Exception:
        pass

    hist_path = resolved_state / "orchestrator" / "goal-history.jsonl"
    if not hist_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        raw_text = hist_path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and item.get("goal_id"):
            entries.append(item)
    return entries[-limit:]


def _summarize_locks(root: Path, resolved_state: Path) -> dict[str, Any]:
    raw = check_all_locks(repo=root, state_dir=resolved_state, strict=False)
    items: list[dict[str, Any]] = []
    for res in raw.get("results") or []:
        if not isinstance(res, dict):
            continue
        run_id = res.get("run_id")
        if not run_id:
            lf = str(res.get("lockfile") or "unknown")
            run_id = Path(lf).name
        violations = res.get("violations") or []
        items.append(
            {
                "lock_id": str(run_id),
                "ok": bool(res.get("ok", False)),
                "checked_files": int(res.get("checked_files", 0)),
                "violation_count": len(violations),
            }
        )
    return {
        "ok": bool(raw.get("ok", True)),
        "reason": str(raw.get("reason", "no_locks_found")),
        "checked_count": int(raw.get("checked_count", len(items))),
        "failed_count": len(raw.get("failed_locks") or []),
        "locks": items,
    }


def _summarize_evolve(root: Path, resolved_state: Path) -> dict[str, Any]:
    evolve_dir = resolved_state / "evolve"
    archives: list[dict[str, Any]] = []
    if evolve_dir.is_dir():
        for path in sorted(evolve_dir.glob("*.json")):
            run_id = path.stem
            try:
                frontier = get_pareto_frontier(root, run_id=run_id, state_dir=resolved_state)
            except Exception:
                continue
            archives.append(
                {
                    "run_id": str(frontier.get("run_id", run_id)),
                    "target_artifact": str(frontier.get("target_artifact", "")),
                    "evaluator_lock": frontier.get("evaluator_lock"),
                    "total_candidates": int(frontier.get("total_candidates", 0)),
                    "frontier_count": int(frontier.get("frontier_count", 0)),
                    "promoted_candidate_id": frontier.get("promoted_candidate_id"),
                    "headroom_hint": str(frontier.get("headroom_hint", "")),
                }
            )
    return {"archive_count": len(archives), "archives": archives}


def _summarize_playbooks(root: Path, resolved_state: Path) -> list[dict[str, Any]]:
    raw = list_playbooks(root, state_dir=resolved_state)
    items: list[dict[str, Any]] = []
    for doc in raw:
        stats = doc.get("stats") if isinstance(doc.get("stats"), dict) else {}
        items.append(
            {
                "playbook_id": str(doc.get("playbook_id", "")),
                "title": str(doc.get("title", "")),
                "status": str(doc.get("status", "active")),
                "uses": int(stats.get("uses", 0)),
                "passes": int(stats.get("passes", 0)),
                "failures": int(stats.get("failures", 0)),
            }
        )
    return items


def _summarize_evals(root: Path, resolved_state: Path) -> dict[str, Any]:
    from .eval_registry import validate_eval_suites

    try:
        val = validate_eval_suites(root, state_dir=resolved_state)
        suites_count, valid = int(val.get("total", 0)), bool(val.get("ok", True))
    except Exception:
        suites_count, valid = 0, True
    sdir = resolved_state / "evals" / "splits"
    splits_count = len(list(sdir.glob("*.json"))) if sdir.is_dir() else 0
    return {"suites_count": suites_count, "splits_count": splits_count, "valid": valid}


def build_mission_control_data(
    repo: Path | str | None = None,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Aggregate portable Mission Control telemetry (never emitting local home paths)."""
    repo_path = Path(repo) if repo is not None else Path(".")
    root = resolve_repo_root(repo_path, require_git=False)
    resolved_state = resolve_state_dir(root, state_dir)

    pulse = compute_pulse(root, state_dir=resolved_state)
    goal_raw = get_goal_status(root, state_dir=resolved_state)
    goal_clean: dict[str, Any] | None = None
    if isinstance(goal_raw, dict):
        goal_clean = dict(goal_raw)
        goal_clean["repo"] = "."
        clean_criteria: list[dict[str, Any]] = []
        for crit in goal_raw.get("success_criteria") or []:
            if not isinstance(crit, dict):
                continue
            clean_criteria.append(
                {
                    "id": str(crit.get("id", "")),
                    "description": str(crit.get("description", "")),
                    "passed": bool(crit.get("passed", False)),
                    "last_checked_at": crit.get("last_checked_at"),
                }
            )
        goal_clean["success_criteria"] = clean_criteria

    history_clean: list[dict[str, Any]] = []
    for entry in _load_goal_history_safe(root, resolved_state):
        history_clean.append(
            {
                "goal_id": str(entry.get("goal_id", "")),
                "event": str(entry.get("event", "")),
                "status": str(entry.get("status", "")),
                "cycles_completed": int(entry.get("cycles_completed", 0)),
                "timestamp": str(entry.get("timestamp") or entry.get("recorded_at") or ""),
            }
        )

    workers_raw = list_workers(root, status=None, state_dir=resolved_state)
    roster = [
        {
            "worker_id": str(w.get("worker_id", "")),
            "role": str(w.get("role", "")),
            "status": str(w.get("status", "active")),
            "objective_area": str(w.get("objective_area", "")),
            "progress_events": int(w.get("progress_events", 0)),
            "cycles_without_progress": int(w.get("cycles_without_progress", 0)),
            "retirement_threshold": int(w.get("retirement_threshold", 3)),
            "retirement_recommended": bool(w.get("retirement_recommended", False)),
            "last_summary": str(w.get("last_summary") or ""),
        }
        for w in workers_raw
    ]

    return {
        "version": MALLET_VERSION,
        "repo": ".",
        "generated_at": utc_now_iso(),
        "goal": goal_clean,
        "goal_history": history_clean,
        "pulse": {
            "s_curve_phase": str(pulse.get("s_curve_phase", "insufficient_history")),
            "wrights_law_slope_b": pulse.get("wrights_law_slope_b"),
            "fpar_pct": pulse.get("fpar_pct"),
            "rework_rate_pct": pulse.get("rework_rate_pct", 0.0),
            "portfolio": dict(pulse.get("portfolio") or {}),
            "active_campaigns": list(pulse.get("active_campaigns") or []),
            "orchestrator_actions": list(pulse.get("orchestrator_actions") or []),
        },
        "roster": roster,
        "playbooks": _summarize_playbooks(root, resolved_state),
        "locks": _summarize_locks(root, resolved_state),
        "evolve": _summarize_evolve(root, resolved_state),
        "eval_summary": _summarize_evals(root, resolved_state),
    }


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    return int(f)


def _fmt_num(val: Any, suffix: str = "") -> str:
    if val is None or isinstance(val, bool):
        return "n/a"
    if isinstance(val, (int, float)):
        f = float(val)
        if not math.isfinite(f):
            return "n/a"
        if isinstance(val, float):
            return f"{f:.2f}{suffix}"
        return f"{val}{suffix}"
    return "n/a"


def _render_goal_section(
    goal: dict[str, Any] | None,
    history: list[dict[str, Any]],
    heading_id: str = "goal-h",
) -> str:
    if not goal:
        body = '<p class="muted">No active Goal Contract configured. Run <code>mallet goal set</code> or apply a template.</p>'
    else:
        criteria = goal.get("success_criteria") or []
        passed = sum(1 for c in criteria if c.get("passed"))
        total = len(criteria)
        pct = int(round((passed / total) * 100)) if total else 0
        status = str(goal.get("status", "active"))
        stop_reason = goal.get("stop_reason") or "none"
        cycles = f"{_safe_int(goal.get('cycles_completed', 0))} / {_safe_int(goal.get('max_cycles', 0))}"
        crit_items: list[str] = []
        for c in criteria:
            is_pass = bool(c.get("passed"))
            badge = '<span class="badge ok">[PASS]</span>' if is_pass else '<span class="badge fail">[FAIL]</span>'
            crit_items.append(
                f"<li>{badge} <strong>{_esc(c.get('id'))}</strong>: {_esc(c.get('description'))}</li>"
            )
        crit_html = "".join(crit_items) or '<li class="muted">No criteria defined.</li>'
        body = (
            f'<div class="kv-row">'
            f'<span><strong>Goal:</strong> {_esc(goal.get("goal_id"))}</span>'
            f'<span class="badge info">{_esc(status)}</span>'
            f'<span><strong>Cycles:</strong> {_esc(cycles)}</span>'
            f'<span><strong>Stop reason:</strong> {_esc(stop_reason)}</span>'
            f"</div>"
            f'<p>{_esc(goal.get("objective"))}</p>'
            f'<div class="progress-wrap" role="progressbar" aria-valuenow="{pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Goal criteria progress">'
            f'<div class="progress-fill" style="width:{pct}%"></div>'
            f"</div>"
            f'<p class="small">{passed} / {total} criteria passed ({pct}%)</p>'
            f'<ul class="crit-list">{crit_html}</ul>'
        )
    if history:
        h_rows = "".join(
            f"<li><code>{_esc(h.get('goal_id'))}</code> &middot; {_esc(h.get('event'))} "
            f"({_esc(h.get('status'))}, cycles={_esc(h.get('cycles_completed'))})</li>"
            for h in reversed(history[-5:])
        )
        body += f'<h3>Recent Goal History</h3><ul class="crit-list">{h_rows}</ul>'
    return f'<section class="card" aria-labelledby="{_esc(heading_id)}"><h2 id="{_esc(heading_id)}">Goal Contract</h2>{body}</section>'


def _render_portfolio_section(pulse: dict[str, Any]) -> str:
    port = pulse.get("portfolio") if isinstance(pulse.get("portfolio"), dict) else {}
    exploit = max(0, min(100, _safe_int(port.get("exploit_pct", 0))))
    explore = max(0, min(100, _safe_int(port.get("explore_pct", 0))))
    compound = max(0, min(100, _safe_int(port.get("compound_pct", 0))))
    jump = bool(port.get("s_curve_jump_needed", False))
    jump_badge = (
        '<span class="badge warn">JUMP RECOMMENDED</span>'
        if jump
        else '<span class="badge ok">ON CURVE</span>'
    )
    actions = pulse.get("orchestrator_actions") or []
    act_html = "".join(
        f"<li><strong>{_esc(a.get('action'))}</strong> &rarr; <code>{_esc(a.get('target'))}</code> "
        f"({_esc(a.get('role'))}): {_esc(a.get('reason'))}</li>"
        for a in actions
    ) or '<li class="muted">No pending orchestrator actions.</li>'
    return (
        f'<section class="card" aria-labelledby="port-h">'
        f'<h2 id="port-h">3-Axis Portfolio &amp; S-Curve Gauge</h2>'
        f'<div class="metric-grid">'
        f'<div class="metric"><span class="m-lbl">S-Curve Phase</span><span class="m-val">{_esc(pulse.get("s_curve_phase"))}</span></div>'
        f'<div class="metric"><span class="m-lbl">Wright&#39;s Law slope_b</span><span class="m-val">{_esc(_fmt_num(pulse.get("wrights_law_slope_b")))}</span></div>'
        f'<div class="metric"><span class="m-lbl">FPAR</span><span class="m-val">{_esc(_fmt_num(pulse.get("fpar_pct"), "%"))}</span></div>'
        f'<div class="metric"><span class="m-lbl">48h Rework</span><span class="m-val">{_esc(_fmt_num(pulse.get("rework_rate_pct"), "%"))}</span></div>'
        f'<div class="metric"><span class="m-lbl">S-Curve Jump</span><span class="m-val">{jump_badge}</span></div>'
        f"</div>"
        f'<div class="split-bar" aria-label="Portfolio allocation: exploit {exploit}%, explore {explore}%, compound {compound}%">'
        f'<div class="seg exploit" style="width:{exploit}%">Exploit {exploit}%</div>'
        f'<div class="seg explore" style="width:{explore}%">Explore {explore}%</div>'
        f'<div class="seg compound" style="width:{compound}%">Compound {compound}%</div>'
        f"</div>"
        f'<h3>Next Orchestrator Actions</h3><ul class="crit-list">{act_html}</ul>'
        f"</section>"
    )


def _render_roster_section(roster: list[dict[str, Any]]) -> str:
    rows: list[str] = []
    for w in roster:
        st = str(w.get("status", "active"))
        st_cls = "ok" if st == "active" else "muted-b"
        stalled = f"{_safe_int(w.get('cycles_without_progress', 0))}/{_safe_int(w.get('retirement_threshold', 3), 3)}"
        rows.append(
            f'<tr data-status="{_esc(st)}">'
            f"<td><code>{_esc(w.get('worker_id'))}</code></td>"
            f"<td>{_esc(w.get('role'))}</td>"
            f'<td><span class="badge {st_cls}">{_esc(st)}</span></td>'
            f"<td>{_esc(w.get('progress_events'))}</td>"
            f"<td>{_esc(stalled)}</td>"
            f"<td>{_esc(w.get('objective_area'))}</td>"
            f"</tr>"
        )
    tbody = "".join(rows) or '<tr><td colspan="6" class="muted">No workers registered in roster.</td></tr>'
    return (
        '<section class="card" aria-labelledby="roster-h">'
        '<div class="card-head"><h2 id="roster-h">Elastic Swarm Roster</h2>'
        '<div class="filter-group" role="group" aria-label="Filter workers by status">'
        '<button type="button" class="flt active" data-filter="all" aria-pressed="true">All</button>'
        '<button type="button" class="flt" data-filter="active" aria-pressed="false">Active</button>'
        '<button type="button" class="flt" data-filter="retired" aria-pressed="false">Retired</button>'
        "</div></div>"
        '<div class="tbl-wrap"><table id="roster-table">'
        "<thead><tr><th>Worker</th><th>Role</th><th>Status</th><th>Progress</th><th>Stalled</th><th>Objective Area</th></tr></thead>"
        f"<tbody>{tbody}</tbody></table></div></section>"
    )


def _render_compounding_section(
    playbooks: list[dict[str, Any]],
    locks: dict[str, Any],
    evolve: dict[str, Any],
) -> str:
    pb_rows = "".join(
        f"<tr><td><code>{_esc(p.get('playbook_id'))}</code></td><td>{_esc(p.get('title'))}</td>"
        f"<td>{_esc(p.get('status'))}</td><td>{_esc(p.get('uses'))}</td>"
        f"<td>{_esc(p.get('passes'))}/{_esc(p.get('failures'))}</td></tr>"
        for p in playbooks
    ) or '<tr><td colspan="5" class="muted">No playbooks registered.</td></tr>'

    lock_badge = '<span class="badge ok">ALL VALID</span>' if locks.get("ok") else '<span class="badge fail">VIOLATION</span>'
    lk_items: list[str] = []
    for lk in locks.get("locks") or []:
        lk_ok = bool(lk.get("ok"))
        lk_cls = "ok" if lk_ok else "fail"
        lk_lbl = "OK" if lk_ok else "FAIL"
        lk_items.append(
            f"<tr><td><code>{_esc(lk.get('lock_id'))}</code></td>"
            f'<td><span class="badge {lk_cls}">{lk_lbl}</span></td>'
            f"<td>{_esc(lk.get('checked_files'))}</td><td>{_esc(lk.get('violation_count'))}</td></tr>"
        )
    lk_rows = "".join(lk_items) or '<tr><td colspan="4" class="muted">No verifier locks configured.</td></tr>'

    ev_rows = "".join(
        f"<tr><td><code>{_esc(a.get('run_id'))}</code></td><td>{_esc(a.get('target_artifact'))}</td>"
        f"<td>{_esc(a.get('frontier_count'))}/{_esc(a.get('total_candidates'))}</td>"
        f"<td>{_esc(a.get('promoted_candidate_id') or 'none')}</td></tr>"
        for a in (evolve.get("archives") or [])
    ) or '<tr><td colspan="4" class="muted">No evolve Pareto archives yet.</td></tr>'

    return (
        '<section class="card" aria-labelledby="locks-h">'
        f'<div class="card-head"><h2 id="locks-h">Strict Verifier Locks</h2>{lock_badge}</div>'
        '<div class="tbl-wrap"><table><thead><tr><th>Lock ID</th><th>Status</th><th>Files</th><th>Violations</th></tr></thead>'
        f"<tbody>{lk_rows}</tbody></table></div></section>"
        '<section class="card" aria-labelledby="pb-h"><h2 id="pb-h">Procedural Playbooks</h2>'
        '<div class="tbl-wrap"><table><thead><tr><th>Playbook</th><th>Title</th><th>Status</th><th>Uses</th><th>Pass/Fail</th></tr></thead>'
        f"<tbody>{pb_rows}</tbody></table></div></section>"
        '<section class="card" aria-labelledby="ev-h"><h2 id="ev-h">Evolve 3D Pareto Frontier</h2>'
        '<div class="tbl-wrap"><table><thead><tr><th>Archive</th><th>Target</th><th>Frontier/Total</th><th>Promoted</th></tr></thead>'
        f"<tbody>{ev_rows}</tbody></table></div></section>"
    )


_CSS = """
:root{--bg:#0f172a;--fg:#e2e8f0;--card:#1e293b;--bd:#334155;--muted:#94a3b8;--accent:#38bdf8;--ok:#22c55e;--fail:#ef4444;--warn:#f59e0b}
html[data-theme="light"]{--bg:#f8fafc;--fg:#0f172a;--card:#ffffff;--bd:#cbd5e1;--muted:#475569;--accent:#0284c7;--ok:#15803d;--fail:#b91c1c;--warn:#b45309}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg);line-height:1.5}
.skip{position:absolute;left:-999px}.skip:focus{left:1rem;top:1rem;background:var(--accent);color:#000;padding:.4rem .8rem;border-radius:4px}
header{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.75rem;padding:1rem 1.5rem;border-bottom:1px solid var(--bd);background:var(--card)}
header h1{margin:0;font-size:1.25rem}main{max-width:1120px;margin:0 auto;padding:1.25rem}
.tabs{display:flex;gap:.5rem;margin-bottom:1rem;flex-wrap:wrap}
button{cursor:pointer;font:inherit;border:1px solid var(--bd);background:var(--card);color:var(--fg);padding:.45rem .85rem;border-radius:6px}
button[aria-selected="true"],button.active{background:var(--accent);color:#0f172a;border-color:var(--accent);font-weight:600}
.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:1rem 1.25rem;margin-bottom:1rem}
.card-head{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:.5rem}
.kv-row{display:flex;flex-wrap:wrap;gap:1rem;align-items:center;margin-bottom:.5rem}
.metric-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:.75rem;margin:.75rem 0}
.metric{border:1px solid var(--bd);border-radius:8px;padding:.65rem}.m-lbl{display:block;font-size:.8rem;color:var(--muted)}.m-val{font-size:1.1rem;font-weight:700}
.progress-wrap{height:14px;background:var(--bd);border-radius:999px;overflow:hidden;margin:.5rem 0}
.progress-fill{height:100%;background:var(--ok)}.split-bar{display:flex;height:28px;border-radius:6px;overflow:hidden;margin:.75rem 0;font-size:.78rem;font-weight:600;color:#0f172a}
.seg{display:flex;align-items:center;justify-content:center;white-space:nowrap;overflow:hidden}.exploit{background:#38bdf8}.explore{background:#a78bfa}.compound{background:#34d399}
.badge{display:inline-block;padding:.15rem .5rem;border-radius:999px;font-size:.75rem;font-weight:700}
.badge.ok{background:var(--ok);color:#052e16}.badge.fail{background:var(--fail);color:#fff}.badge.warn{background:var(--warn);color:#0f172a}.badge.info{background:var(--accent);color:#0f172a}.badge.muted-b{background:var(--bd);color:var(--fg)}
.crit-list{list-style:none;padding:0;margin:.5rem 0}.crit-list li{padding:.3rem 0;border-bottom:1px solid var(--bd)}
.tbl-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:.9rem}th,td{text-align:left;padding:.5rem;border-bottom:1px solid var(--bd)}
.muted{color:var(--muted)}.small{font-size:.85rem;color:var(--muted)}[hidden]{display:none!important}
""".strip()

_JS = """
(function(){
  var root=document.documentElement,tBtn=document.getElementById('theme-toggle');
  if(tBtn){tBtn.addEventListener('click',function(){
    var next=root.getAttribute('data-theme')==='dark'?'light':'dark';
    root.setAttribute('data-theme',next);tBtn.setAttribute('aria-pressed',String(next==='light'));
    tBtn.textContent=next==='dark'?'Light Theme':'Dark Theme';
  });}
  var tabs=Array.prototype.slice.call(document.querySelectorAll('[role="tab"]'));
  tabs.forEach(function(tab){
    tab.addEventListener('click',function(){
      tabs.forEach(function(t){
        var sel=t===tab;t.setAttribute('aria-selected',String(sel));
        var p=document.getElementById(t.getAttribute('aria-controls'));
        if(p){p.hidden=!sel;}
      });
    });
  });
  var flts=Array.prototype.slice.call(document.querySelectorAll('.flt'));
  var rows=Array.prototype.slice.call(document.querySelectorAll('#roster-table tbody tr[data-status]'));
  flts.forEach(function(btn){
    btn.addEventListener('click',function(){
      var want=btn.getAttribute('data-filter');
      flts.forEach(function(b){var on=b===btn;b.classList.toggle('active',on);b.setAttribute('aria-pressed',String(on));});
      rows.forEach(function(r){r.hidden=(want!=='all'&&r.getAttribute('data-status')!==want);});
    });
  });
})();
""".strip()


def render_mission_control_html(data: dict[str, Any]) -> str:
    """Render a self-contained, zero-CDN, WCAG-accessible HTML5 Mission Control dashboard."""
    pulse = data.get("pulse") if isinstance(data.get("pulse"), dict) else {}
    goal = data.get("goal") if isinstance(data.get("goal"), dict) else None
    history = data.get("goal_history") if isinstance(data.get("goal_history"), list) else []
    roster = data.get("roster") if isinstance(data.get("roster"), list) else []
    playbooks = data.get("playbooks") if isinstance(data.get("playbooks"), list) else []
    locks = data.get("locks") if isinstance(data.get("locks"), dict) else {}
    evolve = data.get("evolve") if isinstance(data.get("evolve"), dict) else {}

    goal_overview_html = _render_goal_section(goal, history, heading_id="goal-h-overview")
    goal_roster_html = _render_goal_section(goal, history, heading_id="goal-h-roster")
    port_html = _render_portfolio_section(pulse)
    roster_html = _render_roster_section(roster)
    comp_html = _render_compounding_section(playbooks, locks, evolve)

    ver = _esc(data.get("version", MALLET_VERSION))
    gen = _esc(data.get("generated_at", ""))
    repo_disp = _esc(data.get("repo", "."))

    ev = data.get("eval_summary") if isinstance(data.get("eval_summary"), dict) else {}
    ev_st = "PASS" if ev.get("valid", True) else "FAIL"
    eval_html = f'<section class="card" aria-label="Eval Health"><h3>Eval Health</h3><p>{_safe_int(ev.get("suites_count", 0))} suite(s) &middot; {_safe_int(ev.get("splits_count", 0))} split(s) &middot; <strong>{ev_st}</strong></p></section>'
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en" data-theme="dark">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        "<title>Mallet Mission Control</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '<a class="skip" href="#main-content">Skip to main content</a>\n'
        '<header role="banner">\n'
        f'<div><h1>Mallet Mission Control</h1><span class="small">v{ver} &middot; repo <code>{repo_disp}</code> &middot; {gen}</span></div>\n'
        '<button type="button" id="theme-toggle" aria-pressed="false">Light Theme</button>\n'
        "</header>\n"
        '<main id="main-content" role="main">\n'
        '<div class="tabs" role="tablist" aria-label="Mission Control Sections">\n'
        '<button type="button" role="tab" id="tab-overview" aria-selected="true" aria-controls="panel-overview">Overview</button>\n'
        '<button type="button" role="tab" id="tab-goal-roster" aria-selected="false" aria-controls="panel-goal-roster">Goal &amp; Roster</button>\n'
        '<button type="button" role="tab" id="tab-compounding" aria-selected="false" aria-controls="panel-compounding">Compounding &amp; Locks</button>\n'
        "</div>\n"
        f'<div id="panel-overview" role="tabpanel" aria-labelledby="tab-overview">{port_html}{goal_overview_html}</div>\n'
        f'<div id="panel-goal-roster" role="tabpanel" aria-labelledby="tab-goal-roster" hidden>{goal_roster_html}{roster_html}</div>\n'
        f'<div id="panel-compounding" role="tabpanel" aria-labelledby="tab-compounding" hidden>{comp_html}{eval_html}</div>\n'
        "</main>\n"
        f"<script>{_JS}</script>\n"
        "</body>\n"
        "</html>\n"
    )


def write_mission_control_dashboard(
    repo: Path | str,
    output_path: Path | str,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Generate and atomically write the Mission Control HTML dashboard."""
    root = resolve_repo_root(Path(repo), require_git=False)
    data = build_mission_control_data(root, state_dir=state_dir)
    html_text = render_mission_control_html(data)

    raw_out = Path(output_path)
    out_abs = raw_out.resolve() if raw_out.is_absolute() else (root / raw_out).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(out_abs, html_text)

    try:
        out_display = out_abs.relative_to(root).as_posix()
    except ValueError:
        out_display = str(out_abs)

    roster = data.get("roster") or []
    active_count = sum(1 for w in roster if w.get("status") == "active")
    retired_count = sum(1 for w in roster if w.get("status") == "retired")
    goal = data.get("goal")
    pulse = data.get("pulse") or {}

    return {
        "repo": ".",
        "output": out_display,
        "bytes": len(html_text.encode("utf-8")),
        "goal_id": goal.get("goal_id") if isinstance(goal, dict) else None,
        "goal_status": goal.get("status") if isinstance(goal, dict) else "none",
        "active_workers": active_count,
        "retired_workers": retired_count,
        "phase": str(pulse.get("s_curve_phase", "insufficient_history")),
        "locks_ok": bool((data.get("locks") or {}).get("ok", True)),
        "playbooks_count": len(data.get("playbooks") or []),
        "evolve_archives": int((data.get("evolve") or {}).get("archive_count", 0)),
    }


def _md_cell(val: Any) -> str:
    raw = "" if val is None else str(val)
    redacted, _ = redact_text(raw)
    cleaned = redacted.replace("[REDACTED:home_path]", "~").replace("\r", " ").replace("\n", " ")
    return cleaned.replace("|", "\\|").strip()


def render_step_summary_markdown(data: dict[str, Any]) -> str:
    """Render a zero-dep GitHub Actions $GITHUB_STEP_SUMMARY / PR comment Markdown scorecard."""
    pulse = data.get("pulse") if isinstance(data.get("pulse"), dict) else {}
    portfolio = pulse.get("portfolio") if isinstance(pulse.get("portfolio"), dict) else {}
    alloc = portfolio.get("allocation") if isinstance(portfolio.get("allocation"), dict) else portfolio
    goal = data.get("goal") if isinstance(data.get("goal"), dict) else None
    roster = data.get("roster") if isinstance(data.get("roster"), list) else []
    playbooks = data.get("playbooks") if isinstance(data.get("playbooks"), list) else []
    locks = data.get("locks") if isinstance(data.get("locks"), dict) else {}

    phase = _md_cell(pulse.get("s_curve_phase", "insufficient_history"))
    rec_axis = _md_cell(portfolio.get("recommended_axis", "exploit"))
    slope_str = _fmt_num(pulse.get("wrights_law_slope_b"))
    fpar_str = _fmt_num(pulse.get("fpar_pct"), "%")
    rework_str = _fmt_num(pulse.get("rework_rate_pct", 0.0), "%")
    ver = _md_cell(data.get("version", MALLET_VERSION))
    gen = _md_cell(data.get("generated_at", ""))

    lines = [
        "# Mallet Mission Control",
        "",
        f"- **Version:** `v{ver}` | **Repo:** `{_md_cell(data.get('repo', '.'))}` | **Generated:** `{gen}`",
        f"- **S-Curve Phase:** `{phase}` | **Recommended Axis:** `{rec_axis}` | **Wright's Law `slope_b`:** `{slope_str}` | **FPAR:** `{fpar_str}` | **48h Rework:** `{rework_str}`",
        "",
        "## Goal Contract",
        "",
    ]

    if not goal:
        lines.append("_No active Goal Contract configured._")
    else:
        gid = _md_cell(goal.get("goal_id", ""))
        gstatus = _md_cell(goal.get("status", "active"))
        cycles = f"{_safe_int(goal.get('cycles_completed', 0))}/{_safe_int(goal.get('max_cycles', 0))}"
        lines.extend(
            [
                "| Field | Value |",
                "|---|---|",
                f"| `goal_id` | `{gid}` |",
                f"| `status` | `{gstatus}` |",
                f"| `cycles` | `{cycles}` |",
                "",
                "| Criterion | Status | Description |",
                "|---|---|---|",
            ]
        )
        criteria = goal.get("success_criteria") or []
        if not criteria:
            lines.append("| `-` | `NONE` | No criteria defined |")
        else:
            for crit in criteria:
                if not isinstance(crit, dict):
                    continue
                badge = "PASS" if crit.get("passed") else "FAIL"
                lines.append(
                    f"| `{_md_cell(crit.get('id', ''))}` | `{badge}` | {_md_cell(crit.get('description', ''))} |"
                )

    exploit_pct = _fmt_num(alloc.get("exploit_pct", 0.0), "%")
    explore_pct = _fmt_num(alloc.get("explore_pct", 0.0), "%")
    compound_pct = _fmt_num(alloc.get("compound_pct", 0.0), "%")
    active_w = sum(1 for w in roster if isinstance(w, dict) and w.get("status") == "active")
    retired_w = sum(1 for w in roster if isinstance(w, dict) and w.get("status") == "retired")
    pb_count = len(playbooks)
    lock_count = int(locks.get("checked_count", len(locks.get("locks") or [])))
    locks_state = "OK" if locks.get("ok", True) else "FAILED"

    ev = data.get("eval_summary") if isinstance(data.get("eval_summary"), dict) else {}
    ev_state = "PASS" if ev.get("valid", True) else "FAIL"
    lines.extend(
        [
            "",
            "## 3-Axis Portfolio & Guards",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| Portfolio Split (Exploit / Explore / Compound) | `{exploit_pct}` / `{explore_pct}` / `{compound_pct}` |",
            f"| Swarm Workers (Active / Retired) | `{active_w}` active / `{retired_w}` retired |",
            f"| Playbooks | `{pb_count}` |",
            f"| Strict Verifier Locks | `{lock_count}` (`{locks_state}`) |",
            f"| Eval Health | `{_safe_int(ev.get('suites_count', 0))}` suite(s), `{_safe_int(ev.get('splits_count', 0))}` split(s) (`{ev_state}`) |",
        ]
    )

    raw_md = "\n".join(lines).rstrip() + "\n"
    redacted_md, _ = redact_text(raw_md)
    return redacted_md.replace("[REDACTED:home_path]", "~")


def write_step_summary_markdown(
    repo: Path | str,
    output_path: Path | str,
    state_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Generate and atomically write the GitHub Actions Step Summary Markdown scorecard."""
    root = resolve_repo_root(Path(repo), require_git=False)
    data = build_mission_control_data(root, state_dir=state_dir)
    md_text = render_step_summary_markdown(data)

    raw_out = Path(output_path)
    out_abs = raw_out.resolve() if raw_out.is_absolute() else (root / raw_out).resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(out_abs, md_text)

    try:
        out_display = out_abs.relative_to(root).as_posix()
    except ValueError:
        out_display = out_abs.name

    goal = data.get("goal")
    pulse = data.get("pulse") or {}
    return {
        "repo": ".",
        "output": out_display,
        "bytes": len(md_text.encode("utf-8")),
        "goal_id": goal.get("goal_id") if isinstance(goal, dict) else None,
        "goal_status": goal.get("status") if isinstance(goal, dict) else "none",
        "phase": str(pulse.get("s_curve_phase", "insufficient_history")),
        "locks_ok": bool((data.get("locks") or {}).get("ok", True)),
    }
