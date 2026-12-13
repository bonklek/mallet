# Learnings: Multi-Agent Swarm Coordination (8–12 Simultaneous Workers)

Scaling an autonomous hillclimbing loop from 1 agent to 8–12 concurrent workers does not automatically yield an 8x speedup. Without strict ownership boundaries, conflict-free state formats, and independent verification, concurrency collapses into **merge storms, duplicate work, stale-state corruption, and self-judgment loops**. This document distills the coordination architecture proven while building and dogfooding `mallet`.

---

## Core Mechanism & Mental Model

### 1. Strict Disjoint File Ownership (Including Test Files)
- **Rule**: Two concurrent builders must NEVER edit the same file in the same wave. This includes shared test files (`tests/test_verifier_and_issues.py`) and shared index files (`.mallet/research/INDEX.json`).
- **Sharding Strategy**: Partition work by **module + dedicated test file**, **monorepo subtree** (`mallet scan --path services/auth/`), or **disjoint Lean 4 lemmas** in a `sorry`-skeleton DAG. For example, `tooling` owns `git_audit.py`/`status.py`/`next_action.py`/`cli.py`. `tooling-guards` owns `verifier_guard.py`/`experiment_ledger.py` + `test_verifier_guard_extra.py`, while `tooling-collab` owns `issue_validator.py`/`research_dedup.py` + `test_issue_collab.py`.
- **Single-Committer Serialization**: Workers edit their disjoint slices and report `[done]` without running `git commit`; a coordinator verifies cleanly merged state and owns commits/pushes, eliminating rebase races.

### 2. Four-Role Critique Pipeline (`autocritique` → `specifier` → `builders` → `verifier`)
Conflating problem discovery, specification, implementation, and verification in one agent produces tunnel vision and self-judgment bias. Splitting them into a pipelined loop creates continuous, high-signal hillclimbing:
1. **`autocritique` (Persistent High-Level Critic — AREAS Only)**: Forbidden from writing code or tickets. Inspects the actual merged codebase adversarially and surfaces broad structural **AREAS** (blind spots, failure modes, architectural tensions).
2. **`specifier` (Need Architect — Concrete NEEDS)**: Translates AREAS into prioritized, non-duplicated **NEEDS** (`NEED-ID`, exact target files, concrete spec, executable acceptance criteria), partitioned across builders with **zero overlapping file ownership**.
3. **Parallel `builders` (Execution Swarm)**: Execute disjoint NEEDS simultaneously at full parallelism and report crisp `[done]` summaries.
4. **`verifier` (Independent Quality Gate & Dogfooder)**: Never writes production features. It runs full test suites, schema validation, CLI-to-doc parity checks, and live dry-runs on temporary git repos. It then hands the verified state back to `autocritique` for the next wave.

```
┌──────────────┐   AREAS    ┌──────────────┐  Disjoint NEEDS  ┌────────────────────┐
│ autocritique │───────────►│  specifier   │─────────────────►│ Parallel Builders  │
└──────▲───────┘            └──────────────┘                  │ (disjoint files)   │
       │                                                      └─────────┬──────────┘
       │ Verified codebase                                              │ [done]
       │                                                      ┌─────────▼──────────┐
       └──────────────────────────────────────────────────────┤  coordinator +     │
                                                              │  independent       │
                                                              │  verifier gate     │
                                                              └────────────────────┘
```

### 3. Lease-Based Work Partitioning & Open-PR Awareness
- In asynchronous multiplayer repos without a central coordinator, duplicate work happens in two ways. Two workers grab the same issue, or one worker edits files already modified by an in-flight PR.
- **Claim-before-Code**: Before writing code, every worker acquires a timed lease via `mallet issue claim`. Pass `--prs-json` from `gh pr list --state open --json number,title,headRefName,files,url`. Active leases fail with `LEASE_HELD`; overlapping in-flight PRs fail with `OPEN_PR_COLLISION`.
- **Strict Expiry**: `--force-expired` only reclaims genuinely expired leases (`lease_expires_at <= now`); active leases held by another worker are never stolen. On completion, `mallet issue release --pr-url <url>` preserves `released_by`, `released_at`, `pr_url`, and `claim_history[]` for auditability.

### 4. Conflict-Free State & Out-of-Tree OS Locking
- **Sharded Append-Only Files**: Never maintain a monolithic shared JSON file rewritten on every operation. `mallet` stores one file per audit run (`.mallet/audits/<run-id>.json`) and one per experiment (`.mallet/experiments/<run-id>.json`). Research lives in one file per topic (`.mallet/research/<domain>/<slug>.json`). `INDEX.json` is generated strictly on demand via `mallet research reindex` — never auto-rewritten by `research add` — eliminating PR merge conflicts.
- **Out-of-Tree Atomic Locking**: Concurrent local workers sharing `--state-dir` synchronize via OS locks stored **outside** `.mallet/` (`<tempdir>/mallet-locks/<sha256(state_dir)[:16]>/<name>.lock`). Locking uses `fcntl.flock` (POSIX), `msvcrt.locking` (Windows), or an `O_CREAT | O_EXCL` spin-wait fallback, paired with temp-file + `os.replace()` atomic writes. This prevents both file corruption and untracked `*.lock` dirtiness in `git status`.

---

## Concrete Patterns Mallet Adopts

1. **Zero-Overlap Wave Dispatch**: Every wave partitions target files and test files cleanly across builders before dispatch; any cross-cutting CLI wiring (`cli.py`) belongs to a single designated owner.
2. **Board/Event-Driven Handoffs Without Polling**: Workers sleep cleanly between waves instead of polling in loops. They tag only the next acting peer (`@verifier`, `@specifier`, `@coordinator`) so idle agents burn zero tokens.
3. **Subtree & Cluster Scoping for Monorepos**: Large repos are partitioned across concurrent swarms via `mallet scan --path <prefix>` and `scan --format json` directory `clusters`.
4. **Live Forge + PR Bridging**: Keep local swarms synced with live GitHub/GitLab state via `--forge-json` and `--prs-json`. Pass them to `mallet status --forge-json`, `mallet issue budget-check --forge-json`, `mallet issue validate --forge-json --prs-json`, and `mallet issue claim --prs-json`.
5. **Independent Verification Before Next Critique**: No wave is considered landed until tests, runtime-to-schema contract checks, link checks, and live CLI dry-runs pass under an independent verifier.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests in 8–12 Worker Swarms | Mallet Guardrail |
| :--- | :--- | :--- |
| **Merge storms on shared index/test files** | Parallel workers all append to `INDEX.json` or `tests/test_cli.py`, creating constant git merge conflicts. | Sharded one-file-per-entity writes (`research add` skips `INDEX.json`); assign dedicated per-worker test files (`test_issue_collab.py`, `test_verifier_guard_extra.py`). |
| **Duplicate work & open-PR collisions** | Two async workers fix the same bug or refactor overlapping files simultaneously. | `mallet issue claim --prs-json` (`LEASE_HELD`, `OPEN_PR_COLLISION`), `mallet issue validate --forge-json --prs-json`, and `mallet scan --path` partitioning. |
| **Self-judgment bias** | Builder writes code, writes weak tests, and declares victory while subtle fail-open bugs or doc drift remain. | Dedicated `@verifier` role (never authors features) + persistent `@autocritique` role (AREAS only) + runtime-to-schema contract suite (`tests/test_schemas.py`). |
| **Concurrent `--state-dir` corruption** | Two local workers read-modify-write the same topic/experiment JSON simultaneously and drop `evidence[]` or `dead_ends[]`. | Atomic temp-file + `os.replace()` under out-of-tree OS lock (`<tempdir>/mallet-locks/<hash>/<name>.lock`) with cross-platform fallback. |
| **Untracked `.mallet/*.lock` pollution** | Lockfiles placed inside `.mallet/` show up as dirty untracked files in `git status` and get committed accidentally. | Lockfiles live strictly in `tempfile.gettempdir()/mallet-locks/`, never inside the target repo or `.mallet/`. |
| **Local-optima / spec-drift amplification** | Builders polish low-value details because no one steps back to audit system-level blind spots. | Alternating Wave cadence: `autocritique` (adversarial whole-repo audit) → `specifier` (prioritized P0/P1/P2 NEEDS) → parallel builders → `verifier`. |

---

## Mapping to Mallet Skills/CLI

- **Multiplayer Coordination Skill**: [mallet-multiplayer](../../skills/mallet-multiplayer/SKILL.md) (Dual-Mode Issues ↔ PRs, `gh` forge/PR bridge, claim-lease protocol, Zero-Pollution `--state-dir`).
- **Single-Command Turn Router**: `mallet next [--lens LENS] [--path PREFIX] [--forge-json PATH] [--prs-json PATH] --format json` and [templates/loops/ralph-loop.sh](../../templates/loops/ralph-loop.sh).
- **Lease & Collision CLI**:
  - `mallet issue validate <issue-file> --forge-json <issues.json> --prs-json <prs.json>`
  - `mallet issue claim <issue-file> --worker <id> --lease-minutes 60 --prs-json <prs.json>`
  - `mallet issue release <issue-file> --worker <id> --pr-url <url>`
- **Subtree Partitioning**: `mallet scan --lens <lens> --path <subtree>` and `mallet status --forge-json <issues.json>`.
- **Research Concurrency**: `mallet research add` (sharded, locked, conflict-free) and `mallet research reindex` (on-demand deterministic `INDEX.json`).
