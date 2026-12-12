# Learnings: Ralph Mode (Fresh-Context Iterative Loops)

Ralph mode (popularized by Geoffrey Huntley's Ralph Wiggum loop) treats an autonomous coding agent as a **stateless pure function over repository state**: each iteration starts with a clean context window, reads state from the filesystem and git, executes one bounded task, verifies via hard backpressure, commits, and exits.

---

## Core Mechanism & Mental Model

- **Fresh Context Per Iteration**: Long-running agent sessions suffer from context rot — stale tool outputs, abandoned hypotheses, and contradictory partial edits accumulate in the context window and degrade reasoning quality. Ralph mode eliminates context rot by killing the session after every single task and spawning a fresh process.
- **Filesystem & Git as Durable Memory**: Nothing important lives only in conversation history. All persistent state is externalized into git commits, trailers, `.mallet/research/` JSON files, issue trackers, and `AGENTS.md`.
- **1-Task-Per-Loop Atomicity**: Each loop iteration selects exactly one atomic unit of work (one unaudited file/module, one failing invariant, one benchmark hypothesis), completes it end-to-end, verifies it, and lands or reverts it.
- **Backpressure Gates**: Automated, deterministic checks (compilers, typecheckers, unit tests, linters, locked verifiers) act as physical backpressure. An iteration cannot advance state unless every gate passes.
- **"Putting Up a Sign"**: Whenever an agent hits a subtle codebase trap, undocumented invariant, or recurring failure mode, it leaves a durable "sign" in the repo (a concise rule in `AGENTS.md`, a regression test, a linter rule, or a `dead_ends[]` entry in `.mallet/research/`) so the *next* fresh-context iteration does not step on the same rake.

```
┌──────────────────────────────────────────────────────────┐
│  1. Fresh context wakes up                               │
│  2. Read repo state (git log, mallet scan, .mallet/)     │
│  3. Pick ONE bounded task                                │
│  4. Execute edit + run deterministic backpressure gates  │
│  5. Pass? -> commit with Mallet-* trailers + exit        │
│     Fail? -> revert or log dead_end + "put up a sign"    │
└──────────────────────────────────────────────────────────┘
```

---

## Concrete Patterns Mallet Adopts

1. **Deterministic Single-Command Router & Outer Loop (`mallet next` + `ralph-loop.sh`)**: Instead of burning tokens every fresh turn manually invoking `status`, `issue budget-check`, `scan`, `research check-stale`, and `experiment status`, fresh-context workers call `mallet next --format json` to receive the exact next action, target files, and command. Drop-in outer-loop orchestration is provided by [ralph-loop.sh](../../templates/loops/ralph-loop.sh) (`mallet next --format json` → single bounded `$AGENT_CMD` turn → `verify-lock check` → `mallet status`, stopping cleanly on `max_iterations` or `stop`).
2. **Git-Trailer Incrementalism Instead of Session Memory**: Rather than relying on an agent remembering which files it audited 40 turns ago, `mallet scan --lens <lens>` reconstructs exact audit coverage from git history (`Mallet-*` trailers + `.mallet/audits/<run-id>.json` blob SHAs). A brand-new context immediately knows the exact delta of `never_audited` and `modified_since_audit` files.
3. **Disk-Backed Experiment & Island Ledger for Continuous Grinders**: Exhaustible lenses reconstruct state from `.mallet/audits/`, while continuous metric grinders (`mallet-metric-grind`, `mallet-math-proof`) persist iteration state in `.mallet/experiments/<run-id>.json` (schema: [experiment-ledger.schema.json](../../schemas/experiment-ledger.schema.json)) via `mallet experiment init|record|status`. Every fresh Ralph iteration deterministically reads `best_score`, `best_commit`, `consecutive_non_improving`, `plateau_triggered`, `recommended_escalation` (`continue | tier1_prior_art | tier2_island_branch | tier3_stop_and_log`), and per-island bests (`islands{}`) — eliminating amnesia and premature or overdue pivots.
4. **Scoped Single-Lens, Single-Target Iterations**: Every `mallet` skill (`mallet-bug-audit`, `mallet-security`, `mallet-efficiency`, etc.) enforces working on one bounded slice per iteration, committing a clean, self-contained PR/commit, and handing off cleanly.
5. **Structured "Signs" via Remispec Research**: Instead of bloating `AGENTS.md` into a 2,000-line dumping ground, `mallet` splits signs by scope:
   - Repo-wide invariants → concise line in `AGENTS.md` or automated linter/test.
   - Topic-specific failed approaches → `dead_ends[]` in `.mallet/research/<domain>/<slug>.json` (see [remispec-research-format.md](../remispec-research-format.md)).
6. **Progressive Disclosure in `AGENTS.md`**: Because every fresh iteration loads `AGENTS.md`, `mallet` keeps `AGENTS.md` minimal — acting strictly as a router to domain-specific `skills/*/SKILL.md` files so context budget stays focused on the actual code under edit.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests in Ralph Loops | Mallet Guardrail |
| :--- | :--- | :--- |
| **Context rot** | Agent keeps chaining 10 tasks in one session; starts hallucinating file contents or forgetting constraints. | Strict 1-task-per-loop exit rule; fresh context reads state via `mallet scan` and `mallet research lookup`. |
| **Amnesia / Infinite retry loop** | Fresh iteration lacks memory of why a previous iteration failed and retries the exact same broken optimization. | Mandatory `dead_ends[]` logging with `commit_sha` + `failure_reason` in `.mallet/research/` before reverting; mandatory `mallet research lookup` in every skill's Pre-flight. |
| **Sign bloat (`AGENTS.md` decay)** | Agents append verbose prose to `AGENTS.md` every loop until it consumes half the context window. | Keep `AGENTS.md` as a slim index; route durable negative knowledge to `.mallet/research/` and enforce mechanical rules via tests/linters. |
| **Reward hacking / Weak backpressure** | Agent deletes a failing test, weakens an assertion, or skips a check to make the loop "succeed." | Immutable SHA-256 locks via `mallet verify-lock` on verifiers/tests; require failing→passing repro tests for bug fixes. |
| **Self-judgment bias** | Agent declares its own refactor "cleaner" or "faster" without objective evidence. | Every skill mandates an external deterministic Verification Gate (repro test, before/after profile, or formal verifier). |
| **Local optima plateaus** | Fresh loops keep making tiny micro-tweaks to the same file without stepping back, or forget how many non-improving trials have elapsed. | Disk-backed `mallet experiment status` tracks `consecutive_non_improving` and triggers 3-tier plateau escalation: (1) `mallet-prior-art` research → (2) isolated island branch → (3) stop and log dead ends. |

---

## Mapping to Mallet Skills/CLI

- **Single-Command Outer-Loop Router**: `python3 <mallet>/tools/mallet.py next --format json` (and drop-in runner [templates/loops/ralph-loop.sh](../../templates/loops/ralph-loop.sh)) deterministically selects the next bounded action, target, and CLI command for each fresh-context iteration.
- **State Reconstruction**: `python3 <mallet>/tools/mallet.py status --repo .` (live `HEAD`-intersected coverage + active experiments) and `scan --lens <lens> --limit 1` pick the single highest-priority unaudited/modified target for the current loop.
- **Continuous Grinder State**: `python3 <mallet>/tools/mallet.py experiment init|record|status --run-id <id>` persists `.mallet/experiments/<run-id>.json` (`best_score`, `consecutive_non_improving`, `recommended_escalation`, `islands{}`) across fresh-context iterations.
- **Pre-Flight Memory Recall**: `python3 <mallet>/tools/mallet.py research lookup <topic>` loads prior `evidence[]` and `dead_ends[]` into the fresh context.
- **Backpressure Locking**: `python3 <mallet>/tools/mallet.py verify-lock check <lockfile>` ensures the backpressure harness was not tampered with during the iteration.
- **Durable Checkpoint**: `python3 <mallet>/tools/mallet.py record-audit --lens <lens> --files <paths...> --mode pr` writes `.mallet/audits/<run-id>.json` and emits `Mallet-*` git trailers so the next fresh iteration skips unchanged files.
- **Skills**: Enforced across all skills, anchored by [mallet-bootstrap](../../skills/mallet-bootstrap/SKILL.md) and [mallet-multiplayer](../../skills/mallet-multiplayer/SKILL.md).
