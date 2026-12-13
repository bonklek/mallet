# Learnings: Self-Dogfooding Report (Waves 1–11 & Campaigns 8–29)

During Waves 1–11 of building `mallet`, we pointed our own adversarial `autocritique` → `specifier` → builder → `verifier` loop directly at `mallet`'s codebase. The loop audited `tools/mallet_cli/`, `schemas/`, `skills/`, `templates/`, `examples/`, and `integrations/`. Every wave surfaced real, non-obvious failure modes that would have silently bitten autonomous swarms in messy monorepos, low-level systems repos, or math research repos.

This report serves as a **field guide for future target-repo swarms**: recognize these failure patterns early and rely on the concrete guardrails now built into `mallet`.

---

## Core Mechanism & Mental Model

- **First-Build Optimism Is Always Incomplete**: Wave 1 passed 100% of its unit tests and dry-runs, yet failed under real-world stress tests. Those stress tests exposed shallow CI clones, squash-merges, `node_modules/` monorepo trees, quantized benchmarks, concurrent writers, and adversarial `--run-id` inputs.
- **Adversarial Stress-Testing Beats Happy-Path Testing**: Every defect below was caught by explicitly modeling hostile or messy real-world environments:
  1. **Messy Monorepo**: `--depth=1` shallow clones, squash-merges, `git mv` renames, empty `__init__.py` boilerplate, `vendor/`/`node_modules/`, 100+ open GitHub issues, concurrent PRs.
  2. **Low-Level Systems / Perf Repo**: Thermal throttling, quantized metrics (`MAD == 0`), compiler flag gaming (`CFLAGS`/`-ffast-math`), committed `Makefile` edits across multi-step hillclimbs, `.env` overrides.
  3. **FV & Math Research Repo**: Statement weakening, shrinking Kani `unwind` bounds, full Mathlib rebuild latency, island-branch plateau conflation.

---

## Concrete Patterns Mallet Adopts (Wave 1–11 Field Catalog)

| Wave | Failure Mode Surfaced | Real-World Impact if Unfixed | Concrete Mallet Guardrail Shipped |
| :--- | :--- | :--- | :--- |
| **Wave 2** | **Git-trailer provenance breaks on shallow clones (`--depth=1`) & squash-merges** | CI/agent shallow clones see zero git history and re-audit the entire monorepo every turn. | Tree-state-first discovery in `mallet scan` (loads `.mallet/audits/*.json` from `HEAD`/state-dir first, merges git trailers optionally), plus `--min-lens-version` and `--state-dir` Zero-Pollution Mode. |
| **Wave 2** | **Indirect reward hacking & noisy micro-wins** | Agents tweak `CFLAGS`/`RUSTFLAGS`, edit helper modules outside target scope, or ratchet 2% thermal jitter. | `mallet verify-lock create --allow-mutable <glob>... --lock-env <VAR>...` and `verify-lock compare` (`median_mad` statistical separation). |
| **Wave 2** | **Stale `dead_ends[]` poisoning & lexical drift** | Dead ends tied to old MSRV/code permanently block newly viable optimizations; synonym slugs duplicate topics. | `aliases[]`, `dead_ends[].invalidated_when` (`files_changed` / `assumption`), and `mallet research check-stale`. |
| **Wave 3** | **Empty/boilerplate `blob_sha` rename collisions** | Auditing one empty `__init__.py` or `.gitkeep` misclassifies every other empty file across the repo as `renamed_since_audit`. | `git_audit.py` only classifies `renamed_since_audit` if the prior audited path for that `blob_sha` **no longer exists in `HEAD`**. |
| **Wave 3** | **`INDEX.json` merge-conflict magnet & silent `research lookup ""`** | Auto-rewriting `INDEX.json` guarantees PR merge conflicts across parallel workers; `research lookup ""` returned 0 matches, hiding existing research. | `research add` writes only sharded `<domain>/<slug>.json` atomically; `research reindex` is on-demand; `lookup ""` / `--all` lists all entries sorted by `updated_at` desc. |
| **Wave 3** | **Committed edits outside `allowed_mutable_globs` & `MAD == 0` collapse** | `git status` missed already-committed `Makefile` tampering; quantized metrics with >50% ties yielded `MAD == 0`, collapsing the noise band to zero. | `verify-lock` records `baseline_commit` and diffs `baseline_commit..HEAD` + working tree; `compare` enforces a non-zero quantized floor (`max(mad_band, abs(base_med) * min_effect_pct / 100)`) + IQR check + `interleaved: true`. |
| **Wave 3** | **Local `.mallet/issues/` blind to live GitHub/GitLab issues** | `issue budget-check` reported `0/15` on a repo with 100 open GitHub issues. | `--forge-json PATH` (`gh issue list --json ...`) wired into `issue budget-check`, `issue validate`, and `mallet status`. |
| **Wave 4** | **`git status --porcelain --ignored -uall` monorepo hang/OOM** | Enumerating every ignored file inside `node_modules/`, `target/`, and `vendor/` hangs or exhausts memory in large repos. | Pathspec-scoped `.env` / `.env.*` lookup in `verifier_guard.py` so dependency/build trees are never traversed. |
| **Wave 4** | **Fail-open `baseline_commit` after rebase/shallow clone** | Unreachable `baseline_commit` silently returned `[]` (no violations), letting tampered commits slip past `verify-lock check`. | **Fail-closed** `baseline_commit_unreachable` error unless `--allow-missing-baseline` is explicitly passed. |
| **Wave 4** | **Un-intersected `mallet status` coverage & Ralph-mode grinder amnesia** | Deleted/edited files stayed counted as "covered"; fresh-context metric grinders forgot `best_score`, streak, and island lineage. | Live `HEAD`-intersected `up_to_date_files` / `coverage_pct` in `status.py`; persistent `.mallet/experiments/<run-id>.json` (`mallet experiment init|record|status`). |
| **Wave 4** | **Workspace-local lockfile is advisory without external CI** | An agent with full workspace write access could bypass self-policed checks before push/PR. | Out-of-band [mallet-verify.yml](../../templates/ci/mallet-verify.yml) GitHub Actions gate and [pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh) hook. |
| **Wave 5** | **Unsanitized `--run-id` path traversal (`../`, `feat/perf`)** | Branch names with `/` crashed writers; `../` escaped `.mallet/` and broke Zero-Pollution isolation. | Shared `validate_run_id` (`^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`) + `resolve().is_relative_to(target_dir)` containment check across all state writers. |
| **Wave 5** | **Untracked `.mallet/.*.lock` dirtiness & non-POSIX no-op locks** | `.audits.lock` / `.research.lock` dirtied `git status`; Windows/non-POSIX silently skipped locking. | Lockfiles moved to `tempfile.gettempdir()/mallet-locks/<sha256[:16]>/` with `fcntl.flock` / `msvcrt.locking` / `O_CREAT|O_EXCL` fallback. |
| **Wave 5** | **Island plateau conflation & `NaN`/`Inf` score corruption** | Forking a Tier 2 island below global `best_score` kept escalating toward `tier3_stop_and_log` even while improving; `NaN` corrupted comparisons. | `experiment_ledger.py` rejects non-finite scores (`math.isfinite`) and computes `plateau_triggered` / `recommended_escalation` from the **active island's** streak. |
| **Wave 5** | **Markdown issue claim crash, permissive `--force-expired` & pre-flight sprawl** | `issue claim` failed on `.md` issues; `--force-expired` could steal active leases; fresh Ralph turns needed 4–5 manual commands. | Markdown `<!-- mallet-claim: {...} -->` support, strict expiry check (`LEASE_HELD` on active leases), `claim_history[]` on release, `mallet next` single-command router + [ralph-loop.sh](../../templates/loops/ralph-loop.sh), and runtime-to-schema contract tests (`tests/test_schemas.py`). |
| **Wave 6** | **`mallet next` blind to claimable issues & single-lens only** | In Dual-Mode multiplayer, `mallet next` jumped straight to scanning new files instead of draining unclaimed local issues first, and could only check one lens per turn. | `mallet next` prioritizes `claim_issue` on open unclaimed issues before discovery scans and supports multi-lens `--lenses` routing (`bug-audit,security,efficiency`). |
| **Wave 6** | **`O(N_runs)` `git show` subprocess scaling & unbounded `.mallet/audits/` growth** | Long-lived swarms accumulated hundreds of audit manifests and spawned a separate `git show` process per historical manifest on every scan. | `git_audit.py` batches historical manifest reads through a single `git cat-file --batch` pipe, and `mallet audit-compact --lens <lens>` compacts old runs into a single snapshot. |
| **Wave 6** | **Unpaired thermal drift in `verify-lock compare` & pre-existing dirty files** | Even interleaved A/B runs lost statistical power if compared as unpaired pools under linear thermal drift; pre-existing dirty files outside `--allow-mutable` broke `verify-lock check` on valid workspaces. | Paired interleaved A/B delta analysis (`interleaved: true` pairwise differences) in `verify-lock compare`, and `baseline_dirty_files` snapshot in `verify-lock create` so only *new* out-of-scope edits fail `verify-lock check`. |
| **Wave 6** | **Multi-island plateau clobbering & zombie experiment ledgers** | Alternating iterations between two islands clobbered shared top-level plateau flags, and finished experiments lingered forever in `mallet status` / `mallet next`. | Per-island `plateau_triggered` / `recommended_escalation` stored inside `islands{}` plus `mallet experiment close --run-id <id>` to mark completed/archived runs. |
| **Wave 6** | **Issue-cap lockout on released PRs & shallow-clone `check-stale` blind spot** | Issues released with `--pr-url` still counted against the local open issue cap (locking out work generation), and `research check-stale` silently ignored unreachable `tested_at_commit` SHAs in shallow clones. | `issue_validator.py` excludes released/PR-linked issues from open cap counts (plus `mallet issue list` for triage), `research check-stale` explicitly reports `commit_unreachable`, and `mallet doctor` checks shallow-clone / git / `gh` / lock health upfront. |
| **Wave 7** | **`baseline_dirty_files` tampering loophole & symlink escape in `verify-lock`** | Recording only dirty *filenames* allowed an agent to modify an already-dirty out-of-scope file freely; symlinks inside allowed paths could point outside the repo root and evade containment checks. | `verifier_guard.py` hashes pre-existing dirty files into `baseline_dirty_hashes` (rejecting any post-lock mutation) and rejects out-of-repo symlinks with `symlink_escape`. |
| **Wave 7** | **Shallow-clone `research check-stale` unable to detect file changes** | When `tested_at_commit` was truncated by `--depth=1`, `git diff` failed and `check-stale` could not tell whether watched files actually changed. | `research_dedup.py` snapshots `watched_file_hashes` at `dead_ends[]` creation so `check-stale` detects watched-file mutations directly via SHA-256 even when git history is shallow. |
| **Wave 7** | **Soft-warning hijacking of `mallet next` & unscoped `--path` claims** | Non-blocking warnings (like stale dead ends) hijacked `mallet next` away from actionable work, and `--path` subtree workers could be routed to claim issues outside their assigned subtree. | `next_action.py` keeps soft warnings advisory rather than blocking productive actions, enforces `--path` filtering on `claim_issue` candidates, and `mallet experiment list` exposes ledger lifecycle visibility across runs. |
| **Wave 8** | **`audit-compact` `lens_version` inflation & `mallet next` missing `--min-lens-version`** | Compacting mixed `v1` and `v2` manifests flattened all files up to `v2`, silently skipping files that still needed a `v2` re-audit; `mallet next` lacked `--min-lens-version`. | `compact_audits` partitions snapshots by `lens_version` (dropping lower-version entries only when superseded in a higher bucket) and adds `--prune-deleted`; `mallet next` forwards `--min-lens-version` to `scan_repo`. |
| **Wave 8** | **Locked/mutable glob overlap & glob-addition dead-end blind spot** | `--allow-mutable` globs could accidentally overlap locked verifier files, and `dead_ends[].invalidated_when` missed newly added files matching watched globs. | `verify-lock create` rejects overlapping locked/mutable globs upfront, and `research check-stale` tracks glob membership changes alongside file hashes. |
| **Wave 8** | **Hand-authored issue fingerprint drift & silent corrupt state files** | Agents hand-crafting issue JSON/Markdown produced inconsistent fingerprints; corrupted `.mallet/` JSON or malformed `config.json` types crashed downstream commands unpredictably. | `mallet issue create` computes deterministic fingerprints automatically, and `mallet doctor` validates `.mallet/config.json` types and scans all state JSONs (`corrupt_state_files[]`, failing `ok: false`). |
| **Wave 9** | **TOCTOU gap between `verify-lock check` and running `verifier.sh`** | Separate check-then-run steps allowed a script or concurrent process to mutate locked files between check and execution. | Atomic `mallet verify-lock run` executes pre-check, verifier command, and post-check in a single fail-closed invocation. |
| **Wave 9** | **`mutation_gate.py` false-positive `STAGE4_PASS` on syntax errors or timeouts** | A broken mutant that failed to parse or timed out exited non-zero and falsely passed the Stage 4 anti-vacuity gate without exercising the invariant. | `mutation_gate.py` adds `--syntax-check-cmd` and `--expect-fail-regex` so mutants only pass Stage 4 when they compile cleanly and trip the exact target invariant. |
| **Wave 9** | **Closed/PR-linked issues blocking future bugs & `root.glob` monorepo crawl** | Resolved/PR-linked issues stayed in semantic `(lens, scope)` overlap checks, blocking new bugs on the same file; recursive `root.glob()` in `research check-stale` crawled `node_modules/`/`.venv/`. | `issue_validator.py` excludes closed/resolved/PR-linked issues from overlap checks and enforces `check_issue_budget` inside `create_issue`; `research_dedup.py` enumerates via `git ls-files` + ignore filters and adds `--dead-ends-only`. |
| **Wave 9** | **`audit-compact` temporal inversion across `lens_version` buckets** | Compacting manifests across mixed `lens_version` buckets could let an older higher-version entry mask a newer audit of a modified file. | `compact_audits` preserves chronological recency across `lens_version` buckets, while `mallet experiment summary` and `compare-islands` expose clean cross-island reporting. |
| **Wave 10** | **UTF-8/space filename octal-quoting bugs & missing self-hosted CI** | Standard `git ls-tree`/`status`/`diff` output octal-quoted non-ASCII or space-containing paths, breaking audits/locks on internationalized repos; POSIX-only shell runners blocked Windows/cross-platform loops. | Switched all git parsers to NUL-delimited `-z` output (`git ls-tree -r -z`, `git status -z`, `git diff -z`, `git ls-files -z`), added self-hosted `.github/workflows/ci.yml` + `test_e2e_lifecycle.py` + `test_fv_math_helpers.py`, and shipped cross-platform `integrations/generic/run-mallet-loop.py`. |
| **Wave 11** | **Unconstrained `verify-lock run` extra args, $O(N)$ `hash-object` spawns & ad-hoc doc parity** | Passing arbitrary trailing args into a locked verifier command risked shell/flag injection; `record-audit` spawned one `git hash-object` per file; doc links and skill frontmatter relied on manual verifier scripts. | Opt-in `--allow-extra-args` + `--allow-arg-prefix` with `shell=False` (`shlex.split`, rejecting compound shell operators), $O(1)$ batched `git hash-object --stdin-paths`, and permanent `tests/test_docs_and_cli_parity.py` CI gate enforcing 0 broken links and valid `SKILL.md` frontmatter. |

---

## Campaigns 8–19 Outcomes (Dogfooding Mallet on Itself)

Running `mallet`'s own **Autocritique → Campaign → Milestone** engine against this repository delivered verified, measurable gains across code structure, documentation, CI speed, and security:

- **Monolith & Duplication Reduction (`loc-reduction`)**: Cut maximum module size from `1,658` → `755` LOC (`-54%`) across `tools/mallet_cli/` while maintaining 100% backward-compatible exports. Collapsed `duplicate_block_lines` by `-23%` (`936` → `720` lines) with zero dropped tests (`test_case_count` strictly preserved).
- **Zero Prose-Audit Debt (`prose-audit`)**: Eliminated all over-limit sentences and hedges across all 50 core docs and skills (`1,853` sentences, `0` over-limit, `0` hedges, `0` unbalanced fences). CI now enforces `prose_audit_oracle.py --fail-on-issues` on every PR.
- **Parallel CI & Demo Throughput (`ci-perf`)**: Cut parallel test wall-clock time from `71.6s` → `36.6s` (`-49%`) across 35 test modules via LPT test sharding and balanced suite splits. All 8 zero-dependency runnable demos now execute in parallel in CI.
- **Adversarial Black-Box Retesting Lessons**:
  - *Worktree Snapshot & Symlink Parity*: Hashing valid and dangling symlinks with exact Git symlink blob semantics (`sha1("blob <len>\0" + readlink)`) achieved `head == worktree` parity without following external links.
  - *Fail-Closed Lock Contracts*: Empty lock contracts now fail closed with `EMPTY_LOCK_CONTRACT` under `verify-lock check-all --strict`.
  - *Cross-`TMPDIR` Colocated Locks*: Issue claim locks colocated cleanly across differing `TMPDIR` environments prevent silent concurrent claim races.
  - *Strategy-Lens Parity*: Omitting `--lens` on loop/integration wrappers when `--strategy` is set routes to the strategy's preferred default lens, while explicit `--lens` remains authoritative.

## Campaigns 20–29 Outcomes (Deep Hardening, Greenfield & MCP)

Ten follow-on campaigns hardened every core CLI module, added negative-space discovery, and shipped native MCP and interactive reporting:

- **Deep Bug Audits (`bug-audit`)**: Fixed 40+ real bugs across 12 core modules (`git_audit`, `next_action`, `status`, `issue_validator`, `campaign`, `experiment_ledger`, `research_dedup`, `ambition_policy`, `codeowners`, `forge_sync`, `stats_compare`, `verifier_guard`).
- **Deterministic Parser Fuzzing (`fuzz-pbt`)**: Added a 600-case deterministic fuzz suite covering `CODEOWNERS`, issue Markdown/JSON, research frontmatter, and lock-contract parsers with zero crashes.
- **Greenfield Discovery Engine (`greenfield`)**: Shipped negative-space capability scanning (`mallet greenfield scan|propose|promote|reject`) governed by `allow_greenfield` and `exploration_ratio` to balance Explore vs. Exploit work.
- **Native MCP Server (`mallet-mcp`)**: Added zero-dependency JSON-RPC 2.0 stdio server (`tools/mallet_mcp.py`) exposing structured Mallet tools directly to MCP-native agent harnesses.
- **Interactive Mission Control Dashboard (`report`)**: Upgraded `mallet report --format html` to a zero-dependency interactive HTML5 dashboard with campaign KPIs, coverage views, and automatic home-path redaction.

### Campaigns 35–40 Outcomes (Self-Accelerating Codebases Program)

- **Longitudinal Telemetry (`meta record` / Wright's Law)**: Added append-only iteration telemetry tracking `wall_clock_sec`, first-pass acceptance rate (`FPAR`), Wright's Law slope `b`, and S-curve phase classification.
- **Knowledge Graph & Episodic Memory (`graph`, `meta distill-failures`)**: Indexed cross-file imports for reverse-dependency impact slicing and automatic CoALA episodic failure warnings injected into `mallet next`.
- **Executable Playbooks & Oracle Factory (`playbook`)**: Turned recurring defect classes into self-testing regex oracles and procedural playbooks validated by `mallet doctor` and pruned automatically.
- **Impact-Scoped Verification & Pareto Evolution (`verify`, `loop`, `evolve`)**: Added `mallet loop profile`, graph-scoped `mallet verify --changed`, and 3D Pareto harness evolution (`quality`, `efficiency`, `safety`) with GEPA trace reflection.
- **Closed-Loop Portfolio Controller (`meta allocate`)**: Shipped a 3-axis budget controller (`exploit_pct`, `explore_pct`, `compound_pct`) with automatic S-curve jump triggers and 20 native MCP tools.

### Campaigns 41–43 Outcomes (Exemplar-Driven Toolkit & Visual-First Docs)

- **8-Domain Exemplar Resource Toolkit (`resources`)**: Shipped curated exemplar matching (`mallet resources list|match|show`) plus an MCP tool so agents benchmark against proven SOTA references before editing.
- **Visual-First Skills & README Oracle (`mallet-readme-explainer`, `mallet-visual-explainer`)**: Added visual-first communication skills, deterministic `readme_visual_oracle.py` enforcement, and self-contained SVG architecture diagrams directly into Mallet's own README and CI.

### Campaigns 49–50 Outcomes (Core Goal Loop Backbone)

- **Single-Pulse Orchestrator & Hysteresis Roster (`pulse`, `roster`)**: Shipped `mallet pulse` (`< 2,500`-char JSON orientation) and `.mallet/orchestrator/roster.json` tracking worker heartbeats, progress streaks, and 3-cycle retirement hysteresis.
- **Thin-Orchestrator Backbone Skill & Swarm Launcher (`mallet-goal-loop`, `run-mallet-swarm.sh`)**: Codified strict summary-envelope boundaries, added the `orchestrator-goal-loop-demo` CI sandbox, and wired `mallet pulse` into `integrations/swarm/run-mallet-swarm.sh`.

---

## Failure Modes & Guardrails (Meta-Lessons for Target Repos)

| Meta-Failure Pattern | Why It Keeps Happening in Agent Codebases | Preventive Guardrail |
| :--- | :--- | :--- |
| **Fail-open fallbacks on git/subprocess errors** | Returning `[]` or `0` when a git command fails hides rebases, shallow clones, and tampered baselines. | Default to **fail-closed** on security/verifier checks (`baseline_commit_unreachable`); only fail-open on strictly advisory heuristics (e.g., 90-day churn scoring on shallow clones). |
| **Broad filesystem/git walks (`-uall`, unbounded `git log`)** | Fast on a 10-file unit test repo, catastrophic on a 100k-file monorepo. | Always scope pathspecs (`.env`), bound history (`--history-depth 200`), and support `--path` subtree filtering. |
| **Schema-to-implementation drift** | Testing that schemas parse as valid JSON does not prove CLI outputs match the schema. | Enforce runtime-to-schema contract tests (`tests/test_schemas.py`) validating every live CLI artifact against `schemas/*.schema.json`. |
| **Skill-to-CLI drift (`.json` vs `.lock.json`, missing flags)** | Docs and skills are updated separately from CLI code and silently diverge. | Run an automated CLI parity check comparing every `mallet <subcommand> --flag` in `skills/` and `docs/` against `build_parser()` on every verification pass. |
| **Self-policed invariants** | An agent auditing its own work misses structural blind spots outside its immediate ticket. | Keep `autocritique` (adversarial AREAS), `verifier` (independent dogfooding), and out-of-band CI (`mallet-verify.yml`) permanently separate from builders. |

---

## Mapping to Mallet Skills/CLI

- **Verification & Readiness**: `mallet doctor --repo .`, [tests/test_schemas.py](../../tests/test_schemas.py), `python3 -m unittest discover -s tests -v`.
- **Single-Command Entrypoint**: `mallet next --lenses bug-audit,security --format json` and [templates/loops/ralph-loop.sh](../../templates/loops/ralph-loop.sh).
- **Out-of-Band Gates**: [templates/ci/mallet-verify.yml](../../templates/ci/mallet-verify.yml) and [templates/ci/pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh).
- **Companion Guides**: [multi-agent-coordination.md](./multi-agent-coordination.md), [benchmarks-and-evals.md](./benchmarks-and-evals.md), [token-roi-and-stopping.md](./token-roi-and-stopping.md), [security-and-sandboxing.md](./security-and-sandboxing.md), and [ralph-mode.md](./ralph-mode.md).
