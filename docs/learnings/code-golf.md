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

## Deterministic AST Minification vs. Raw-DEFLATE

Run deterministic transforms only after algorithmic search plateaus:

- **AST Minification (`mallet golf minify --mangle`)**: Strips docstrings, type annotations, comments, and redundant whitespace. Folds safe constant expressions (`60 * 60 * 24` -> `86400`) and applies scope-aware single-letter local renaming while preserving entrypoints (`--keep-names`), builtins, attributes, and keyword arguments.
- **Raw-DEFLATE Compression (`--try-zlib`)**: Uses `#coding:L1` with `zlib.decompress(bytes(...,'L1'),-9)` to skip base64 expansion and zlib headers. Raw-DEFLATE typically breaks even around 200+ bytes of repetitive source. `mallet golf minify` selects `zlib_raw_deflate` only when wrapped bytes strictly beat `ast_minified` bytes.
- **Safe Candidate Verification**: Passing `--test-cmd` evaluates the minified or compressed candidate in an isolated copy before overwriting any file.

## Correctness-Before-Bytes & Anti-Gaming

- **Locked Oracle First**: Lock the test harness with `mallet verify-lock create` before editing the target solution. Any candidate that fails `--test-cmd` is disqualified immediately (`ok: false`, `disqualified_reason: "test_failed"`).
- **Hidden Boundary Cases**: Include randomized and edge-case tests inside the locked verifier to block hardcoded output tables.
- **High-Leverage Idioms**: Query `mallet golf idioms --lang <lang>` for curated byte-saving patterns. Examples include Python `-~x`, `~-x`, `:=`, `open(0)`, JavaScript `!0`, `+s`, and Rust FD-0 stdin reads.

## Research Provenance

- `.mallet/research/code-golf/two-phase-and-mdl-search.json`
- `.mallet/research/code-golf/compression-and-ast-minification.json`
- `.mallet/research/code-golf/anti-gaming-and-language-idioms.json`
