---
name: mallet-formal-verify
description: Multi-step hillclimbing skill for formal verification in any target repo using TLA+/TLC, Kani, Verus, Lean 4, or Dafny — with mandatory pre-proof spec planning, counterexample/obligation hillclimbing, and an anti-vacuity spec mutation gate.
---

# `mallet-formal-verify`

Use formal methods to prove critical invariants — or uncover real bugs via counterexample traces — without falling into vacuous specs or unbounded proof loops.

See [docs/learnings/formal-verification.md](../../docs/learnings/formal-verification.md) for the underlying methodology and failure modes.

---

## 1. Trigger & Scope

Invoke this skill when improving a repository that contains high-leverage invariants where unit tests alone miss corner cases or interleavings:

- **State machines & protocols** (locks, leases, retries, consensus, lifecycle transitions)
- **Concurrency & distributed coordination** (race conditions, deadlocks, linearizability)
- **Parsers, codecs & serialization boundaries** (untrusted input bounds, round-trip safety)
- **Ledger, billing & conservation math** (overflow, underflow, conservation of value, idempotence)
- **`unsafe` memory & FFI boundaries** (Rust `unsafe`, pointer aliasing, slice bounds, UB freedom)

**Do NOT use** this skill for CRUD glue code, UI styling, or low-risk scripts where standard tests suffice.

---

## 2. Pre-flight

Before writing any model or proof, establish incremental scope and check prior dead ends:

```bash
# 1. Find unaudited or modified files for the formal-verify lens
python3 <mallet>/tools/mallet.py scan --lens formal-verify --repo . --format text

# 2. Check prior research / dead ends so you never retry failed proof strategies
python3 <mallet>/tools/mallet.py research lookup "formal-verify" --repo .
```

Confirm which verifier toolchain is installed in the environment (`tlc`, `cargo kani`, `verus`, `lean` / `lake`, `dafny`). If no suitable verifier is installed, stop and report the missing toolchain or file a validated Issue.

---

## 3. Execution Loop (4-Stage Hillclimb)

Maintain **Ralph hygiene**: one invariant cluster per iteration, fresh context when switching targets, and commit/record only verified monotonic progress.

### Stage 1: Plan & Model (`spec-plan.md` BEFORE Proving)

Copy [templates/formal-verify/spec-plan.md](../../templates/formal-verify/spec-plan.md) into the target repo (e.g., `docs/verification/<component>-spec-plan.md` or `.mallet/plans/<component>-spec-plan.md`) and fill it out **before** writing proofs:

1. **Identify critical invariants** (`INV-1`, `INV-2`, …) and explicit trust-boundary assumptions.
2. **Select the right verifier:**

| Problem Domain | Recommended Verifier | Starter Template |
| --- | --- | --- |
| Distributed / concurrent state machines | **TLA+ / TLC** | [tla-plus-starter.tla](../../templates/formal-verify/tla-plus-starter.tla) |
| Rust `unsafe`, panics, overflow, bounded slices | **Kani** | [kani-harness-starter.rs](../../templates/formal-verify/kani-harness-starter.rs) |
| Unbounded functional correctness in Rust | **Verus** | [verus-starter.rs](../../templates/formal-verify/verus-starter.rs) |
| Unbounded inductive invariants / protocol math | **Lean 4** | [lean4-invariant-starter.lean](../../templates/formal-verify/lean4-invariant-starter.lean) |
| Imperative algorithm pre/postconditions | **Dafny** | [dafny-starter.dfy](../../templates/formal-verify/dafny-starter.dfy) |

3. **Fill out the Guarantee Tier & Bounds Table** in `spec-plan.md`:
   - Explicitly declare whether each property is **`bounded`** (e.g., Kani `#[kani::unwind(N)]`, TLC `CONSTANTS`) or **`unbounded`** (e.g., Lean 4 induction, Verus/Dafny).
   - Record the exact bound parameters (`unwind`, TLC `CONSTANTS`, bit-widths) and lock the config/harness file via `mallet verify-lock create` so bounds cannot be silently shrunk to force a green run.
4. **Fill out the Model-to-Code Symbol Mapping** (`file:line`) in `spec-plan.md` mapping every abstract state variable and transition to its exact production code symbol, so reviewers can audit the model-reality gap.
5. **Pre-register anti-vacuity mutations** (`MUT-1`, …) in `spec-plan.md`, including **at least one code-level fault injection** (not abstract-model-only mutation) that MUST cause verification to fail in Stage 4.

### Stage 2: Scaffold & Smoke Check

1. Copy the matching starter template into the target repo and adapt it to the target component.
2. Run the verifier command from `spec-plan.md` end-to-end to confirm the toolchain parses, builds, and executes cleanly (even if obligations initially fail).
3. **Lock the verifier bounds & spec contract** (e.g., TLC `.cfg` `CONSTANTS`, Kani harness/unwind parameters, or immutable spec interface) with `--allow-mutable` restricting edits to the target production/fix paths, so Stage 3 cannot game verification by shrinking state bounds or weakening properties:
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock create \
     <spec-or-cfg-files...> \
     --run-id <run-id> \
     --allow-mutable "<target-src-glob>" \
     --repo .
   ```

### Stage 3: Counterexample & Obligation Hillclimb

Track the progress tuple **`(failing_checks, unproven_obligations)`** in `spec-plan.md` and drive it **strictly downward** to `(0, 0)`:

1. Run the verifier.
2. **If a counterexample trace is returned (TLC / Kani / Verus / Dafny):**
   - Classify the trace: **Real production bug** vs. **Under-constrained spec/model** vs. **Missing inductive invariant**.
   - For a **real production bug**: write a minimal regression test reproducing the trace, fix the production code, and re-run the verifier.
   - For a **missing inductive invariant**: strengthen the invariant (never weaken the property or add `assume(false)`).
3. **If a proof obligation times out or fails to discharge:**
   - Decompose into smaller helper lemmas or narrower state abstractions.
   - Log every failed strategy / SMT timeout / dead-end lemma in `.mallet/research/` so future agents do not repeat it.

**3-Tier Plateau Escalation:**
- **Tier 1 (Prior-art research):** Check `.mallet/research/` and existing lemmas/models for known invariant patterns.
- **Tier 2 (Island branch):** Try an alternative abstraction or verifier encoding on a clean branch without polluting the working spec.
- **Tier 3 (Stop & log dead ends):** If obligations stop decreasing after bounded effort, revert unproven hacks, record `dead_ends[]` in `.mallet/research/`, and open a validated Issue with the minimal counterexample or remaining obligation.

---

## 4. Verification Gate: Stage 4 — Spec Mutation Gate (Anti-Vacuity)

Passing verification alone is **insufficient**: a vacuous spec (`TRUE`, contradictory `kani::assume`, or unreachable transitions) passes trivially while proving nothing.

Before declaring success, you **MUST** pass the Anti-Vacuity Gate:

1. **Bounds & spec lock check:** Confirm locked verifier bounds (`unwind`, TLC `CONSTANTS`) and spec files were not weakened, and no edits occurred outside `--allow-mutable`:
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<run-id>.lock.json --repo .
   ```
2. **Run the automated Stage 4 Anti-Vacuity Mutation Gate** using [templates/formal-verify/mutation_gate.py](../../templates/formal-verify/mutation_gate.py) (verifies baseline passes, injects at least one **`code-level`** fault from `spec-plan.md`, optionally verifies the mutated file still compiles/parses via `--syntax-check-cmd`, requires the verifier to FAIL without timing out and optionally match `--expect-fail-regex` for the targeted invariant, always restores the original bytes in `finally:`, and re-verifies clean pass):
   ```bash
   python3 <mallet>/templates/formal-verify/mutation_gate.py \
     --target <production-file> \
     --search "<exact-clean-line>" \
     --replace "<fault-injected-line>" \
     --syntax-check-cmd "<compile-or-parse-check>" \
     --expect-fail-regex "<TargetInvariantName>" \
     --verifier-cmd "<exact-verifier-command>"
   ```
   *(Or pass `--mutant-cmd "<script>"` for multi-line / structural faults.)*
   - Deliberately mutate **actual production code** (e.g., off-by-one balance credit, dropped lock guard, skipped bounds check in the target `.rs`/`.c`/`.go`/`.py` file verified by Kani/Verus/Dafny or bridged to the TLA+/Lean model via a conformance/trace check) — do **NOT** rely solely on abstract-model-only mutations.
   - If verifying an abstract protocol model (TLA+/Lean) without direct code extraction, mutate the production implementation and confirm your trace-validation / conformance test catches the divergence against the verified spec.
3. **Require `STAGE4_PASS` (exit 0):** Timeouts (`MUTANT_TIMEOUT`), broken syntax (`MUTANT_INVALID_SYNTAX`), unmatched failure messages (`MUTANT_UNEXPECTED_ERROR`), no-ops (`MUTATION_NOOP`), and surviving mutants (`VACUOUS_SPEC_MUTANT_SURVIVED`) all fail non-zero — **do not merge**; fix the mutant or spec and re-run Stage 4.

---

## 5. Provenance & Multiplayer Exit

1. **Log research & dead ends** (canonical `domain/slug` format; see [docs/remispec-research-format.md](../../docs/remispec-research-format.md)):
   ```bash
   python3 <mallet>/tools/mallet.py research add \
     --id formal-verify/<component-slug> \
     --summary "<verified invariants and key findings>" \
     --repo .
   ```
2. **Record audited files & generate `Mallet-*` commit trailers** (see [docs/audit-provenance.md](../../docs/audit-provenance.md)):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit \
     --lens formal-verify \
     --files <verified-source-files...> \
     --mode <pr|issue> \
     --repo .
   ```
3. **Multiplayer exit:**
   - **PR mode:** Commit the spec, harness, any production bug fixes, and `.mallet/audits/<run-id>.json` with the printed `Mallet-*` trailers (`Mallet-Version`, `Mallet-Lens`, `Mallet-Run-Id`, `Mallet-Audited-Manifest`, `Mallet-Mode`). Include Stage 4 mutant-failure evidence in the PR body.
   - **Issue mode** (if a real bug or intractable obligation was discovered without a fix): write a structured issue with the counterexample trace and validate it via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --repo .`.
