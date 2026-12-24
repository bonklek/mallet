# Mallet

**Mallet** is a zero-dependency hillclimbing toolkit, CLI, MCP server, and skill library that turns coding-agent tokens into verified, compounding improvements across any repository.

![Mallet 3-Axis Engine](docs/assets/mallet-3-axis-loop.svg)

## 3-Minute Quickstart

Install `mallet` (Python 3.11+ stdlib + `git` only), initialize any target repo, and run your first deterministic loop:

```bash
# 1. Install editable CLI (or invoke via: uvx --from <mallet> mallet ...)
pip install -e <mallet>

# 2. One-command kickoff (auto-init, doctor, AST graph, resources, autocritique, portfolio, next)
python3 <mallet>/tools/mallet.py kickoff --ambition high --strategy speed --repo /path/to/target-repo

# 3. Or run individual orientation steps directly
python3 <mallet>/tools/mallet.py init --detect --ambition high --repo /path/to/target-repo
python3 <mallet>/tools/mallet.py doctor --repo /path/to/target-repo
python3 <mallet>/tools/mallet.py resources match --repo /path/to/target-repo
python3 <mallet>/tools/mallet.py next --ambition high --strategy speed --repo /path/to/target-repo

# 4. After landing a verified win, record blob-SHA provenance
python3 <mallet>/tools/mallet.py record-audit --lens bug-audit --files src/foo.py --mode pr --repo /path/to/target-repo
```

Point your agent or swarm at [`AGENTS.md`](AGENTS.md) to start with [`skills/mallet-goal-loop/SKILL.md`](skills/mallet-goal-loop/SKILL.md) (thin-orchestrator backbone), [`skills/mallet-bootstrap/SKILL.md`](skills/mallet-bootstrap/SKILL.md), and [`skills/mallet-multiplayer/SKILL.md`](skills/mallet-multiplayer/SKILL.md).

> **Zero-Pollution Mode (`--state-dir`)**: Pass `--state-dir PATH` (or set `MALLET_STATE_DIR=PATH`) to keep target `git status --porcelain` completely clean. Out-of-tree audits emit portable `Mallet-Audited-Manifest: state://audits/<run-id>.json` trailers with zero local home paths in git history.
>
> **Reporting Friction & Feature Requests (Privacy-Safe)**: Report Mallet bugs or friction on `bonklek/mallet` via `gh issue create --repo bonklek/mallet --label bug|enhancement`. Redact private repo names, proprietary code, internal URLs, user data, local `$HOME` paths, tokens, and emails into minimal synthetic repros first.

## Documentation Compass (Diátaxis)

| Quadrant | Goal | Start Here |
| :--- | :--- | :--- |
| **Tutorials** | Learn by running end-to-end loops | [`docs/walkthrough.md`](docs/walkthrough.md), [`examples/README.md`](examples/README.md) |
| **How-To Guides** | Solve a specific quality or speed goal | [`AGENTS.md`](AGENTS.md), [`skills/mallet-bootstrap/SKILL.md`](skills/mallet-bootstrap/SKILL.md), `mallet resources match` |
| **Reference** | Look up exact schemas, flags, and tools | [`docs/config-reference.md`](docs/config-reference.md), [`integrations/mcp/README.md`](integrations/mcp/README.md), [CLI Reference](#cli-reference-toolsmalletpy) |
| **Explanation** | Understand architecture and research | [`docs/architecture.md`](docs/architecture.md), [`docs/learnings/exemplar-driven-critique.md`](docs/learnings/exemplar-driven-critique.md), [`docs/learnings/compounding-and-meta-hillclimbing.md`](docs/learnings/compounding-and-meta-hillclimbing.md) |

## Zero-Pollution Architecture

![Mallet Zero-Pollution Architecture](docs/assets/mallet-zero-pollution-architecture.svg)

Mallet separates mutable target code from durable agent memory, locked evaluators, and control-plane policies:

- **Two Hillclimb Archetypes**: Distinguish **Exhaustible / Discovery** lenses (which converge as files are audited) from **Continuous Metric Grinders** (which iterate against immutable evaluators). See [`docs/architecture.md`](docs/architecture.md).
- **Blob-SHA Incremental Provenance**: Git history (`Mallet-*` trailers and optional `refs/notes/mallet`) plus audit manifests ensure swarms skip unchanged files automatically. See [`docs/audit-provenance.md`](docs/audit-provenance.md).
- **Non-Duplicated Shared Research**: `.mallet/research/` stores canonical `domain/slug` entries with append-only `evidence[]` and `dead_ends[]` so swarms never repeat failed experiments. See [`docs/remispec-research-format.md`](docs/remispec-research-format.md).
- **Tamper-Evident Evaluation**: Metric grinders lock verifier scripts via `mallet verify-lock` (SHA-256). `verify-lock check-all --strict` fails closed with `EMPTY_LOCK_CONTRACT` when no lockfiles exist.
- **Ralph Hygiene & 3-Tier Plateau Escalation**: Run one bounded task per fresh context. When stuck, escalate from **Tier 1 (Prior-Art Research)** → **Tier 2 (Island Branch)** → **Tier 3 (Stop & Log Dead Ends)**.

## Ambition & Strategy Control Plane

Mallet steers work via a **4-tier Ambition Ladder** (`conservative`, `standard`, `high`, `moonshot`) and **5 Strategy Profiles** (`balanced`, `speed`, `hardening`, `modernize`, `cost`). It also supports risk envelopes, exploration/compounding dials, and per-path monorepo overlays (`path_policies`):

```bash
# Inspect effective policy & provenance for any path
python3 <mallet>/tools/mallet.py ambition explain --path packages/billing/ledger.ts --repo /path/to/target-repo

# Configure repo-wide tier + strategy, or per-subsystem monorepo overlays
python3 <mallet>/tools/mallet.py ambition set --tier high --strategy speed --repo /path/to/target-repo
python3 <mallet>/tools/mallet.py ambition set-path "packages/billing/**" --tier conservative --strategy hardening --max-files-per-pr 3 --repo /path/to/target-repo
python3 <mallet>/tools/mallet.py ambition set-path "packages/search/**" --tier moonshot --strategy speed --repo /path/to/target-repo
```

See [`docs/config-reference.md`](docs/config-reference.md) and [`docs/learnings/ambition-and-work-generation.md`](docs/learnings/ambition-and-work-generation.md) for all mechanical gates (`NORTH_STAR_NOT_QUANTIFIED`, `ISSUE_TOO_MARGINAL`, `ISSUE_BLAST_RADIUS_TOO_NARROW`, `min_churn_90d`, `plateau_escalation_after`, and `max_consecutive_incremental`). `mallet doctor` validates Control Plane v2 config and `CODEOWNERS`, while `mallet report` renders Control Plane v2 + Campaigns with home-path redaction.

## Out-of-Band CI, Loops, Integrations & Demos

Do not rely solely on self-policed checks inside an agent's writable workspace. Drop in Mallet's external verification, outer-loop, and runnable demo assets:

- **GitHub Actions PR Gate (Target Repos)**: [`templates/ci/mallet-verify.yml`](templates/ci/mallet-verify.yml) enforces fail-closed CLI install, `--state-dir`, `mallet status`, `mallet verify-lock check-all`, `mallet research check-stale`, and `Mallet-*` trailers.
- **GitHub Actions Sticky PR Report**: [`templates/ci/mallet-pr-report.yml`](templates/ci/mallet-pr-report.yml) runs `mallet doctor`, optional `MALLET_REQUIRED_LOCKS` checks, and `mallet report --format markdown` in a single sticky PR comment.
- **Self-Hosted Mallet CI**: [`.github/workflows/ci.yml`](.github/workflows/ci.yml) validates `mallet` on Python 3.11 and 3.12 using parallel runner [`tools/run_tests.py`](tools/run_tests.py). It also runs strict lock checks, prose/visual gates, and all demos.
- **Git Pre-Push Hook**: [`templates/ci/pre-push-mallet.sh`](templates/ci/pre-push-mallet.sh) — copy to `.git/hooks/pre-push` for local pre-push enforcement.
- **Ralph Outer-Loop Runner**: [`templates/loops/ralph-loop.sh`](templates/loops/ralph-loop.sh) runs bounded fresh-context iterations with `mallet doctor`, `MAX_CONSECUTIVE_FAILURES`, `MALLET_AMBITION`, `MALLET_STRATEGY`, `MALLET_OWNER`, and `mallet verify-lock check`.
- **Harness Integrations**: [`integrations/README.md`](integrations/README.md) ships adapters for Claude Code, Gemini CLI, Codex/Astra, Python 3 ([`integrations/generic/run-mallet-loop.py`](integrations/generic/run-mallet-loop.py)), GitHub Actions, and parallel swarms.
- **Native MCP Server (26 Core + 4 Extended Tools)**: [`integrations/mcp/README.md`](integrations/mcp/README.md) exposes planning, discovery, compounding, kickoff, dashboard, and verification tools over stdio JSON-RPC 2.0 via `mallet-mcp`. Extended tools (`mallet_eval_matrix`, `mallet_eval_check_splits`, `mallet_plan_detect`, `mallet_golf_score`) are available via `tools/call` and `tools/list` with `include_extended=true`.
- **Runnable Examples**: [`examples/README.md`](examples/README.md) ships zero-dependency sandboxes including `audit-demo`, `metric-grind-demo`, [`formal-verify-demo`](examples/formal-verify-demo/README.md), [`math-proof-demo`](examples/math-proof-demo/README.md), [`multiplayer-swarm-demo`](examples/multiplayer-swarm-demo/README.md), and [`security-and-mutation-demo`](examples/security-and-mutation-demo/README.md).

## Skill Catalog (33 Skills)

### Orchestration, Exploration & Meta-Compounding Skills (9)
- [`skills/mallet-goal-loop/SKILL.md`](skills/mallet-goal-loop/SKILL.md) — Core thin-orchestrator backbone (`mallet pulse`, elastic worker rosters with hysteresis, strict 10-line Summary Envelopes, and review separation).
- [`skills/mallet-bootstrap/SKILL.md`](skills/mallet-bootstrap/SKILL.md) — Onboard any target repo, choose archetype and lens, and launch the first loop.
- [`skills/mallet-autocritique/SKILL.md`](skills/mallet-autocritique/SKILL.md) — AREAS-only strategic critic that zooms out to surface 3–5 structural 10x reward opportunities.
- [`skills/mallet-greenfield/SKILL.md`](skills/mallet-greenfield/SKILL.md) — Negative-space discovery across 7 archetypes with falsifiable 1-PR validation spikes and kill criteria.
- [`skills/mallet-compounding/SKILL.md`](skills/mallet-compounding/SKILL.md) — Second-order meta-hillclimbing (`d²Q/dt²`) using Wright's Law telemetry, graphs, playbooks, and GEPA Pareto evolution.
- [`skills/mallet-campaign/SKILL.md`](skills/mallet-campaign/SKILL.md) — Converts a strategic AREA into a tracked multi-milestone campaign (`mallet campaign`) passing `min_impact_tier`.
- [`skills/mallet-ticket-planner/SKILL.md`](skills/mallet-ticket-planner/SKILL.md) — Pure-planning, zero-execution ticket generator (`mallet plan`) publishing deduplicated tickets to GitHub, Linear, PaperTiger, Jira, `local-json`, or a custom CLI.
- [`skills/mallet-meta-eval/SKILL.md`](skills/mallet-meta-eval/SKILL.md) — Audits and calibrates evaluators using the 7×7 eval matrix, locked holdout splits, blinded Goodhart checks, `mallet eval run`, and Rogan-Gladen calibration.
- [`skills/mallet-multiplayer/SKILL.md`](skills/mallet-multiplayer/SKILL.md) — Dual-Mode Issues ↔ PRs coordination protocol for swarms.

### 24 Improvement & Explainer Lenses

| Lens | Archetype | Skill | Primary Verification Gate |
|---|---|---|---|
| `bug-audit` | Exhaustible | [`skills/mallet-bug-audit/SKILL.md`](skills/mallet-bug-audit/SKILL.md) | Failing → passing reproduction test |
| `efficiency` | Hybrid | [`skills/mallet-efficiency/SKILL.md`](skills/mallet-efficiency/SKILL.md) | Repo-specific hotspot/load-time profile before & after |
| `prior-art` | Exhaustible | [`skills/mallet-prior-art/SKILL.md`](skills/mallet-prior-art/SKILL.md) | Cited evidence + deduped `.mallet/research/` entry |
| `metric-grind` | Continuous | [`skills/mallet-metric-grind/SKILL.md`](skills/mallet-metric-grind/SKILL.md) | Locked `verifier.sh` + correctness oracle |
| `security` | Exhaustible | [`skills/mallet-security/SKILL.md`](skills/mallet-security/SKILL.md) | Exploit/PoC test failing → passing + boundary check |
| `mutation-test` | Exhaustible | [`skills/mallet-mutation-test/SKILL.md`](skills/mallet-mutation-test/SKILL.md) | Mutant killed by new/strengthened assertion |
| `architecture` | Exhaustible | [`skills/mallet-architecture/SKILL.md`](skills/mallet-architecture/SKILL.md) | Rebuild Test + green test suite + cleaner boundary |
| `reliability` | Exhaustible | [`skills/mallet-reliability/SKILL.md`](skills/mallet-reliability/SKILL.md) | Fault-injection / chaos repro failing → passing |
| `a11y-ux` | Exhaustible | [`skills/mallet-a11y-ux/SKILL.md`](skills/mallet-a11y-ux/SKILL.md) | Automated a11y/keyboard/contrast check + user flow |
| `formal-verify` | Hybrid | [`skills/mallet-formal-verify/SKILL.md`](skills/mallet-formal-verify/SKILL.md) | Discharged obligations + anti-vacuity spec mutation gate |
| `math-proof` | Continuous | [`skills/mallet-math-proof/SKILL.md`](skills/mallet-math-proof/SKILL.md) | Falsify-first + zero `sorry` + `#print axioms` gate |
| `fuzz-pbt` | Hybrid | [`skills/mallet-fuzz-pbt/SKILL.md`](skills/mallet-fuzz-pbt/SKILL.md) | Minimized fuzz/PBT counterexample → permanent regression test |
| `eval-grind` | Continuous | [`skills/mallet-eval-grind/SKILL.md`](skills/mallet-eval-grind/SKILL.md) | Locked held-out eval suite + statistical `verify-lock compare` |
| `size-mem-grind` | Continuous | [`skills/mallet-size-mem-grind/SKILL.md`](skills/mallet-size-mem-grind/SKILL.md) | Locked byte-size / RSS peak / cold-start bench + tests |
| `query-perf` | Hybrid | [`skills/mallet-query-perf/SKILL.md`](skills/mallet-query-perf/SKILL.md) | Locked seed `EXPLAIN ANALYZE` + exact result equivalence |
| `compat-audit` | Exhaustible | [`skills/mallet-compat-audit/SKILL.md`](skills/mallet-compat-audit/SKILL.md) | N-1 contract replay / migration up-down rollback repro |
| `finops-grind` | Hybrid | [`skills/mallet-finops-grind/SKILL.md`](skills/mallet-finops-grind/SKILL.md) | Locked unit-cost delta + preserved latency/quality SLO |
| `privacy-audit` | Exhaustible | [`skills/mallet-privacy-audit/SKILL.md`](skills/mallet-privacy-audit/SKILL.md) | Sentinel PII / deletion / consent regression test failing → passing |
| `ci-perf` | Hybrid | [`skills/mallet-ci-perf/SKILL.md`](skills/mallet-ci-perf/SKILL.md) | Locked test/check-count invariant + paired cold/warm CI duration delta |
| `prose-audit` | Hybrid | [`skills/mallet-prose-audit/SKILL.md`](skills/mallet-prose-audit/SKILL.md) | Unweighted clarity metrics + meaning-preservation token retention gate |
| `readme-explainer` | Hybrid | [`skills/mallet-readme-explainer/SKILL.md`](skills/mallet-readme-explainer/SKILL.md) | Visual hero + 3-minute quickstart + Diátaxis compass + zero oracle issues |
| `visual-explainer` | Hybrid | [`skills/mallet-visual-explainer/SKILL.md`](skills/mallet-visual-explainer/SKILL.md) | Visual-first diagram before formalism + Dual Coding + rubric anchors |
| `loc-reduction` | Hybrid | [`skills/mallet-loc-reduction/SKILL.md`](skills/mallet-loc-reduction/SKILL.md) | Locked test suite + net LOC/duplication drop with zero dropped tests |
| `code-golf` | Continuous | [`skills/mallet-code-golf/SKILL.md`](skills/mallet-code-golf/SKILL.md) | Locked test oracle + strict UTF-8 byte reduction via `mallet golf score` |

## CLI Reference (`tools/mallet.py`)

<details>
<summary>Full CLI Reference (all subcommands)</summary>

```bash
python3 <mallet>/tools/mallet.py init [--detect] [--ambition conservative|standard|high|moonshot] [--snapshot head|worktree] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py doctor [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py autocritique [--snapshot head|worktree] [--path PREFIX...] [--owner @TEAM...] [--max-areas 5] [--ambition TIER] [--strategy STRATEGY] [--separate-test-coupling] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py ambition show [--ambition TIER] [--strategy STRATEGY] [--path PREFIX...] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py ambition explain [--ambition TIER] [--strategy STRATEGY] [--path PREFIX...] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py ambition set [--tier TIER] [--strategy STRATEGY] [--min-impact TIER] [--min-blast-radius R] [--require-campaign BOOL] [--require-quantified-north-star BOOL] [--allow-breaking-refactor BOOL] [--allow-public-api-break BOOL] [--allow-schema-migration BOOL] [--allow-new-dependencies BOOL] [--max-files-per-pr N] [--required-gates G...] [--min-churn N] [--min-file-loc N] [--prioritize-lenses L...] [--plateau-escalation-after N] [--max-consecutive-incremental N] [--reset-overrides] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py ambition set-path <glob> [--tier TIER] [--strategy STRATEGY] [policy knobs...] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py ambition rm-path <glob> [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py next [--lens LENS] [--lenses L1,L2,...] [--allowed-lenses L...] [--ambition conservative|standard|high|moonshot] [--strategy balanced|speed|hardening|modernize|cost] [--min-lens-version N] [--snapshot head|worktree] [--mode hybrid|pr|issue-only] [--path PREFIX...] [--paths P...] [--owner @TEAM...] [--forge-json PATH] [--prs-json PATH] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py status [--min-lens-version N] [--snapshot head|worktree] [--forge-json PATH] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py report [--forge-json PATH] [--prs-json PATH] [--format markdown|html|json] [--output PATH] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py dashboard [--output PATH] [--ambition TIER] [--strategy STRATEGY] [--repo PATH] [--state-dir PATH] [--format text|json|markdown]
python3 <mallet>/tools/mallet.py scan --lens <lens> [--snapshot head|worktree] [--path PREFIX...] [--owner @TEAM...] [--history-depth N] [--repo PATH] [--state-dir PATH] [--min-lens-version N] [--format json|text] [--limit N]
python3 <mallet>/tools/mallet.py record-audit --lens <lens> --files <paths...> [--snapshot head|worktree] [--mode pr|issue] [--lens-version N] [--scope-type file|subsystem] [--run-id ID] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py audit-compact --lens <lens> [--prune-deleted] [--dry-run] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py research lookup <query> [--all] [--domain DOMAIN] [--status STATUS] [--dead-ends-only] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py research add ...
python3 <mallet>/tools/mallet.py research reindex [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py research check-stale [--max-age-days 90] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py research update-dead-end <id> --index N --status active|stale|revisited [--note TEXT] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py verify-lock create --run-id <id> <files...> [--allow-mutable GLOB...] [--lock-env VAR...] [--allow-extra-args] [--allow-arg-prefix PREFIX...] [--sidecar ALIAS=PATH...] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py verify-lock check <lockfile> [--allow-missing-baseline] [--sidecar ALIAS=PATH...] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py verify-lock check-all [--require-lock ID_OR_FILE...] [--strict] [--allow-missing-baseline] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py verify-lock run <lockfile> [--command CMD] [--verifier-arg ARG...] [--timeout 300] [--allow-missing-baseline] [--sidecar ALIAS=PATH...] [--repo PATH] [--format text|json]
python3 <mallet>/tools/mallet.py verify-lock bench --baseline-cmd CMD --candidate-cmd CMD [--runs 7] [--order abba|random] [--baseline-out PATH] [--candidate-out PATH] [--min-effect-pct 2.0] [--direction minimize|maximize] [--repo PATH] [--format text|json]
python3 <mallet>/tools/mallet.py verify-lock compare --baseline <json> --candidate <json> [--min-runs 5] [--min-effect-pct 2.0] [--direction minimize|maximize] [--sample-kind repeated_runs|paired_domains] [--format text|json]
python3 <mallet>/tools/mallet.py experiment init --run-id <id> --metric <name> --direction maximize|minimize [--plateau-threshold 5] [--island main] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py experiment record --run-id <id> --score <float> --status keep|revert|crash [--commit SHA] [--island NAME] [--parent-iteration N] [--hypothesis TEXT] [--notes TEXT] [--failed-gate NAME]... [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py experiment status --run-id <id> [--format text|json] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py experiment summary --run-id <id> [--format markdown|text|json] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py experiment diff --run-id <id> --island-a <name> --island-b <name> [--format text|json] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py experiment list [--status active|completed|archived] [--format text|json] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py experiment close --run-id <id> [--status completed|archived] [--reason TEXT] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py campaign init ...
python3 <mallet>/tools/mallet.py campaign add-milestone ...
python3 <mallet>/tools/mallet.py campaign update-milestone ...
python3 <mallet>/tools/mallet.py campaign status ...
python3 <mallet>/tools/mallet.py campaign list [--status active|completed|archived] [--format text|json] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py campaign close ...
python3 <mallet>/tools/mallet.py greenfield scan [--snapshot head|worktree] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py greenfield propose --opportunity-id ID --title TEXT --archetype ARCHETYPE --why-absent TEXT --orthogonal-to TEXT --value-hypothesis TEXT --validation-spike TEXT --kill-criteria TEXT [--lenses L...] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py greenfield list [--status proposed|promoted_to_campaign|rejected_dead_end] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py greenfield promote --opportunity-id ID [--campaign-id ID] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py greenfield reject --opportunity-id ID --reason TEXT [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py meta measure [--window-commits 20] [--rework-window-hours 48] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py meta record --campaign-id ID --lens LENS [--verified-win|--no-verified-win] [--first-pass|--no-first-pass] [--wall-clock-sec N] [--verify-sec N] [--attempts N] [--rework] [--tokens-used N] [--substrate-hit ID...] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py meta compare --before REF [--after HEAD] [--window-commits 20] [--rework-window-hours 48] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py meta distill-failures [--limit-commits 100] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py meta allocate [--ambition TIER] [--strategy STRATEGY] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py graph build [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py graph impact --files <paths...> [--max-depth 3] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py graph context --target PATH [--budget-lines 200] [--exclude-split SPLIT] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py playbook add --id ID --title TEXT --command CMD [--applies-to GLOB...] [--composes ID...] [--self-test-cmd CMD] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py playbook list [--status active|retired] [--path PATH] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py playbook run --id ID [--timeout 120] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py playbook verify [--id ID] [--timeout 120] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py playbook prune [--max-failure-rate 0.5] [--min-uses 3] [--stale-days 90] [--apply] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py playbook scaffold-oracle --id ID --title TEXT --pattern REGEX --applies-to GLOB... [--message TEXT] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py loop profile [--command CMD...] [--runs 3] [--timeout 120] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py verify [--changed] [--files <paths...>] [--base-ref HEAD] [--max-depth 3] [--no-playbooks] [--no-locks] [--dry-run] [--timeout 120] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py evolve init --run-id ID --target ARTIFACT [--evaluator-lock LOCK] [--description TEXT] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py evolve record --run-id ID --candidate-id CID --quality F --efficiency F --safety F [--parent-id PID] [--hypothesis TEXT] [--failure-trace TEXT] [--artifact-ref REF] [--no-check-lock] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py evolve frontier --run-id ID [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py evolve reflect --run-id ID [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py evolve promote --run-id ID --candidate-id CID [--reason TEXT] [--force] [--no-check-lock] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py resources list [--domain DOMAIN] [--format text|json]
python3 <mallet>/tools/mallet.py resources match [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py resources show --pack-id ID [--format text|json]
python3 <mallet>/tools/mallet.py kickoff [--ambition TIER] [--strategy STRATEGY] [--snapshot head|worktree] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py pulse [--ambition TIER] [--strategy STRATEGY] [--max-active-workers 4] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py roster register --worker-id ID --role ROLE --objective-area TEXT [--assigned-path P...] [--metric-watch NAME] [--retirement-threshold 3] [--campaign-id ID] [--milestone-index N] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py roster heartbeat --worker-id ID [--progress|--no-progress] [--metric-delta FLOAT] [--summary TEXT] [--artifact-digest DIGEST] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py roster list [--status active|retired] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py roster retire --worker-id ID [--reason TEXT] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py roster review-queue [--status pending|in_review|approved|changes_requested] [--current-only] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py roster review-claim --review-id ID --reviewer-id ID [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py roster review-verdict --review-id ID --reviewer-id ID --verdict approved|changes_requested [--artifact-digest DIGEST] [--execution-scope SCOPE] [--static-verdict VERDICT] [--notes TEXT] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal set --goal-id ID --objective TEXT --criterion "ID::DESC::CMD" [--criterion ...] [--flow NAME] [--campaign-id ID] [--milestone-index N] [--max-cycles 20] [--max-stalled-cycles 3] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal status [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal check [--advance-cycle] [--progress|--no-progress] [--timeout 60] [--require-satisfied] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal step [--check] [--advance-cycle] [--progress] [--max-workers 4] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal close [--reason TEXT] [--outcome TEXT] [--require-satisfied] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal pause [--reason TEXT] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal resume [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal amend [--objective TEXT] [--criterion "ID::DESC::CMD" ...] [--max-cycles N] [--max-stalled-cycles N] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal template list [--format text|json]
python3 <mallet>/tools/mallet.py goal template apply --template ID [--goal-id ID] [--max-cycles N] [--max-stalled-cycles N] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py goal history [--limit N] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py plan detect [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py plan generate [--lens LENS] [--paths P...] [--ambition TIER] [--max-tickets N] [--tracker auto|github|linear|papertiger|jira|local-json|custom] [--snapshot head|worktree] [--repo PATH] [--state-dir PATH] [--format text|json|markdown]
python3 <mallet>/tools/mallet.py plan publish --plan-id ID [--tracker auto|github|linear|papertiger|jira|local-json|custom] [--dry-run|--apply] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py plan list [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py golf score <file> [--test-cmd CMD] [--max-bytes N] [--repo PATH] [--format text|json]
python3 <mallet>/tools/mallet.py golf minify <file> [--output PATH] [--in-place] [--structural] [--mangle] [--keep-names N...] [--optimize-for-zlib] [--try-zlib] [--test-cmd CMD] [--repo PATH] [--format text|json]
python3 <mallet>/tools/mallet.py golf compare --baseline PATH --candidate PATH [--test-cmd CMD] [--repo PATH] [--format text|json]
python3 <mallet>/tools/mallet.py golf idioms [--lang all|python|javascript|rust|universal] [--format text|json]
python3 <mallet>/tools/mallet.py golf breakdown <file> [--format text|json]
python3 <mallet>/tools/mallet.py golf archive add --task-id ID --file PATH [--language python] [--tags T...] [--idioms I...] [--strategy S] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py golf archive list [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py golf archive search [--query Q] [--language L] [--tag T] [--idiom I] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval taxonomy [--format text|json]
python3 <mallet>/tools/mallet.py eval register --eval-id ID --kind KIND --category CATEGORY --primary-metric METRIC [--direction maximize|minimize] [--lock-id ID] [--split dev|heldout|calibration] [--safety-floor F] [--min-runs N] [--interleaved] [--judge-model M] [--calibration-min-kappa K] [--checks-process] [--blinded] [--command CMD] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval list [--kind KIND] [--category CATEGORY] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval validate [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval run [--suite ID...] [--all] [--category CATEGORY] [--kind KIND] [--timeout 120] [--record] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval matrix [--repo PATH] [--state-dir PATH] [--format text|json|markdown]
python3 <mallet>/tools/mallet.py eval split --split-id ID --inputs PATTERN... [--seed 42] [--ratios 60,20,20] [--stratify-by FIELD] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval check-splits --split-id ID [--lock-test] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval record-split-evaluation --split-id ID --candidate-digest DIGEST [--split-name train|val|test] [--branch NAME] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval split-reuse-report --split-id ID [--split-name train|val|test] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval blind-pack --gold PATH --candidates PATH --output DIR [--seed 42] [--pack-id ID] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval blind-lint --pack DIR [--forbidden-term TERM...] [--format text|json]
python3 <mallet>/tools/mallet.py eval blind-score --pack-id ID --guesses FILE [--alpha 0.05] [--pack DIR] [--repo PATH] [--state-dir PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval goodhart-check --auto-scores FILE --blind-result FILE [--auto-threshold 0.80] [--format text|json]
python3 <mallet>/tools/mallet.py eval meta-test --eval-cmd CMD --controls FILE [--min-kappa 0.6] [--min-tpr 0.8] [--min-tnr 0.8] [--repo PATH] [--format text|json]
python3 <mallet>/tools/mallet.py eval bias-check [--swap --results-ab FILE --results-ba FILE --max-bias 0.10] [--invariance --baseline-scores FILE --perturbed-scores FILE --max-drift 0.05] [--format text|json]
python3 <mallet>/tools/mallet.py eval calibrate --raw-pass-rate F --n N --tpr F --tnr F [--val-pos 50] [--val-neg 50] [--format text|json]
python3 <mallet>/tools/mallet.py issue list [--forge-json PATH] [--prs-json PATH] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py issue create --lens <lens> --title <text> --scope <file...> --evidence <text> --acceptance <text> --verify-cmd <cmd> [--priority P0|P1|P2] [--impact-tier breakthrough|major|incremental] [--blast-radius repo|subsystem|file] [--expected-reward TEXT] [--campaign-id ID] [--min-impact breakthrough|major|incremental] [--evidence-type TYPE] [--out-of-scope TEXT] [--ignore-budget] [--output PATH] [--format json|markdown] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py issue validate <issue-file> [--min-impact breakthrough|major|incremental] [--forge-json PATH] [--prs-json PATH] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py issue budget-check [--forge-json PATH] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py issue claim <issue-file> --worker <id> [--lease-minutes 60] [--prs-json PATH] [--force-expired] [--repo PATH] [--state-dir PATH]
python3 <mallet>/tools/mallet.py issue release <issue-file> --worker <id> [--pr-url URL] [--repo PATH] [--state-dir PATH]
```

</details>

## Documentation & Research Foundations

- [`docs/config-reference.md`](docs/config-reference.md) — Complete `.mallet/config.json` schema reference (control plane, `path_policies`, `contract_dependencies`, snapshots, and lens versions).
- [`docs/walkthrough.md`](docs/walkthrough.md) — Copy-pasteable end-to-end walkthroughs (Exhaustible Lens + Continuous Metric Grinder in Zero-Pollution mode).
- [`docs/architecture.md`](docs/architecture.md) — Archetypes, lens taxonomy, Multiplayer Dual-Mode state machine, and compounding engines.
- [`docs/audit-provenance.md`](docs/audit-provenance.md) — `Mallet-*` git trailers, `refs/notes/mallet`, and blob-SHA incremental scanning.
- [`docs/remispec-research-format.md`](docs/remispec-research-format.md) — Canonical `.mallet/research/` schema, dead-end logging, and dedup workflow.
- Research & harness learnings under `docs/learnings/`:
  - [`ralph-mode.md`](docs/learnings/ralph-mode.md)
  - [`astra-persistent-mode.md`](docs/learnings/astra-persistent-mode.md)
  - [`yukon-regents-hills.md`](docs/learnings/yukon-regents-hills.md)
  - [`metric-grinders.md`](docs/learnings/metric-grinders.md)
  - [`formal-verification.md`](docs/learnings/formal-verification.md)
  - [`math-proof-harnesses.md`](docs/learnings/math-proof-harnesses.md)
  - [`benchmarks-and-evals.md`](docs/learnings/benchmarks-and-evals.md)
  - [`token-roi-and-stopping.md`](docs/learnings/token-roi-and-stopping.md)
  - [`ambition-and-work-generation.md`](docs/learnings/ambition-and-work-generation.md)
  - [`compounding-and-meta-hillclimbing.md`](docs/learnings/compounding-and-meta-hillclimbing.md)
  - [`security-and-sandboxing.md`](docs/learnings/security-and-sandboxing.md)
  - [`multi-agent-coordination.md`](docs/learnings/multi-agent-coordination.md)
  - [`orchestrator-goal-loop.md`](docs/learnings/orchestrator-goal-loop.md)
  - [`expanded-domains.md`](docs/learnings/expanded-domains.md)
  - [`ci-optimization.md`](docs/learnings/ci-optimization.md)
  - [`prose-and-loc-hillclimbing.md`](docs/learnings/prose-and-loc-hillclimbing.md)
  - [`exemplar-driven-critique.md`](docs/learnings/exemplar-driven-critique.md)
  - [`self-dogfooding-report.md`](docs/learnings/self-dogfooding-report.md)
  - [`code-golf.md`](docs/learnings/code-golf.md)
- JSON Schemas under [`schemas/`](schemas/audit-manifest.schema.json) and formal/math starters under `templates/`.
