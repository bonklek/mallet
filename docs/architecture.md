# Mallet Architecture

Mallet turns idle or budgeted agent tokens into compounding repository improvements by combining **incremental audit provenance**, **non-duplicated shared research**, **strict verification gates**, and a **dual-mode multiplayer work loop**.

## 1. Two Hillclimb Archetypes

Not all improvement work terminates the same way. Treating an exhaustible audit like an infinite loop wastes tokens on low-signal churn; treating a continuous benchmark grinder like a file checklist stops too early.

### Archetype A: Exhaustible / Discovery Hillclimb
- **Goal**: Sweep a bounded surface (tracked files, endpoints, invariants, UI flows) to discover and fix concrete defects or gaps.
- **Termination Signal**: `mallet scan --lens <lens>` returns zero `never_audited` and zero `modified_since_audit` files, and the open issue queue for that lens is drained.
- **Work Unit**: A small batch of unaudited/modified files or a single validated issue.
- **Default Lenses**: `bug-audit`, `security`, `mutation-test`, `architecture`, `reliability`, `a11y-ux`, `prior-art`, `compat-audit`, `privacy-audit` (and discovery phases of `efficiency`, `formal-verify`, `fuzz-pbt`, `query-perf`, `finops-grind`, and `ci-perf`).
- **Multiplayer Behavior**: When the PR/issue execution queue drains, workers automatically flip to **Work-Generation Mode** and scan unaudited files for new validated issues. Once the surface is fully audited, they switch to the next lens.

### Archetype B: Continuous Metric Grinder
- **Goal**: Monotonically improve a quantitative objective function (`score`, `p99_ms`, `fast_p`, `ops/sec`, `(remaining_sorry_count, subgoal_count)`) against an immutable verifier.
- **Termination Signal**: Token/time budget exhausted, target threshold reached, or **Tier 3 Plateau** reached after exhausting prior-art research and island branches.
- **Work Unit**: A single hypothesis → patch → immutable verifier check → commit-on-win / reset-on-loss cycle ([`docs/learnings/yukon-regents-hills.md`](learnings/yukon-regents-hills.md), [`docs/learnings/metric-grinders.md`](learnings/metric-grinders.md)).
- **Default Lenses**: `metric-grind`, `math-proof`, `eval-grind`, `size-mem-grind` (and profiling/grinding phases of `efficiency`, `formal-verify`, `query-perf`, `finops-grind`, `fuzz-pbt`, and `ci-perf`).
- **Multiplayer Behavior**: **Does NOT auto-flip to issue generation** when an issue queue drains. Instead, workers keep running independent hypotheses or island branches against the locked verifier until the budget or plateau stop condition fires.

## 2. The 19-Lens Taxonomy

Each lens isolates a single quality dimension with its own provenance namespace (`Mallet-Lens: <lens>`) and verification gate. Four orchestration meta-skills (`mallet-bootstrap`, `mallet-autocritique`, `mallet-campaign`, and `mallet-multiplayer`) bring the catalog to 23 total skills:

| # | Lens | Archetype | Focus | Primary Gate | Skill |
|---|---|---|---|---|---|
| 1 | `bug-audit` | Exhaustible | Logic errors, edge cases, state corruption, data races | Failing → passing repro test | [`mallet-bug-audit`](../skills/mallet-bug-audit/SKILL.md) |
| 2 | `efficiency` | Hybrid | User-facing load times, hot paths, allocations, N+1 queries | Profiled before/after delta + green tests | [`mallet-efficiency`](../skills/mallet-efficiency/SKILL.md) |
| 3 | `prior-art` | Exhaustible | External algorithms, RFCs, competitor patterns, SOTA literature | Cited, deduped `.mallet/research/` entry | [`mallet-prior-art`](../skills/mallet-prior-art/SKILL.md) |
| 4 | `metric-grind` | Continuous | Scalar benchmark / kernel / solver / model optimization | SHA-256 locked `verifier.sh` + correctness oracle | [`mallet-metric-grind`](../skills/mallet-metric-grind/SKILL.md) |
| 5 | `security` | Exhaustible | Injection, authz/authn bypass, deserialization, secret/SSRF leaks | PoC test failing → passing + boundary check | [`mallet-security`](../skills/mallet-security/SKILL.md) |
| 6 | `mutation-test` | Exhaustible | Surviving mutants, weak assertions, untested branches | Mutant killed by new test; original suite green | [`mallet-mutation-test`](../skills/mallet-mutation-test/SKILL.md) |
| 7 | `architecture` | Exhaustible | High coupling, dead abstractions, leaky module boundaries | Rebuild Test + green tests + simpler diff | [`mallet-architecture`](../skills/mallet-architecture/SKILL.md) |
| 8 | `reliability` | Exhaustible | Timeouts, retries, idempotency, crash recovery, partial failures | Fault-injection repro failing → passing | [`mallet-reliability`](../skills/mallet-reliability/SKILL.md) |
| 9 | `a11y-ux` | Exhaustible | WCAG compliance, keyboard focus, ARIA, contrast, broken flows | Automated a11y audit + flow check | [`mallet-a11y-ux`](../skills/mallet-a11y-ux/SKILL.md) |
| 10 | `formal-verify` | Hybrid | State machines, concurrency, parsers, `unsafe` invariants | Discharged obligations + anti-vacuity mutation gate | [`mallet-formal-verify`](../skills/mallet-formal-verify/SKILL.md) |
| 11 | `math-proof` | Continuous | Conjectures, Lean 4 theorem proving, lemma DAG discharge | Falsify-first + zero `sorry` + `#print axioms` | [`mallet-math-proof`](../skills/mallet-math-proof/SKILL.md) |
| 12 | `fuzz-pbt` | Hybrid | Property-based invariants, coverage-guided fuzzing, parser crashes | Minimized counterexample → permanent regression test | [`mallet-fuzz-pbt`](../skills/mallet-fuzz-pbt/SKILL.md) |
| 13 | `eval-grind` | Continuous | Prompts, eval harnesses, agent trajectories, retrieval/routing quality | Locked held-out eval suite + statistical `verify-lock compare` | [`mallet-eval-grind`](../skills/mallet-eval-grind/SKILL.md) |
| 14 | `size-mem-grind` | Continuous | Binary/JS-bundle/Docker image size, peak RSS memory, cold start | Locked byte-size/RSS bench + green functional tests | [`mallet-size-mem-grind`](../skills/mallet-size-mem-grind/SKILL.md) |
| 15 | `query-perf` | Hybrid | SQL/ORM `EXPLAIN ANALYZE` cost, indexes, N+1 waterfalls, pagination | Locked seed `EXPLAIN ANALYZE` + exact result equivalence | [`mallet-query-perf`](../skills/mallet-query-perf/SKILL.md) |
| 16 | `compat-audit` | Exhaustible | Public API wire compatibility, CLI flags, expand-and-contract DB migrations | N-1 contract replay / migration up-down rollback test | [`mallet-compat-audit`](../skills/mallet-compat-audit/SKILL.md) |
| 17 | `finops-grind` | Hybrid | Cloud compute/storage/egress, CI minutes, LLM token unit cost | Locked unit-cost delta + preserved latency/quality SLO | [`mallet-finops-grind`](../skills/mallet-finops-grind/SKILL.md) |
| 18 | `privacy-audit` | Exhaustible | PII in logs/telemetry, retention/erasure, consent/cookies, secret leaks | Sentinel PII / deletion / consent regression test failing → passing | [`mallet-privacy-audit`](../skills/mallet-privacy-audit/SKILL.md) |
| 19 | `ci-perf` | Hybrid | CI critical-path latency, DAG parallelization, build/Docker caching, sharding | Locked test/check-count invariants + paired critical-path speedup | [`mallet-ci-perf`](../skills/mallet-ci-perf/SKILL.md) |
| 19 | `ci-perf` | Hybrid | CI critical-path wall-clock latency, caching, sharding, affected-path filtering | Locked test/check-count invariant + paired cold/warm CI duration delta | [`mallet-ci-perf`](../skills/mallet-ci-perf/SKILL.md) |

## 3. Multiplayer Dual-Mode State Machine

Swarms using [`skills/mallet-multiplayer/SKILL.md`](../skills/mallet-multiplayer/SKILL.md) operate in two coupled modes: **Work-Execution Mode (PRs)** and **Work-Generation Mode (Issues)**. This keeps workers productive without stepping on each other or spamming unvalidated tickets.

```mermaid
stateDiagram-v2
    [*] --> CheckArchetype
    CheckArchetype --> MetricGrindLoop : Continuous Metric Grinder
    CheckArchetype --> QueueCheck : Exhaustible / Discovery

    MetricGrindLoop --> MetricGrindLoop : Hypothesis -> Verify -> Commit/Revert
    MetricGrindLoop --> TierEscalation : Plateau Detected
    TierEscalation --> MetricGrindLoop : New Prior Art or Island Branch
    TierEscalation --> [*] : Tier 3 Stop & Log Dead Ends

    QueueCheck --> ExecutionMode : Validated Open Issues > 0
    QueueCheck --> GenerationMode : Open Issues == 0

    ExecutionMode --> QueueCheck : PR Merged / Issue Closed
    GenerationMode --> ExecutionMode : New Validated Issues Filed
    GenerationMode --> NextLens : scan returns 0 unaudited/modified files
    NextLens --> [*] : All target lenses exhausted
```

### Mode Transition Rules
1. **Execution Mode (Issues → PRs)**:
   - Workers claim one validated issue (passing `mallet issue validate <file>`), implement the fix, and satisfy the lens Verification Gate. They then run `mallet record-audit --mode pr` and open or land the PR.
2. **Automatic Flip to Generation Mode (Code → Issues)**:
   - When the open issue queue for the active lens is empty **and** the lens is **not** a Continuous Metric Grinder, workers flip to Generation Mode.
   - Workers run `mallet scan --lens <lens> --limit N`, inspect only `never_audited` or `modified_since_audit` files, and verify findings with concrete reproduction evidence. They validate each issue via `mallet issue validate` and record coverage via `mallet record-audit --mode issue`.
   - Once new validated issues exist, workers flip back to Execution Mode.
3. **Continuous Metric Grinder Exception**:
   - Lenses in Archetype B (`metric-grind`, `math-proof`) **never** auto-flip to filing discovery issues when a queue empties. They stay in the hypothesis → locked-verifier loop until budget exhaustion or Tier 3 Plateau.

### Cross-File / Boundary Audit Pass (Beyond File-Level Scans)
Single-file blob-SHA scanning catches localized defects, but emergent bugs cross file boundaries. Lock-order deadlocks, FFI/ABI mismatches, split authz/middleware chains, and caller/callee contract drift arise even when a neighbor's blob SHA did not change.

- Whenever `mallet scan` flags a file as `modified_since_audit`, agents MUST run a **Cross-File / Boundary Audit Pass**. Inspect direct callers, callees, and shared-state neighbors (locks, schemas, authz middleware, IPC/FFI types) alongside the modified file.
- Record cross-file audits with `scope_type: "subsystem"` (`mallet record-audit --scope-type subsystem ...`) listing all files in the inspected boundary.

### High-Ambition Work-Generation Engine (Autocritique → Campaign → Impact Floor)
File-level scanning alone can trap autonomous agents in low-ROI local nits. Setting `--ambition high` (or `"default_ambition": "high"` + `"min_impact_tier": "major"` in `.mallet/config.json`) activates a 3-stage strategic loop before file-level scanning:
1. **Autocritique ([`mallet-autocritique`](../skills/mallet-autocritique/SKILL.md))**: When no active campaign or `P0`/`major`/`breakthrough` issue exists, `mallet next --ambition high` emits `action: "run_autocritique"`. This directs the agent to zoom out and surface 3–5 subsystem/repo-wide **AREAS** for 10x rewards.
2. **Campaign ([`mallet-campaign`](../skills/mallet-campaign/SKILL.md))**: Converts the top AREA into a tracked `.mallet/campaigns/<id>.json` ledger (`mallet campaign init|add-milestone|update-milestone|close`) with a measurable `north_star` and ordered milestones. While milestones remain `pending` or `in_progress`, `mallet next --ambition high` emits `action: "advance_campaign"`.
3. **Anti-Triviality Impact Floor (`min_impact_tier`)**: `mallet issue create` and `mallet issue validate` enforce `--min-impact breakthrough|major|incremental`. Low-ROI nits fail closed with `ISSUE_TOO_MARGINAL` so agents consolidate or escalate into structural campaigns. See [`docs/learnings/ambition-and-work-generation.md`](learnings/ambition-and-work-generation.md).

### Explore vs. Exploit Work Generation (Greenfield Discovery)
Existing-code audits (**Exploit**) miss orthogonal capabilities absent from the repository (**Explore**). Control Plane v2 balances both modes via `allow_greenfield` and `exploration_ratio`:
- **Negative-Space Discovery ([`mallet-greenfield`](../skills/mallet-greenfield/SKILL.md))**: `mallet greenfield scan` surfaces absent capability archetypes; `propose` records candidate ideas, `promote` converts validated proposals into `breakthrough` campaigns, and `reject` logs `dead_ends[]` in `.mallet/research/`.
- **Dialed Routing**: When `allow_greenfield: true` is active and completed exploit campaigns outpace `exploration_ratio`, `mallet next` routes workers to greenfield discovery instead of grinding saturated surfaces.

### Meta-Compounding Auto-Routing & Scorecard
When `compounding_ratio > 0` and no active campaign exists, `mallet next` checks `mallet meta measure` telemetry. If trajectory reports `diminishing_returns`, it automatically routes to `run_meta_compounding` (`skills/mallet-compounding/SKILL.md`). `mallet report` also surfaces a Meta-Compounding scorecard across JSON, Markdown, and HTML outputs.

### Codebase Knowledge Graph & CoALA Episodic Memory
`mallet graph build|impact|context` indexes repository imports, reverse-dependency impact, and budget-capped working-memory slices. `mallet next` automatically injects matching CoALA episodic warnings from `.mallet/meta/episodic.jsonl` into returned payloads so workers avoid repeating prior failures.

### Executable Procedural Playbooks & Oracle Factory
`mallet playbook add|verify|prune|scaffold-oracle` turns recurring engineering fixes into self-testing procedural playbooks and generated regex oracles under `.mallet/playbooks/`. `mallet doctor` validates every registered playbook manifest, while `prune` retires stale or high-failure entries to prevent skill bloat.

### Inner-Loop Latency & Impact-Scoped Verification
`mallet loop profile` measures p50 and p95 durations across verification commands to expose inner-loop bottlenecks. `mallet verify --changed` uses the codebase knowledge graph to run only impacted tests, matching playbooks, and active locks for fast shift-left feedback.

### Pareto Harness & Process Evolution
`mallet evolve init|record|frontier|reflect|promote` tracks harness and workflow candidates on a 3D Pareto frontier (`quality`, `efficiency`, `safety`) guarded fail-closed by `mallet verify-lock`. GEPA-style trace reflection (`reflect`) clusters recurring failure tokens on the weakest axis before promoting non-dominated frontier winners.

### Exemplar Resource Toolkit & Visual-First Skills
`mallet resources list|match|show` matches repository signals to 8 curated domain exemplar packs in `resources/catalog.json` with anchored `pass_anchor` / `fail_anchor` rubrics. [`mallet-readme-explainer`](../skills/mallet-readme-explainer/SKILL.md) and [`mallet-visual-explainer`](../skills/mallet-visual-explainer/SKILL.md) pair these packs with visual-first Dual Coding and deterministic README/prose oracles.

### Thin-Orchestrator Goal Loop Backbone
[`mallet-goal-loop`](../skills/mallet-goal-loop/SKILL.md) pairs bounded `mallet pulse` telemetry (`< 2,500` chars) with elastic `mallet roster` hysteresis retirement so orchestrators never bloat context with raw diffs. Workers return `<= 10`-line Summary Envelopes and delegate verification to independent `verifier-reviewer` subagents.

### Closed-Loop 3-Axis Portfolio Controller & S-Curve Jump Protocol
`mallet meta allocate` synthesizes Wright's Law slope, S-curve phase, episodic memory, active playbooks, and graph readiness into normalized `exploit_pct`, `explore_pct`, and `compound_pct` budgets. On `plateau_saturation` or `regressing` phases, it triggers an explicit 3-step S-curve jump protocol spanning greenfield discovery, Pareto reflection, and failure distillation.

### Native MCP Server (`mallet-mcp`)
Agents supporting the Model Context Protocol can invoke Mallet directly over JSON-RPC 2.0 stdio via `mallet-mcp` (or `python3 <mallet>/tools/mallet_mcp.py`) without shell-wrapping CLI output. The zero-dependency server exposes structured tools for `mallet_status`, `mallet_next`, `mallet_scan`, `mallet_autocritique`, `mallet_greenfield_scan`, `mallet_campaign`, `mallet_research`, and `mallet_verify_lock`.

## 4. Shared Memory & Guardrails

Mallet replaces fragile chat history with durable repository artifacts under `.mallet/`:

| Directory | Purpose | Backing Tool / Schema |
|---|---|---|
| `.mallet/audits/` | Per-run `{path: blob_sha}` audit manifests | `mallet scan`, `mallet record-audit`, [`audit-manifest.schema.json`](../schemas/audit-manifest.schema.json) |
| `.mallet/campaigns/` | High-ambition north-star campaigns & milestones | `mallet campaign`, `mallet next --ambition high`, [`campaign.schema.json`](../schemas/campaign.schema.json) |
| `.mallet/research/` | Canonical `domain/slug` claims, `evidence[]`, `dead_ends[]` | `mallet research lookup/add`, [`research-claim.schema.json`](../schemas/research-claim.schema.json) |
| `.mallet/locks/` | SHA-256 locks for immutable verifiers & benchmarks | `mallet verify-lock create/check/run`, [`verifier-contract.schema.json`](../schemas/verifier-contract.schema.json) |

### 3-Tier Plateau Escalation
Every skill enforces the same anti-spinning protocol when 2–3 consecutive attempts fail to advance:
1. **Tier 1 — Prior-Art Research**: Invoke [`skills/mallet-prior-art/SKILL.md`](../skills/mallet-prior-art/SKILL.md) to search `.mallet/research/` and external SOTA before guessing again.
2. **Tier 2 — Island Branch**: Fork a fresh branch to test a fundamentally different structural or algorithmic hypothesis (MAP-Elites / island search; see [`docs/learnings/metric-grinders.md`](learnings/metric-grinders.md)).
3. **Tier 3 — Stop & Log Dead Ends**: Record failed approaches, commit SHAs, and root causes in `.mallet/research/` `dead_ends[]` and yield cleanly to the next task or lens.
