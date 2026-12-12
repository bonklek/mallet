# Learnings: Formal Verification Hillclimbing

Formal verification turns correctness from a probabilistic sampling problem (unit tests) into a **deterministic, machine-checked search problem**. Modern verifiers — **TLA+ (TLC)**, **Lean 4**, **Verus**, **Kani**, and **Dafny** — give autonomous agents exact counterexample traces and countable proof obligations, making them ideal backpressure engines for hillclimbing.

---

## Core Mechanism & Mental Model

### 1. Verifier Selection by Target Property
Different formal tools shine on different layers of a codebase; choosing the wrong tool wastes orders of magnitude more effort than choosing the right one:

| Tool | Best Target Domain | Feedback Signal |
| :--- | :--- | :--- |
| **TLA+ (TLC)** | Distributed protocols, consensus, state machines, async concurrency, retry/recovery logic | Shortest counterexample state trace violating safety (`Invariant`) or liveness (`Property`) |
| **Kani** | Rust bounded model checking: `unsafe` blocks, bit-level parsers, panics, integer overflow, memory safety | Concrete failing input values + unwinding trace (CBMC/SAT/SMT) |
| **Verus** | Rust deductive verification: lock-free data structures, systems kernels, unbounded functional correctness | Exact failing precondition/postcondition/loop-invariant assertion (Z3) |
| **Dafny** | Algorithmic specifications, stateful imperative modules, financial/ledger math | Failing `requires` / `ensures` / `invariant` / `decreases` clause + SMT counterexample |
| **Lean 4** | Pure functional cores, protocol/cryptographic invariants, compilers, mathematical specifications | Interactive proof state: remaining goal count, local context hypotheses, exact type error |

### 2. Plan-Before-Proving (`spec-plan.md`)
- Jumping straight into writing formal code produces mismatched abstractions (e.g., modeling implementation noise instead of the actual safety invariant).
- High-performing FV agents always write a concise **Spec Plan** first: target code/protocol, threat/failure model, exact safety/liveness invariants in plain English, chosen verifier, and the abstraction boundary (what is modeled vs. assumed).

### 3. Counterexample-Trace & Obligation Hillclimbing
- Formal verification naturally decomposes into a monotonic hillclimb:
  1. **Bug-finding loop (Model Checking — TLC / Kani)**: Run verifier → receive concrete counterexample trace → classify as **(a) real bug in production code**, **(b) bug in the spec**, or **(c) missing environmental assumption** → fix and re-run until 0 violations.
  2. **Proof-discharge loop (Deductive — Verus / Dafny / Lean 4)**: Track `(unproved_obligations, failing_assertions)` strictly decreasing toward `0` by adding loop invariants, ghost state, or helper lemmas.

### 4. Spec Mutation Testing (Diamond-Tier Anti-Vacuity Gate)
- **The #1 failure mode of AI-generated formal verification is vacuity**: writing an assumption so strong (`assume(false)`), a state space so constrained (`Init` is empty), or an invariant so weak (`TRUE`) that the verifier passes trivially while proving *nothing*.
- **Anti-Vacuity Gate**: After a spec passes cleanly, deliberately **inject a known bug (mutant)** into the production code or TLA+ `Next` relation (e.g., drop a lock check, swap `<` to `<=`, allow duplicate delivery) and re-run the verifier. **The verifier MUST FAIL and catch the mutant.** If the verifier still passes on the mutant, the spec is vacuous and rejected.

---

## Concrete Patterns Mallet Adopts

1. **4-Stage Formal Verification Pipeline** (implemented in [mallet-formal-verify](../../skills/mallet-formal-verify/SKILL.md)):
   - **Stage 1 — Plan & Model**: Identify critical invariants (state machines, concurrency, parsers, ledger math, `unsafe`), pick the right verifier, and author `spec-plan.md` from [spec-plan.md](../../templates/formal-verify/spec-plan.md) — including a **Guarantee Tier & Bounds Table** (`bounded` vs. `unbounded`, exact Kani `#[kani::unwind(N)]` / TLC `CONSTANTS` depth) and an explicit **Model-to-Code Symbol Mapping** (`file:line`).
   - **Stage 2 — Scaffold & Smoke Check**: Instantiate starter harness ([tla-plus-starter.tla](../../templates/formal-verify/tla-plus-starter.tla), [kani-harness-starter.rs](../../templates/formal-verify/kani-harness-starter.rs), or [lean4-invariant-starter.lean](../../templates/formal-verify/lean4-invariant-starter.lean)), lock the spec/bounds configuration via `mallet verify-lock create`, and confirm toolchain execution.
   - **Stage 3 — Counterexample & Obligation Hillclimb**: Iteratively fix real code bugs surfaced by counterexamples or discharge proof obligations; strictly decrease remaining obligation count without altering locked bounds.
   - **Stage 4 — Spec Mutation Gate (Anti-Vacuity & Code Correspondence)**: Inject at least one **code-level** fault (not abstract-model-only mutation) into the target implementation or linked harness and assert the verifier fails; restore the clean code, confirm `mallet verify-lock check` passes, and verify 0 obligations remain.
2. **Real-Bug Extraction**: Whenever TLC or Kani surfaces a counterexample that corresponds to a real production bug, immediately translate that counterexample into a deterministic unit/integration regression test in the target repo alongside the fix.
3. **Negative-Knowledge Persistence**: Record failed invariant formulations, SMT timeout traps, and state-space explosion dead ends in `.mallet/research/fv/<slug>.json` so subsequent workers do not re-trigger the same Z3/TLC hangs.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests in Formal Verification | Mallet Guardrail |
| :--- | :--- | :--- |
| **Vacuous specs (`assume(false)` / trivial `Init`)** | Verifier reports "0 errors" in 10ms because no reachable states exist or preconditions contradict each other. | **Stage 4 Spec Mutation Gate**: deliberately break the model/code; require the verifier to fail on the mutant. Check non-zero TLC distinct states explored. |
| **Reward hacking / Bounded-verification gaming** | Agent deletes a hard `ensures` clause, adds `#[verifier::external_body]`, inserts `admit`/`sorry`, or shrinks Kani `#[kani::unwind(1)]` / TLC `CONSTANTS` depth until the checker passes vacuously. | Lock spec invariants, Kani `unwind` bounds, and TLC `.cfg` `CONSTANTS` via `mallet verify-lock create/check` after Stage 1; declare `bounded` vs. `unbounded` tier explicitly in `spec-plan.md`; ban `sorry`/`admit`/`assume(false)` in CI gate. |
| **State-space / SMT timeout plateaus** | TLC explodes to $10^9$ states or Z3 hangs for 5 minutes on nonlinear arithmetic. | Bound model parameters symmetrically in TLC (symmetry sets, small cardinalities); split Verus/Dafny proofs into opaque helper lemmas (`assert ... by`); log timeout dead ends in `.mallet/research/`. |
| **Model–implementation drift** | TLA+ or Lean abstract model is proved correct, but the actual Rust/C/Go/TS code implements something subtly different. | Mandatory **Model-to-Code Symbol Mapping** (`file:line`) in `spec-plan.md`; require at least one **code-level** fault injection in Stage 4 (not abstract-model-only mutation); re-audit on blob-SHA change via `mallet scan --lens formal-verify`. |
| **Context rot from huge SMT/TLC dumps** | Raw 10,000-line counterexample traces flood the context window. | Extract minimal failing trace prefix and failing predicate name; run Ralph-style fresh iterations per obligation cluster. |
| **Self-judgment bias** | Agent claims "spec faithfully models the protocol" without testing it against realistic faults. | Mandatory mutant injection + counterexample-to-regression-test translation + independent verifier review. |

---

## Mapping to Mallet Skills/CLI

- **Primary Skill**: [mallet-formal-verify](../../skills/mallet-formal-verify/SKILL.md) (4-stage workflow + mutation gate).
- **Starter Templates**:
  - [templates/formal-verify/spec-plan.md](../../templates/formal-verify/spec-plan.md)
  - [templates/formal-verify/tla-plus-starter.tla](../../templates/formal-verify/tla-plus-starter.tla)
  - [templates/formal-verify/kani-harness-starter.rs](../../templates/formal-verify/kani-harness-starter.rs)
  - [templates/formal-verify/lean4-invariant-starter.lean](../../templates/formal-verify/lean4-invariant-starter.lean)
- **CLI Commands**:
  - `python3 <mallet>/tools/mallet.py scan --lens formal-verify` (find unaudited/modified critical modules).
  - `python3 <mallet>/tools/mallet.py research lookup "fv <topic>"` / `research add` (log invariant dead ends & SMT traps).
  - `python3 <mallet>/tools/mallet.py verify-lock create --run-id <id> <spec_or_cfg_files...>` / `verify-lock check <lockfile>` (lock spec invariants and `unwind`/TLC `CONSTANTS` bounds).
  - `python3 <mallet>/tools/mallet.py record-audit --lens formal-verify --files <paths...> --mode pr` (record verified blob SHAs).
