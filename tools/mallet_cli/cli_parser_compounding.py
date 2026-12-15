"""Compounding, greenfield, knowledge graph, playbook, evolution, and kickoff CLI subparser definitions."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Callable

from .greenfield import GREENFIELD_ARCHETYPES, VALID_PROPOSAL_STATUSES


def register_compounding_subparsers(
    subparsers: Any,
    *,
    add_common_state_args: Callable[..., None],
    add_snapshot_arg: Callable[..., None],
    add_ambition_args: Callable[..., None],
) -> None:
    """Register greenfield, meta, graph, playbook, loop, verify, evolve, resources, and kickoff subparsers."""
    # mallet greenfield
    p_gf = subparsers.add_parser(
        "greenfield",
        help="Discover, propose, promote, or reject orthogonal negative-space greenfield capabilities.",
    )
    gf_sub = p_gf.add_subparsers(dest="gf_cmd", required=True)

    p_gf_scan = gf_sub.add_parser("scan", help="Profile absent orthogonal workflow archetypes and negative-space opportunities.")
    add_snapshot_arg(p_gf_scan, default="head", help_text="Snapshot mode for repo profiling: head (default) or worktree.")
    add_common_state_args(p_gf_scan)

    p_gf_prop = gf_sub.add_parser("propose", help="Record a falsifiable greenfield proposal with validation spike and kill criteria.")
    p_gf_prop.add_argument("--opportunity-id", "--id", dest="opportunity_id", required=True, help="Short slug ID (e.g. gf-token-roi-ledger).")
    p_gf_prop.add_argument("--title", required=True, help="Concise proposal title.")
    p_gf_prop.add_argument("--archetype", choices=GREENFIELD_ARCHETYPES, required=True, help="Orthogonal greenfield archetype.")
    p_gf_prop.add_argument("--why-absent", required=True, help="Why existing lenses and autocritique cannot discover this capability.")
    p_gf_prop.add_argument("--orthogonal-to", required=True, help="Contrast with existing lenses/campaigns.")
    p_gf_prop.add_argument("--value-hypothesis", "--hypothesis", dest="value_hypothesis", required=True, help="Quantified user value hypothesis.")
    p_gf_prop.add_argument("--validation-spike", "--spike", dest="validation_spike", required=True, help="Bounded 1-PR falsifiable prototype and success oracle.")
    p_gf_prop.add_argument("--kill-criteria", required=True, help="Explicit condition to reject and log as a research dead end.")
    p_gf_prop.add_argument("--lenses", "--lens", dest="lenses", nargs="+", default=None, help="Optional target lenses for promotion.")
    add_common_state_args(p_gf_prop)

    p_gf_ls = gf_sub.add_parser("list", help="List greenfield proposals with optional lifecycle status filter.")
    p_gf_ls.add_argument("--status", choices=VALID_PROPOSAL_STATUSES, default=None)
    add_common_state_args(p_gf_ls)

    p_gf_prom = gf_sub.add_parser("promote", help="Promote a greenfield proposal into a breakthrough/repo campaign.")
    p_gf_prom.add_argument("--opportunity-id", "--id", dest="opportunity_id", required=True, help="Greenfield proposal ID to promote.")
    p_gf_prom.add_argument("--campaign-id", default=None, help="Optional target campaign ID.")
    add_common_state_args(p_gf_prom)

    p_gf_rej = gf_sub.add_parser("reject", help="Reject a greenfield proposal and log a dead end in .mallet/research/.")
    p_gf_rej.add_argument("--opportunity-id", "--id", dest="opportunity_id", required=True, help="Greenfield proposal ID to reject.")
    p_gf_rej.add_argument("--reason", required=True, help="Concrete rejection rationale.")
    add_common_state_args(p_gf_rej)

    # mallet meta
    p_meta = subparsers.add_parser(
        "meta",
        help="Measure second-order improvement acceleration (d2Q/dt2), rework rate, and compounding leverage.",
    )
    meta_sub = p_meta.add_subparsers(dest="meta_cmd", required=True)

    p_meta_meas = meta_sub.add_parser(
        "measure",
        help="Compute rolling-window verified throughput, rework rate, knowledge density, and S-curve trajectory.",
    )
    p_meta_meas.add_argument(
        "--window-commits",
        type=int,
        default=20,
        help="Commits per rolling comparison window (default: 20).",
    )
    p_meta_meas.add_argument(
        "--rework-window-hours",
        type=float,
        default=48.0,
        help="Hours within which same-file fix/revert commits count as rework (default: 48).",
    )
    add_common_state_args(p_meta_meas)

    p_meta_rec = meta_sub.add_parser(
        "record",
        help="Append an empirical campaign/milestone telemetry event to meta/telemetry.jsonl.",
    )
    p_meta_rec.add_argument("--campaign-id", required=True, help="Campaign ID for this telemetry event.")
    p_meta_rec.add_argument("--lens", required=True, help="Mallet lens executed.")
    p_meta_rec.add_argument(
        "--verified-win",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Whether the iteration produced a verified win (default: true).",
    )
    p_meta_rec.add_argument(
        "--first-pass",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Whether the iteration passed verification on the first attempt (default: true).",
    )
    p_meta_rec.add_argument("--wall-clock-sec", type=float, default=None, help="Wall-clock duration in seconds.")
    p_meta_rec.add_argument("--verify-sec", type=float, default=None, help="Verification command duration in seconds.")
    p_meta_rec.add_argument("--attempts", type=int, default=1, help="Number of attempts required (default: 1).")
    p_meta_rec.add_argument("--rework", action="store_true", default=False, help="Mark as rework within 48h.")
    p_meta_rec.add_argument("--tokens-used", type=int, default=None, help="Optional token count used.")
    p_meta_rec.add_argument(
        "--substrate-hit",
        dest="substrate_hits",
        action="append",
        default=None,
        help="Reusable substrate artifact hit (research/lock/oracle/skill, repeatable).",
    )
    p_meta_rec.add_argument("--milestone-index", type=int, default=None, help="Optional zero-based milestone index.")
    p_meta_rec.add_argument("--outcome", choices=("verified_win", "abstained_negative", "measurement_only", "failed"), default=None, help="Optional structured iteration outcome.")
    p_meta_rec.add_argument("--review-revisions", type=int, default=None, help="Optional number of review revisions.")
    p_meta_rec.add_argument("--ci-attempts", type=int, default=None, help="Optional number of CI attempts.")
    p_meta_rec.add_argument("--notes", default="", help="Optional short notes.")
    add_common_state_args(p_meta_rec)

    p_meta_cmp = meta_sub.add_parser(
        "compare",
        help="Compare rolling compounding windows anchored at before_ref vs. after_ref.",
    )
    p_meta_cmp.add_argument("--before", dest="before_ref", required=True, help="Baseline git ref (commit/tag/branch).")
    p_meta_cmp.add_argument("--after", dest="after_ref", default="HEAD", help="Comparison git ref (default: HEAD).")
    p_meta_cmp.add_argument(
        "--window-commits",
        type=int,
        default=20,
        help="Commits per comparison window (default: 20).",
    )
    p_meta_cmp.add_argument(
        "--rework-window-hours",
        type=float,
        default=48.0,
        help="Hours within which same-file fix/revert commits count as rework (default: 48).",
    )
    add_common_state_args(p_meta_cmp)

    p_meta_distill = meta_sub.add_parser(
        "distill-failures",
        help="Distill git reverts, failed experiments, and research dead ends into meta/episodic.jsonl.",
    )
    p_meta_distill.add_argument(
        "--limit-commits",
        type=int,
        default=100,
        help="Maximum recent commits to scan for revert/fixup episodes (default: 100).",
    )
    add_common_state_args(p_meta_distill)

    p_meta_alloc = meta_sub.add_parser(
        "allocate",
        help="Compute closed-loop 3-axis (exploit/explore/compound) portfolio allocation and S-curve jump protocol.",
    )
    add_ambition_args(
        p_meta_alloc,
        ambition_help="Optional ambition tier override (conservative|standard|high|moonshot).",
        strategy_help="Optional strategy profile override (balanced|speed|hardening|modernize|cost).",
    )
    add_common_state_args(p_meta_alloc)

    # mallet graph
    p_graph = subparsers.add_parser(
        "graph",
        help="Build and query the repository symbol/import knowledge graph and CoALA context slices.",
    )
    graph_sub = p_graph.add_subparsers(dest="graph_cmd", required=True)

    p_graph_build = graph_sub.add_parser(
        "build",
        help="Index tracked source/test files, imports, symbols, and reverse-dependency edges.",
    )
    add_common_state_args(p_graph_build)

    p_graph_impact = graph_sub.add_parser(
        "impact",
        help="Compute reverse-dependency impact, impacted tests, and suggested contract rules.",
    )
    p_graph_impact.add_argument(
        "--files",
        nargs="+",
        required=True,
        help="Seed repo-relative file path(s) to analyze impact for.",
    )
    p_graph_impact.add_argument(
        "--max-depth",
        type=int,
        default=3,
        help="Maximum reverse-dependency traversal depth (default: 3).",
    )
    add_common_state_args(p_graph_impact)

    p_graph_ctx = graph_sub.add_parser(
        "context",
        help="Pack a minimal CoALA working-memory slice (1-hop imports, importers, episodic warnings).",
    )
    p_graph_ctx.add_argument(
        "--target",
        required=True,
        help="Target repo-relative file path to pack context for.",
    )
    p_graph_ctx.add_argument(
        "--budget-lines",
        type=int,
        default=200,
        help="Maximum line budget for packed context slices (default: 200).",
    )
    p_graph_ctx.add_argument("--exclude-split", default=None, help="Exclude held-out split paths (e.g. my-split:test).")
    add_common_state_args(p_graph_ctx)

    # mallet playbook
    p_pb = subparsers.add_parser(
        "playbook",
        help="Manage executable procedural playbooks, self-tests, GSE pruning, and regex oracles.",
    )
    pb_sub = p_pb.add_subparsers(dest="playbook_cmd", required=True)

    p_pb_add = pb_sub.add_parser("add", help="Register an executable procedural playbook.")
    p_pb_add.add_argument("--id", "--playbook-id", dest="playbook_id", required=True, help="Playbook slug ID.")
    p_pb_add.add_argument("--title", required=True, help="Concise playbook title.")
    p_pb_add.add_argument("--command", dest="playbook_command", required=True, help="Shell command executed by this playbook.")
    p_pb_add.add_argument("--applies-to", nargs="+", default=None, help="File glob(s) this playbook applies to.")
    p_pb_add.add_argument("--composes", nargs="+", default=None, help="Prerequisite playbook ID(s) to verify first.")
    p_pb_add.add_argument("--description", default="", help="Optional playbook description.")
    p_pb_add.add_argument("--self-test-cmd", default=None, help="Optional verification self-test command.")
    add_common_state_args(p_pb_add)

    p_pb_ls = pb_sub.add_parser("list", help="List registered procedural playbooks.")
    p_pb_ls.add_argument("--status", choices=("active", "retired"), default=None, help="Optional status filter.")
    p_pb_ls.add_argument("--path", default=None, help="Optional repo-relative path to match against applies_to.")
    add_common_state_args(p_pb_ls)

    p_pb_run = pb_sub.add_parser("run", help="Execute a playbook and record pass/fail telemetry.")
    p_pb_run.add_argument("--id", "--playbook-id", dest="playbook_id", required=True, help="Playbook slug ID.")
    p_pb_run.add_argument("--timeout", type=int, default=120, help="Command timeout in seconds (default: 120).")
    add_common_state_args(p_pb_run)

    p_pb_ver = pb_sub.add_parser("verify", help="Verify one or all active playbooks (resolving composes[]).")
    p_pb_ver.add_argument("--id", "--playbook-id", dest="playbook_id", default=None, help="Optional playbook ID.")
    p_pb_ver.add_argument("--timeout", type=int, default=120, help="Per-playbook timeout in seconds (default: 120).")
    add_common_state_args(p_pb_ver)

    p_pb_prune = pb_sub.add_parser("prune", help="Identify or retire high-failure, duplicate, or stale playbooks.")
    p_pb_prune.add_argument("--max-failure-rate", type=float, default=0.5, help="Failure-rate threshold (default: 0.5).")
    p_pb_prune.add_argument("--min-uses", type=int, default=3, help="Minimum uses before failure-rate pruning (default: 3).")
    p_pb_prune.add_argument("--stale-days", type=int, default=90, help="Unused age threshold in days (default: 90).")
    p_pb_prune.add_argument("--apply", action="store_true", default=False, help="Retire flagged playbooks (default: dry-run).")
    add_common_state_args(p_pb_prune)

    p_pb_ora = pb_sub.add_parser("scaffold-oracle", help="Generate a zero-dep Python regex oracle and register it.")
    p_pb_ora.add_argument("--id", "--oracle-id", dest="oracle_id", required=True, help="Oracle playbook slug ID.")
    p_pb_ora.add_argument("--title", required=True, help="Concise oracle title.")
    p_pb_ora.add_argument("--pattern", required=True, help="Forbidden regex pattern to flag.")
    p_pb_ora.add_argument("--applies-to", nargs="+", required=True, help="File glob(s) scanned by this oracle.")
    p_pb_ora.add_argument("--message", default="", help="Optional remediation message.")
    add_common_state_args(p_pb_ora)

    # mallet loop
    p_loop = subparsers.add_parser(
        "loop",
        help="Profile inner-loop verification latency and identify critical-path bottlenecks.",
    )
    loop_sub = p_loop.add_subparsers(dest="loop_cmd", required=True)

    p_loop_prof = loop_sub.add_parser(
        "profile",
        help="Benchmark verification commands across repeated runs and report p50/p95 bottlenecks.",
    )
    p_loop_prof.add_argument(
        "--command",
        dest="profile_commands",
        action="append",
        default=None,
        help="Verification command to benchmark (repeatable; auto-detects active playbooks/locks if omitted).",
    )
    p_loop_prof.add_argument("--runs", type=int, default=3, help="Runs per command (default: 3).")
    p_loop_prof.add_argument("--timeout", type=int, default=120, help="Per-run timeout in seconds (default: 120).")
    add_common_state_args(p_loop_prof)

    # mallet verify
    p_ver = subparsers.add_parser(
        "verify",
        help="Run fast graph-impact-selected tests, matching playbooks, and verifier locks for changed files.",
    )
    p_ver.add_argument("--changed", action="store_true", default=False, help="Verify files changed vs. --base-ref (default).")
    p_ver.add_argument("--files", nargs="+", default=None, help="Explicit repo-relative file path(s) to verify.")
    p_ver.add_argument("--base-ref", default="HEAD", help="Git ref to diff against when --files is omitted (default: HEAD).")
    p_ver.add_argument("--max-depth", type=int, default=3, help="Reverse-dependency graph depth (default: 3).")
    p_ver.add_argument("--no-playbooks", action="store_true", default=False, help="Skip matching procedural playbooks.")
    p_ver.add_argument("--no-locks", action="store_true", default=False, help="Skip verifier lockfile checks.")
    p_ver.add_argument("--dry-run", action="store_true", default=False, help="Preview selected tests/playbooks without running.")
    p_ver.add_argument("--timeout", type=int, default=120, help="Per-step timeout in seconds (default: 120).")
    add_common_state_args(p_ver)

    # mallet evolve
    p_ev = subparsers.add_parser(
        "evolve",
        help="Run GEPA/DGM verifier-locked 3D Pareto evolution over harness prompts, configs, or skills.",
    )
    ev_sub = p_ev.add_subparsers(dest="evolve_cmd", required=True)

    p_ev_init = ev_sub.add_parser("init", help="Initialize a new Pareto evolution archive.")
    p_ev_init.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    p_ev_init.add_argument("--target", "--target-artifact", dest="target_artifact", required=True, help="Target artifact path or identifier.")
    p_ev_init.add_argument("--evaluator-lock", default=None, help="Optional verifier lock ID/path enforced before recording/promoting.")
    p_ev_init.add_argument("--description", default="", help="Optional archive description.")
    add_common_state_args(p_ev_init)

    p_ev_rec = ev_sub.add_parser("record", help="Record an evaluated candidate and recompute the 3D Pareto frontier.")
    p_ev_rec.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    p_ev_rec.add_argument("--candidate-id", required=True, help="Unique candidate ID.")
    p_ev_rec.add_argument("--parent-id", default=None, help="Optional parent candidate ID.")
    p_ev_rec.add_argument("--quality", type=float, required=True, help="Quality objective score (higher is better).")
    p_ev_rec.add_argument("--efficiency", type=float, required=True, help="Efficiency objective score (higher is better).")
    p_ev_rec.add_argument("--safety", type=float, required=True, help="Safety objective score (higher is better).")
    p_ev_rec.add_argument("--hypothesis", "--mutation-hypothesis", dest="mutation_hypothesis", default="", help="Mutation hypothesis tested.")
    p_ev_rec.add_argument("--failure-trace", default="", help="Optional failure trace for GEPA reflection.")
    p_ev_rec.add_argument("--artifact-ref", default="", help="Optional commit/branch/file ref for this candidate.")
    p_ev_rec.add_argument("--no-check-lock", action="store_true", default=False, help="Skip evaluator_lock check.")
    add_common_state_args(p_ev_rec)

    p_ev_fr = ev_sub.add_parser("frontier", help="Inspect the current 3D Pareto frontier and headroom hint.")
    p_ev_fr.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    add_common_state_args(p_ev_fr)

    p_ev_ref = ev_sub.add_parser("reflect", help="Run GEPA trace reflection over dominated/weak candidates.")
    p_ev_ref.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    add_common_state_args(p_ev_ref)

    p_ev_prom = ev_sub.add_parser("promote", help="Promote a Pareto-frontier candidate (fails on dominated unless --force).")
    p_ev_prom.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    p_ev_prom.add_argument("--candidate-id", required=True, help="Candidate ID to promote.")
    p_ev_prom.add_argument("--reason", default="", help="Promotion rationale.")
    p_ev_prom.add_argument("--force", action="store_true", default=False, help="Allow promoting a dominated candidate.")
    p_ev_prom.add_argument("--no-check-lock", action="store_true", default=False, help="Skip evaluator_lock check.")
    add_common_state_args(p_ev_prom)

    # mallet resources
    p_rsc = subparsers.add_parser(
        "resources",
        help="Browse, inspect, and match cross-domain exemplar resource packs and critique rubrics.",
    )
    rsc_sub = p_rsc.add_subparsers(dest="resources_cmd", required=True)

    p_rsc_list = rsc_sub.add_parser("list", help="List curated cross-domain exemplar resource packs.")
    p_rsc_list.add_argument("--domain", default=None, help="Optional domain filter.")
    add_common_state_args(p_rsc_list, include_repo=False, include_state_dir=False)

    p_rsc_match = rsc_sub.add_parser("match", help="Detect repository features and rank matching exemplar resource packs.")
    add_common_state_args(p_rsc_match)

    p_rsc_show = rsc_sub.add_parser("show", help="Show full exemplars, visual-first guidance, and critique rubric for a pack.")
    p_rsc_show.add_argument("--pack-id", "--id", dest="pack_id", required=True, help="Resource pack ID (e.g. readme-and-docs).")
    add_common_state_args(p_rsc_show, include_repo=False, include_state_dir=False)

    # mallet kickoff
    p_kick = subparsers.add_parser(
        "kickoff",
        help="One-command onboarding: init, doctor, graph build, resource match, autocritique, portfolio, and next action.",
    )
    add_ambition_args(
        p_kick,
        ambition_help="Optional ambition tier override (conservative|standard|high|moonshot).",
        strategy_help="Optional strategy profile override (balanced|speed|hardening|modernize|cost).",
    )
    add_snapshot_arg(p_kick, default="head", help_text="Snapshot mode for repo profiling: head (default) or worktree.")
    p_kick.add_argument(
        "--goal-template",
        default=None,
        help="Optional built-in Goal Contract template ID to initialize during kickoff (e.g. sub-700-loc).",
    )
    add_common_state_args(p_kick)

    # mallet pulse
    p_pulse = subparsers.add_parser(
        "pulse",
        help="Compute a compact thin-orchestrator goal-loop pulse with portfolio allocation and worker hysteresis.",
    )
    add_ambition_args(
        p_pulse,
        ambition_help="Optional ambition tier override (conservative|standard|high|moonshot).",
        strategy_help="Optional strategy profile override (balanced|speed|hardening|modernize|cost).",
    )
    p_pulse.add_argument(
        "--max-active-workers",
        type=int,
        default=4,
        help="Maximum concurrent active workers before hysteresis caps spawning (default: 4).",
    )
    add_common_state_args(p_pulse)

    # mallet roster
    p_roster = subparsers.add_parser(
        "roster",
        help="Manage the elastic worker roster (register, heartbeat, list, retire).",
    )
    roster_sub = p_roster.add_subparsers(dest="roster_cmd", required=True)

    p_ros_reg = roster_sub.add_parser("register", help="Register a worker in the elastic orchestrator roster.")
    p_ros_reg.add_argument("--worker-id", required=True, help="Unique worker identifier.")
    p_ros_reg.add_argument(
        "--role",
        required=True,
        choices=("implementer", "verifier-reviewer", "autocritique-scout", "researcher", "compounding-eng"),
        help="Worker role.",
    )
    p_ros_reg.add_argument("--objective-area", required=True, help="Bounded objective area owned by this worker.")
    p_ros_reg.add_argument(
        "--assigned-path",
        action="append",
        dest="assigned_paths",
        default=[],
        help="Disjoint file/directory path owned by this worker (repeatable).",
    )
    p_ros_reg.add_argument(
        "--metric-watch",
        default="verified_wins",
        help="Metric watched for marginal-utility hysteresis (default: verified_wins).",
    )
    p_ros_reg.add_argument(
        "--retirement-threshold",
        type=int,
        default=3,
        help="Consecutive stalled heartbeats before recommending retirement (default: 3).",
    )
    p_ros_reg.add_argument("--campaign-id", default="", help="Optional campaign ID owned by this worker.")
    p_ros_reg.add_argument("--milestone-index", type=int, default=None, help="Optional zero-based campaign milestone index.")
    add_common_state_args(p_ros_reg)

    p_ros_hb = roster_sub.add_parser("heartbeat", help="Record a worker heartbeat and update hysteresis stall counter.")
    p_ros_hb.add_argument("--worker-id", required=True, help="Unique worker identifier.")
    p_ros_hb.add_argument(
        "--progress",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Whether the worker made verified progress on this heartbeat (--progress / --no-progress).",
    )
    p_ros_hb.add_argument("--metric-delta", type=float, default=None, help="Optional signed metric delta.")
    p_ros_hb.add_argument("--summary", default="", help="Compact summary envelope for this heartbeat.")
    p_ros_hb.add_argument("--artifact-digest", default="", help="Optional artifact SHA-256 digest for auto-enqueued review.")
    add_common_state_args(p_ros_hb)

    p_ros_list = roster_sub.add_parser("list", help="List registered workers in the elastic roster.")
    p_ros_list.add_argument(
        "--status",
        choices=("active", "retired"),
        default=None,
        help="Optional status filter (active|retired).",
    )
    add_common_state_args(p_ros_list)

    p_ros_ret = roster_sub.add_parser("retire", help="Retire an active worker from the elastic roster.")
    p_ros_ret.add_argument("--worker-id", required=True, help="Unique worker identifier.")
    p_ros_ret.add_argument("--reason", default="", help="Retirement rationale.")
    add_common_state_args(p_ros_ret)

    p_ros_rq = roster_sub.add_parser("review-queue", help="List persistent digest-bound reviews in the review queue.")
    p_ros_rq.add_argument(
        "--status",
        choices=("pending", "in_review", "approved", "changes_requested"),
        default=None,
        help="Optional review status filter.",
    )
    p_ros_rq.add_argument(
        "--current-only",
        action="store_true",
        default=False,
        help="Return only the latest non-superseded review per (worker_id, assigned_paths).",
    )
    add_common_state_args(p_ros_rq)

    p_ros_rc = roster_sub.add_parser("review-claim", help="Claim a pending review for an independent verifier-reviewer.")
    p_ros_rc.add_argument("--review-id", required=True, help="Review ID to claim.")
    p_ros_rc.add_argument("--reviewer-id", required=True, help="Reviewer worker identifier.")
    add_common_state_args(p_ros_rc)

    p_ros_rv = roster_sub.add_parser("review-verdict", help="Record an approved or changes_requested verdict on a review.")
    p_ros_rv.add_argument("--review-id", required=True, help="Review ID to record verdict for.")
    p_ros_rv.add_argument("--reviewer-id", required=True, help="Reviewer worker identifier.")
    p_ros_rv.add_argument("--verdict", choices=("approved", "changes_requested"), required=True)
    p_ros_rv.add_argument("--artifact-digest", default="", help="Optional artifact SHA-256 digest to verify.")
    p_ros_rv.add_argument("--notes", default="", help="Optional concise review notes.")
    p_ros_rv.add_argument("--execution-scope", default="", help="Optional execution scope (e.g. synthetic, offline, release).")
    p_ros_rv.add_argument("--static-verdict", choices=("", "safe", "unsafe"), default="", help="Optional static verdict (safe|unsafe).")
    p_ros_rv.add_argument("--receipt-digest", default="", help="Optional execution receipt command digest.")
    p_ros_rv.add_argument("--row-count", type=int, default=None, help="Optional execution receipt row count.")
    add_common_state_args(p_ros_rv)

    # mallet goal
    p_goal = subparsers.add_parser(
        "goal",
        help="Manage machine-checked Goal Contracts for continuous orchestrator goal loops.",
    )
    goal_sub = p_goal.add_subparsers(dest="goal_cmd", required=True)

    p_goal_set = goal_sub.add_parser("set", help="Create or replace the active Goal Contract.")
    p_goal_set.add_argument("--goal-id", required=True, help="Unique goal identifier (^[a-z0-9][a-z0-9_-]{1,63}$).")
    p_goal_set.add_argument("--objective", required=True, help="High-level objective statement.")
    p_goal_set.add_argument(
        "--criterion",
        action="append",
        dest="criteria",
        required=True,
        help="Machine-checked criterion formatted as 'ID::DESCRIPTION::CHECK_CMD' (repeatable).",
    )
    p_goal_set.add_argument("--max-cycles", type=int, default=20, help="Maximum goal-loop cycles (default: 20).")
    p_goal_set.add_argument(
        "--max-stalled-cycles",
        type=int,
        default=3,
        help="Maximum consecutive stalled cycles before plateau stop (default: 3).",
    )
    add_common_state_args(p_goal_set)

    p_goal_st = goal_sub.add_parser("status", help="Inspect the current Goal Contract status.")
    add_common_state_args(p_goal_st)

    p_goal_chk = goal_sub.add_parser("check", help="Evaluate all Goal Contract check_cmd predicates.")
    p_goal_chk.add_argument(
        "--advance-cycle",
        action="store_true",
        default=False,
        help="Increment cycles_completed and update stalled_cycles counter.",
    )
    p_goal_chk.add_argument(
        "--progress",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Record whether this cycle made verified progress (--progress / --no-progress).",
    )
    p_goal_chk.add_argument(
        "--timeout",
        type=int,
        default=60,
        help="Per-criterion shell check timeout in seconds (default: 60).",
    )
    p_goal_chk.add_argument(
        "--require-satisfied",
        action="store_true",
        default=False,
        help="Exit with status code 1 unless goal status is 'satisfied'.",
    )
    add_common_state_args(p_goal_chk)

    p_goal_cls = goal_sub.add_parser("close", help="Close the active Goal Contract.")
    p_goal_cls.add_argument("--reason", default="", help="Closure rationale.")
    add_common_state_args(p_goal_cls)

    p_goal_pause = goal_sub.add_parser("pause", help="Pause an active Goal Contract while preserving progress.")
    p_goal_pause.add_argument("--reason", default="paused", help="Pause rationale.")
    add_common_state_args(p_goal_pause)

    p_goal_resume = goal_sub.add_parser("resume", help="Resume a paused Goal Contract if cycle budget remains.")
    add_common_state_args(p_goal_resume)

    p_goal_amend = goal_sub.add_parser("amend", help="Strengthen-only amend an active or paused Goal Contract.")
    p_goal_amend.add_argument(
        "--criterion",
        action="append",
        dest="criteria",
        default=[],
        help="Additional criterion 'ID::DESCRIPTION::CHECK_CMD' (repeatable).",
    )
    p_goal_amend.add_argument("--max-cycles", type=int, default=None, help="Optionally raise max_cycles (cannot shrink).")
    add_common_state_args(p_goal_amend)

    p_goal_tpl = goal_sub.add_parser("template", help="List or apply reusable Goal Contract templates.")
    goal_tpl_sub = p_goal_tpl.add_subparsers(dest="goal_template_cmd", required=True)

    p_goal_tpl_list = goal_tpl_sub.add_parser("list", help="List built-in Goal Contract templates.")
    add_common_state_args(p_goal_tpl_list)

    p_goal_tpl_apply = goal_tpl_sub.add_parser("apply", help="Apply a built-in Goal Contract template.")
    p_goal_tpl_apply.add_argument("--template", required=True, help="Goal template ID (see 'mallet goal template list').")
    p_goal_tpl_apply.add_argument("--goal-id", default=None, help="Optional custom goal ID override.")
    p_goal_tpl_apply.add_argument("--max-cycles", type=int, default=6, help="Maximum goal-loop cycles (default: 6).")
    p_goal_tpl_apply.add_argument(
        "--max-stalled-cycles",
        type=int,
        default=3,
        help="Maximum consecutive stalled cycles before plateau stop (default: 3).",
    )
    add_common_state_args(p_goal_tpl_apply)

    p_goal_hist = goal_sub.add_parser("history", help="Show append-only Goal Contract lifecycle history.")
    p_goal_hist.add_argument("--limit", type=int, default=20, help="Maximum history events to display (default: 20).")
    add_common_state_args(p_goal_hist)

    p_goal_step = goal_sub.add_parser("step", help="Plan one thin-orchestrator goal-loop tick in a single compact call.")
    p_goal_step.add_argument(
        "--check",
        action="store_true",
        default=False,
        help="Evaluate goal check_cmd predicates before planning the turn.",
    )
    p_goal_step.add_argument(
        "--advance-cycle",
        action="store_true",
        default=False,
        help="Advance goal cycle counter when --check is set.",
    )
    p_goal_step.add_argument(
        "--progress",
        action="store_true",
        default=False,
        help="Explicitly mark this cycle as having verified progress (resets stalled_cycles).",
    )
    p_goal_step.add_argument(
        "--max-workers",
        type=int,
        default=4,
        help="Maximum concurrent active workers (default: 4).",
    )
    add_common_state_args(p_goal_step)

    # mallet dashboard
    p_dash = subparsers.add_parser(
        "dashboard",
        help="Generate a self-contained, zero-CDN, WCAG-accessible Mission Control HTML dashboard or Markdown step summary.",
    )
    p_dash.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output HTML file path (default: <state-dir>/dashboard.html).",
    )
    p_dash.add_argument(
        "--markdown-output",
        type=Path,
        default=None,
        help="Optional output Markdown file path when --format markdown is used.",
    )
    add_common_state_args(p_dash, format_choices=("text", "json", "markdown"))

    # mallet plan (pure-planning ticket creation mode)
    p_plan = subparsers.add_parser(
        "plan",
        help="Pure-planning ticket mode: detect trackers, synthesize deduplicated ticket plans, and publish safely.",
    )
    plan_sub = p_plan.add_subparsers(dest="plan_cmd", required=True)
    _tracker_choices = ("auto", "github", "linear", "papertiger", "jira", "local-json", "custom")

    p_plan_det = plan_sub.add_parser("detect", help="Detect available issue trackers in the target repository.")
    add_common_state_args(p_plan_det)

    p_plan_gen = plan_sub.add_parser("generate", help="Generate a deduplicated, zero-edit ticket plan.")
    p_plan_gen.add_argument("--lens", dest="lenses", action="append", default=[], help="Audit lens to plan for (repeatable).")
    p_plan_gen.add_argument("--paths", dest="paths", action="append", default=[], help="Optional repo-relative path filter (repeatable).")
    p_plan_gen.add_argument("--ambition", default="high", help="Ambition tier (default: high).")
    p_plan_gen.add_argument("--max-tickets", type=int, default=5, help="Maximum tickets to synthesize (default: 5).")
    p_plan_gen.add_argument("--tracker", choices=_tracker_choices, default="auto", help="Target tracker adapter (default: auto).")
    p_plan_gen.add_argument("--snapshot", choices=("head", "worktree"), default="head", help="Git snapshot mode (default: head).")
    add_common_state_args(p_plan_gen, format_choices=("text", "json", "markdown"))

    p_plan_pub = plan_sub.add_parser("publish", help="Dry-run or apply-publish tickets from a saved plan.")
    p_plan_pub.add_argument("--plan-id", required=True, help="Saved ticket plan ID to publish.")
    p_plan_pub.add_argument("--tracker", choices=_tracker_choices, default=None, help="Optional tracker adapter override.")
    pub_grp = p_plan_pub.add_mutually_exclusive_group()
    pub_grp.add_argument("--dry-run", action="store_true", default=False, help="Preview formatted payloads without writing (default).")
    pub_grp.add_argument("--apply", action="store_true", default=False, help="Publish draft tickets idempotently.")
    add_common_state_args(p_plan_pub)

    p_plan_lst = plan_sub.add_parser("list", help="List saved ticket plans.")
    add_common_state_args(p_plan_lst)

    from .code_golf import register_golf_subparser
    from .eval_cli import register_eval_subparser

    register_golf_subparser(subparsers)
    register_eval_subparser(subparsers, add_common_state_args)
