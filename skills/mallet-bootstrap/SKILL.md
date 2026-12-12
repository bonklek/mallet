---
name: mallet-bootstrap
description: Onboard any target repository into Mallet, initialize .mallet/ state, select the right hillclimb archetype and lens, and launch the first verified loop.
---

# Mallet Bootstrap

## 1. Trigger & Scope

- **Trigger**: Starting a Mallet session or swarm inside a target repository for the first time, switching lenses after exhausting one, or deciding where tokens will have the highest ROI.
- **Scope**: Target repository initialization (`.mallet/`), archetype classification (Exhaustible/Discovery vs. Continuous Metric Grinder), lens selection, and handoff to the chosen lens skill (plus [`mallet-multiplayer`](../mallet-multiplayer/SKILL.md) for swarms).
- **Reference**: [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md).

## 2. Pre-flight

1. **Confirm target repo is a clean git worktree**:
   ```bash
   git -C <target> status --short
   ```
2. **Initialize Mallet state & run pre-flight readiness check** (idempotent; creates `.mallet/{audits,research,locks,issues,experiments}` and `.mallet/config.json`, then verifies Python, git, config, state dir, and optional toolchains):
   ```bash
   python3 <mallet>/tools/mallet.py init --repo <target>
   python3 <mallet>/tools/mallet.py doctor --repo <target>
   ```
3. **Check next action (prefer `--ambition high` to avoid marginal file-level nits), cross-lens health & existing shared research** before picking work so you get deterministic routing and see active campaigns, coverage, stale dead ends, active locks, and issue budgets:
   ```bash
   python3 <mallet>/tools/mallet.py next --ambition high --lenses bug-audit,security,reliability --repo <target>
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --repo <target>
   ```
   - When `mallet next --ambition high` emits `action: "run_autocritique"`, run [`skills/mallet-autocritique/SKILL.md`](../mallet-autocritique/SKILL.md) → [`skills/mallet-campaign/SKILL.md`](../mallet-campaign/SKILL.md) first to define a high-impact north-star campaign before scanning individual files.
4. **Probe unaudited surface** across candidate lenses (use repeatable `--path` to scope to a specific monorepo subtree):
   ```bash
   python3 <mallet>/tools/mallet.py scan --lens bug-audit --path src/ --repo <target> --limit 10
   ```

## 3. Execution Loop

1. **Profile the target repo & monorepo boundaries**:
   - Detect language(s), build/test commands, workspace/monorepo layout (`CODEOWNERS`, workspace manifests like `pnpm-workspace.yaml`, `Cargo.toml`, `go.work`, `pyproject.toml`), and generated/vendored directories (`*.pb.go`, `*_generated.*`, `vendor/`, `dist/`, `node_modules/`).
   - Populate `.mallet/config.json` with explicit `ignore_globs` (excluding generated/vendored/deprecated trees), `priority_paths` (critical-path subsystems, entrypoints, core libraries), optional `default_ambition` (`"high"` recommended to enforce Autocritique → Campaign framing) and `min_impact_tier` (`"major"` recommended to block low-ROI nits with `ISSUE_TOO_MARGINAL`), optional `default_snapshot` (`"head"` or `"worktree"` if auditing uncommitted edits), and optional `contract_dependencies` (mapping shared contract/type/schema files to dependent packages so contract changes automatically reopen affected dependents as `stale_dependency`).
   - If the target repo forbids `.mallet/` files in-tree, configure **Zero-Pollution Mode** using `--state-dir PATH` (or `MALLET_STATE_DIR=PATH` pointing at a local directory or orphan branch `mallet-state` worktree); `record-audit` automatically emits portable `state://audits/<run-id>.json` trailers so no local home paths enter git history.
2. **Ground repo-specific workloads & threat models** (mandatory before launching `efficiency` or `security`):
   - **For `efficiency`**: Define and record a concrete **target workload** in `.mallet/research/` (e.g., `efficiency/target-workload`): exact user-facing command/endpoint/UI flow, representative input size, profiler command, and baseline median/p95 numbers. Never optimize cold paths without a grounded workload.
   - **For `security`**: Define and record a concrete **threat model** in `.mallet/research/` (e.g., `security/threat-model`): untrusted input surfaces, trust boundaries, attacker capabilities, and sensitive assets/secrets.
3. **Classify the goal into an Archetype**:
   - **Exhaustible / Discovery**: Choose one of `bug-audit`, `security`, `reliability`, `mutation-test`, `architecture`, `a11y-ux`, `prior-art` (or discovery phase of `efficiency` / `formal-verify`).
   - **Continuous Metric Grinder**: Choose `metric-grind` or `math-proof` when an objective quantitative metric or theorem target exists.
4. **Select the highest-leverage starting lens**:
   - No tests or broken baseline? Start with `bug-audit` or `mutation-test`.
   - Slow startup, sluggish UI, or high CPU/memory? Start with `efficiency`.
   - External-facing API/auth/parsers? Start with `security` or `formal-verify`.
   - Benchmark/kernel/solver leaderboard? Lock the evaluator and start `metric-grind`.
5. **Establish Ralph hygiene**: Define a single bounded task per iteration and ensure every worker runs with fresh context ([`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md)).
6. **3-Tier Plateau Escalation** (when onboarding hits a blocked build/test environment):
   - **Tier 1 (Prior-Art Research)**: Check repo docs, CI workflows, and `.mallet/research/` for known setup steps.
   - **Tier 2 (Island Branch)**: Test an isolated minimal harness/repro branch for a single module rather than blocking on the entire monorepo.
   - **Tier 3 (Stop & Log Dead Ends)**: Record the exact environment blocker in `.mallet/research/` (`dead_ends[]`) and escalate to the user/coordinator.

## 4. Verification Gate

Before handing off to a lens skill, verify all four bootstrap invariants:
- `.mallet/config.json` exists with `ignore_globs` (generated/vendored excluded) and `priority_paths` populated for the repo/monorepo.
- If launching `efficiency`, a grounded **target workload** is recorded in `.mallet/research/`; if launching `security`, a grounded **threat model** is recorded in `.mallet/research/`.
- `python3 <mallet>/tools/mallet.py scan --lens <chosen-lens> --repo <target> --limit 5` exits `0` and lists real source files.
- The target repo's baseline test or benchmark command runs and its baseline result is recorded.
- For Continuous Metric Grinders, the evaluator is locked via `python3 <mallet>/tools/mallet.py verify-lock create --run-id <id> <files...>` and verified via `python3 <mallet>/tools/mallet.py verify-lock check-all --strict --require-lock <id> --repo <target>` (and wired into CI via `MALLET_REQUIRED_LOCKS` / `MALLET_STRICT_LOCKS` in [`templates/ci/mallet-verify.yml`](../../templates/ci/mallet-verify.yml)).

## 5. Provenance & Multiplayer Exit

- Commit `.mallet/config.json` (and any initial `.mallet/locks/` file) so all swarm workers inherit the same baseline.
- If running a multi-agent swarm, immediately load [`skills/mallet-multiplayer/SKILL.md`](../mallet-multiplayer/SKILL.md) to govern Issues ↔ PRs routing.
- Otherwise, transition directly into the selected lens skill under `skills/mallet-<lens>/SKILL.md`.
- Log any repo-specific setup pitfalls or non-working commands in `.mallet/research/` via `mallet research add` so future sessions skip trial-and-error.
- After long multi-session campaigns, roll up superseded manifests per lens with `python3 <mallet>/tools/mallet.py audit-compact --lens <lens> --repo <target>`.
