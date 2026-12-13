---
name: mallet-fuzz-pbt
description: Property-based testing and coverage-guided fuzzing lens (Hypothesis, Atheris, cargo-fuzz, fast-check, QuickCheck) to uncover parser crashes, round-trip violations, state-machine bugs, and differential mismatches with minimal shrunk reproducers.
---

# `mallet-fuzz-pbt`

Systematically uncover deep edge-case bugs by synthesizing property-based tests (PBT) and coverage-guided fuzz targets, shrinking every counterexample into a permanent deterministic regression test.

See [docs/learnings/expanded-domains.md](../../docs/learnings/expanded-domains.md) for property taxonomy and anti-flakiness guardrails.

---

## 1. Trigger & Scope

Invoke this lens on code with large or adversarial input domains where hand-written unit tests miss corner cases:

- **Parsers, codecs, serializers & validators** (round-trip `decode(encode(x)) == x`, crash/panic freedom on arbitrary bytes)
- **State machines & data structures** (model-based / stateful testing against a simple reference model)
- **Algorithmic & numerical kernels** (differential testing: fast implementation vs. naive oracle, algebraic laws like associativity/commutativity/idempotence/monotonicity)
- **Query planners, compilers, routers & ACL evaluators** (metamorphic properties and equivalence invariants)

**Recommended stack toolchains:** Python (`Hypothesis`, `Atheris`), Rust (`cargo-fuzz` / `proptest`), TypeScript/JS (`fast-check`), Go (`go test -fuzz`), Haskell/Scala/Java (`QuickCheck` / `jqwik`), or zero-dep [templates/lenses/fuzz-pbt-starter.py](../../templates/lenses/fuzz-pbt-starter.py).

---

## 2. Pre-flight

```bash
# 1. Check repo health and prioritize unaudited/high-churn targets
python3 <mallet>/tools/mallet.py status --repo . --format text
python3 <mallet>/tools/mallet.py scan --lens fuzz-pbt --repo . --format text

# 2. Check existing research and active dead ends before authoring properties
python3 <mallet>/tools/mallet.py research lookup "fuzz-pbt" --repo .
python3 <mallet>/tools/mallet.py research lookup "" --dead-ends-only --repo .
```

Select **one bounded module or boundary** per Ralph iteration (use `--path <subdir>` on monorepos).

---

## 3. Execution Loop (Ralph Hygiene + 3-Tier Plateau Escalation)

1. **Choose high-signal properties** (never write tautologies that mirror production code):
   - **Round-trip:** `parse(format(x)) == x` or `decompress(compress(b)) == b`
   - **Differential oracle:** `optimized(x) == naive_reference(x)`
   - **Crash / UB freedom:** arbitrary untrusted input raises only documented typed errors (never panics, OOMs, or hangs)
   - **Metamorphic / algebraic:** idempotence `f(f(x)) == f(x)`, ordering preservation, conservation laws
2. **Scaffold & run bounded fuzz/PBT harness:**
   - Start from the repo's native PBT/fuzz framework or copy [templates/lenses/fuzz-pbt-starter.py](../../templates/lenses/fuzz-pbt-starter.py).
   - Pin a deterministic seed and bounded example/time budget (`--trials`, `--max-time`) so runs are reproducible and fast.
3. **Shrink & classify every counterexample:**
   - Minimize the failing input to the smallest reproducer (using Hypothesis/fast-check shrinking or `fuzz-pbt-starter.py` shrinking).
   - Distinguish **real production bug** vs. **over-broad input generator** (fix generator preconditions only when violating documented API contracts — never filter away real bugs).
4. **Fix & crystallize:**
   - Add the **minimal shrunk counterexample** as a deterministic, fast unit regression test (fails before fix, passes after fix).
   - Keep the PBT/fuzz harness (with bounded examples in CI) to prevent regressions.

**3-Tier Plateau Escalation:**
- **Tier 1 (Prior-art & corpus enrichment):** Seed the fuzzer with real fixtures, boundary values (`0`, `-1`, `MAX_INT`, empty/Unicode/NUL strings, deeply nested structures), and check `.mallet/research/`.
- **Tier 2 (Island branch — stateful/differential shift):** Switch from stateless input fuzzing to stateful command-sequence testing or differential testing against a reference oracle on an isolated branch.
- **Tier 3 (Stop & log dead ends):** If a target survives bounded fuzzing with high branch coverage and no new failures, stop grinding it. Record covered properties/generators in `.mallet/research/` and move to the next unaudited target.

---

## 4. Verification Gate

A `fuzz-pbt` change is **NOT done** until:

1. **Failing → Passing shrunk reproducer:** Every bug fix includes a deterministic unit test containing the exact minimal shrunk counterexample (confirmed FAIL before fix, PASS after fix).
2. **Deterministic PBT/fuzz pass:** The property harness runs deterministically with fixed seed / bounded budget and exits `0` cleanly (zero flakiness across 2 consecutive runs).
3. **Full existing suite green:** All existing repository tests pass without weakening assertions or silently catching unexpected exceptions.

---

## 5. Provenance & Multiplayer Exit

1. **Log findings & dead ends** (see [docs/remispec-research-format.md](../../docs/remispec-research-format.md)):
   ```bash
   python3 <mallet>/tools/mallet.py research add \
     --id fuzz-pbt/<component-slug> \
     --summary "<properties verified, shrunk bugs fixed, and generator invariants>" \
     --repo .
   ```
2. **Record audit provenance & generate `Mallet-*` trailers** (see [docs/audit-provenance.md](../../docs/audit-provenance.md)):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit \
     --lens fuzz-pbt \
     --files <audited-files...> \
     --mode <pr|issue> \
     --repo .
   ```
3. **Multiplayer exit:**
   - **PR mode:** Commit the fix, shrunk regression test, bounded PBT/fuzz harness, and audit manifest with `Mallet-*` trailers.
   - **Issue mode:** If a complex bug cannot be fixed in one bounded turn, file an issue with the exact shrunk counterexample and seed. Validate it via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --repo .`.
