"""Self-contained, zero-dependency interactive Mission Control HTML dashboard renderer (`mallet report --format html`)."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from .redact import redact_text

_HTML_STYLES = """
  :root {
    --bg: #f9fafb; --surface: #ffffff; --text: #1f2937; --heading: #111827;
    --muted: #6b7280; --border: #e5e7eb; --sub-border: #f3f4f6; --th-bg: #f3f4f6;
    --code-bg: #f3f4f6; --badge-bg: #e0f2fe; --badge-fg: #0369a1;
    --warn-bg: #fef3c7; --warn-fg: #92400e; --bar-bg: #e5e7eb; --fill: #10b981;
    --accent: #2563eb; --btn-bg: #ffffff; --btn-fg: #1f2937;
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      --bg: #0f172a; --surface: #1e293b; --text: #e2e8f0; --heading: #f8fafc;
      --muted: #94a3b8; --border: #334155; --sub-border: #334155; --th-bg: #0f172a;
      --code-bg: #0f172a; --badge-bg: #1e3a5f; --badge-fg: #7dd3fc;
      --warn-bg: #451a03; --warn-fg: #fcd34d; --bar-bg: #334155; --fill: #34d399;
      --accent: #60a5fa; --btn-bg: #1e293b; --btn-fg: #e2e8f0;
    }
  }
  :root[data-theme="dark"] {
    --bg: #0f172a; --surface: #1e293b; --text: #e2e8f0; --heading: #f8fafc;
    --muted: #94a3b8; --border: #334155; --sub-border: #334155; --th-bg: #0f172a;
    --code-bg: #0f172a; --badge-bg: #1e3a5f; --badge-fg: #7dd3fc;
    --warn-bg: #451a03; --warn-fg: #fcd34d; --bar-bg: #334155; --fill: #34d399;
    --accent: #60a5fa; --btn-bg: #1e293b; --btn-fg: #e2e8f0;
  }
  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 24px auto; max-width: 980px; padding: 0 16px; color: var(--text); background: var(--bg); }
  h1, h2, h3 { color: var(--heading); }
  .toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 14px 0 18px; padding: 10px 14px; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; }
  .toolbar input[type="search"] { flex: 1 1 220px; padding: 7px 10px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg); color: var(--text); font-size: 0.92rem; }
  .pill-group { display: inline-flex; gap: 6px; flex-wrap: wrap; }
  .pill, .theme-btn { padding: 6px 12px; border: 1px solid var(--border); border-radius: 999px; background: var(--btn-bg); color: var(--btn-fg); font-size: 0.85rem; cursor: pointer; font-weight: 500; }
  .pill[aria-pressed="true"] { background: var(--accent); color: #ffffff; border-color: var(--accent); }
  .pill:focus-visible, .theme-btn:focus-visible, .toolbar input[type="search"]:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 16px 0 24px; }
  .card, .section { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; box-shadow: 0 1px 2px rgba(0,0,0,0.03); }
  .section { margin-bottom: 18px; }
  .subcard { border-top: 1px solid var(--sub-border); padding-top: 10px; margin-top: 10px; }
  .kpi { font-size: 1.45rem; font-weight: 700; margin-top: 4px; }
  .label { font-size: 0.8rem; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
  table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 0.92rem; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }
  th { background: var(--th-bg); font-weight: 600; }
  .bar { display: inline-block; width: 110px; height: 10px; background: var(--bar-bg); border-radius: 999px; overflow: hidden; vertical-align: middle; margin-right: 6px; }
  .fill { height: 100%; background: var(--fill); }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.78rem; background: var(--badge-bg); color: var(--badge-fg); }
  .badge.warn { background: var(--warn-bg); color: var(--warn-fg); }
  .muted { color: var(--muted); }
  code { background: var(--code-bg); padding: 1px 5px; border-radius: 4px; font-size: 0.88em; }
"""

_HTML_SCRIPT = """
(function () {
  var searchEl = document.getElementById("mallet-search");
  var pills = Array.prototype.slice.call(document.querySelectorAll("[data-campaign-filter]"));
  var themeBtn = document.getElementById("mallet-theme-toggle");
  var activeStatus = "all";

  function applyFilters() {
    var q = (searchEl && searchEl.value ? searchEl.value : "").trim().toLowerCase();
    var tables = document.querySelectorAll("table");
    for (var i = 0; i < tables.length; i++) {
      var tbl = tables[i];
      var isCampaign = tbl.getAttribute("data-table") === "campaigns";
      var rows = tbl.querySelectorAll("tbody tr");
      for (var j = 0; j < rows.length; j++) {
        var row = rows[j];
        var txt = (row.textContent || "").toLowerCase();
        var matchText = !q || txt.indexOf(q) !== -1;
        var rowStatus = (row.getAttribute("data-status") || "").toLowerCase();
        var matchStatus = !isCampaign || activeStatus === "all" || rowStatus === activeStatus;
        row.style.display = (matchText && matchStatus) ? "" : "none";
      }
    }
  }

  if (searchEl) {
    searchEl.addEventListener("input", applyFilters);
  }
  pills.forEach(function (btn) {
    btn.addEventListener("click", function () {
      activeStatus = btn.getAttribute("data-campaign-filter") || "all";
      pills.forEach(function (p) {
        p.setAttribute("aria-pressed", p === btn ? "true" : "false");
      });
      applyFilters();
    });
  });

  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var root = document.documentElement;
      var cur = root.getAttribute("data-theme");
      if (!cur) {
        var prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
        cur = prefersDark ? "dark" : "light";
      }
      root.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
    });
  }
})();
"""


def _sanitize_shareable_text(text: str) -> str:
    """Redact secrets, PII, and machine-local home paths (rendering home prefixes as '~')."""
    redacted, _ = redact_text(text)
    return redacted.replace("[REDACTED:home_path]", "~")


def render_report_html(report: dict[str, Any]) -> str:
    def esc(val: Any) -> str:
        return html.escape(_sanitize_shareable_text(str(val)))

    st = report["status"]
    audits = st["audits"]
    research = st["research"]
    locks = st["locks"]
    issues = st["issues"]
    iq = report["issue_queue"]
    de = report["dead_ends"]

    ap = report.get("ambition_policy") or {}
    camp = report.get("campaigns") or {}
    vel = camp.get("velocity") or {}
    camp_items = camp.get("items", [])
    policy_html = (
        f"<p><strong>Ambition Policy:</strong> "
        f"<span class='badge'>tier: {esc(str(ap.get('tier', 'standard')))}</span> "
        f"<span class='badge'>strategy: {esc(str(ap.get('strategy', 'balanced')))}</span> "
        f"<span class='badge'>min_impact: {esc(str(ap.get('min_impact', 'incremental')))}</span> "
        f"<span class='badge'>min_blast_radius: {esc(str(ap.get('min_blast_radius', 'file')))}</span> "
        f"<span class='badge'>path_policies: {esc(str(ap.get('path_policy_count', 0)))}</span> "
        f"<span class='badge'>breakthrough: {esc(str(vel.get('breakthrough_count', 0)))}</span> "
        f"<span class='badge'>greenfield_promoted: {esc(str(vel.get('greenfield_promoted_count', 0)))}</span></p>"
    )
    camp_rows = []
    for c in camp_items:
        pct = max(0.0, min(100.0, float(c.get("progress_pct", 0.0))))
        status_val = str(c.get("status", "active"))
        camp_rows.append(
            f"<tr data-status='{esc(status_val.lower())}'>"
            f"<td><code>{esc(str(c.get('campaign_id', '')))}</code></td>"
            f"<td><span class='badge'>{esc(status_val)}</span></td>"
            f"<td>{esc(str(c.get('title', '')))}</td>"
            f"<td><code>{esc(str(c.get('impact_tier', '')))}</code></td>"
            f"<td><code>{esc(str(c.get('blast_radius', '')))}</code></td>"
            f"<td><div class='bar'><div class='fill' style='width:{pct:.1f}%'></div></div> "
            f"{c.get('completed_milestones', 0)}/{c.get('total_milestones', 0)}</td>"
            f"<td>{esc(str(c.get('north_star', '')))}</td>"
            f"</tr>"
        )
    camp_table = (
        "<table data-table='campaigns'><thead><tr><th>Campaign</th><th>Status</th><th>Title</th><th>Impact</th>"
        "<th>Blast Radius</th><th>Milestones</th><th>North Star</th></tr></thead>"
        f"<tbody>{''.join(camp_rows)}</tbody></table>"
        if camp_rows
        else "<p class='muted'>No campaigns recorded.</p>"
    )

    gf = report.get("greenfield") or {}
    gf_items = gf.get("items", [])
    gf_rows = []
    for p in gf_items:
        cid = p.get("promoted_campaign_id") or "-"
        gf_rows.append(
            f"<tr>"
            f"<td><code>{esc(str(p.get('opportunity_id', '')))}</code></td>"
            f"<td><span class='badge'>{esc(str(p.get('status', 'proposed')))}</span></td>"
            f"<td><code>{esc(str(p.get('archetype', '')))}</code></td>"
            f"<td>{esc(str(p.get('title', '')))}</td>"
            f"<td><code>{esc(str(cid))}</code></td>"
            f"</tr>"
        )
    gf_table = (
        f"<p class='muted'>{gf.get('proposed_count', 0)} proposed &middot; "
        f"{gf.get('promoted_count', 0)} promoted &middot; "
        f"{gf.get('rejected_count', 0)} rejected ({gf.get('total_count', len(gf_items))} total)</p>"
        "<table><thead><tr><th>Opportunity</th><th>Status</th><th>Archetype</th>"
        "<th>Title</th><th>Campaign</th></tr></thead>"
        f"<tbody>{''.join(gf_rows)}</tbody></table>"
        if gf_rows
        else "<p class='muted'>No greenfield proposals recorded.</p>"
    )

    mc = report.get("meta_compounding") or {}
    mc_traj = str(mc.get("trajectory", "insufficient_history"))
    mc_tp = mc.get("throughput_delta_pct")
    mc_tp_str = f"{float(mc_tp):+.1f}%" if isinstance(mc_tp, (int, float)) else "n/a"
    mc_rw = mc.get("rework_delta_pct")
    mc_rw_str = f"{float(mc_rw):+.1f}%" if isinstance(mc_rw, (int, float)) else "n/a"
    mc_sc_phase = str(mc.get("s_curve_phase", "insufficient_history"))
    mc_wl = mc.get("wrights_law_slope_b")
    mc_wl_str = f"{float(mc_wl):.3f}" if isinstance(mc_wl, (int, float)) else "n/a"
    mc_fpar = mc.get("fpar_pct")
    mc_fpar_str = f"{float(mc_fpar):.1f}%" if isinstance(mc_fpar, (int, float)) else "n/a"
    mc_slr = mc.get("substrate_leverage_ratio")
    mc_slr_str = f"{float(mc_slr):.2f}" if isinstance(mc_slr, (int, float)) else "n/a"
    mc_pa = mc.get("portfolio_allocation")
    mc_pa_html = ""
    if isinstance(mc_pa, dict):
        jump_badge = (
            "<span class='badge warn'>s_curve_jump: yes</span>"
            if mc_pa.get("s_curve_jump_needed")
            else "<span class='badge'>s_curve_jump: no</span>"
        )
        mc_pa_html = (
            f"<p><strong>Portfolio Allocation:</strong> "
            f"<span class='badge'>exploit: {float(mc_pa.get('exploit_pct', 0.0)):.1f}%</span> "
            f"<span class='badge'>explore: {float(mc_pa.get('explore_pct', 0.0)):.1f}%</span> "
            f"<span class='badge'>compound: {float(mc_pa.get('compound_pct', 0.0)):.1f}%</span> "
            f"<span class='badge'>recommended: {esc(str(mc_pa.get('recommended_axis', 'exploit')))}</span> "
            f"{jump_badge}</p>"
        )
    mc_opp = mc.get("top_opportunity")
    mc_opp_cell = (
        f"<code>{esc(str(mc_opp.get('category', '')))}</code> — {esc(str(mc_opp.get('recommended_action', '')))}"
        if isinstance(mc_opp, dict) and mc_opp.get("category")
        else "<span class='muted'>None</span>"
    )
    meta_table = (
        f"<p><strong>Learning Curve:</strong> "
        f"<span class='badge'>s_curve: {esc(mc_sc_phase)}</span> "
        f"<span class='badge'>wrights_b: {esc(mc_wl_str)}</span> "
        f"<span class='badge'>fpar: {esc(mc_fpar_str)}</span> "
        f"<span class='badge'>substrate_leverage: {esc(mc_slr_str)}</span></p>"
        f"{mc_pa_html}"
        "<table><thead><tr><th>Trajectory</th><th>Verified Wins (Recent/Prior)</th>"
        "<th>48h Rework Rate</th><th>Knowledge Density</th><th>Top Opportunity</th></tr></thead>"
        f"<tbody><tr>"
        f"<td><span class='badge'>{esc(mc_traj)}</span></td>"
        f"<td>{mc.get('recent_verified_wins', 0)} / {mc.get('prior_verified_wins', 0)} ({esc(mc_tp_str)})</td>"
        f"<td>{float(mc.get('recent_rework_rate_pct', 0.0)):.1f}% ({esc(mc_rw_str)})</td>"
        f"<td>{float(mc.get('knowledge_density_per_campaign', 0.0)):.2f}/campaign</td>"
        f"<td>{mc_opp_cell}</td>"
        f"</tr></tbody></table>"
    )

    lens_rows = []
    for lens, info in audits.get("by_lens", {}).items():
        pct = max(0.0, min(100.0, float(info.get("coverage_pct", 0.0))))
        lens_rows.append(
            f"<tr>"
            f"<td><code>{esc(lens)}</code></td>"
            f"<td><div class='bar'><div class='fill' style='width:{pct:.1f}%'></div></div> {pct:.1f}%</td>"
            f"<td>{info['up_to_date_files']}/{info['total_tracked_files']}</td>"
            f"<td>{info['stale_or_deleted_files']}</td>"
            f"<td>{info['runs']}</td>"
            f"<td>v{info['max_lens_version']}</td>"
            f"</tr>"
        )
    lens_table = (
        "<table><thead><tr><th>Lens</th><th>Coverage</th><th>Up-to-Date</th><th>Stale</th><th>Runs</th><th>Version</th></tr></thead>"
        f"<tbody>{''.join(lens_rows)}</tbody></table>"
        if lens_rows
        else "<p class='muted'>No audit manifests recorded yet.</p>"
    )

    exp_blocks = []
    for exp in report.get("experiments", []):
        rid = esc(str(exp.get("run_id", "")))
        metric = esc(str(exp.get("metric", "")))
        direction = esc(str(exp.get("direction", "")))
        status_lbl = esc(str(exp.get("status", "active")))
        best = esc(str(exp.get("best_score")))
        lb_rows = []
        for isl in exp.get("islands_leaderboard", []):
            lb_rows.append(
                f"<tr><td><code>{esc(str(isl.get('island', '')))}</code></td>"
                f"<td>{esc(str(isl.get('best_score')))}</td>"
                f"<td>{esc(str(isl.get('iterations_count', 0)))}</td>"
                f"<td><code>{esc(str(isl.get('recommended_escalation', 'continue')))}</code></td></tr>"
            )
        inner = (
            "<table><thead><tr><th>Island</th><th>Best Score</th><th>Iterations</th><th>Escalation</th></tr></thead>"
            f"<tbody>{''.join(lb_rows)}</tbody></table>"
            if lb_rows
            else ""
        )
        exp_blocks.append(
            f"<div class='subcard'><h3><code>{rid}</code> <span class='badge'>{status_lbl}</span></h3>"
            f"<p>Metric: <code>{metric}</code> ({direction}) &middot; Best: <strong>{best}</strong></p>{inner}</div>"
        )
    exp_html = "".join(exp_blocks) if exp_blocks else "<p class='muted'>No experiment ledgers recorded.</p>"

    claim_rows = []
    for item in iq.get("top_claimable", []):
        claim_rows.append(
            f"<tr><td><code>{esc(str(item.get('priority') or '-'))}</code></td>"
            f"<td><code>{esc(str(item.get('lens') or '-'))}</code></td>"
            f"<td><code>{esc(str(item.get('queue_state') or ''))}</code></td>"
            f"<td><code>{esc(str(item.get('path') or ''))}</code></td></tr>"
        )
    issue_table = (
        "<table><thead><tr><th>Priority</th><th>Lens</th><th>State</th><th>Issue</th></tr></thead>"
        f"<tbody>{''.join(claim_rows)}</tbody></table>"
        if claim_rows
        else "<p class='muted'>No claimable issues in queue.</p>"
    )

    stale_items_html = ""
    if de["stale_items"]:
        lis = "".join(
            f"<li><code>{esc(s['id'])}[{s['dead_end_index']}]</code> "
            f"<span class='badge warn'>{esc(str(s.get('severity', 'warning')))}</span> "
            f"{esc(str(s.get('approach', '')))} — {esc(', '.join(s.get('reasons', [])))}</li>"
            for s in de["stale_items"]
        )
        stale_items_html = f"<ul>{lis}</ul>"
    else:
        stale_items_html = f"<p class='muted'>0 stale dead ends ({research['dead_ends_active']} active).</p>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mallet Report — {esc(Path(report['repo']).name)}</title>
<style>{_HTML_STYLES}</style>
</head>
<body>
  <h1>Mallet Repository Health Report</h1>
  <p class="muted">Repo: <code>{esc(report['repo'])}</code> &middot; Generated: <code>{esc(report['generated_at'])}</code></p>
  <div class="toolbar" role="region" aria-label="Mission Control filters">
    <input type="search" id="mallet-search" placeholder="Filter tables..." aria-label="Filter report tables">
    <div class="pill-group" role="group" aria-label="Filter campaigns by status">
      <button type="button" class="pill" data-campaign-filter="all" aria-pressed="true">All</button>
      <button type="button" class="pill" data-campaign-filter="active" aria-pressed="false">Active</button>
      <button type="button" class="pill" data-campaign-filter="completed" aria-pressed="false">Completed</button>
    </div>
    <button type="button" id="mallet-theme-toggle" class="theme-btn" aria-label="Toggle dark or light theme">Toggle Theme</button>
  </div>
  <div class="grid">
    <div class="card"><div class="label">Live Audited Files</div><div class="kpi">{audits['unique_covered_files']}/{audits['total_tracked_files']}</div></div>
    <div class="card"><div class="label">Open Issues</div><div class="kpi">{issues['open_count']}/{issues['max_open']}</div></div>
    <div class="card"><div class="label">Active Experiments</div><div class="kpi">{len(report['experiments'])}</div></div>
    <div class="card"><div class="label">Research Dead Ends</div><div class="kpi">{research['dead_ends_active']} ({de['stale_count']} stale)</div></div>
    <div class="card"><div class="label">Active Campaigns</div><div class="kpi">{camp.get('active_count', 0)}/{camp.get('total_count', 0)}</div></div>
    <div class="card"><div class="label">Milestone Velocity</div><div class="kpi">{vel.get('completed_milestones', 0)}/{vel.get('total_milestones', 0)} ({float(vel.get('milestone_completion_pct', 0.0)):.1f}%)</div></div>
    <div class="card"><div class="label">Greenfield Proposals</div><div class="kpi">{gf.get('total_count', 0)} ({gf.get('promoted_count', 0)} promoted)</div></div>
    <div class="card"><div class="label">Meta-Compounding</div><div class="kpi">{esc(mc_traj)}</div></div>
    <div class="card"><div class="label">Active Verifier Locks</div><div class="kpi">{locks['active_count']}</div></div>
  </div>
  <div class="section"><h2>Control Plane &amp; Campaigns</h2>{policy_html}{camp_table}</div>
  <div class="section"><h2>Greenfield Proposals</h2>{gf_table}</div>
  <div class="section"><h2>Meta-Compounding Acceleration</h2>{meta_table}</div>
  <div class="section"><h2>Per-Lens Coverage</h2>{lens_table}</div>
  <div class="section"><h2>Experiment Leaderboards</h2>{exp_html}</div>
  <div class="section"><h2>Multiplayer Issue Queue</h2>{issue_table}</div>
  <div class="section"><h2>Research Dead Ends</h2>{stale_items_html}</div>
  <script>{_HTML_SCRIPT}</script>
</body>
</html>
"""
