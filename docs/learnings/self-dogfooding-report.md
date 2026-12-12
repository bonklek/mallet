# Learnings: Self-Dogfooding Report (Waves 1–6 Field Guide)

During Waves 1–6 of building `mallet`, we pointed our own adversarial `autocritique` → `specifier` → builder → `verifier` loop directly at `mallet`'s codebase (`tools/mallet_cli/`, `schemas/`, `skills/`, `templates/`, `examples/`, `integrations/`). Every wave surfaced real, non-obvious failure modes that would have silently bitten autonomous swarms in messy monorepos, low-level systems repos, or math research repos.

This report serves as a **field guide for future target-repo swarms**: recognize these failure patterns early and rely on the concrete guardrails now built into `mallet`.

---

## Core Mechanism & Mental Model

- **First-Build Optimism Is Always Incomplete**: Wave 1 passed 100% of its unit tests and dry-runs, yet failed under real-world stress tests (shallow CI clones, squash-merges, `node_modules/` monorepo trees, quantized benchmarks, concurrent writers, and adversarial `--run-id` inputs).
- **Adversarial Stress-Testing Beats Happy-Path Testing**: Every defect below was caught by explicitly modeling hostile or messy real-world environments:
  1. **Messy Monorepo**: `--depth=1` shallow clones, squash-merges, `git mv` renames, empty `__init__.py` boilerplate, `vendor/`/`node_modules/`, 100+ open GitHub issues, concurrent PRs.
  2. **Low-Level Systems / Perf Repo**: Thermal throttling, quantized metrics (`MAD == 0`), compiler flag gaming (`CFLAGS`/`-ffast-math`), committed `Makefile` edits across multi-step hillclimbs, `.env` overrides.
  3. **FV & Math Research Repo**: Statement weakening, shrinking Kani `unwind` bounds, full Mathlib rebuild latency, island-branch plateau conflation.

---

## Concrete Patterns Mallet Adopts (Wave 1–6 Field Catalog)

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
- **Companion Guides**: [multi-agent-coordination.md](./multi-agent-coordination.md), [benchmarks-and-evals.md](./benchmarks-and-evals.md), and [ralph-mode.md](./ralph-mode.md).
