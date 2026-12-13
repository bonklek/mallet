---
name: mallet-ticket-planner
description: Pure-planning, zero-execution ticket generator that scans any repository, deduplicates work, and publishes structured tickets to the repo's native tracker (GitHub, Linear, PaperTiger, Jira, local-json, or custom CLI).
---

# Mallet Ticket Planner (Pure-Planning, Zero-Execution Mode)

## 1. Trigger & Scope

- **Trigger**: Creating high-impact, deduplicated backlog tickets without modifying code, opening PRs, or running execution workers.
- **Archetype**: Pure-Planning Work Generator (`execution_mode: "plan_only"`).
- **Non-Negotiable Invariants**:
  - **NEVER edit repository source code** or commit source changes.
  - **NEVER open pull requests** or create implementation branches.
  - **NEVER spawn execution workers**; this skill stops after ticket publication.
- **Tracker-Agnostic Design**: Mallet respects whatever tracker the target repository already uses. Supported adapters include `auto`, `github` (`gh`), `linear` (MCP `save_issue` or API), `papertiger`, `jira`, and `local-json`. Use `custom` with `tracker.create_cmd` in `.mallet/config.json` for any other CLI.
- **Reference**: [`docs/config-reference.md`](../../docs/config-reference.md), [`docs/architecture.md`](../../docs/architecture.md), `schemas/ticket-plan.schema.json`.

## 2. Pre-flight

1. **Detect the target repository's tracker** and inspect existing work so you never duplicate open tickets:
   ```bash
   python3 <mallet>/tools/mallet.py plan detect --repo <target> --format json
   python3 <mallet>/tools/mallet.py plan list --repo <target> --format json
   python3 <mallet>/tools/mallet.py issue budget-check --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --repo <target>
   ```
2. **Verify Zero-Pollution Mode when required**: Pass `--state-dir PATH` (or set `MALLET_STATE_DIR=PATH`) whenever the target repository forbids in-tree `.mallet/` files.
3. **Confirm scope and ambition floor**: Check `mallet ambition explain --repo <target>` so generated tickets meet `min_impact_tier` and `min_blast_radius`.

## 3. Execution Loop

1. **Generate a structured ticket plan** (`execution_mode: "plan_only"` saved under `<state_dir>/plans/<plan_id>.json`):
   ```bash
   python3 <mallet>/tools/mallet.py plan generate \
     --lens <lens> \
     --ambition high \
     --max-tickets 5 \
     --tracker auto \
     --repo <target> \
     --format json
   ```
   - Pass `--paths <prefix...>` to focus on specific subsystems or `--snapshot worktree` to inspect uncommitted files.
2. **Review deduplication and issue budget**:
   - Drop any ticket overlapping open tracker issues, active PRs, or logged `dead_ends[]` in `.mallet/research/`.
   - Confirm every ticket includes concrete file scope, falsifiable evidence, acceptance criteria, and an executable `verify_cmd`.
3. **Preview publication with `--dry-run`** before mutating any external tracker:
   ```bash
   python3 <mallet>/tools/mallet.py plan publish \
     --plan-id <plan-id> \
     --tracker auto \
     --dry-run \
     --repo <target> \
     --format json
   ```
4. **Publish tickets to the target tracker**:
   - For CLI-backed trackers (`github`, `papertiger`, `jira`, `local-json`, or `custom`), execute:
     ```bash
     python3 <mallet>/tools/mallet.py plan publish \
       --plan-id <plan-id> \
       --tracker <adapter> \
       --apply \
       --repo <target> \
       --format json
     ```
   - For MCP-backed trackers (such as Linear MCP `save_issue`, PaperTiger MCP, or GitHub MCP), pass the formatted payload from `--dry-run` directly to the MCP tool.
5. **3-Tier Plateau Escalation** (when `plan generate` yields zero high-impact candidates):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) or `mallet autocritique` to surface unexamined structural AREAS.
   - **Tier 2 (Lens Rotation)**: Switch `--lens` or broaden `--paths` across uncovered subsystems without lowering `min_impact_tier`.
   - **Tier 3 (Stop & Log)**: Stop cleanly when the issue budget is full or no high-impact work remains; log dead ends via `mallet research add`.

## 4. Verification Gate

A planning run passes **ONLY** when ALL of the following hold:
- **Zero Code Mutation**: `git status --porcelain` in `<target>` shows zero source-code edits (and zero untracked files when `--state-dir` is used).
- **Valid Plan Artifact**: `<state_dir>/plans/<plan_id>.json` records `"execution_mode": "plan_only"` and every ticket carries scope, evidence, acceptance criteria, and `verify_cmd`.
- **Dry-Run Before Apply**: `mallet plan publish --plan-id <id> --dry-run` succeeded with zero schema or tracker configuration errors before `--apply` or MCP dispatch.
- **Budget & Dedup Respected**: Published ticket count respects `--max-tickets` and `max_open_issues`, with zero duplicates against open issues or logged dead ends.

## 5. Provenance & Multiplayer Exit

1. **Preserve the plan ledger**: Keep `<state_dir>/plans/<plan_id>.json` so downstream swarms or humans can trace every ticket back to its `plan_id` and lens.
2. **Record research dead ends**: Log any rejected candidate ideas via `mallet research add` so future planning cycles never re-propose them.
3. **Hand off without executing**: Return the `plan_id`, resolved tracker adapter, and published ticket URLs or IDs. Execution belongs strictly to separate [`mallet-multiplayer`](../mallet-multiplayer/SKILL.md) or lens-skill runs.
