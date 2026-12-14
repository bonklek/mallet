# Code Golf Hillclimbing: Two-Phase MDL Search & Deterministic Minification

Code golf is a **Continuous Metric Grinder** where the objective is strict UTF-8 byte minimization (`--metric bytes --direction minimize`) under a tamper-evident correctness oracle.

## 4-Stage Golf Hillclimb Pipeline

```mermaid
flowchart LR
    S0["Stage 0: Lock Oracle & Ledger (verify-lock + experiment init)"] --> S1["Stage 1: Readable Passing Baseline"]
    S1 --> S2["Stage 2: Algorithmic / MDL Island Search"]
    S2 --> S3["Stage 3: Deterministic AST Minify & Raw-DEFLATE Gate"]
    S3 -->|"Verified byte win"| KEEP["Keep Commit & Record Ledger"]
    S3 -->|"Test fail or regression"| REV["Revert & Log Dead End"]
```

Separating correctness, algorithmic compression, and syntax minification prevents early obfuscation from trapping the search in a weak algorithm.

## Why One-Shot Golfing Fails

1. **The Token-vs-Byte Trap**: LLMs optimize BPE token counts rather than UTF-8 byte lengths. Common English keywords cost one token even when they consume 6–10 bytes. Always measure candidates with `mallet golf score` instead of trusting visual intuition.
2. **Premature Syntax Compression**: Golfing syntax during Stage 1 hides subtle edge-case bugs and makes algorithmic refactoring harder. Build a clean, passing reference implementation first.
3. **Local Algorithmic Minima**: Local character shaving cannot turn an `O(N)` simulation into a closed-form formula. Use island branches (`mallet experiment record --island <name>`) to explore orthogonal algorithms and Minimum Description Length (MDL) representations.

## Deterministic AST Minification, Entropy Renaming & Exhaustive Compression

Profile where bytes go before optimizing with `mallet golf breakdown <file>`: it buckets bytes across `imports`, `whitespace_indent`, `comments`, `identifiers`, `literals`, and `operators_syntax`, and recommends `zlib_compression`, `ast_and_mangle`, or `algorithmic_rewrite`.

Run deterministic transforms only after algorithmic search plateaus:

- **Structural & AST Minification (`mallet golf minify --structural --mangle`)**: Strips docstrings, type annotations, comments, and redundant whitespace. Folds safe constant expressions (`60 * 60 * 24` -> `86400`), converts single-statement `def` to `lambda`, and collapses simple `if/else` assignments into ternaries.
- **Entropy-Guided Identifier Renaming (`--optimize-for-zlib`)**: Arbitrary alphabetical mangling hurts DEFLATE ratios. Instead, Mallet prioritizes single-letter names clustering with surrounding Python syntax (`i, r, n, e, f, t, o, a, s`) and runs greedy pairwise swaps against compressed wrapper size.
- **Exhaustive Wrapper Sweep (`--try-zlib`)**: Sweeps `zlib` strategies (`Z_DEFAULT_STRATEGY`, `Z_FILTERED`, `Z_HUFFMAN_ONLY`, `Z_RLE`, `Z_FIXED`) across `wbits` (`-9`, `-15`), `memLevel` (`8`, `9`), and optimal quote delimiters (`'`, `"`, `'''`, `"""`). Auto-detects optional `zopfli` (3–8% denser) and tests `bz2`/`lzma` above 400 bytes, selecting compression only when wrapped bytes strictly beat raw bytes.
- **4 Mandatory AST Safety Guards**: Mallet skips mangling in functions calling `eval`, `exec`, `locals`, `globals`, or `vars`. It retains docstrings if `__doc__` is referenced, preserves referenced builtins, keeps mandatory newlines, and verifies `--test-cmd` before overwriting any file.

## Multi-Language Packers, Cross-Task Archive & Anti-Gaming

- **Locked Oracle First**: Lock the test harness with `mallet verify-lock create` before editing the target solution. Any candidate that fails `--test-cmd` is disqualified immediately (`ok: false`, `disqualified_reason: "test_failed"`).
- **Hidden Boundary Cases**: Include randomized and edge-case tests inside the locked verifier to block hardcoded output tables.
- **JavaScript Packers & UTF-16 Trap**: For JavaScript, RegPack (`~39B` stub) wins below 4 KB while Roadroller wins at 4–13 KB+. Never use Python UTF-16 `u16` packing in UTF-8 byte-scored contests because BMP characters expand to 3 UTF-8 bytes.
- **Cross-Task Solution Archive (`mallet golf archive`)**: Persist winning snippets under `<state_dir>/golf/archive.json` via `mallet golf archive add|list|search` for cross-task idiom crossover.
- **High-Leverage Idioms**: Query `mallet golf idioms --lang <lang>` for curated byte-saving patterns. Examples include Python `-~x`, `~-x`, `:=`, `open(0)`, `zip(*g)`, JavaScript `!0`, `+s`, and Rust FD-0 stdin reads.

## Research Provenance

- `.mallet/research/code-golf/two-phase-and-mdl-search.json`
- `.mallet/research/code-golf/compression-and-ast-minification.json`
- `.mallet/research/code-golf/anti-gaming-and-language-idioms.json`
- `.mallet/research/code-golf/entropy-renaming-and-deflate-sweep.json`
- `.mallet/research/code-golf/multilang-packers-and-ast-pitfalls.json`
