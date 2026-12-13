"""Argument parser definition for the mallet CLI."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import __version__
from .ambition_policy import VALID_STRATEGIES
from .campaign import (
    VALID_BLAST_RADII,
    VALID_CAMPAIGN_STATUSES,
    VALID_IMPACT_TIERS,
    VALID_MILESTONE_STATUSES,
)
from .experiment_ledger import VALID_DIRECTIONS, VALID_ITERATION_STATUSES
from .git_audit import VALID_SNAPSHOTS
from .greenfield import GREENFIELD_ARCHETYPES, VALID_PROPOSAL_STATUSES
from .next_action import VALID_AMBITIONS, VALID_NEXT_MODES
from .research_dedup import VALID_DEAD_END_STATUSES, VALID_STATUSES


def _add_common_state_args(
    p: argparse.ArgumentParser,
    include_repo: bool = True,
    *,
    include_state_dir: bool = True,
    format_choices: tuple[str, ...] = ("text", "json"),
    format_default: str = "text",
) -> None:
    if include_repo:
        p.add_argument("--repo", type=Path, default=None, help="Target repository path (default: cwd).")
    if include_state_dir:
        p.add_argument(
            "--state-dir",
            type=Path,
            default=None,
            help="External mallet state directory (overrides MALLET_STATE_DIR and <repo>/.mallet).",
        )
    p.add_argument("--format", choices=format_choices, default=format_default)


def _add_snapshot_arg(
    p: argparse.ArgumentParser,
    *,
    default: str | None = None,
    help_text: str = "Evaluate against HEAD (default) or on-disk worktree.",
) -> None:
    p.add_argument("--snapshot", choices=VALID_SNAPSHOTS, default=default, help=help_text)


def _add_scope_args(
    p: argparse.ArgumentParser,
    *,
    path_dest: str | None = "paths",
    path_default: list[str] | None = None,
    include_owner: bool = True,
    path_help: str = "Subtree prefix or glob (repeatable).",
    owner_help: str = "CODEOWNERS handle (e.g. @org/team) to scope files (repeatable).",
) -> None:
    path_kwargs: dict[str, object] = {"action": "append", "default": path_default, "help": path_help}
    if path_dest is not None:
        path_kwargs["dest"] = path_dest
    p.add_argument("--path", **path_kwargs)  # type: ignore[arg-type]
    if include_owner:
        p.add_argument("--owner", dest="owners", action="append", default=None, help=owner_help)


def _add_ambition_args(
    p: argparse.ArgumentParser,
    *,
    ambition_help: str = "Ambition tier preset (conservative|standard|high|moonshot).",
    strategy_help: str = "Orthogonal strategy profile (balanced|speed|hardening|modernize|cost).",
) -> None:
    p.add_argument("--ambition", choices=VALID_AMBITIONS, default=None, help=ambition_help)
    p.add_argument("--strategy", choices=VALID_STRATEGIES, default=None, help=strategy_help)


def _add_forge_prs_args(
    p: argparse.ArgumentParser,
    *,
    include_forge: bool = True,
    include_prs: bool = True,
) -> None:
    if include_forge:
        p.add_argument("--forge-json", type=Path, default=None, help="JSON snapshot of live forge issues (`gh issue list --json`).")
    if include_prs:
        p.add_argument("--prs-json", type=Path, default=None, help="JSON snapshot of live open PRs (`gh pr list --json`).")


def _parse_bool_flag(val: str) -> bool:
    low = val.strip().lower()
    if low in ("true", "1", "yes", "on"):
        return True
    if low in ("false", "0", "no", "off"):
        return False
    raise argparse.ArgumentTypeError(f"Expected true|false, got {val!r}")


_POLICY_BOOL_KNOBS: tuple[tuple[str, str], ...] = (
    ("--require-campaign", "Force campaign/autocritique before file scans (true|false)."),
    ("--require-quantified-north-star", "Require numeric/comparative/zero north_star in campaign init (true|false)."),
    ("--allow-breaking-refactor", "Allow breaking architectural refactors in autocritique (true|false)."),
    ("--allow-public-api-break", "Allow public API breaking changes (true|false)."),
    ("--allow-schema-migration", "Allow DB/schema migrations (true|false)."),
    ("--allow-new-dependencies", "Allow introducing new third-party dependencies (true|false)."),
    ("--allow-greenfield", "Allow orthogonal greenfield discovery routing (true|false)."),
)

_POLICY_INT_KNOBS: tuple[tuple[str, str], ...] = (
    ("--max-files-per-pr", "Max files modified per PR iteration."),
    ("--min-churn", "Skip never_audited files below this 90d commit churn count."),
    ("--min-file-loc", "Minimum LOC threshold for strategic profiling."),
    ("--plateau-escalation-after", "Consecutive flat iterations before plateau escalation."),
    ("--max-consecutive-incremental", "Auto-ratchet to autocritique after N consecutive file-level audits."),
)


def _add_policy_knob_args(target_parser: argparse.ArgumentParser) -> None:
    target_parser.add_argument("--tier", choices=VALID_AMBITIONS, default=None, help="Ambition tier preset.")
    target_parser.add_argument("--strategy", choices=VALID_STRATEGIES, default=None, help="Orthogonal strategy profile.")
    target_parser.add_argument("--min-impact", choices=VALID_IMPACT_TIERS, default=None, help="Minimum impact_tier gate.")
    target_parser.add_argument("--min-blast-radius", choices=VALID_BLAST_RADII, default=None, help="Minimum blast_radius gate.")
    for flag, help_text in _POLICY_BOOL_KNOBS:
        target_parser.add_argument(flag, type=_parse_bool_flag, default=None, help=help_text)
    for flag, help_text in _POLICY_INT_KNOBS:
        target_parser.add_argument(flag, type=int, default=None, help=help_text)
    target_parser.add_argument(
        "--exploration-ratio",
        type=float,
        default=None,
        help="Share of cycles reserved for orthogonal greenfield discovery (0.0 to 1.0).",
    )
    target_parser.add_argument(
        "--compounding-ratio",
        type=float,
        default=None,
        help="Share of cycles reserved for second-order meta-compounding (0.0 to 1.0).",
    )
    target_parser.add_argument("--required-gates", nargs="+", default=None, help="Required verification gates (e.g. tests verify_lock benchmark_delta).")
    target_parser.add_argument("--prioritize-lenses", nargs="+", default=None, help="Ordered default lens priority queue.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mallet",
        description="Zero-dependency hillclimbing provenance, dedup, and verification CLI.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--state-dir",
        dest="global_state_dir",
        type=Path,
        default=None,
        help="Global external mallet state directory (overrides MALLET_STATE_DIR and <repo>/.mallet).",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # mallet init
    p_init = subparsers.add_parser("init", help="Scaffold .mallet/ (or --state-dir) and default config.json.")
    p_init.add_argument("--detect", action="store_true", help="Auto-detect repository stack, monorepo layout, CI/tests, and configure recommended lenses.")
    p_init.add_argument("--ambition", choices=VALID_AMBITIONS, default=None, help="Optional default ambition tier to persist in config.json (standard|high).")
    _add_snapshot_arg(p_init, default="head", help_text="Snapshot mode for --detect file inspection: head (default) or worktree.")
    _add_common_state_args(p_init)

    # mallet doctor
    p_doc = subparsers.add_parser("doctor", help="Run pre-flight environment readiness checks.")
    p_doc.add_argument(
        "--strict-locks",
        action="store_true",
        help="Fail if state_dir/locks is missing or 0 verifier lockfiles exist.",
    )
    p_doc.add_argument(
        "--require-lock",
        dest="required_locks",
        action="append",
        default=None,
        help="Required verifier lock run_id or filename (repeatable).",
    )
    _add_common_state_args(p_doc)

    # mallet audit-compact
    p_cmp = subparsers.add_parser("audit-compact", help="Compact multiple per-lens audit manifests into one snapshot per lens_version.")
    p_cmp.add_argument("--lens", required=True, help="Audit lens to compact.")
    p_cmp.add_argument("--dry-run", action="store_true", help="Preview compaction without modifying files.")
    p_cmp.add_argument("--prune-deleted", action="store_true", help="Drop paths no longer present in HEAD.")
    _add_common_state_args(p_cmp)

    # mallet status
    p_status = subparsers.add_parser("status", help="Show cross-lens audit coverage, research, locks, experiments, and issue budget.")
    p_status.add_argument("--max-age-days", type=int, default=90, help="Stale dead-end age threshold (default: 90).")
    p_status.add_argument("--min-lens-version", type=int, default=None, help="Minimum lens_version required for up_to_date coverage.")
    _add_snapshot_arg(p_status, help_text="Compare against HEAD or on-disk worktree.")
    _add_forge_prs_args(p_status, include_prs=False)
    _add_common_state_args(p_status)

    # mallet report
    p_report = subparsers.add_parser("report", help="Generate a Markdown, standalone HTML, or JSON health/hillclimb report.")
    _add_forge_prs_args(p_report)
    p_report.add_argument("--max-age-days", type=int, default=90)
    p_report.add_argument("--output", type=Path, default=None, help="Optional output file path.")
    _add_common_state_args(p_report, format_choices=("markdown", "html", "json"), format_default="markdown")

    # mallet next
    p_next = subparsers.add_parser("next", help="Deterministically route the next bounded Ralph-mode action.")
    p_next.add_argument("--lens", default=None, help="Target audit lens (default: bug-audit).")
    p_next.add_argument("--lenses", default=None, help="Comma-separated lens rotation queue (e.g. bug-audit,security).")
    p_next.add_argument("--mode", choices=VALID_NEXT_MODES, default="hybrid")
    p_next.add_argument("--min-lens-version", type=int, default=None, help="Minimum lens_version required before files are considered up_to_date.")
    _add_snapshot_arg(p_next, help_text="Evaluate against HEAD or on-disk worktree.")
    _add_ambition_args(p_next, ambition_help="Routing ambition tier (conservative|standard|high|moonshot).")
    _add_scope_args(p_next)
    _add_forge_prs_args(p_next)
    p_next.add_argument("--max-age-days", type=int, default=90)
    _add_common_state_args(p_next)

    # mallet scan
    p_scan = subparsers.add_parser("scan", help="Find unaudited, modified, renamed, or stale files for a lens.")
    p_scan.add_argument("--lens", required=True, help="Audit lens name (e.g., bug-audit, efficiency, security).")
    p_scan.add_argument("--limit", type=int, default=None, help="Maximum number of files to emit.")
    _add_scope_args(
        p_scan,
        path_help="Restrict scan to a subtree prefix or glob (repeatable).",
        owner_help="Restrict scan to files owned by a CODEOWNERS handle (e.g. @org/team, repeatable).",
    )
    p_scan.add_argument("--history-depth", type=int, default=200, help="Max commits to inspect for Mallet-* trailers (0 skips git log walk; default: 200).")
    p_scan.add_argument("--min-lens-version", type=int, default=1, help="Re-queue files whose latest audit manifest has lens_version < N.")
    _add_snapshot_arg(p_scan)
    p_scan.add_argument("--include-up-to-date", action="store_true", help="Include up_to_date_files list in JSON output.")
    _add_common_state_args(p_scan)

    # mallet record-audit
    p_rec = subparsers.add_parser("record-audit", help="Write audits/<run-id>.json manifest and print Mallet-* git commit trailers.")
    p_rec.add_argument("--lens", required=True, help="Audit lens name.")
    p_rec.add_argument("--files", nargs="+", required=True, help="Audited file paths.")
    p_rec.add_argument("--mode", choices=("pr", "issue", "hybrid", "note"), default="pr")
    p_rec.add_argument("--run-id", default=None, help="Explicit run ID (auto-generated if omitted).")
    p_rec.add_argument("--lens-version", type=int, default=1, help="Lens methodology version (default: 1).")
    p_rec.add_argument("--scope-type", choices=("file", "subsystem"), default="file", help="Whether the audit covers individual files or cross-file subsystem boundaries.")
    p_rec.add_argument("--scope", nargs="*", default=None, help="Optional scope globs/paths.")
    p_rec.add_argument("--summary", default=None, help="Optional findings summary.")
    _add_snapshot_arg(p_rec, help_text="Hash files from HEAD (default) or on-disk worktree.")
    _add_common_state_args(p_rec)

    # mallet research
    p_res = subparsers.add_parser("research", help="Lookup, add/update, check, reindex, or check-stale research entries.")
    res_sub = p_res.add_subparsers(dest="research_cmd", required=True)

    p_res_lookup = res_sub.add_parser("lookup", help="Search research/ for prior findings, aliases, and dead ends.")
    p_res_lookup.add_argument("query", nargs="?", default="", help="Search query (empty or '*' lists all entries).")
    p_res_lookup.add_argument("--all", dest="list_all", action="store_true", help="Return all research entries.")
    p_res_lookup.add_argument("--tags", nargs="*", default=None, help="Optional applicability tags to match.")
    p_res_lookup.add_argument("--domain", default=None, help="Optional domain filter.")
    p_res_lookup.add_argument("--status", choices=VALID_STATUSES, default=None, help="Optional status filter.")
    p_res_lookup.add_argument("--dead-ends-only", action="store_true", help="Return only entries with >= 1 active dead_end.")
    p_res_lookup.add_argument("--limit", type=int, default=10)
    _add_common_state_args(p_res_lookup)

    p_res_add = res_sub.add_parser("add", help="Create or update a canonical domain/slug research entry.")
    p_res_add.add_argument("--id", required=True, dest="entry_id", help="Canonical ID in domain/slug format.")
    p_res_add.add_argument("--title", default=None, help="Short descriptive title (required for new entries).")
    p_res_add.add_argument("--summary", default=None, help="Concise technical summary.")
    p_res_add.add_argument("--tags", nargs="*", default=None, help="Applicability tags.")
    p_res_add.add_argument("--aliases", nargs="*", default=None, help="Synonym slugs or alternate terms.")
    p_res_add.add_argument("--status", choices=VALID_STATUSES, default=None)
    p_res_add.add_argument("--evidence", default=None, help="Append-only evidence item to record.")
    p_res_add.add_argument("--source", default=None, help="Source URL/paper/reference for the evidence.")
    p_res_add.add_argument("--dead-end", default=None, help="Failed approach to record in dead_ends[].")
    p_res_add.add_argument("--reason", default=None, help="Why the dead-end approach failed.")
    p_res_add.add_argument("--watch-files", nargs="*", default=None, help="Files whose changes invalidate the dead_end.")
    p_res_add.add_argument("--invalidated-when", default=None, help="Condition under which the dead_end becomes stale.")
    p_res_add.add_argument("--dead-end-status", choices=VALID_DEAD_END_STATUSES, default="active")
    p_res_add.add_argument("--commit", default=None, help="Associated commit SHA (tested_at_commit).")
    p_res_add.add_argument("--lens", default=None, help="Associated mallet lens.")
    p_res_add.add_argument("--supersedes", default=None, help="Canonical ID that this entry supersedes.")
    p_res_add.add_argument("--linked-issues", nargs="*", default=None)
    p_res_add.add_argument("--allow-similar", action="store_true", help="Override near-duplicate warning.")
    _add_common_state_args(p_res_add)

    p_res_check = res_sub.add_parser("check", help="Validate a research JSON file and check for duplicates.")
    p_res_check.add_argument("file", type=Path, help="Path to research JSON file.")
    _add_common_state_args(p_res_check)

    p_res_reindex = res_sub.add_parser("reindex", help="Deterministically rebuild research/INDEX.json from all entries.")
    _add_common_state_args(p_res_reindex)

    p_res_stale = res_sub.add_parser("check-stale", help="Check dead_ends[] for invalidated watched files or age.")
    p_res_stale.add_argument("--max-age-days", type=int, default=90)
    _add_common_state_args(p_res_stale)

    p_res_upd = res_sub.add_parser("update-dead-end", help="Transition a dead_end entry's status atomically.")
    p_res_upd.add_argument("entry_id", help="Canonical domain/slug research ID.")
    p_res_upd.add_argument("--index", type=int, required=True, help="Zero-based index in dead_ends[].")
    p_res_upd.add_argument("--status", choices=VALID_DEAD_END_STATUSES, required=True)
    p_res_upd.add_argument("--note", default=None, help="Optional rationale note.")
    _add_common_state_args(p_res_upd)

    # mallet verify-lock
    p_vl = subparsers.add_parser("verify-lock", help="Create, check, or statistically compare immutable verifiers.")
    vl_sub = p_vl.add_subparsers(dest="lock_cmd", required=True)

    p_vl_create = vl_sub.add_parser("create", help="Create a SHA-256 lockfile with optional mutable allowlist and env guards.")
    p_vl_create.add_argument("--run-id", required=True, help="Hillclimb run ID.")
    p_vl_create.add_argument("files", nargs="+", help="Files to lock.")
    p_vl_create.add_argument("--output", type=Path, default=None, help="Explicit output lockfile path.")
    p_vl_create.add_argument("--command", dest="verifier_command", default=None, help="Optional verifier command.")
    p_vl_create.add_argument("--metric-direction", choices=("maximize", "minimize"), default=None)
    p_vl_create.add_argument("--allow-mutable", nargs="*", default=None, help="Allowed mutable file globs.")
    p_vl_create.add_argument("--lock-env", nargs="*", default=None, help="Environment variable names to snapshot.")
    p_vl_create.add_argument("--allow-extra-args", action="store_true", help="Opt in to passing runtime --verifier-arg values in verify-lock run.")
    p_vl_create.add_argument("--allow-arg-prefix", dest="allowed_arg_prefixes", action="append", default=None, help="Restrict runtime --verifier-arg flags to allowed prefixes (repeatable).")
    p_vl_create.add_argument("--min-runs", type=int, default=None, help="stats_policy min_runs.")
    p_vl_create.add_argument("--min-effect-pct", type=float, default=None, help="stats_policy min_effect_pct.")
    _add_common_state_args(p_vl_create)

    p_vl_check = vl_sub.add_parser("check", help="Verify locked files, mutable allowlist, and env vars against a lockfile.")
    p_vl_check.add_argument("lockfile", type=Path, help="Path to lockfile JSON.")
    p_vl_check.add_argument("--allow-missing-baseline", action="store_true", help="Allow check to proceed if baseline_commit is unreachable (shallow clone/rebase).")
    _add_common_state_args(p_vl_check)

    p_vl_cmp = vl_sub.add_parser("compare", help="Compare baseline vs candidate benchmark JSON using median+MAD+IQR.")
    p_vl_cmp.add_argument("--baseline", type=Path, required=True, help="Baseline samples JSON file.")
    p_vl_cmp.add_argument("--candidate", type=Path, required=True, help="Candidate samples JSON file.")
    p_vl_cmp.add_argument("--min-runs", type=int, default=5, help="Minimum samples required per side (default: 5).")
    p_vl_cmp.add_argument("--min-effect-pct", type=float, default=2.0, help="Minimum median effect percent (default: 2.0).")
    p_vl_cmp.add_argument("--direction", choices=("minimize", "maximize"), default=None)
    _add_common_state_args(p_vl_cmp, include_repo=False, include_state_dir=False)

    p_vl_run = vl_sub.add_parser("run", help="Atomically run pre-check, locked verifier command, and post-check.")
    p_vl_run.add_argument("lockfile", type=Path, help="Path to lockfile JSON.")
    p_vl_run.add_argument("--command", dest="verifier_command", default=None, help="Command (only used if lockfile has no stored command).")
    p_vl_run.add_argument("--verifier-arg", dest="verifier_args", action="append", default=None, help="Safe runtime argument appended to the locked verifier command (repeatable).")
    p_vl_run.add_argument("--timeout", type=int, default=300, help="Execution timeout in seconds (default: 300).")
    p_vl_run.add_argument("--allow-missing-baseline", action="store_true")
    _add_common_state_args(p_vl_run, include_state_dir=False)

    p_vl_bench = vl_sub.add_parser("bench", help="Run baseline vs candidate commands in interleaved ABBA/random order and compare.")
    p_vl_bench.add_argument("--baseline-cmd", required=True, help="Baseline benchmark command.")
    p_vl_bench.add_argument("--candidate-cmd", required=True, help="Candidate benchmark command.")
    p_vl_bench.add_argument("--runs", type=int, default=7, help="Paired trial count per side (default: 7).")
    p_vl_bench.add_argument("--order", choices=("abba", "random"), default="abba")
    p_vl_bench.add_argument("--baseline-out", type=Path, default=None, help="Optional JSON path to save baseline samples.")
    p_vl_bench.add_argument("--candidate-out", type=Path, default=None, help="Optional JSON path to save candidate samples.")
    p_vl_bench.add_argument("--min-effect-pct", type=float, default=2.0)
    p_vl_bench.add_argument("--direction", choices=("minimize", "maximize"), default="minimize")
    p_vl_bench.add_argument("--timeout", type=int, default=120, help="Per-trial command timeout in seconds (default: 120).")
    _add_common_state_args(p_vl_bench, include_state_dir=False)

    p_vl_all = vl_sub.add_parser("check-all", help="Verify all (or required) lockfiles with optional strict enforcement.")
    p_vl_all.add_argument("--require-lock", dest="required_locks", action="append", default=None, help="Required lock run_id or filename (repeatable).")
    p_vl_all.add_argument("--strict", action="store_true", help="Fail if state_dir/locks is missing or 0 lockfiles exist.")
    p_vl_all.add_argument("--allow-missing-baseline", action="store_true")
    _add_common_state_args(p_vl_all)

    # mallet experiment
    p_exp = subparsers.add_parser("experiment", help="Manage persistent Ralph-mode experiment and island ledgers.")
    exp_sub = p_exp.add_subparsers(dest="exp_cmd", required=True)

    p_exp_init = exp_sub.add_parser("init", help="Initialize an experiment ledger for a continuous hillclimb run.")
    p_exp_init.add_argument("--run-id", required=True, help="Unique experiment run ID.")
    p_exp_init.add_argument("--metric", required=True, help="Target scalar metric name.")
    p_exp_init.add_argument("--direction", choices=VALID_DIRECTIONS, required=True)
    p_exp_init.add_argument("--plateau-threshold", type=int, default=None, help="Consecutive non-improving iterations before plateau (defaults to ambition policy or 5).")
    p_exp_init.add_argument("--island", default="main", help="Initial island branch name (default: main).")
    _add_common_state_args(p_exp_init)

    p_exp_rec = exp_sub.add_parser("record", help="Record an iteration outcome in an experiment ledger.")
    p_exp_rec.add_argument("--run-id", required=True, help="Experiment run ID.")
    p_exp_rec.add_argument("--score", type=float, required=True, help="Measured scalar score.")
    p_exp_rec.add_argument("--status", choices=VALID_ITERATION_STATUSES, required=True)
    p_exp_rec.add_argument("--commit", default=None, help="Associated commit SHA (defaults to HEAD).")
    p_exp_rec.add_argument("--island", default=None, help="Island branch name.")
    p_exp_rec.add_argument("--parent-iteration", type=int, default=None, help="Parent iteration number.")
    p_exp_rec.add_argument("--hypothesis", default=None, help="Short hypothesis tested in this iteration.")
    p_exp_rec.add_argument("--notes", default=None, help="Additional notes.")
    _add_common_state_args(p_exp_rec)

    p_exp_st = exp_sub.add_parser("status", help="Inspect current best score, streak, plateau, and islands.")
    p_exp_st.add_argument("--run-id", required=True, help="Experiment run ID.")
    _add_common_state_args(p_exp_st)

    p_exp_close = exp_sub.add_parser("close", help="Mark an experiment ledger as completed or archived.")
    p_exp_close.add_argument("run_id_pos", nargs="?", default=None, help="Experiment run ID (positional, optional if --run-id is used).")
    p_exp_close.add_argument("--run-id", dest="run_id_opt", default=None, help="Experiment run ID to close.")
    p_exp_close.add_argument("--status", choices=("completed", "archived"), default="completed")
    p_exp_close.add_argument("--reason", default=None, help="Optional close rationale.")
    _add_common_state_args(p_exp_close)

    p_exp_list = exp_sub.add_parser("list", help="List experiment ledgers with optional lifecycle status filter.")
    p_exp_list.add_argument("--status", choices=("active", "completed", "archived"), default=None, help="Filter by lifecycle status.")
    _add_common_state_args(p_exp_list)

    p_exp_sum = exp_sub.add_parser("summary", help="Export a PR/CI-ready per-island leaderboard summary for an experiment.")
    p_exp_sum.add_argument("--run-id", required=True, help="Experiment run ID.")
    _add_common_state_args(p_exp_sum, format_choices=("markdown", "text", "json"), format_default="markdown")

    p_exp_diff = exp_sub.add_parser("diff", help="Compare two islands within an experiment ledger.")
    p_exp_diff.add_argument("--run-id", required=True, help="Experiment run ID.")
    p_exp_diff.add_argument("--island-a", required=True, help="First island name.")
    p_exp_diff.add_argument("--island-b", required=True, help="Second island name.")
    _add_common_state_args(p_exp_diff)

    # mallet campaign
    p_camp = subparsers.add_parser("campaign", help="Manage high-ambition multi-milestone campaigns from strategic AREAS.")
    camp_sub = p_camp.add_subparsers(dest="camp_cmd", required=True)

    p_camp_init = camp_sub.add_parser("init", help="Initialize a new strategic campaign.")
    p_camp_init.add_argument("--campaign-id", required=True, help="Unique campaign ID.")
    p_camp_init.add_argument("--title", required=True, help="Campaign title.")
    p_camp_init.add_argument("--area", required=True, help="Strategic AREA this campaign addresses.")
    p_camp_init.add_argument("--north-star", required=True, help="Measurable north-star target outcome.")
    p_camp_init.add_argument("--impact-tier", choices=VALID_IMPACT_TIERS, default="major")
    p_camp_init.add_argument("--blast-radius", choices=VALID_BLAST_RADII, default="subsystem")
    p_camp_init.add_argument("--lenses", nargs="*", default=None, help="Planned lenses for this campaign.")
    p_camp_init.add_argument("--target-paths", nargs="*", default=None, help="Target repo paths/subsystems.")
    _add_common_state_args(p_camp_init)

    p_camp_add = camp_sub.add_parser("add-milestone", help="Append a milestone to an active campaign.")
    p_camp_add.add_argument("--campaign-id", required=True, help="Campaign ID.")
    p_camp_add.add_argument("--title", required=True, help="Milestone title.")
    p_camp_add.add_argument("--lens", required=True, help="Mallet lens executing this milestone.")
    p_camp_add.add_argument("--verify-cmd", default=None, help="Objective verification command.")
    p_camp_add.add_argument("--issue-ref", default=None, help="Linked issue path or URL.")
    p_camp_add.add_argument("--status", choices=VALID_MILESTONE_STATUSES, default="pending")
    _add_common_state_args(p_camp_add)

    p_camp_upd = camp_sub.add_parser("update-milestone", help="Update a milestone's status, PR URL, or outcome.")
    p_camp_upd.add_argument("--campaign-id", required=True, help="Campaign ID.")
    p_camp_upd.add_argument("--index", type=int, required=True, help="Zero-based milestone index.")
    p_camp_upd.add_argument("--status", choices=VALID_MILESTONE_STATUSES, required=True)
    p_camp_upd.add_argument("--pr-url", default=None, help="PR URL implementing the milestone.")
    p_camp_upd.add_argument("--outcome", default=None, help="Measured outcome summary.")
    _add_common_state_args(p_camp_upd)

    p_camp_st = camp_sub.add_parser("status", help="Inspect a campaign's progress and next pending milestone.")
    p_camp_st.add_argument("--campaign-id", required=True, help="Campaign ID.")
    _add_common_state_args(p_camp_st)

    p_camp_ls = camp_sub.add_parser("list", help="List campaigns with optional lifecycle status filter.")
    p_camp_ls.add_argument("--status", choices=VALID_CAMPAIGN_STATUSES, default=None)
    _add_common_state_args(p_camp_ls)

    p_camp_cl = camp_sub.add_parser("close", help="Mark a campaign as completed or archived.")
    p_camp_cl.add_argument("--campaign-id", required=True, help="Campaign ID.")
    p_camp_cl.add_argument("--status", choices=("completed", "archived"), default="completed")
    p_camp_cl.add_argument("--reason", default=None, help="Close rationale.")
    _add_common_state_args(p_camp_cl)

    # mallet issue
    p_iss = subparsers.add_parser("issue", help="Validate issues, check budgets, and manage multiplayer claim leases.")
    iss_sub = p_iss.add_subparsers(dest="issue_cmd", required=True)

    p_iss_val = iss_sub.add_parser("validate", help="Validate issue fields, fingerprint, semantic overlap, and open-PR collisions.")
    p_iss_val.add_argument("issue_file", type=Path, help="Path to issue .md or .json file.")
    p_iss_val.add_argument("--issues-dir", type=Path, default=None, help="Directory of existing issues to check.")
    _add_forge_prs_args(p_iss_val)
    p_iss_val.add_argument("--min-impact", choices=VALID_IMPACT_TIERS, default=None, help="Minimum required impact_tier (anti-triviality floor).")
    _add_common_state_args(p_iss_val)

    p_iss_budget = iss_sub.add_parser("budget-check", help="Check whether open issue count has reached max_open cap.")
    p_iss_budget.add_argument("--max-open", type=int, default=None, help="Maximum allowed open issues (default from config: 15).")
    p_iss_budget.add_argument("--open-count", type=int, default=None, help="Explicit current open issue count.")
    p_iss_budget.add_argument("--issues-dir", type=Path, default=None, help="Directory to count open issues in.")
    _add_forge_prs_args(p_iss_budget, include_prs=False)
    _add_common_state_args(p_iss_budget)

    p_iss_claim = iss_sub.add_parser("claim", help="Atomically claim a JSON issue with a timed lease and open-PR collision check.")
    p_iss_claim.add_argument("issue_file", type=Path, help="Path to issue .json file.")
    p_iss_claim.add_argument("--worker", required=True, help="Worker / agent identifier.")
    p_iss_claim.add_argument("--lease-minutes", type=int, default=60, help="Lease TTL in minutes (default: 60).")
    _add_forge_prs_args(p_iss_claim, include_forge=False)
    p_iss_claim.add_argument("--force-expired", action="store_true", help="Override an existing lease.")
    _add_common_state_args(p_iss_claim)

    p_iss_rel = iss_sub.add_parser("release", help="Release a claimed JSON issue lease and optionally record pr_url.")
    p_iss_rel.add_argument("issue_file", type=Path, help="Path to issue .json file.")
    p_iss_rel.add_argument("--worker", required=True, help="Worker / agent identifier holding the lease.")
    p_iss_rel.add_argument("--pr-url", default=None, help="Optional PR URL implementing this issue.")
    _add_common_state_args(p_iss_rel)

    p_iss_list = iss_sub.add_parser("list", help="List local and forge issues grouped by claim/lease queue state.")
    _add_forge_prs_args(p_iss_list)
    _add_common_state_args(p_iss_list)

    p_iss_create = iss_sub.add_parser("create", help="Deterministically scaffold a schema-valid multiplayer issue with fingerprint.")
    p_iss_create.add_argument("--lens", required=True, help="Audit lens name.")
    p_iss_create.add_argument("--title", required=True, help="Concise issue title.")
    p_iss_create.add_argument("--scope", nargs="+", required=True, help="Repo-relative scope file paths.")
    p_iss_create.add_argument("--evidence", required=True, help="Concrete evidence or reproduction trace.")
    p_iss_create.add_argument("--acceptance", required=True, help="Acceptance criteria.")
    p_iss_create.add_argument("--verify-cmd", required=True, help="Verification command.")
    p_iss_create.add_argument("--priority", choices=("P0", "P1", "P2", "P3"), default="P1")
    p_iss_create.add_argument("--impact-tier", choices=VALID_IMPACT_TIERS, default=None, help="Expected impact tier (breakthrough|major|incremental).")
    p_iss_create.add_argument("--blast-radius", choices=VALID_BLAST_RADII, default=None, help="Expected blast radius (repo|subsystem|file).")
    p_iss_create.add_argument("--expected-reward", default=None, help="Quantified expected reward.")
    p_iss_create.add_argument("--campaign-id", default=None, help="Linked campaign ID.")
    p_iss_create.add_argument("--min-impact", choices=VALID_IMPACT_TIERS, default=None, help="Minimum required impact_tier (anti-triviality floor).")
    p_iss_create.add_argument("--evidence-type", default="repro_test")
    p_iss_create.add_argument("--out-of-scope", default=None, help="Explicit out-of-scope note.")
    p_iss_create.add_argument("--output", type=Path, default=None, help="Explicit output file path.")
    p_iss_create.add_argument("--ignore-budget", action="store_true", help="Bypass max_open_issues budget cap.")
    _add_common_state_args(p_iss_create, format_choices=("json", "markdown"), format_default="json")

    # mallet autocritique
    p_auto = subparsers.add_parser("autocritique", help="Profile repository structure, hotspots, co-change coupling, and generate 3-5 strategic AREAS.")
    _add_snapshot_arg(p_auto, default="head", help_text="Snapshot mode for file discovery: head (default) or worktree.")
    _add_scope_args(
        p_auto,
        path_dest=None,
        path_default=[],
        path_help="Limit strategic dossier to a repo-relative path prefix or glob (repeatable).",
        owner_help="Limit strategic dossier to files owned by a CODEOWNERS handle (e.g. @org/team, repeatable).",
    )
    p_auto.add_argument("--max-areas", type=int, default=5, help="Maximum candidate strategic AREAS to return (default: 5).")
    p_auto.add_argument(
        "--separate-test-coupling",
        action="store_true",
        help="Split source+test co-change pairs into test_cochange_pairs so normal test maintenance does not trigger area-cochange-coupling.",
    )
    _add_ambition_args(
        p_auto,
        ambition_help="Override ambition tier for AREA filtering (conservative|standard|high|moonshot).",
        strategy_help="Override strategy profile for AREA ranking (balanced|speed|hardening|modernize|cost).",
    )
    _add_common_state_args(p_auto)

    # mallet ambition
    p_amb = subparsers.add_parser("ambition", help="Inspect or configure mechanical ambition tiers, strategies, risk envelopes, and per-path policy overlays.")
    amb_sub = p_amb.add_subparsers(dest="amb_cmd", required=True)

    for sub_name, sub_help, path_help in (
        ("show", "Show resolved effective ambition policy and all 4 tier presets.", "Preview effective policy for a path selector."),
        ("explain", "Explain effective policy provenance (preset -> repo -> path overlay -> CLI).", "Path selector(s) to evaluate path_policies against."),
    ):
        p_amb_view = amb_sub.add_parser(sub_name, help=sub_help)
        _add_ambition_args(p_amb_view, ambition_help="Preview a specific tier preset.", strategy_help="Preview a specific strategy profile.")
        _add_scope_args(p_amb_view, path_dest=None, path_default=[], include_owner=False, path_help=path_help)
        _add_common_state_args(p_amb_view)

    p_amb_set = amb_sub.add_parser("set", help="Set default ambition tier and/or custom mechanical policy overrides.")
    _add_policy_knob_args(p_amb_set)
    p_amb_set.add_argument("--reset-overrides", action="store_true", help="Clear custom overrides and use the tier preset cleanly.")
    _add_common_state_args(p_amb_set)

    p_amb_set_path = amb_sub.add_parser("set-path", help="Configure a glob-keyed per-path policy overlay (e.g. packages/billing/**).")
    p_amb_set_path.add_argument("pattern", help="Repo-relative glob or directory prefix (e.g. packages/billing/**).")
    _add_policy_knob_args(p_amb_set_path)
    _add_common_state_args(p_amb_set_path)

    p_amb_rm_path = amb_sub.add_parser("rm-path", help="Remove a glob-keyed per-path policy overlay.")
    p_amb_rm_path.add_argument("pattern", help="Exact glob pattern previously registered with set-path.")
    _add_common_state_args(p_amb_rm_path)

    # mallet greenfield
    p_gf = subparsers.add_parser(
        "greenfield",
        help="Discover, propose, promote, or reject orthogonal negative-space greenfield capabilities.",
    )
    gf_sub = p_gf.add_subparsers(dest="gf_cmd", required=True)

    p_gf_scan = gf_sub.add_parser("scan", help="Profile absent orthogonal workflow archetypes and negative-space opportunities.")
    _add_snapshot_arg(p_gf_scan, default="head", help_text="Snapshot mode for repo profiling: head (default) or worktree.")
    _add_common_state_args(p_gf_scan)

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
    _add_common_state_args(p_gf_prop)

    p_gf_ls = gf_sub.add_parser("list", help="List greenfield proposals with optional lifecycle status filter.")
    p_gf_ls.add_argument("--status", choices=VALID_PROPOSAL_STATUSES, default=None)
    _add_common_state_args(p_gf_ls)

    p_gf_prom = gf_sub.add_parser("promote", help="Promote a greenfield proposal into a breakthrough/repo campaign.")
    p_gf_prom.add_argument("--opportunity-id", "--id", dest="opportunity_id", required=True, help="Greenfield proposal ID to promote.")
    p_gf_prom.add_argument("--campaign-id", default=None, help="Optional target campaign ID.")
    _add_common_state_args(p_gf_prom)

    p_gf_rej = gf_sub.add_parser("reject", help="Reject a greenfield proposal and log a dead end in .mallet/research/.")
    p_gf_rej.add_argument("--opportunity-id", "--id", dest="opportunity_id", required=True, help="Greenfield proposal ID to reject.")
    p_gf_rej.add_argument("--reason", required=True, help="Concrete rejection rationale.")
    _add_common_state_args(p_gf_rej)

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
    _add_common_state_args(p_meta_meas)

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
    p_meta_rec.add_argument("--notes", default="", help="Optional short notes.")
    _add_common_state_args(p_meta_rec)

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
    _add_common_state_args(p_meta_cmp)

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
    _add_common_state_args(p_meta_distill)

    p_meta_alloc = meta_sub.add_parser(
        "allocate",
        help="Compute closed-loop 3-axis (exploit/explore/compound) portfolio allocation and S-curve jump protocol.",
    )
    _add_ambition_args(
        p_meta_alloc,
        ambition_help="Optional ambition tier override (conservative|standard|high|moonshot).",
        strategy_help="Optional strategy profile override (balanced|speed|hardening|modernize|cost).",
    )
    _add_common_state_args(p_meta_alloc)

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
    _add_common_state_args(p_graph_build)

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
    _add_common_state_args(p_graph_impact)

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
    _add_common_state_args(p_graph_ctx)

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
    _add_common_state_args(p_pb_add)

    p_pb_ls = pb_sub.add_parser("list", help="List registered procedural playbooks.")
    p_pb_ls.add_argument("--status", choices=("active", "retired"), default=None, help="Optional status filter.")
    p_pb_ls.add_argument("--path", default=None, help="Optional repo-relative path to match against applies_to.")
    _add_common_state_args(p_pb_ls)

    p_pb_run = pb_sub.add_parser("run", help="Execute a playbook and record pass/fail telemetry.")
    p_pb_run.add_argument("--id", "--playbook-id", dest="playbook_id", required=True, help="Playbook slug ID.")
    p_pb_run.add_argument("--timeout", type=int, default=120, help="Command timeout in seconds (default: 120).")
    _add_common_state_args(p_pb_run)

    p_pb_ver = pb_sub.add_parser("verify", help="Verify one or all active playbooks (resolving composes[]).")
    p_pb_ver.add_argument("--id", "--playbook-id", dest="playbook_id", default=None, help="Optional playbook ID.")
    p_pb_ver.add_argument("--timeout", type=int, default=120, help="Per-playbook timeout in seconds (default: 120).")
    _add_common_state_args(p_pb_ver)

    p_pb_prune = pb_sub.add_parser("prune", help="Identify or retire high-failure, duplicate, or stale playbooks.")
    p_pb_prune.add_argument("--max-failure-rate", type=float, default=0.5, help="Failure-rate threshold (default: 0.5).")
    p_pb_prune.add_argument("--min-uses", type=int, default=3, help="Minimum uses before failure-rate pruning (default: 3).")
    p_pb_prune.add_argument("--stale-days", type=int, default=90, help="Unused age threshold in days (default: 90).")
    p_pb_prune.add_argument("--apply", action="store_true", default=False, help="Retire flagged playbooks (default: dry-run).")
    _add_common_state_args(p_pb_prune)

    p_pb_ora = pb_sub.add_parser("scaffold-oracle", help="Generate a zero-dep Python regex oracle and register it.")
    p_pb_ora.add_argument("--id", "--oracle-id", dest="oracle_id", required=True, help="Oracle playbook slug ID.")
    p_pb_ora.add_argument("--title", required=True, help="Concise oracle title.")
    p_pb_ora.add_argument("--pattern", required=True, help="Forbidden regex pattern to flag.")
    p_pb_ora.add_argument("--applies-to", nargs="+", required=True, help="File glob(s) scanned by this oracle.")
    p_pb_ora.add_argument("--message", default="", help="Optional remediation message.")
    _add_common_state_args(p_pb_ora)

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
    _add_common_state_args(p_loop_prof)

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
    _add_common_state_args(p_ver)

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
    _add_common_state_args(p_ev_init)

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
    _add_common_state_args(p_ev_rec)

    p_ev_fr = ev_sub.add_parser("frontier", help="Inspect the current 3D Pareto frontier and headroom hint.")
    p_ev_fr.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    _add_common_state_args(p_ev_fr)

    p_ev_ref = ev_sub.add_parser("reflect", help="Run GEPA trace reflection over dominated/weak candidates.")
    p_ev_ref.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    _add_common_state_args(p_ev_ref)

    p_ev_prom = ev_sub.add_parser("promote", help="Promote a Pareto-frontier candidate (fails on dominated unless --force).")
    p_ev_prom.add_argument("--run-id", required=True, help="Evolution archive run ID.")
    p_ev_prom.add_argument("--candidate-id", required=True, help="Candidate ID to promote.")
    p_ev_prom.add_argument("--reason", default="", help="Promotion rationale.")
    p_ev_prom.add_argument("--force", action="store_true", default=False, help="Allow promoting a dominated candidate.")
    p_ev_prom.add_argument("--no-check-lock", action="store_true", default=False, help="Skip evaluator_lock check.")
    _add_common_state_args(p_ev_prom)

    # mallet resources
    p_rsc = subparsers.add_parser(
        "resources",
        help="Browse, inspect, and match cross-domain exemplar resource packs and critique rubrics.",
    )
    rsc_sub = p_rsc.add_subparsers(dest="resources_cmd", required=True)

    p_rsc_list = rsc_sub.add_parser("list", help="List curated cross-domain exemplar resource packs.")
    p_rsc_list.add_argument("--domain", default=None, help="Optional domain filter.")
    _add_common_state_args(p_rsc_list, include_repo=False, include_state_dir=False)

    p_rsc_match = rsc_sub.add_parser("match", help="Detect repository features and rank matching exemplar resource packs.")
    _add_common_state_args(p_rsc_match)

    p_rsc_show = rsc_sub.add_parser("show", help="Show full exemplars, visual-first guidance, and critique rubric for a pack.")
    p_rsc_show.add_argument("--pack-id", "--id", dest="pack_id", required=True, help="Resource pack ID (e.g. readme-and-docs).")
    _add_common_state_args(p_rsc_show, include_repo=False, include_state_dir=False)

    # mallet kickoff
    p_kick = subparsers.add_parser(
        "kickoff",
        help="One-command onboarding: init, doctor, graph build, resource match, autocritique, portfolio, and next action.",
    )
    _add_ambition_args(
        p_kick,
        ambition_help="Optional ambition tier override (conservative|standard|high|moonshot).",
        strategy_help="Optional strategy profile override (balanced|speed|hardening|modernize|cost).",
    )
    _add_snapshot_arg(p_kick, default="head", help_text="Snapshot mode for repo profiling: head (default) or worktree.")
    _add_common_state_args(p_kick)

    return parser
