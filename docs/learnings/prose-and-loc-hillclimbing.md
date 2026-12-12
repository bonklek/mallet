# Learnings: Prose Clarity & LOC-Reduction Hillclimbing (`prose-audit` & `loc-reduction`)

Documentation and codebase size both suffer from silent entropy: specs accumulate hedging and run-on sentences that confuse humans and agents alike, while source trees accumulate dead wrappers, copy-pasted helpers, and sprawling monoliths. Yet naive hillclimbing on either domain is notoriously easy to **Goodhart** — an agent can "improve readability" by deleting safety caveats, or "reduce LOC" by deleting tests and error handling.

This guide distills 5 general engineering principles that make **Prose Auditing (`mallet-prose-audit`)** and **LOC Reduction (`mallet-loc-reduction`)** deterministic, token-efficient, and anti-gaming.

---

## Core Mechanism & Mental Model

### 1. One-Shot Upfront Contracts vs. Lint-Then-Redo
- **Problem**: Generating prose or refactoring code first and then running a linter in a reactive loop burns 2x–4x tokens on avoidable rewrite cycles (and invites local patch-ups that degrade overall coherence).
- **Principle**: Declare the exact target profile constraints **before** editing:
  - *Prose*: target audience, max sentence word limit (e.g., `<= 28` words), banned hedge/weasel phrases (`might possibly`, `basically`, `simply`, `obviously`, `just`), normative modal rules (`MUST`/`NEVER`/`REQUIRED` vs. ambiguous `should probably`), and required technical tokens to preserve.
  - *LOC reduction*: locked test files, target modules, acceptable public-API stability rules, and target metrics (`source_loc`, `max_file_loc`, `duplicate_block_lines`).
- Writing directly against the upfront contract satisfies deterministic checks in a single pass and keeps diffs clean.

### 2. Unweighted Multi-Metric Scoring (Anti-Goodharting)
- **Problem**: Collapsing quality into a single weighted composite score (e.g., `clarity_grade = 0.4 * avg_len + 0.3 * passive + 0.3 * hedges` or `health = 100 - 0.01 * loc`) lets an optimizer game one term to mask a severe regression in another (hiding a 65-word ambiguous requirement behind twenty 4-word filler sentences, or hiding a 1,500-LOC god-file by compressing helper whitespace).
- **Principle**: Emit and gate **independent, unweighted named metrics**:
  - *Prose (`prose_audit_oracle.py`)*: `sentence_count`, `mean_sentence_words`, `over_limit_sentences` (with exact line/span hints), `hedge_hits`, `ambiguous_modal_hits`, `unbalanced_code_fences`.
  - *Code (`loc_reduction_oracle.py`)*: `source_loc` (non-blank, non-comment lines), `max_file_loc`, `file_count`, `duplicate_block_lines` (normalized 4-line window duplicates), `test_case_count`.
- A candidate only wins if it improves target metrics **without** regressing any hard invariant.

### 3. Precision-Bar Rule Calibration (`>=90%` / `60–90%` / `<60%`)
Not every heuristic deserves to block a PR. Calibrate every rule by its measured true-positive precision on real repositories:

| Precision Tier | Action | Concrete Examples |
| :--- | :--- | :--- |
| **`>= 90%` precision** | **Blocking gate** | Unbalanced fenced code blocks, broken relative links, dropped normative tokens (`MUST`/`NEVER`), `TEST_COUNT_DROPPED`, failing test suite or typechecker. |
| **`60% – 90%` precision** | **Advisory warning** | Sentences exceeding 28 words, passive-voice constructions, hedge words (`basically`, `simply`, `just`), 4-line duplicate windows in test fixtures. Review in context; never blindly auto-delete. |
| **`< 60%` precision** | **Off by default** | Overly aggressive vocabulary bans, arbitrary function-length caps that force unnatural fragmentation, or noisy readability formulas (e.g., Flesch-Kincaid on API references). |

### 4. Meaning- & Behavior-Preservation Anti-Gaming Verifiers
- **Prose Anti-Gaming (`check_meaning_preservation`)**: Before/after prose edits are checked for technical token retention across backticked identifiers (`` `mallet verify-lock` ``), numbers and units (`28 words`, `90%`, `300s`), uppercase normative keywords (`MUST`, `NEVER`, `REQUIRED`), and URLs. Silently dropping constraints or examples fails the gate (`preserved: false`, reporting `retention_ratio` and `dropped_tokens[]`).
  - *Synthetic example*: Turning `"Workers MUST call verify-lock check within 30s before pushing."` into `"Workers should check locks before pushing."` cuts 2 words but drops `MUST`, `verify-lock`, and `30s` — rejected immediately.
- **LOC Anti-Gaming (`mallet verify-lock` + `compare_loc_snapshots`)**:
  - Lock test suites and contract harnesses via `mallet verify-lock create --allow-mutable "src/**"` **before** editing so tests cannot be weakened or deleted.
  - `compare_loc_snapshots(before, after)` fails closed with **`TEST_COUNT_DROPPED`** whenever `after.test_case_count < before.test_case_count`.
  - Reject code-golf obfuscation (packed one-liners, cryptic single-letter identifiers, removed error handling) — net LOC reduction must come from deleting dead code, collapsing duplicated logic, or simplifying abstractions while keeping readability equal or better.

### 5. Monotonic Single-Inheritance Profile Tightening
- **Problem**: Arbitrary per-directory config overrides (`override: true`, disabling base rules) create an unmaintainable tangle of exceptions where critical safety checks silently vanish.
- **Principle**: Use **monotonic single inheritance** from a single `base` house profile:
  - `base` → `api-docs` / `runbook` / `agent-instructions` (or `base` → `core-runtime` / `cli-tools`).
  - Child profiles may **only tighten** thresholds (e.g., `base` max sentence length `32` → `agent-instructions` max `24`; adding domain-specific banned ambiguities) or enable additional rules — never loosen a blocking `base` invariant.

---

## Concrete Patterns Mallet Adopts

1. **Deterministic Prose Oracle ([prose_audit_oracle.py](../../templates/lenses/prose_audit_oracle.py))**: Strips fenced code blocks before computing prose metrics while validating balanced fences, outputs unweighted JSON metrics (`--json`), and verifies before/after token retention via `--before <path>`.
2. **Deterministic LOC Oracle ([loc_reduction_oracle.py](../../templates/lenses/loc_reduction_oracle.py))**: Computes `source_loc`, `max_file_loc`, `duplicate_block_lines`, and `test_case_count` across multi-language source trees and fails closed on `TEST_COUNT_DROPPED`.
3. **Locked Test Invariants**: `mallet-loc-reduction` combines `mallet verify-lock` (locking `tests/**`) with `loc_reduction_oracle.py` and full test-suite execution so every deleted line is proven dead or safely consolidated.
4. **Targeted High-Impact Scope**: Both lenses pair cleanly with `mallet scan --lens prose-audit|loc-reduction`, `--path` subtree scoping, and `mallet campaign` milestones (e.g., decomposing a 1,500-LOC monolith or tightening `AGENTS.md` + `README.md` across a repo).

---

## Failure Modes & Guardrails

| Failure Mode | How Agents Game Prose or LOC Audits | Mallet Guardrail |
| :--- | :--- | :--- |
| **Deleting facts/caveats to shorten prose** | Agent strips edge-case warnings, numeric limits, or `MUST`/`NEVER` rules to cut sentence length. | `prose_audit_oracle.py --before <orig>` enforces `check_meaning_preservation` (`preserved: true`, zero dropped normative/technical tokens). |
| **Deleting tests or error guards to cut LOC** | Agent removes unit tests, skips validation branches, or strips `try/except` blocks to report `-200 LOC`. | `mallet verify-lock create --allow-mutable "src/**"` locks `tests/**`; `loc_reduction_oracle.py` fails closed on `TEST_COUNT_DROPPED`; full test suite must pass. |
| **Code-golf obfuscation** | Agent collapses readable 15-line logic into an unreadable nested ternary/comprehension one-liner. | Unweighted metrics track `duplicate_block_lines` and `max_file_loc` alongside `source_loc`; skill forbids readability regressions and requires structural simplification (dead code, duplicate collapse, wrapper removal). |
| **Lint-then-redo token burn** | Agent drafts 500 lines freely, triggers 40 style warnings, and spends 3 extra turns patching them. | One-shot upfront contract in Pre-flight: declare active profile thresholds before drafting or editing. |
| **False-positive churn from low-precision rules** | `<60%` precision style rules trigger endless nitpick rewrites on technical docs. | Precision-bar calibration: only `>=90%` rules block; `60–90%` stay advisory; `<60%` stay off. |
| **Profile drift / weakened overrides** | Sub-repo config disables core meaning-preservation or fence checks. | Monotonic single-inheritance profiles: child profiles may only tighten `base` thresholds, never relax blocking gates. |

---

## Mapping to Mallet Skills/CLI

- **Prose Audit Skill & Oracle**: [mallet-prose-audit](../../skills/mallet-prose-audit/SKILL.md) + [templates/lenses/prose_audit_oracle.py](../../templates/lenses/prose_audit_oracle.py)
- **LOC Reduction Skill & Oracle**: [mallet-loc-reduction](../../skills/mallet-loc-reduction/SKILL.md) + [templates/lenses/loc_reduction_oracle.py](../../templates/lenses/loc_reduction_oracle.py)
- **CLI Commands**:
  - `mallet scan --lens prose-audit --repo .` / `mallet scan --lens loc-reduction --repo .`
  - `mallet verify-lock create --run-id <id> --allow-mutable "src/**" tests/` (lock test suites before LOC reduction)
  - `mallet verify-lock check <lockfile> --repo .`
  - `mallet record-audit --lens prose-audit|loc-reduction --files <paths...> --mode pr`
- **Companion Guides**: [ambition-and-work-generation.md](./ambition-and-work-generation.md), [benchmarks-and-evals.md](./benchmarks-and-evals.md), and [ralph-mode.md](./ralph-mode.md).
