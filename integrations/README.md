# Mallet Agent Harness Integrations

Drop-in outer-loop adapters, prompt templates, GitHub Actions workflows, and swarm dispatchers connect **Mallet** (`tools/mallet.py`) to coding agent CLIs (Claude Code, Gemini CLI, Codex, or custom CLIs). Every adapter supports Zero-Pollution `--state-dir` mode and fail-closed `verify-lock check` enforcement.

## Components

| Component | Path | Purpose |
|---|---|---|
| **MCP Stdio Server (`mallet-mcp`)** | [`mcp/README.md`](mcp/README.md) | Zero-dep JSON-RPC 2.0 MCP server exposing 8 Mallet read/plan/verify tools to Claude Code, Cursor, Codex, Antigravity, and Gemini CLI. |
| **Cross-Platform Generic Ralph Loop** | [`generic/run-mallet-loop.py`](generic/run-mallet-loop.py) | Zero-dep Python 3 Ralph runner (macOS, Linux, Windows — no bash required) with `mallet doctor`, `mallet next --format json`, custom `--agent-cmd`, fail-closed `verify-lock check`, and `mallet status`. |
| **Claude Code Ralph Loop** | [`claude-code/run-mallet-ralph.sh`](claude-code/run-mallet-ralph.sh) | Fresh-context outer loop: `mallet next --format json` -> render prompt -> `claude -p` -> `mallet verify-lock check` -> `mallet status`. |
| **Gemini CLI Ralph Loop** | [`gemini-cli/run-mallet-ralph.sh`](gemini-cli/run-mallet-ralph.sh) | Fresh-context outer loop with `mallet doctor` preflight: `mallet next --format json` -> render prompt -> `gemini -p` -> `mallet verify-lock check` -> `mallet status`. |
| **Codex / Astra Persistent Adapter** | [`codex/run-mallet-astra.sh`](codex/run-mallet-astra.sh) | Bounded-deadline persistent reasoning run seeded from `mallet status --format json` + `mallet next --format json`, with hard wall-clock timeout and post-run `verify-lock check`. |
| **Parallel Swarm Dispatcher** | [`swarm/dispatch-workers.sh`](swarm/dispatch-workers.sh) | Runs `mallet scan --format json`, bin-packs disjoint `--path` subtrees across `N` workers (`worker-1..N`), claims local issue leases via `mallet issue claim --worker worker-$i`, and launches parallel workers. |
| **Nightly GitHub Actions Swarm** | [`github-actions/mallet-nightly-swarm.yml`](github-actions/mallet-nightly-swarm.yml) | Scheduled nightly workflow exporting live `gh issue list` + `gh pr list` snapshots, running `mallet doctor`, `mallet status --forge-json`, and `mallet next --mode issue-only --forge-json --prs-json`. |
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

### 0. Cross-Platform Generic Python 3 Runner (`generic/run-mallet-loop.py`)

Works on **macOS, Linux, and Windows** with zero dependencies (Python 3 stdlib only, no bash required):

```bash
# Smoke-test without calling an agent CLI (Zero-Pollution state dir optional):
python3 ./integrations/generic/run-mallet-loop.py \
  --repo /path/to/target-repo \
  --lenses bug-audit,security \
  --state-dir /tmp/mallet-state \
  --dry-run

# Live run with any agent CLI (prompt piped on stdin, or use {prompt_file} placeholder):
python3 ./integrations/generic/run-mallet-loop.py \
  --repo /path/to/target-repo \
  --lenses bug-audit,security \
  --max-iterations 5 \
  --agent-cmd "claude -p" \
  --state-dir /tmp/mallet-state
```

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

### 2. Gemini CLI Ralph Loop (`gemini-cli/run-mallet-ralph.sh`)

```bash
# Smoke-test with `mallet doctor` preflight + `--lenses` rotation (no live Gemini CLI needed):
./integrations/gemini-cli/run-mallet-ralph.sh \
  --repo /path/to/target-repo \
  --lenses bug-audit,security \
  --state-dir /tmp/mallet-state \
  --dry-run

# Live run (5 fresh-context iterations):
./integrations/gemini-cli/run-mallet-ralph.sh \
  --repo /path/to/target-repo \
  --lens bug-audit \
  --mode hybrid \
  --max-iterations 5 \
  --state-dir /tmp/mallet-state
```

### 3. Codex / Astra Bounded-Deadline Run (`run-mallet-astra.sh`)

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

### 4. Parallel Swarm Dispatcher (`dispatch-workers.sh`)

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

### 5. Nightly GitHub Actions Triage (`github-actions/mallet-nightly-swarm.yml`)

Copy [`github-actions/mallet-nightly-swarm.yml`](github-actions/mallet-nightly-swarm.yml) into `.github/workflows/mallet-nightly-swarm.yml` in your target repository and configure the `MALLET_INSTALL_SPEC` (or `MALLET_PATH`) and optional `MALLET_STATE_DIR` Actions repository variables. On schedule (`03:00 UTC` daily) or manual `workflow_dispatch`, it exports `gh issue list` and `gh pr list` snapshots. It then runs `mallet doctor`, `mallet status --forge-json`, and `mallet next --mode issue-only --forge-json --prs-json`, verifies active locks, and publishes a JSON + Markdown step summary.

### 6. Customizing the Prompt Template (`prompts/iteration-prompt.md`)

Pass `--prompt-template /path/to/custom-prompt.md` to `claude-code/run-mallet-ralph.sh`, `gemini-cli/run-mallet-ralph.sh`, or `codex/run-mallet-astra.sh`. Supported placeholders:

- `{{MALLET_ROOT}}`, `{{TARGET_REPO}}`, `{{STATE_DIR}}`, `{{STATE_ARGS}}`
- `{{LENS}}`, `{{MODE}}`, `{{ACTION}}`, `{{REASON}}`, `{{TARGETS}}`, `{{RECOMMENDED_COMMAND}}`
- `{{NEXT_JSON}}`, `{{ITERATION}}`, `{{MAX_ITERATIONS}}`, `{{WORKER_ID}}`

### 7. Native MCP Server (`mcp/README.md`)

Run `mallet-mcp` (or `python3 <mallet>/tools/mallet_mcp.py`) as a zero-dependency stdio MCP server. See [`mcp/README.md`](mcp/README.md) for the client configuration snippet and the 8 exposed tools.

---

## Safety Guardrails & Unified Adapter Parity

All CLI adapters (`generic/run-mallet-loop.py`, `claude-code/run-mallet-ralph.sh`, `gemini-cli/run-mallet-ralph.sh`, `codex/run-mallet-astra.sh`, and `swarm/dispatch-workers.sh`) share a unified control surface:

- **Preflight Readiness (`mallet doctor`)**: Every adapter runs `mallet doctor` before dispatching any work to fail fast on broken tooling, invalid `.mallet/config.json`, or tampered locks.
- **Multi-Lens Rotation & Version Upgrades**: All adapters accept `--lenses L1,L2,...` and `--min-lens-version N` (forwarded to `mallet next` / `mallet scan`), plus `--forge-json`, `--prs-json`, and repeatable `--path` filters.
- **Control Plane v2 Flags**: All CLI adapters accept `--ambition` (`conservative|standard|high|moonshot`), `--strategy` (`balanced|speed|hardening|modernize|cost`), and repeatable `--owner` (`CODEOWNERS`). They also honor `MALLET_AMBITION`, `MALLET_STRATEGY`, and `MALLET_OWNER` environment fallbacks and forward them to `mallet next`.
- **Transient Failure Isolation (`--max-consecutive-failures`)**: Ralph and Astra adapters isolate transient agent CLI errors up to `MAX_CONSECUTIVE_FAILURES` while keeping `mallet verify-lock check` strictly fail-closed on every iteration.
- **Fail-Closed Verifier Locks**: The Ralph, Astra, and nightly adapters run `mallet verify-lock check` on every `*.lock.json` under `<state-dir>/locks/`. They exit non-zero if any locked file or environment guard was tampered with.
- **Disjoint Partitioning & Claim Leases**: `dispatch-workers.sh` partitions subtrees so parallel workers never overlap on `--path` prefixes. It queries `mallet issue list --format json` (JSON/Markdown, `P0 > P1 > P2`, active-lease/PR-linked filtering) and acquires leases via `mallet issue claim --worker worker-$i`.
- **Nightly Telemetry**: `github-actions/mallet-nightly-swarm.yml` exports `mallet doctor`, `mallet status`, `mallet issue list`, `mallet experiment list`, and `mallet next` JSON artifacts and summarizes them in `$GITHUB_STEP_SUMMARY`.
- **Clean Stop Conditions**: Loops halt immediately on `mallet next` actions `stop` or `issue_cap_reached`.
