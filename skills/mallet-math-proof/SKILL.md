---
name: mallet-math-proof
description: Dedicated mathematical proof synthesis harness inspired by Aristotle, AlphaProof, LeanMarathon, and Erdős problem pipelines — falsify-first small-case checks, Lean 4 sorry-skeleton lemma DAGs, monotonic subgoal hillclimbing, swarm parallelization, and a strict #print axioms kernel soundness gate.
---

# `mallet-math-proof`

Synthesize machine-checked Lean 4 proofs for mathematical theorems and conjectures using a disciplined falsify-first, lemma-DAG hillclimbing pipeline.

See [docs/learnings/math-proof-harnesses.md](../../docs/learnings/math-proof-harnesses.md) for the research lineage (Aristotle, AlphaProof, LeanMarathon, Erdős pipelines) and failure modes.

---

## 1. Trigger & Scope

Invoke this skill when proving mathematical theorems, algebraic/combinatorial bounds, algorithm correctness theorems, or formalizing conjectures in **Lean 4** (standalone or Mathlib-backed Lake projects).

- **Best fit:** Conjectures, competition/research math, algorithmic inequalities, formalization of paper proofs, discharging `sorry` debt in an existing Lean 4 codebase.
- **Not for:** Systems/protocol model checking (use `mallet-formal-verify` with TLA+/Kani instead).

---

## 2. Pre-flight

```bash
# 1. Identify unaudited or modified Lean/math files (when auditing an existing repo)
python3 <mallet>/tools/mallet.py scan --lens math-proof --repo . --format text

# 2. Check .mallet/research/ for prior tactic dead ends, counterexamples, or reusable lemmas
python3 <mallet>/tools/mallet.py research lookup "math-proof" --repo .
```

Verify the Lean 4 toolchain (`lean --version` and `lake --version` if inside a Lake project) and confirm `python3` is available for Stage 1 falsification.

---

## 3. Execution Loop (4-Stage Proof Synthesis Pipeline)

### Stage 1: Falsify First (Computational Counterexample Search)

**Never spend proof tokens on a potentially false conjecture.**

1. Copy [templates/math-proof/falsify_starter.py](../../templates/math-proof/falsify_starter.py) and encode the conjecture's predicate plus boundary, exhaustive small-case, and randomized generators.
2. Run the script:
   ```bash
   python3 falsify_starter.py --max-n 200 --trials 5000 --seed 42
   ```
3. **Decision gate:**
   - **Exit code `1` (`COUNTEREXAMPLE_FOUND`):** The conjecture is **FALSE**. Stop proof synthesis immediately, record the minimal counterexample witness in `.mallet/research/`, and either refine the hypothesis or report the disproof.
   - **Exit code `0` (`NO_COUNTEREXAMPLE_FOUND`):** Proceed to Stage 2.

### Stage 2: Informal Sketch → Locked `TargetStatement.lean` & Formal Lemma DAG

1. Write a concise informal proof sketch identifying the key intermediate claims and dependencies.
2. **Separate immutable statement from mutable proof** to prevent statement weakening or vacuous extra hypotheses:
   - Put all definitions and the exact target theorem signature in **`TargetStatement.lean`** (see the split pattern in [templates/math-proof/lemma_dag_starter.lean](../../templates/math-proof/lemma_dag_starter.lean)).
   - Immediately lock `TargetStatement.lean` (restricting mutable edits to `Proof.lean` and leaf lemma modules via `--allow-mutable`) before starting proof search:
     ```bash
     python3 <mallet>/tools/mallet.py verify-lock create \
       TargetStatement.lean \
       --run-id <run-id> \
       --allow-mutable "Proof.lean" "Lemmas/*.lean" \
       --repo .
     ```
   - Put the helper Lemma DAG and proof body in **`Proof.lean`** (`import TargetStatement`), using `sorry`-stubbed leaf helper lemmas that compose to prove the target theorem.
3. **Skeleton typecheck gate:** Run `timeout 60 lake env lean Proof.lean` (or `timeout 60 lean Proof.lean`). The top-level theorem **must** already typecheck against the helper lemma signatures (only leaf helper lemmas contain `sorry`) before starting Stage 3.

### Stage 3: Subgoal Hillclimb (Monotonic Reduction, Experiment Ledger & Incremental Build Discipline)

Track the progress pair **`(remaining_sorry_count, subgoal_count)`** and reduce it **monotonically** toward `(0, 0)` using the persistent experiment ledger. Fresh-context Ralph iterations and parallel workers then share exact `best_score`, plateau streaks, and island-branch lineage:

1. **Initialize & update the persistent experiment ledger (Ralph-mode continuity):**
   Use [templates/math-proof/sorry_counter.py](../../templates/math-proof/sorry_counter.py) to count remaining `sorry`/`admit`/`axiom` declarations cleanly (ignoring comments/strings) and feed `--score` directly into `mallet experiment record`:
   ```bash
   # Once at the start of Stage 3:
   python3 <mallet>/tools/mallet.py experiment init \
     --run-id <run-id> \
     --metric remaining_sorry_count \
     --direction minimize \
     --plateau-threshold 5 \
     --island main \
     --repo .

   # After each proof iteration (keep on strict reduction, revert/crash otherwise):
   SCORE=$(python3 <mallet>/templates/math-proof/sorry_counter.py --score-only Proof.lean)
   python3 <mallet>/tools/mallet.py experiment record \
     --run-id <run-id> \
     --score "$SCORE" \
     --status <keep|revert|crash> \
     --island <main|alt-decomp> \
     --hypothesis "<tactic or lemma decomposition attempted>" \
     --repo .

   # Before starting a fresh-context iteration (check best_score & recommended_escalation):
   python3 <mallet>/tools/mallet.py experiment status --run-id <run-id> --format json --repo .
   ```
2. **Incremental Build Discipline (mandatory):**
   - Always check **one isolated file/lemma at a time** with `timeout 60 lake env lean <file.lean>`. Never run full `lake build` or trigger Mathlib rebuilds inside a tactic iteration loop.
   - Enforce strict per-attempt timeouts (`30–60s`). If a tactic or `simp`/`aesop` call hangs, kill it, record `--status crash` in the experiment ledger, and log the timeout in `dead_ends[]`. Simplify the goal instead of raising the timeout indefinitely.
   - Split large proof files into small leaf modules (`Lemmas/<Name>.lean`) so recompilation stays sub-second.
3. **Fast tactics first:** Attempt low-cost, deterministic automation before writing manual proof terms:
   - Arithmetic & algebra: `omega`, `linarith`, `nlinarith`, `ring`, `positivity`, `norm_num`
   - Simplification & search: `simp`, `aesop`, `exact?`, `apply?`, `rw?`
4. **Decompose stubborn lemmas:** If a leaf lemma resists 2–3 tactic iterations, split it into 2–3 smaller intermediate `have` blocks or sub-lemmas. That makes the DAG finer rather than looping on a monolithic goal.
5. **Swarm parallelization:** Stage 2 produces a typed Lemma DAG. Assign **disjoint helper lemmas** (e.g., `[LEAF-1 | Worker-A]`, `[LEAF-2 | Worker-B]`) to parallel swarm workers in separate leaf files, then assemble them in `Proof.lean`.
6. **Log tactic dead ends:** Whenever a proof strategy fails (wrong induction variable, unprovable intermediate claim, missing hypothesis, or tactic timeout), immediately log it in `dead_ends[]` under `.mallet/research/`. Neither you nor parallel workers will retry it.

**3-Tier Plateau Escalation** (driven deterministically by `experiment status` `recommended_escalation`):
- **Tier 1 (`tier1_prior_art` — Prior-art & Mathlib lookup):** Search `.mallet/research/` and Mathlib (`exact?` / `loogle` / docs) for existing theorems matching the subgoal.
- **Tier 2 (`tier2_island_branch` — Island branch):** Switch to a new `--island <name>` in the experiment ledger and attempt a genuinely different proof architecture (e.g., induction vs. contradiction vs. generating function) on a clean branch; also re-run Stage 1 falsification on the *intermediate helper lemma* itself — stubborn helper lemmas are often subtly false!
- **Tier 3 (`tier3_stop_and_log` — Stop & log dead ends):** Record `dead_ends[]` in `.mallet/research/` and preserve any discharged helper lemmas. File a validated Issue with the exact remaining typed `sorry` goal.

---

## 4. Verification Gate: Stage 4 — Kernel Soundness Gate

A Lean 4 proof is **NOT done** until it passes every check below with zero exceptions:

1. **Zero `sorry`, zero `admit`, and zero custom `axiom` declarations:**
   ```bash
   python3 <mallet>/templates/math-proof/sorry_counter.py --fail-on-nonzero <file.lean>
   ```
2. **Zero warnings (warnings-as-errors):**
   ```bash
   lake env lean -DwarningAsError=true <file.lean>
   # or standalone:
   lean -DwarningAsError=true <file.lean>
   ```
3. **Standard axioms only (`#print axioms` + automated gate):**
   Include `#print axioms <main_theorem>` at the bottom of the file. Pipe the Lean output through [templates/math-proof/axiom_check.py](../../templates/math-proof/axiom_check.py) (fail-closed JSON gate):
   ```bash
   lake env lean -DwarningAsError=true <file.lean> \
     | python3 <mallet>/templates/math-proof/axiom_check.py --theorem <main_theorem>
   ```
   Verify the output lists **ONLY** standard Lean 4 axioms:
   - `propext`
   - `Classical.choice`
   - `Quot.sound`
   - *(or no axioms at all)*

   **Instant reject** (non-zero exit from `axiom_check.py`) if `sorryAx`, `Lean.ofReduceBool`, `Lean.trustCompiler`, any custom `axiom`, or empty `#print axioms` output appears.

4. **Statement fidelity lock check:** Verify `TargetStatement.lean` was never altered (no weakened conclusions, renamed definitions, or vacuous extra hypotheses) and no edits escaped `--allow-mutable`:
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<run-id>.lock.json --repo .
   ```

---

## 5. Provenance & Multiplayer Exit

1. **Record research findings & dead ends** (see [docs/remispec-research-format.md](../../docs/remispec-research-format.md)):
   ```bash
   python3 <mallet>/tools/mallet.py research add \
     --id math-proof/<theorem-slug> \
     --summary "<proved theorem, key lemma decomposition, and dead ends>" \
     --repo .
   ```
2. **Record audit provenance & generate `Mallet-*` trailers** (see [docs/audit-provenance.md](../../docs/audit-provenance.md)):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit \
     --lens math-proof \
     --files <lean-files...> \
     --mode <pr|issue> \
     --repo .
   ```
3. **Multiplayer exit:**
   - **PR mode:** Commit the clean Lean 4 proof (zero `sorry`, zero warnings, `#print axioms` output captured in the PR description). Include `.mallet/audits/<run-id>.json` with the `Mallet-*` commit trailers.
   - **Issue mode:** If Stage 1 falsified the conjecture or Stage 3 hit a Tier 3 plateau, open a validated Issue containing the counterexample or exact remaining goal state. Validate it via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --repo .`.
