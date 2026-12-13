# Learnings: Thin Orchestrator Goal Loop, Context Hygiene & Elastic Rosters

A fat supervisor that reads raw source files, massive diffs, and verbose test logs into its own context window rots quickly and caps swarm throughput. Sustaining multi-campaign autonomy requires a **Thin Orchestrator** that stays strictly on high-signal telemetry, manages **elastic workers with hysteresis**, and enforces **compact Summary Envelopes** with independent review separation.

```mermaid
flowchart LR
    PULSE["mallet pulse (bounded snapshot)"] --> EVAL["Evaluate Portfolio & Roster Actions"]
    EVAL -->|"Spawn / Route"| IMPL["Implementer Worker (isolated context)"]
    IMPL -->|"Summary Envelope <= 10 lines"| REV["Verifier-Reviewer Subagent"]
    REV -->|"Verified Win / Reject"| HB["mallet roster heartbeat"]
    HB -->|"cycles_without_progress >= threshold"| RETIRE["mallet roster retire (hysteresis)"]
    HB -->|"Progress"| PULSE
    RETIRE --> PULSE
```

Each turn compresses raw execution behind isolated subagents so the orchestrator consumes only bounded telemetry (`mallet pulse`) and 10-line Summary Envelopes.

---

## Core Mechanism & Mental Model (3 Research Lineages)

### 1. Thin Orchestrator & Context Hygiene
- **Lineage**: `.mallet/research/orchestration/thin-orchestrator-context-hygiene` (Anthropic Multi-Agent Research System, externalized state, observation masking).
- **Principle**: Treat subagents as **information compression funnels**. Subagents absorb noisy file reads, compiler errors, and multi-file diffs inside isolated context windows and return only verified deltas.
- **Mechanical Guard**: `mallet pulse` packs S-curve phase, Wright's Law slope, FPAR, portfolio mix, campaigns, roster health, and prioritized actions into one snapshot. Output stays bounded under 2,500 chars JSON (<= 35 lines text).

### 2. Elastic Worker Lifecycle: Marginal Utility & Hysteresis
- **Lineage**: `.mallet/research/orchestration/elastic-worker-hysteresis-and-marginal-utility`.
- **Principle**: Coordination overhead scales nonlinearly with active worker count. Spawn workers on demand (`Th_high`) only when disjoint work exists, and retire stalled workers cleanly.
- **Dual-Threshold Hysteresis**: Never kill a worker after one stalled turn (prevents spawn/kill thrashing). `mallet roster heartbeat` tracks `cycles_without_progress` and recommends retirement only when `cycles_without_progress >= retirement_threshold` (default `3`).

### 3. Summary Envelopes & Independent Review Separation
- **Lineage**: `.mallet/research/orchestration/summary-envelope-and-review-separation`.
- **Principle**: Workers return a strict **Summary Envelope** (<= 10 lines): `status`, `modified_files`, `verify_cmd`, `verify_ok`, `metric_delta`, `blockers`, and `next_pointer`.
- **Review Separation**: The orchestrator never reviews raw diffs itself. It routes verification and code review to a dedicated `verifier-reviewer` role so implementers never self-judge and orchestrator context stays thin.

---

## Failure Modes & Guardrails

| Failure Mode | How Orchestrators Degrade | Mallet Guardrail |
| :--- | :--- | :--- |
| **Fat supervisor context rot** | Orchestrator reads raw files, full git diffs, and 500-line test logs directly. | Poll `mallet pulse` (< 2,500 chars) and enforce <= 10-line Summary Envelopes from workers. |
| **Static permanent worker pools** | Idle or saturated workers burn quota and create file-claim contention. | Track `active_count <= max_active_workers` and retire plateaued workers via `mallet roster retire`. |
| **Spawn/kill thrashing** | Killing a worker after 1 slow turn wastes setup context and loses momentum. | Hysteresis gate in `mallet roster heartbeat`: recommend retirement only at `cycles_without_progress >= retirement_threshold`. |
| **Self-judging implementers** | Authoring agents rubber-stamp weak tests or subtle regressions. | Delegate verification to an independent `verifier-reviewer` role via `orchestrator_actions`. |

---

## Mapping to Mallet CLI & MCP

- **CLI Commands**:
  - `mallet pulse [--ambition TIER] [--strategy STRATEGY] [--max-active-workers 4] [--repo PATH] [--state-dir PATH] [--format text|json]`
  - `mallet roster register --worker-id ID --role ROLE --objective-area TEXT [--assigned-path P ...] [--retirement-threshold 3] [--repo PATH]`
  - `mallet roster heartbeat --worker-id ID --progress|--no-progress [--metric-delta FLOAT] [--summary TEXT] [--repo PATH]`
  - `mallet roster list [--status active|retired] [--repo PATH]`
  - `mallet roster retire --worker-id ID [--reason TEXT] [--repo PATH]`
- **Native MCP Tools**: `mallet_pulse` and `mallet_roster_manage` (`list|register|heartbeat|retire`).
- **Companion Guides**: [multi-agent-coordination.md](./multi-agent-coordination.md), [ralph-mode.md](./ralph-mode.md), [compounding-and-meta-hillclimbing.md](./compounding-and-meta-hillclimbing.md), and [mallet-multiplayer](../../skills/mallet-multiplayer/SKILL.md).
