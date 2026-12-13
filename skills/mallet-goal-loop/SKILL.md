---
name: mallet-goal-loop
description: Run a thin-orchestrator goal loop using mallet pulse, elastic worker rosters with hysteresis retirement, strict 10-line Summary Envelopes, and independent verifier-reviewer delegation.
---

# Mallet Thin-Orchestrator Goal Loop (Core Backbone)

## 1. Trigger & Scope

- **Trigger**: Running an autonomous multi-campaign swarm or continuous goal loop where a single orchestrator coordinates specialized worker subagents across exploitation, greenfield exploration, and compounding upgrades.
- **Archetype**: Core Orchestration Backbone (Meta-Skill — governs all 29 downstream Mallet skills).
- **Hard Invariants (NEVER VIOLATE)**:
  1. **NEVER read raw source files or full diffs** into the orchestrator's context window.
  2. **NEVER edit source code or write tests** directly as the orchestrator.
  3. **NEVER perform code review directly** — always delegate review and verification to a dedicated `verifier-reviewer` subagent.
  4. **NEVER pass parent chat history or raw test logs** across agent boundaries. Enforce a strict `<= 10`-line **Summary Envelope** (`status`, `modified_files`, `verify_cmd`, `verify_ok`, `metric_delta`, `blockers`, `next_pointer`).
- **Reference**: [`docs/learnings/orchestrator-goal-loop.md`](../../docs/learnings/orchestrator-goal-loop.md), [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/multi-agent-coordination.md`](../../docs/learnings/multi-agent-coordination.md).

## 2. Pre-flight (Single-Pulse Orientation)

1. **Call `mallet pulse` as your sole orientation call** (or invoke MCP tool `mallet_pulse`):
   ```bash
   python3 <mallet>/tools/mallet.py pulse --repo <target> --format json
   ```
   Output stays strictly bounded (`< 2,500` chars JSON, `<= 35` lines text). Inspect `s_curve_phase`, `portfolio`, `active_campaigns`, `roster_summary`, and prioritized `orchestrator_actions[]`.
2. **Never dump full repo listings or raw files** into orchestrator context. All durable memory lives in `.mallet/` (`orchestrator/roster.json`, `campaigns/`, `meta/telemetry.jsonl`, `research/`).

## 3. Execution Loop (Elastic Spawn / Route / Retire with Hysteresis)

1. **Act directly on `orchestrator_actions[]` in priority order**:
   - **`retire_worker`**: Retire any worker flagged with `retirement_recommended: true` before spawning replacements.
   - **`s_curve_jump`**: Shift portfolio focus toward greenfield exploration or compounding substrate upgrades when S-curve saturation triggers.
   - **`delegate_review`**: Route completed implementation work to an independent `verifier-reviewer` subagent (never self-judge).
   - **`route_campaign` / `spawn_worker`**: Assign disjoint pending milestones or areas to specialized workers.
2. **Spawn specialized workers with strict isolation**:
   - Choose one role (`implementer`, `verifier-reviewer`, `autocritique-scout`, `researcher`, `compounding-eng`), strictly disjoint `assigned_paths`, and one focused leaf skill.
   - Register every spawned worker in the elastic roster:
     ```bash
     python3 <mallet>/tools/mallet.py roster register \
       --worker-id <worker-id> \
       --role <role> \
       --objective-area "<bounded area>" \
       --assigned-path <path> \
       --retirement-threshold 3 \
       --repo <target>
     ```
3. **Collect compact Summary Envelopes and record heartbeats**:
   - Require every worker to return a `<= 10`-line Summary Envelope (`status`, `modified_files`, `verify_cmd`, `verify_ok`, `metric_delta`, `blockers`, `next_pointer`).
   - Update roster telemetry immediately after each envelope arrives:
     ```bash
     python3 <mallet>/tools/mallet.py roster heartbeat \
       --worker-id <worker-id> \
       --progress \
       --metric-delta <float> \
       --summary "<one-line outcome>" \
       --repo <target>
     ```
   - Pass `--no-progress` when a worker stalls or fails verification.
4. **Enforce Hysteresis Retirement (Prevent Spawn/Kill Thrashing)**:
   - Retire a worker **ONLY** when `cycles_without_progress >= retirement_threshold` (default `3`), its objective completes, or an `s_curve_jump` shifts the active axis:
     ```bash
     python3 <mallet>/tools/mallet.py roster retire \
       --worker-id <worker-id> \
       --reason "<completed | hysteresis plateau | s_curve_jump>" \
       --repo <target>
     ```
5. **Externalized State & Compaction Hygiene**:
   - Keep all state on disk under `.mallet/` (or `--state-dir`), never inside ephemeral chat history.
   - Start each subsequent cycle from a fresh `mallet pulse` call.

## 4. Verification Gate

A goal-loop cycle is **ONLY** healthy when ALL of the following hold:
- **Thin Context Preserved**: Orchestrator invoked `mallet pulse` (`< 2,500` chars) and received `<= 10`-line Summary Envelopes without reading raw source diffs or full test logs.
- **Disjoint Ownership & Independent Review**: No two active workers overlap on `assigned_paths`, and every merged change passed a `verifier-reviewer` subagent.
- **Hysteresis Respected**: No worker was retired after 1–2 stalled cycles unless its objective finished or an `s_curve_jump` redirected the portfolio.

## 5. Provenance & Multiplayer Exit

1. **Inspect active vs. retired roster state**:
   ```bash
   python3 <mallet>/tools/mallet.py roster list --repo <target> --format json
   ```
2. **Record verified campaign milestones and telemetry** via `mallet campaign update-milestone`, `mallet meta record`, and `mallet record-audit` with `Mallet-*` trailers.
3. **Loop or stop cleanly**: Re-run `mallet pulse` for the next cycle, or retire remaining workers and close active campaigns when the goal budget completes.
