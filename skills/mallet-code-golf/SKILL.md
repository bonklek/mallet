---
name: mallet-code-golf
description: Continuous metric grinder for UTF-8 byte minimization under a locked correctness oracle using two-phase MDL island search, curated idioms, and deterministic AST/raw-DEFLATE minification.
---

# Mallet Code Golf Grinder (`bytes` Minimization)

## 1. Trigger & Scope

- **Trigger**: Minimizing a program's exact UTF-8 byte count under a strict, tamper-evident test suite (competitive code golf, tiny payloads, or MDL program compression).
- **Archetype**: Continuous Metric Grinder (`--metric bytes --direction minimize`).
- **Core Rule**: **Correctness before bytes.** Any candidate that fails the locked test oracle is disqualified immediately regardless of byte count.
- **Reference**: [`docs/learnings/code-golf.md`](../../docs/learnings/code-golf.md), [`docs/learnings/metric-grinders.md`](../../docs/learnings/metric-grinders.md), [`docs/audit-provenance.md`](../../docs/audit-provenance.md).

## 2. Pre-flight (Stage 0: Lock Oracle & Initialize Ledger)

1. **Lock the verifier and hidden test suite** so no iteration can weaken checks:
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock create --run-id <run-id> <test_oracle_files...> --repo <target>
   python3 <mallet>/tools/mallet.py verify-lock check <lockfile> --repo <target>
   ```
2. **Initialize the byte-minimization experiment ledger**:
   ```bash
   python3 <mallet>/tools/mallet.py experiment init \
     --run-id <run-id> \
     --metric bytes \
     --direction minimize \
     --plateau-threshold 5 \
     --repo <target>
   ```
3. **Inspect prior research, idioms, and cross-task archive** so you reuse proven patterns and skip logged dead ends:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "code-golf" --repo <target>
   python3 <mallet>/tools/mallet.py golf idioms --lang python --format json
   python3 <mallet>/tools/mallet.py golf archive search --language python --repo <target> --format json
   ```

## 3. Execution Loop (Stages 1–3)

1. **Stage 1 — Readable Passing Baseline**:
   - Write a clean, readable solution that passes the locked test oracle completely.
   - Score and record the baseline exact UTF-8 byte count:
     ```bash
     python3 <mallet>/tools/mallet.py golf score <solution> --test-cmd "<cmd>" --repo <target> --format json
     python3 <mallet>/tools/mallet.py experiment record --run-id <run-id> --score <bytes> --status keep --hypothesis "readable passing baseline" --repo <target>
     ```
2. **Stage 2 — Byte Breakdown, Algorithmic & MDL Island Search**:
   - Run `mallet golf breakdown <solution> --format json` first to inspect byte buckets and `recommended_lever` (`algorithmic_rewrite`, `ast_and_mangle`, or `zlib_compression`).
   - Never rely on visual token intuition; score every candidate with `mallet golf score`.
   - Reformulate the algorithm before shaving characters: prefer closed-form math, recurrence folding, bit-packing, or shorter data structures.
   - Apply curated idioms from `mallet golf idioms` and `mallet golf archive search`. Avoid Python UTF-16 `u16` packing in UTF-8 byte-scored contests; use RegPack (`<4 KB`) or Roadroller (`4-13 KB+`) for JavaScript.
   - Commit verified strict byte drops (`keep`); revert regressions or failed tests (`revert`) and log dead ends.
3. **Stage 3 — Structural Transforms, Entropy Renaming & Exhaustive Compression Gate**:
   - Run the fail-closed minifier with structural rewrites (`def`->`lambda`, `if/else`->ternary), entropy-guided identifier renaming, and exhaustive `zlib`/optional `zopfli`/`bz2`/`lzma` wrapper sweeps:
     ```bash
     python3 <mallet>/tools/mallet.py golf minify <solution> \
       --output <candidate> \
       --structural \
       --mangle \
       --optimize-for-zlib \
       --try-zlib \
       --test-cmd "<cmd>" \
       --repo <target> \
       --format json
     ```
   - AST pitfall guards automatically skip mangling functions using `eval`/`exec`/`locals`/`globals`/`vars` and retain docstrings if `__doc__` is referenced.
   - Compare baseline and candidate deterministically:
     ```bash
     python3 <mallet>/tools/mallet.py golf compare --baseline <solution> --candidate <candidate> --test-cmd "<cmd>" --repo <target> --format json
     ```
   - Accept compressed wrappers only when wrapped bytes strictly beat `ast_minified` bytes and pass `--test-cmd`.
4. **3-Tier Plateau Escalation** (when `mallet experiment status` signals a plateau):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) and `mallet golf idioms` to surface cross-task algorithmic or language tricks.
   - **Tier 2 (Island Branch)**: Fork a new island (`--island alt-mdl`) to test a completely different representation (lookup table, bitmask, or recurrence).
   - **Tier 3 (Stop & Log Dead Ends)**: Close the experiment cleanly (`mallet experiment close`) and log unproductive approaches in `.mallet/research/`.

## 4. Verification Gate

A code-golf iteration passes **ONLY** when ALL of the following hold:
- **Locked Oracle Unmodified**: `mallet verify-lock check <lockfile> --repo <target>` exits `0`.
- **Correctness-Before-Bytes**: `mallet golf score <solution> --test-cmd "<cmd>" [--max-bytes N]` returns `"ok": true` with zero test failures.
- **Strict Byte Reduction**: `mallet golf compare` confirms `improved: true` (`saved_bytes > 0`) against the previous best commit.
- **Anti-Gaming Preserved**: Solution passes all randomized and hidden boundary cases in the locked verifier with zero hardcoded input tables.

## 5. Provenance & Multiplayer Exit

1. **Summarize the experiment ledger**:
   ```bash
   python3 <mallet>/tools/mallet.py experiment summary --run-id <run-id> --format markdown --repo <target>
   ```
2. **Archive the winning snippet for cross-task crossover**:
   ```bash
   python3 <mallet>/tools/mallet.py golf archive add --task-id <task-id> --file <solution> --language python --repo <target> --format json
   ```
3. **Record audit provenance** with `mallet record-audit --lens code-golf --files <solution> --mode pr --repo <target>` and attach `Mallet-*` trailers to the commit.
4. **Log dead ends and reusable idioms** in `.mallet/research/` via `mallet research add` before handing off or closing the run.
