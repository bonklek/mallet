# Mallet Agent Harness Integrations

Drop-in outer-loop adapters, prompt templates, and parallel swarm dispatchers connecting **Mallet** (`tools/mallet.py`) to coding agent CLIs (Claude Code, Codex, or any custom CLI) with Zero-Pollution `--state-dir` support and fail-closed `verify-lock check` enforcement.

## Components

| Component | Path | Purpose |
|---|---|---|
| **Claude Code Ralph Loop** | [`claude-code/run-mallet-ralph.sh`](claude-code/run-mallet-ralph.sh) | Fresh-context outer loop: `mallet next --format json` -> render prompt -> `claude -p` -> `mallet verify-lock check` -> `mallet status`. |
| **Codex / Astra Persistent Adapter** | [`codex/run-mallet-astra.sh`](codex/run-mallet-astra.sh) | Bounded-deadline persistent reasoning run seeded from `mallet status --format json` + `mallet next --format json`, with hard wall-clock timeout and post-run `verify-lock check`. |
| **Parallel Swarm Dispatcher** | [`swarm/dispatch-workers.sh`](swarm/dispatch-workers.sh) | Runs `mallet scan --format json`, bin-packs disjoint `--path` subtrees across `N` workers (`worker-1..N`), claims local issue leases via `mallet issue claim --worker worker-$i`, and launches parallel workers. |
| **Fresh-Context Prompt Template** | [`prompts/iteration-prompt.md`](prompts/iteration-prompt.md) | Reusable prompt template populated from `mallet next --format json` for any coding agent CLI. |

## Prerequisites

- **Python 3** (stdlib only) + **git**
- **Mallet CLI**: Each script auto-resolves `mallet` in this order:
  1. `--mallet-bin /path/to/tools/mallet.py` (or `MALLET_BIN`)
  2. `mallet` on `PATH` (via `pip install -e <mallet>`)
  3. `<mallet>/tools/mallet.py` relative to `integrations/`
- **Zero-Pollution Mode**: Pass `--state-dir /path/to/state` (or export `MALLET_STATE_DIR=/path/to/state`) to keep the target repository's `git status --porcelain` clean.

All `.sh` adapters support **`--dry-run`** so you can smoke-test routing, prompt rendering, partitioning, and lock verification without live API keys or agent CLIs installed.

---

## Quickstart & Smoke Tests

### 1. Claude Code Ralph Loop (`run-mallet-ralph.sh`)

```bash
# Smoke-test without calling Claude Code (Zero-Pollution state dir optional):
./integrations/claude-code/run-mallet-ralph.sh \
  --repo /path/to/target-repo \
  --lens bug-audit \
  --state-dir /tmp/mallet-state \
  --dry-run

# Live run (5 fresh-context iterations):
./integrations/claude-code/run-mallet-ralph.sh \
  --repo /path/to/target-repo \
  --lens bug-audit \
  --mode hybrid \
  --max-iterations 5 \
  --state-dir /tmp/mallet-state
```

### 2. Codex / Astra Bounded-Deadline Run (`run-mallet-astra.sh`)

```bash
# Smoke-test seeding from `mallet status` + `mallet next`:
./integrations/codex/run-mallet-astra.sh \
  --repo /path/to/target-repo \
  --lens efficiency \
  --deadline-seconds 1800 \
  --max-pivots 3 \
  --state-dir /tmp/mallet-state \
  --dry-run

# Live bounded-deadline Codex run:
./integrations/codex/run-mallet-astra.sh \
  --repo /path/to/target-repo \
  --lens efficiency \
  --deadline-seconds 1800 \
  --codex-flags "--full-auto" \
  --state-dir /tmp/mallet-state
```

### 3. Parallel Swarm Dispatcher (`dispatch-workers.sh`)

```bash
# Smoke-test disjoint --path partitioning, issue lease commands, and scoped `mallet next`:
./integrations/swarm/dispatch-workers.sh \
  --repo /path/to/target-repo \
  --lens bug-audit \
  --workers 3 \
  --state-dir /tmp/mallet-state \
  --dry-run

# Live parallel dispatch (defaults to launching run-mallet-ralph.sh per worker):
./integrations/swarm/dispatch-workers.sh \
  --repo /path/to/target-repo \
  --lens bug-audit \
  --workers 3 \
  --lease-minutes 60 \
  --max-iterations 5 \
  --state-dir /tmp/mallet-state
```

To use a custom worker harness instead of Claude Code, pass `--worker-cmd /path/to/your-worker.sh` (it receives `--repo`, `--lens`, `--mode`, `--max-iterations`, `--worker-id`, `--state-dir`, and disjoint `--path` flags).

### 4. Customizing the Prompt Template (`prompts/iteration-prompt.md`)

Pass `--prompt-template /path/to/custom-prompt.md` to `run-mallet-ralph.sh` or `run-mallet-astra.sh`. Supported placeholders:

- `{{MALLET_ROOT}}`, `{{TARGET_REPO}}`, `{{STATE_DIR}}`, `{{STATE_ARGS}}`
- `{{LENS}}`, `{{MODE}}`, `{{ACTION}}`, `{{REASON}}`, `{{TARGETS}}`, `{{RECOMMENDED_COMMAND}}`
- `{{NEXT_JSON}}`, `{{ITERATION}}`, `{{MAX_ITERATIONS}}`, `{{WORKER_ID}}`

---

## Safety Guardrails

- **Fail-Closed Verifier Locks**: Both `run-mallet-ralph.sh` and `run-mallet-astra.sh` run `mallet verify-lock check` on every `*.lock.json` under `<state-dir>/locks/` after each run and exit non-zero if any locked file or environment guard was tampered with.
- **Disjoint Partitioning & Claim Leases**: `dispatch-workers.sh` partitions subtrees so no two parallel workers overlap on `--path` prefixes, and acquires timed leases via `mallet issue claim --worker worker-$i` (with optional `--prs-json` open-PR collision checks) before dispatching work.
- **Clean Stop Conditions**: Loops halt immediately on `mallet next` actions `stop` or `issue_cap_reached`.
