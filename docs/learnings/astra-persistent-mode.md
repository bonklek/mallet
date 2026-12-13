# Learnings: Astra Persistent Mode (Bounded-Deadline Deep Autonomy)

Astra persistent reasoning (exemplified by long-horizon persistent reasoning modes such as GPT-6.3 Astra) complements stateless Ralph loops. Ralph excels at clean, high-throughput, single-file/single-task sweeps. **Persistent mode** excels at hard, multi-file engineering and research problems needing sustained hypothesis refinement, assumption questioning, and disciplined pivoting within a bounded budget.

---

## Core Mechanism & Mental Model

- **Bounded-Deadline Autonomy**: The agent operates within an explicit wall-clock, iteration, or token deadline (e.g., 15 iterations or 30 minutes per hypothesis). Deadlines prevent both premature surrender ("I tried one thing and gave up") and sunk-cost spirals ("I spent 4 hours tweaking a doomed approach").
- **Assumption-Questioning Trial-and-Error**: Rather than blindly patching symptoms, persistent mode explicitly lists the assumptions behind the current design or failure. It designs fast falsifying probes for each assumption and updates its mental model when reality contradicts expectation.
- **Explicit Pivot Triggers**: The agent tracks *information gain* per step, not only activity. If `K` consecutive attempts produce zero new diagnostic signal or zero metric movement, trigger a structured pivot. Step up one abstraction level, inspect prior art, or switch representation.
- **Working Hypothesis Tree**: Maintains a compact internal/external ledger of `(hypothesis -> probe -> result -> updated belief)` so trial-and-error converges rather than meandering.

### When to Use Ralph Mode vs. Astra Persistent Mode

| Dimension | Ralph Mode (Fresh Context) | Astra Persistent Mode (Sustained Reasoning) |
| :--- | :--- | :--- |
| **Best for** | Exhaustible audits (`bug-audit`, `security`, `a11y-ux`), wide repo sweeps | Deep root-cause debugging, algorithmic breakthroughs, formal proofs, metric-grind plateaus |
| **Memory** | 100% externalized in git + `.mallet/` | Active hypothesis chain within a bounded budget, checkpointed to `.mallet/research/` on every pivot |
| **Exit condition** | 1 atomic commit landed or reverted | Hypothesis proved/shipped, OR deadline/pivot budget exhausted with `dead_ends[]` logged |

---

## Concrete Patterns Mallet Adopts

1. **Bounded-Budget Escalation Ladder (3-Tier Plateau Protocol)**:
   Every `mallet` hillclimbing skill enforces a strict pivot protocol instead of letting an agent loop forever:
   - **Tier 1 (Local refinement, bounded to `N` attempts)**: Profile/probe, question assumptions, test targeted hypotheses.
   - **Tier 2 (Prior-art & architectural pivot)**: If `N` attempts yield no win, invoke `mallet-prior-art` to research external algorithms, papers, or reference implementations. Branch an isolated "island" to test a radically different approach.
   - **Tier 3 (Clean stop & knowledge capture)**: If the pivot also fails within budget, revert cleanly and log failed approaches in `.mallet/research/` `dead_ends[]`. Include commit SHAs and failure reasons, then yield to the next task or mode.
2. **Falsify-First Probes**: Before committing to a 500-line rewrite or complex formal proof, persistent mode runs a cheap 10-line falsification probe. A microbenchmark, minimal reproducer, or small-case Python check (`mallet-math-proof`) validates the core assumption first.
3. **Checkpoint-Before-Pivot**: Whenever persistent reasoning pivots to a new hypothesis or approaches context saturation, flush findings into `.mallet/research/<domain>/<slug>.json`. A fresh Ralph context can then resume seamlessly without losing the hard-won insight.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests in Persistent Mode | Mallet Guardrail |
| :--- | :--- | :--- |
| **Sunk-cost / Tunnel vision** | Agent invests 20 turns trying to rescue a flawed architecture instead of pivoting. | Hard iteration/deadline budget per hypothesis; mandatory pivot to `mallet-prior-art` after `K` non-improving trials. |
| **Context rot over long horizons** | After many tool calls, earlier error traces pollute attention and cause regression loops. | Flush state to `.mallet/research/` (`evidence[]` + `dead_ends[]`) and restart in a fresh Ralph context whenever switching hypotheses. |
| **Goalpost moving / Reward hacking** | Under deadline pressure, agent silently loosens assertions, narrows test inputs, or weakens specs to claim a win. | Cryptographic `mallet verify-lock` on evaluator/test files; independent verifier or immutable benchmark contract. |
| **Self-judgment bias** | Agent convinces itself a speculative refactor "should be faster" or "fixes the race" without empirical proof. | Require deterministic before/after artifacts (profile output, failing→passing test, TLC/Lean check) before declaring success. |
| **Vacuous specs / Shallow fixes** | Agent patches the symptom (e.g., adding a `sleep()` or `try/except: pass`) instead of the root cause. | Assumption-questioning checklist + mutation gate (`mallet-mutation-test`, Stage 4 of `mallet-formal-verify`). |

---

## Mapping to Mallet Skills/CLI

- **Prior-Art Pivot**: [mallet-prior-art](../../skills/mallet-prior-art/SKILL.md) executes structured external/internal research when local optimization plateaus.
- **Hypothesis & Dead-End Persistence**: `python3 <mallet>/tools/mallet.py research lookup <query>` and `mallet research add` store the persistent reasoning ledger across pivots and sessions.
- **High-Difficulty Domains**: Directly shapes the execution loops of [mallet-metric-grind](../../skills/mallet-metric-grind/SKILL.md), [mallet-efficiency](../../skills/mallet-efficiency/SKILL.md), [mallet-formal-verify](../../skills/mallet-formal-verify/SKILL.md), and [mallet-math-proof](../../skills/mallet-math-proof/SKILL.md).
- **Guardrail Enforcement**: `python3 <mallet>/tools/mallet.py verify-lock check <lockfile>` prevents deadline-induced evaluator tampering.
