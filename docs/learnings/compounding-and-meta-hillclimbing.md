# Learnings: Compounding Acceleration & Meta-Hillclimbing ($d^2Q/dt^2$)

Standard autonomous loops optimize **first-order quality** ($dQ/dt$): fixing one bug, speeding up one query, or proving one lemma. Without periodic **second-order meta-hillclimbing** ($d^2Q/dt^2$) — upgrading the verification harness, feedback-loop speed, procedural skill library, and repository memory — improvement velocity flattens into diminishing returns.

```mermaid
flowchart LR
    CODE["Target Codebase & Verified Wins"] --> TELEM["Telemetry + Wright's Law OLS"]
    TELEM --> SCURVE["S-Curve Phase Classifier"]
    SCURVE --> ALLOC["3-Axis Portfolio Allocator"]
    ALLOC -->|"Exploit / Explore"| CODE
    ALLOC -->|"Compound / S-Curve Jump"| SUB["AST Graph + Playbooks + GEPA Evolve"]
    SUB -->|"Faster loops & stronger oracles"| CODE
```

Each cycle turns empirical commit and telemetry signals into an S-curve classification, dynamically shifting effort between exploitation, greenfield exploration, and compounding substrate upgrades.

---

## Core Mechanism & Mental Model

### 1. First-Order ($dQ/dt$) vs. Second-Order ($d^2Q/dt^2$) Hillclimbing
- **First-order work** directly improves product code under today's tools, test speed, and repo knowledge.
- **Second-order (meta) work** improves the *rate* at which future turns produce verified wins:
  - Cutting test/CI latency from 70s to 20s multiplies agent iterations per hour across every lens.
  - Adding a deterministic oracle or locked verifier eliminates entire classes of reward hacking and manual review.
  - Compressing hard-won repo knowledge into `.mallet/research/`, `contract_dependencies`, and `AGENTS.md` eliminates repeat exploration.
- **Early S-Curve Acceleration**: Allocating a bounded fraction (`compounding_ratio`, e.g., 5%–25%) of turns to second-order substrate upgrades bends the improvement curve upward before local optima flatten it.

### 2. Recursive Self-Improvement Literature
Three empirical systems show how to make self-improvement safe, grounded, and non-delusional:
- **Darwin Gödel Machine (DGM)**: Modifies its own agent tools and workflows, then keeps variants **only** if they beat prior versions on empirical coding benchmarks. Maintaining an open-ended archive of past variants allows branching from earlier ancestors whenever a self-modification stalls.
- **ADAS (Meta Agent Search)**: Treats agentic workflows and prompts as executable code searched in an archive against held-out evaluation suites. New designs explicitly inspect prior archive entries to avoid repeating failed patterns.
- **STOP (Self-Taught Optimizer)**: Recursively applies an improver scaffold to optimize the improver script itself against a fixed objective and immutable evaluator.
- **Shared Invariant**: Self-modification is **never** trusted on prose rationale alone. Every meta-upgrade must pass an empirical, locked verifier showing net improvement without regressing safety or correctness.

### 3. Compounding Engineering & Procedural Memory
- **Voyager Skill Libraries**: Autonomous agents compound fastest when solved sub-problems are crystallized into reusable, verified skills rather than re-derived from scratch on every task.
- **Compound Engineering (`Brainstorm → Plan → Work → Review → Compound`)**: Reserves a dedicated final phase after every shipped change. It codifies learnings, invariants, and checks so the next turn starts smarter.
- **Non-Parametric Repository Memory**: Model weights stay frozen between turns, so durable learning lives in git-tracked non-parametric memory. `.mallet/research/` (`evidence[]`, `dead_ends[]`), `contract_dependencies`, `CODEOWNERS`, and locked verifiers cut repeat exploration cost across fresh Ralph contexts.

### 4. AI-Era Velocity Measurement (Anti-Churn Telemetry)
Raw commit count and LOC churn are broken metrics in the AI era: an agent can emit 50 commits per day that merely thrash the same files. Meaningful compounding telemetry combines three signals:
- **DORA Rework Rate**: Fraction of commits whose subject starts with `fix` or `revert` and touches a file modified within the previous 48 hours (`rework_window_hours`). Rising rework exposes AI-inflated churn immediately.
- **SPACE / DevEx Feedback-Loop Latency**: Wall-clock time from edit to deterministic test/oracle verdict directly governs iteration throughput and context-switch cost.
- **Token Efficiency Per Verified Win**: Track verified wins (`Mallet-*` provenance commits) against repeat-churn files and knowledge-substrate growth across consecutive commit windows ($W_t$ vs. $W_{t-1}$).

### 5. Five Foundational Research Lineages (Operationalized in Campaigns 35–40)
Five external research lineages ground Mallet's self-accelerating program (persisted as reusable assets under `.mallet/research/compounding/`):
- **Wright's Law & Foster S-Curves** (`compounding/wrights-law-and-s-curve-dynamics`): Experience curves ($C_n = C_1 n^{-b}$) require institutionalized artifacts. Saturated S-curves demand deliberate regime jumps rather than grinding two short commit windows.
- **DORA, SPACE, DevEx & METR Velocity** (`compounding/dora-space-devex-metr-velocity`): Track Lead Time, CFR, First-Pass Acceptance Rate (FPAR), feedback-loop latency, and counterfactual before/after comparisons. Never treat raw LOC or commit counts as velocity while rework rises.
- **CoALA Memory & Repo Knowledge Graphs** (`compounding/coala-memory-and-repo-knowledge-graphs`): Separate Working, Episodic, Semantic, and Procedural memory. Pack minimal, AST/symbol-grounded context instead of flat keyword notes or full-repo dumps.
- **Voyager, Reflexion, ExpeL & GSE Skill Libraries** (`compounding/voyager-expel-gse-procedural-skills`): Distill verified solutions into executable skills and verbal failure lessons. Prune skills via Skill Relation Graphs to prevent unbounded bloat.
- **DGM, ADAS, AlphaEvolve & GEPA Harness Evolution** (`compounding/dgm-adas-alphaevolve-gepa-harness-evolution`): Evolve prompts, harnesses, and workflows using empirical archives, natural-language trace reflection, and Pareto frontiers. Never collapse quality, cost, and safety into one fragile scalar.

**Program Roadmap (Campaigns 35–40)**:
- **C35 (Empirical Telemetry & Learning Curves)**: Append-only `.mallet/meta/telemetry.jsonl`, OLS Wright's Law slope, S-curve phase classification, FPAR, and counterfactual `mallet meta compare`.
- **C36–C37 (CoALA Memory & Repo Knowledge Graph)**: Typed semantic/procedural retrieval, AST/symbol dependency graphs, and minimal high-precision context packing for fresh Ralph turns.
- **C38 (Verified Procedural Skill Library)**: Automated skill distillation, verification-gated registration, and GSE-style anti-bloat pruning.
- **C39–C40 (GEPA / DGM Pareto Harness Evolution)**: Reflective trace analysis and locked multi-objective Pareto evolution of agent prompts, routing policies, and workflows.

---

## Concrete Patterns Mallet Adopts

1. **Automated Compounding Telemetry (`mallet meta measure|record|compare`)**:
   - Inspects two consecutive git commit windows (`recent` $W_t$ vs. `prior` $W_{t-1}$, default `window_commits=20`) in a single `git log` pass.
   - Measures `verified_wins`, `rework_commits`, `rework_rate_pct` (48h same-file `fix`/`revert` window), and `repeat_churn_files` (files touched `>= 3` times per window).
   - Audits `knowledge_substrate` (`research_entries`, `active_dead_ends`, `verifier_locks`, `contract_dependencies`, `completed_campaigns`, `greenfield_proposals`, `knowledge_density_per_campaign`).
   - Classifies `acceleration.trajectory` into `superlinear_compounding`, `linear_steady`, `diminishing_returns`, or `insufficient_history`.
2. **Ranked Second-Order Leverage Opportunities**:
   - `mallet meta measure` emits 1–4 prioritized `meta_leverage_opportunities` across four categories: `knowledge-compression`, `feedback-loop-latency`, `procedural-skill-library`, and `evaluator-hardening`.
3. **Bounded `compounding_ratio` Control-Plane Dial**:
   - Configured per ambition tier (`0.0` conservative, `0.05` standard, `0.15` high, `0.25` moonshot; float in `[0.0, 1.0]`).
   - Explicit `mallet next --lens compounding` (or `--lens meta`) routes directly to `action: "run_meta_compounding"` and [mallet-compounding](../../skills/mallet-compounding/SKILL.md).

---

## Failure Modes & Guardrails

| Failure Mode | How Meta-Hillclimbing Goes Wrong | Mallet Guardrail |
| :--- | :--- | :--- |
| **AI-inflated churn (fake velocity)** | High commit rate hides rapid same-file `fix:`/`revert:` thrashing. | `mallet meta measure` tracks 48h DORA `rework_rate_pct` and `repeat_churn_files`, flagging `diminishing_returns`. |
| **Infinite meta-yak-shaving** | Swarm spends 100% of tokens building tools and frameworks while shipping zero product wins. | Bound meta investment via `compounding_ratio` (`0.05–0.25`) and require every meta upgrade to show measurable `dQ/dt` lift. |
| **Unverified self-modification** | Agent edits its own harness or oracle to make metrics look artificially better (DGM/STOP failure mode). | Lock core verifiers via `mallet verify-lock check-all --strict`; validate meta changes on held-out checks and independent `@verifier` gates. |
| **Context-bloating memory** | Dumping verbose logs into `AGENTS.md` slows every fresh Ralph turn instead of accelerating it. | Keep `AGENTS.md` as a slim router; shard negative knowledge into `.mallet/research/<domain>/<slug>.json` and compact old audits via `mallet audit-compact`. |
| **Orphaned knowledge substrate** | Campaigns finish without recording `dead_ends[]` or `contract_dependencies`, so future swarms repeat old mistakes. | Track `knowledge_density_per_campaign` in `mallet meta measure` and flag `knowledge-compression` opportunities when density drops. |

---

## Mapping to Mallet Skills/CLI

- **Meta-Compounding Skill**: [mallet-compounding](../../skills/mallet-compounding/SKILL.md)
- **CLI Commands**:
  - `mallet meta measure [--window-commits 20] [--rework-window-hours 48] [--repo PATH] [--state-dir PATH] [--format text|json]`
  - `mallet meta record --campaign-id <id> --lens <lens> [--verified-win|--no-verified-win] [--first-pass|--no-first-pass] [--wall-clock-sec S] [--verify-sec S] [--repo PATH]`
  - `mallet meta compare --before <ref> [--after HEAD] [--window-commits 20] [--rework-window-hours 48] [--repo PATH]`
  - `mallet next --lens compounding --repo .` (routes to `run_meta_compounding`)
  - `mallet ambition set --compounding-ratio 0.15 --repo .`
- **Companion Guides**: [ambition-and-work-generation.md](./ambition-and-work-generation.md), [ralph-mode.md](./ralph-mode.md), [token-roi-and-stopping.md](./token-roi-and-stopping.md), and [ci-optimization.md](./ci-optimization.md).
