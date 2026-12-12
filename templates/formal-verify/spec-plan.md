# Formal Verification Spec Plan: <Component / Protocol Name>

> **Rule (Stage 1 — Plan & Model):** Complete and review this document **before** writing proofs or harnesses. A spec without explicit assumptions and anti-vacuity mutations is a liability.

- **Repo / Subsystem:** `<repo-path-or-crate>`
- **Target Files:** `<comma-separated paths>`
- **Run ID:** `<mallet-run-id>`
- **Lens:** `formal-verify`
- **Selected Verifier:** `<TLA+ (TLC) | Kani | Verus | Lean 4 | Dafny>`
- **Spec Artifact Path(s):** `<path/to/spec-or-harness>`

---

## 1. Critical Invariant Scope & Trust Boundary

Describe the exact mechanism being verified and why testing alone is insufficient (e.g., interleaving explosion, integer overflow in ledger math, `unsafe` pointer aliasing, parser boundary edge cases, distributed consensus safety).

- **Critical Property Class:** `<State Machine | Concurrency / Distributed | Parser / Codec | Ledger / Arithmetic | Unsafe Memory>`
- **Adversary / Failure Model:** `<e.g., arbitrary message reordering & drop, adversarial untrusted input bytes, arbitrary thread preemption>`
- **Explicit Assumptions (Trusted Computing Base):**
  1. `<Assumption A1 — e.g., underlying hash function is collision-free>`
  2. `<Assumption A2 — e.g., bounded model checking unwind depth K = 8>`

---

## 2. Verifier Selection Rationale

| Verifier | Best Fit | Chosen? | Rationale |
| --- | --- | --- | --- |
| **TLA+ / TLC** | Distributed protocols, lock/lease state machines, concurrency interleavings | `[ ]` | |
| **Kani** | Rust `unsafe`, panics, integer overflow, bounded memory/slice safety | `[ ]` | |
| **Verus** | Unbounded functional correctness of Rust code (SMT-backed) | `[ ]` | |
| **Lean 4** | Unbounded inductive invariants, protocol/algorithmic math, zero-trust kernel | `[ ]` | |
| **Dafny** | Imperative algorithm correctness, pre/postconditions & loop invariants | `[ ]` | |

**Exact Verification Command (Stage 2 Smoke Check & Stage 3 Hillclimb):**

```bash
# Replace with the exact deterministic command that exits 0 iff all obligations pass
<verifier-command>
```

---

## 3. Guarantee Tier & Bounds Table (Anti-Bound-Gaming)

Declare whether each property is **bounded** or **unbounded**, and lock the exact bound parameters (`#[kani::unwind(N)]`, TLC `.cfg` `CONSTANTS`, bit-widths) via `mallet verify-lock create` so bounds cannot be shrunk to force a green run.

| Property ID | Guarantee Tier (`bounded` \| `unbounded`) | Exact Bounds / Parameters | Locked Config / File (`mallet verify-lock`) |
| --- | --- | --- | --- |
| `INV-1` | `<bounded \| unbounded>` | `<e.g., unwind(9), MAX_LEN=8 \| Accounts={a1,a2,a3}, InitBalance=3 \| N/A>` | `<path/to/cfg-or-harness>` |
| `INV-2` | `<bounded \| unbounded>` | `<exact parameters>` | `<path/to/cfg-or-harness>` |

---

## 4. Model-to-Code Symbol Mapping (Closing the Model-Reality Gap)

Map every abstract state variable, transition, and invariant to the exact production code symbol (`file:line`) so reviewers can verify the model reflects reality.

| Spec / Model Symbol | Production Code Symbol | Location (`file:line`) | Abstraction / Correspondence Notes |
| --- | --- | --- | --- |
| `<e.g., balance[a]>` | `<e.g., AccountPair::from / to>` | `<src/ledger.rs:14-18>` | `<e.g., Nat in TLA+ vs u64 checked arithmetic in Rust>` |
| `<e.g., StartTransfer>` | `<e.g., AccountPair::transfer>` | `<src/ledger.rs:28-44>` | `<e.g., 1:1 atomic transition>` |

---

## 5. State Space & Formal Invariants

### State Variables
- `<var_1>`: `<type and meaning>`
- `<var_2>`: `<type and meaning>`

### Target Properties

| ID | Type | Plain-English Statement | Formal Expression / Target |
| --- | --- | --- | --- |
| `INV-1` | Safety (Type) | All state variables remain within valid domains | `TypeOK` |
| `INV-2` | Safety | `<e.g., Sum of all account balances is conserved across all transitions>` | `Conservation` |
| `INV-3` | Safety | `<e.g., At most one node holds the lease per epoch>` | `MutualExclusion` |
| `LIVE-1` | Liveness *(optional)* | `<e.g., Every pending request eventually resolves under weak fairness>` | `EventualProgress` |

---

## 6. Obligation Ledger (Stage 3 Hillclimb Tracker)

Track strictly decreasing unproven obligations `(failing_checks, unproven_obligations)`.

| Iteration | Commit / Patch | Failing / Unproven Count | Counterexample or Blocker | Action Taken |
| --- | --- | --- | --- | --- |
| 0 (Scaffold) | `<sha>` | `<N>` | Initial smoke check | Scaffolded spec & harness |
| 1 | `<sha>` | `<N-k>` | `<trace summary or goal>` | `<strengthened guard / fixed bug / added helper>` |

---

## 7. Anti-Vacuity Spec Mutation Plan (Stage 4 Gate)

Every invariant **must** be proven non-vacuous by injecting deliberate faults and confirming the verifier **FAILS** with a counterexample. **At least one mutant MUST be `code-level`** (mutating actual production code verified directly or via conformance/trace check — never abstract-model-only).

| Mutant ID | Level (`code-level` \| `model-level`) | Target Property | Deliberate Mutation (`file:line`) | Expected Verifier Outcome | Observed Result |
| --- | --- | --- | --- | --- | --- |
| `MUT-1` | `code-level` | `INV-2` | `<e.g., src/ledger.rs:39 — credit amount + 1 while debiting amount>` | FAIL with counterexample violating `INV-2` | `[ ] PASS (caught)` |
| `MUT-2` | `model-level` | `INV-3` | `<e.g., spec.tla:64 — remove epoch guard on lease acquisition>` | FAIL with counterexample violating `INV-3` | `[ ] PASS (caught)` |

> **Hard Gate:** If a mutant still passes verification, the specification is vacuous or disconnected from production code (`assume(false)` / unreachable transitions / unbridged model). Fix the spec or code bridge before claiming completion.

---

## 8. Non-Goals & Deferred Obligations

- `<Explicitly list what is NOT proved so reviewers do not over-claim coverage>`
- `<Record any dead ends in .mallet/research/ so future runs do not retry them>`
