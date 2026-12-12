# Learnings: Math Proof Harnesses (Aristotle, AlphaProof, LeanMarathon & Erdős Pipelines)

Automated mathematical theorem proving in Lean 4 has converged on a highly structured hillclimbing architecture demonstrated by **Aristotle (Harmonic)**, **AlphaProof (DeepMind)**, **LeanMarathon**, and **Erdős problem harnesses**. Unlike open-ended software engineering, formal mathematics offers an **infallible cryptographic-strength verifier** (the Lean 4 kernel) — provided the theorem statement itself is faithful and axiom-clean.

---

## Core Mechanism & Mental Model

### 1. Falsify-First Computational Checks
- Conjectures — and especially newly formalized helper lemmas — are frequently false due to missing edge-case hypotheses (e.g., $n = 0$, empty sets, degenerate boundary conditions, off-by-one bounds).
- Trying to prove a false statement in Lean burns unbounded tokens.
- **Falsify First**: Before writing a single proof tactic, execute a fast small-case computational search in Python (e.g., `falsify_starter.py`) over small parameters, boundary cases, and random instances to try to **disprove** the target conjecture and every intermediate helper lemma.

### 2. `sorry`-Skeleton Lemma DAG (Informal Sketch → Formal Architecture)
- Monolithic 300-line tactic scripts fail catastrophically because Lean's proof state becomes unmanageable and errors cascade.
- Instead, agents separate **proof architecture** from **local tactic discharge** (the core insight of Aristotle & LeanMarathon):
  1. Write an informal mathematical proof sketch identifying the key intermediate lemmas.
  2. Formalize the entire theorem and its helper lemmas as a **typechecked Lean 4 skeleton** where every lemma body is `sorry` and the top-level theorem compiles cleanly using those lemmas.
  3. This produces a **Lemma DAG** with well-typed interfaces. Disjoint lemmas in the DAG can be proved **in parallel** by independent swarm workers without merge conflicts.

### 3. Subgoal-Count Hillclimbing
- Once the `sorry`-skeleton compiles, proving becomes a pure monotonic hillclimb on the lexicographic metric:
  $$\text{score} = (\text{remaining\_sorry\_count},\; \text{open\_subgoal\_count})$$
- **Fast Tactics First**: Attempt cheap, deterministic decision procedures before manual tactic engineering:
  - `simp`, `omega` (linear integer/nat arithmetic), `linarith` / `nlinarith`, `ring`, `norm_num`, `positivity`, `aesop`, `exact?`, `apply?`.
- **Recursive Decomposition**: If a lemma resists discharge within a small budget (e.g., 5–8 tactic attempts), do not brute-force longer scripts — **split it** into 2–3 smaller `sorry`-stubbed sub-lemmas, check each sub-lemma with a falsification script, and hillclimb the smaller DAG.

### 4. Kernel Soundness & `#print axioms` Gate
- A Lean file that compiles with exit code `0` is **not** automatically a valid proof: it could contain `sorry`, custom `axiom` declarations, `native_decide` (which trusts the compiler), or a weakened theorem statement.
- Every proof must pass a strict **Kernel Soundness Gate**:
  1. Zero `sorry` (and zero `admit`) anywhere in the dependency closure.
  2. Zero compiler warnings (`lake build` clean).
  3. `#print axioms <target_theorem>` reports **only** Lean's standard foundational axioms: `propext`, `Classical.choice`, `Quot.sound` (no `sorryAx`, no `Lean.ofReduceBool`, no custom axioms).
  4. **Immutable `TargetStatement.lean` Separation**: Separate immutable `TargetStatement.lean` (definitions + target theorem signature, locked via `mallet verify-lock create`) from mutable `Proof.lean` (helper lemmas and tactic proofs). This physically prevents statement weakening, vacuous hypotheses, or silent definition edits while allowing free iteration inside `Proof.lean`.

### 5. Incremental Build Discipline
- Naïvely running a full `lake build` across a Mathlib project on every tactic tweak wastes minutes per iteration and starves search throughput.
- During Stage 3 hillclimbing, compile only the isolated lemma file via `lake env lean <file>` with a strict per-attempt timeout (e.g., 30–60s), reserving full `lake build` for the final Stage 4 soundness gate.

---

## Concrete Patterns Mallet Adopts

1. **4-Stage Proof Synthesis Pipeline** (implemented in [mallet-math-proof](../../skills/mallet-math-proof/SKILL.md)):
   - **Stage 1 — Falsify First**: Run [falsify_starter.py](../../templates/math-proof/falsify_starter.py) across small cases and edge cases to catch false conjectures or missing hypotheses before touching Lean.
   - **Stage 2 — Informal Sketch → Formal Lemma DAG**: Separate immutable `TargetStatement.lean` (definitions + target theorem signature, locked via `mallet verify-lock create`) from mutable `Proof.lean` ([lemma_dag_starter.lean](../../templates/math-proof/lemma_dag_starter.lean)) containing the compiling `sorry`-skeleton.
   - **Stage 3 — Subgoal Hillclimb**: Monotonically drive `(remaining_sorry_count, open_subgoal_count) -> (0, 0)` using incremental `lake env lean <file>` checks (never full Mathlib rebuilds) with per-attempt timeouts. Fast tactics first; decompose stubborn lemmas; parallelize independent lemmas across swarm workers; log failed tactic strategies in `.mallet/research/math/<slug>.json` `dead_ends[]`.
   - **Stage 4 — Kernel Soundness Gate**: Clean `lake build`, zero `sorry`, `#print axioms <theorem>` audit, and `mallet verify-lock check` confirming `TargetStatement.lean` was untouched.
2. **Swarm Parallelism Over Disjoint Lemmas**: Because the `sorry`-skeleton defines fixed type signatures for every helper lemma, a coordinator can assign `lemma_1`, `lemma_2`, `lemma_3` to separate workers simultaneously and merge their proofs cleanly.
3. **Dead-End Tactic Memory**: Failed proof angles (e.g., "induction on `n` gets stuck on cross-terms; need strong induction on `n + k`") are recorded in `.mallet/research/` so fresh Ralph iterations do not repeat doomed proof strategies.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests in Math Proof Harnesses | Mallet Guardrail |
| :--- | :--- | :--- |
| **Reward hacking (statement weakening)** | Agent adds an extra hypothesis (e.g., `h : n = 0`), changes `∀` to `∃`, or redefines a helper predicate vacuously so the theorem becomes trivial. | Separate immutable `TargetStatement.lean` from mutable `Proof.lean` and lock `TargetStatement.lean` with `mallet verify-lock create/check` before Stage 3 begins. |
| **Build-latency thrashing** | Running full `lake build` on a Mathlib repo after every tactic edit burns wall-clock time and stalls search. | Enforce Incremental Build Discipline: `lake env lean <file>` on isolated lemma files with per-attempt timeouts; full `lake build` only in Stage 4. |
| **Axiom smuggling / `sorryAx`** | Proof compiles via `sorry`, `axiom`, `unsafe`, or `native_decide` (`Lean.ofReduceBool`). | Mandatory Stage 4 `#print axioms <theorem>` check allowing only `{propext, Classical.choice, Quot.sound}` + zero warnings. |
| **Proving a false helper lemma** | Agent writes a plausible-looking intermediate lemma in Stage 2 that is actually false for `n = 0`, then burns 50 turns trying to prove it. | Mandatory Stage 1 falsification check (`falsify_starter.py`) on both the main theorem and any newly introduced intermediate lemma. |
| **Local optima / Tactic thrashing** | Agent loops endlessly trying variations of `simp [a, b, c]` on a goal that requires a structural change of variables. | Bounded attempt budget per lemma (Astra persistent mode) → decompose into sub-lemmas or pivot via `mallet-prior-art` (Mathlib search / literature) → log `dead_ends[]`. |
| **Context rot from verbose Lean goal states** | Huge tactic state dumps and Mathlib search outputs pollute context and degrade tactic selection. | Prove one helper lemma per fresh Ralph iteration; keep each lemma short (<40 lines) via DAG decomposition. |
| **Vacuous definitions** | Formalized definition of a mathematical object (e.g., a graph or density) accidentally excludes all interesting cases. | Write concrete sanity-check `example`s (unit tests for definitions) proving that known small examples satisfy the definitions and non-examples do not. |

---

## Mapping to Mallet Skills/CLI

- **Primary Skill**: [mallet-math-proof](../../skills/mallet-math-proof/SKILL.md) (4-stage falsify → lemma DAG → subgoal hillclimb → `#print axioms` gate).
- **Starter Templates**:
  - [templates/math-proof/falsify_starter.py](../../templates/math-proof/falsify_starter.py)
  - [templates/math-proof/lemma_dag_starter.lean](../../templates/math-proof/lemma_dag_starter.lean)
- **CLI Commands**:
  - `python3 <mallet>/tools/mallet.py verify-lock create --run-id <id> --allow-mutable "Proof.lean" TargetStatement.lean` (lock immutable target statement).
  - `python3 <mallet>/tools/mallet.py verify-lock check <lockfile> --repo .` (confirm `TargetStatement.lean` integrity).
  - `python3 <mallet>/tools/mallet.py research lookup "math <topic>"` / `research add` (record failed proof directions & Mathlib lemma findings).
  - `python3 <mallet>/tools/mallet.py record-audit --lens math-proof --files <paths...> --mode pr`.
