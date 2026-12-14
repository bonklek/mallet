---
name: mallet-goal-loop
description: Run a continuous, pipelined thin-orchestrator goal loop using machine-checked Goal Contracts (mallet goal), bounded mallet pulse telemetry, elastic hysteresis rosters, and 10-line Summary Envelopes.
---

# Mallet Thin-Orchestrator Goal Loop (Continuous Backbone)

## 1. Trigger & Scope

- **Trigger**: Running a continuous multi-campaign swarm or autonomous goal loop where one thin orchestrator drives a machine-checked Goal Contract to completion across exploitation, exploration, and compounding waves.
- **Archetype**: Continuous Orchestration Backbone (Meta-Skill — governs all downstream Mallet skills).
- **Hard Invariants (NEVER VIOLATE)**:
  1. **NEVER read raw source files or full diffs** into the orchestrator's context window.
  2. **NEVER edit source code or write tests** directly as the orchestrator.
  3. **NEVER perform code review directly** — always delegate review and verification to a dedicated `verifier-reviewer` subagent.
  4. **NEVER pass parent chat history or raw test logs** across agent boundaries. Enforce a strict `<= 10`-line **Summary Envelope** (`status`, `modified_files`, `verify_cmd`, `verify_ok`, `metric_delta`, `blockers`, `next_pointer`).
  5. **NEVER stop after 1 PR to ask the user** while `continue_loop` is `true` and the Goal Contract remains `active`.
- **Reference**: [`docs/learnings/orchestrator-goal-loop.md`](../../docs/learnings/orchestrator-goal-loop.md), [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/multi-agent-coordination.md`](../../docs/learnings/multi-agent-coordination.md).

## 2. Pre-flight (Mandatory Goal Contract Intake & Single-Pulse)

1. **Register or inspect the machine-checked Goal Contract BEFORE spawning any worker**:
   ```bash
   python3 <mallet>/tools/mallet.py goal set \
     --goal-id <goal-id> \
     --objective "<concise measurable objective>" \
     --criterion "c1::<criterion description>::<shell check cmd>" \
     --max-cycles 20 \
     --max-stalled-cycles 3 \
     --repo <target>
   python3 <mallet>/tools/mallet.py goal check --repo <target> --format json
   ```
   (Or invoke MCP tool `mallet_goal_manage`.) Verify `status: "active"` and `continue_loop: true` before dispatching work.
2. **Call `mallet pulse` as your sole orientation call** (or invoke MCP tool `mallet_pulse`):
   ```bash
   python3 <mallet>/tools/mallet.py pulse --repo <target> --format json
   ```
   Output stays strictly bounded (`< 2,500` chars JSON, `<= 35` lines text). Inspect `goal`, `s_curve_phase`, `portfolio`, `active_campaigns`, `roster_summary`, and prioritized `orchestrator_actions[]`.
3. **Externalize all state**: Persist durable memory under `.mallet/` (`orchestrator/goal.json`, `orchestrator/roster.json`, `campaigns/`, `meta/telemetry.jsonl`, `research/`), never in chat history.

## 3. Execution Loop (Continuous Pipelined `while continue_loop:`)

Run an event-driven, continuous loop until `mallet goal check` flips `continue_loop` to `false`:

1. **Maintain a Continuous 3–4 Worker Pipeline** (across strictly disjoint `assigned_paths`):
   - **Implementers (2–3 workers)**: Execute disjoint milestones or areas using one focused leaf skill each.
   - **Scout / Researcher (0–1 worker)**: Feed the next wave's AREAS, greenfield spikes, or prior-art research while implementers code.
   - **Independent `verifier-reviewer` (1 worker)**: Drain completed Summary Envelopes, audit diffs, and run locked verification gates.
   - Register every spawned worker via `mallet roster register`:
     ```bash
     python3 <mallet>/tools/mallet.py roster register \
       --worker-id <worker-id> \
       --role <role> \
       --objective-area "<bounded area>" \
       --assigned-path <path> \
       --retirement-threshold 3 \
       --repo <target>
     ```
2. **Wake on ANY Worker Summary Envelope (Event-Driven Pipelining)**:
   - Require every worker to return a `<= 10`-line Summary Envelope (`status`, `modified_files`, `verify_cmd`, `verify_ok`, `metric_delta`, `blockers`, `next_pointer`).
   - Record worker progress immediately via `mallet roster heartbeat` (pass `--artifact-digest <sha256>` when submitting a verifiable artifact):
     ```bash
     python3 <mallet>/tools/mallet.py roster heartbeat \
       --worker-id <worker-id> \
       --progress \
       --metric-delta <float> \
       --summary "<one-line outcome>" \
       --artifact-digest <sha256> \
       --repo <target>
     ```
   - Pass `--no-progress` when a worker stalls or fails verification.
   - Route completed implementer envelopes immediately to `verifier-reviewer` via `mallet roster review-queue --current-only`; refill freed path slots without idling the pipeline.
3. **Enforce Hysteresis Retirement (Prevent Spawn/Kill Thrashing)**:
   - Retire a worker **ONLY** when `cycles_without_progress >= retirement_threshold` (default `3`), its objective completes, or an `s_curve_jump` shifts the active axis:
     ```bash
     python3 <mallet>/tools/mallet.py roster retire \
       --worker-id <worker-id> \
       --reason "<completed | hysteresis plateau | s_curve_jump>" \
       --repo <target>
     ```
4. **Advance the Goal Contract and Plan the Next Tick**:
   ```bash
   python3 <mallet>/tools/mallet.py goal step --check --advance-cycle --progress --max-workers 4 --repo <target> --format json
   ```
   - `mallet goal step` (using `--max-workers`, while `mallet pulse` uses `--max-active-workers`) collapses `goal check` + `mallet pulse` into one bounded control-plane tick (`< 2,500` chars).
   - Act directly on `decision`: **`stop`** (terminate cleanly on `stop_reason`), **`retire`** (retire stalled `retire_workers`), **`dispatch`** (fill `dispatch_slots`), or **`wait`** (all slots busy).
   - Call `mallet goal check --advance-cycle --progress|--no-progress` and `mallet pulse --max-active-workers 4` separately whenever you need explicit `--no-progress` tagging.

## 4. Verification Gate

A continuous goal loop is **ONLY** healthy when ALL of the following hold:
- **Machine-Checked Goal Contract**: Every cycle evaluates real shell predicates via `mallet goal check`, exiting strictly on `goal_satisfied`, `plateau_stopped`, or `budget_exhausted`.
- **Thin Context Preserved**: Orchestrator relied on `mallet pulse` (`< 2,500` chars) and `<= 10`-line Summary Envelopes without reading raw diffs or full logs.
- **Disjoint Pipelining & Independent Review**: No two active workers overlap on `assigned_paths`, and every merged change passed a `verifier-reviewer` subagent.
- **Hysteresis Respected**: No worker was retired after 1–2 stalled cycles unless its objective finished or an `s_curve_jump` redirected the portfolio.

## 5. Provenance & Multiplayer Exit

1. **Inspect final goal and roster state**:
   ```bash
   python3 <mallet>/tools/mallet.py goal status --repo <target> --format json
   python3 <mallet>/tools/mallet.py roster list --repo <target> --format json
   ```
2. **Close the goal and retire remaining workers** once `continue_loop` is `false` (or when halting early):
   ```bash
   python3 <mallet>/tools/mallet.py goal close --reason "<final outcome>" --repo <target>
   ```
3. **Record verified provenance**: Ensure landed PRs carry `Mallet-*` trailers (`mallet record-audit`), campaign milestones are updated, and telemetry is recorded via `mallet meta record`.
