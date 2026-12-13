# End-to-End Mallet Walkthrough

Two copy-pasteable, zero-pollution (`--state-dir`) walkthroughs showing how an agent or orchestrator chains Mallet CLI commands from initialization to verified commit.

> **Tip**: Both walkthroughs use `--state-dir /tmp/mallet-state` so the target repository's `git status --porcelain` stays completely clean. Remove `--state-dir` if you prefer committing `.mallet/` in-tree.

## Visual Overview: Two Zero-Pollution Loops

```mermaid
flowchart LR
    INIT["init + doctor + status"] --> NEXT["mallet next"]
    NEXT -->|"Exhaustible Lens"| SCAN["scan unaudited files"]
    SCAN --> REPRO["repro test + fix"]
    REPRO --> AUDIT["record-audit + Mallet-* trailers"]
    AUDIT -->|"unchanged files skipped"| NEXT

    NEXT -->|"Metric Grinder"| LOCK["verify-lock create + experiment init"]
    LOCK --> PATCH["one bounded hypothesis patch"]
    PATCH --> GATE["verify-lock check + compare"]
    GATE -->|"IMPROVED"| KEEP["commit + experiment record keep"]
    GATE -->|"NOISE / LOSS"| REVERT["revert + log dead_ends"]
    KEEP --> LOCK
    REVERT --> LOCK
```

Walkthrough 1 follows the top **Exhaustible Lens Audit Loop**, while Walkthrough 2 follows the bottom **Continuous Metric Grinder** loop with a locked verifier.

---

## Walkthrough 1: Exhaustible Lens Cycle (`bug-audit`)

Use this loop for discovery lenses (`bug-audit`, `security`, `reliability`, `mutation-test`, `architecture`, `a11y-ux`).

### 1. Initialize, Run `mallet doctor`, Check Status & Ask `mallet next`
```bash
export TARGET=/path/to/target-repo
export STATE=/tmp/mallet-state

python3 <mallet>/tools/mallet.py init --repo "$TARGET" --state-dir "$STATE"
python3 <mallet>/tools/mallet.py doctor --repo "$TARGET" --state-dir "$STATE"
python3 <mallet>/tools/mallet.py status --repo "$TARGET" --state-dir "$STATE"
python3 <mallet>/tools/mallet.py next --lenses bug-audit,security --path src/ --repo "$TARGET" --state-dir "$STATE"
```

### 2. Scan Unaudited / Modified Files (Scoped to a Subtree)
```bash
python3 <mallet>/tools/mallet.py scan \
  --lens bug-audit \
  --path src/ \
  --format json \
  --limit 10 \
  --repo "$TARGET" \
  --state-dir "$STATE"
```
Inspect the prioritized queue (`never_audited`, `modified_since_audit`, `stale_lens_version`) and any `clusters` grouping modified files by directory.

### 3. Check Shared Research & Dead Ends Before Editing
```bash
python3 <mallet>/tools/mallet.py research lookup "" --repo "$TARGET" --state-dir "$STATE"
```

### 4. Reproduce, Fix, and Verify
1. Write a failing reproduction test targeting the bug in `src/parser.py`.
2. Implement the minimal root-cause fix and confirm the repro test + full test suite pass.
3. If a hypothesis fails, revert and log the dead end so future sessions never retry it:
   ```bash
   python3 <mallet>/tools/mallet.py research add \
     --id parser/streaming-rewind \
     --title "Streaming rewind optimization" \
     --summary "Attempted zero-copy rewind on chunk boundaries" \
     --dead-end \
     --reason "Breaks multi-byte UTF-8 boundary decoding" \
     --repo "$TARGET" \
     --state-dir "$STATE"
   ```

### 5. Record Provenance & Commit with `Mallet-*` Trailers
```bash
python3 <mallet>/tools/mallet.py record-audit \
  --lens bug-audit \
  --files src/parser.py \
  --scope-type file \
  --mode pr \
  --repo "$TARGET" \
  --state-dir "$STATE"
```
Copy the printed `Mallet-*` trailers into your commit:
```bash
git -C "$TARGET" add src/parser.py tests/test_parser.py
git -C "$TARGET" commit -m "fix(parser): handle empty token boundary" \
  --trailer "Mallet-Version: 1" \
  --trailer "Mallet-Lens: bug-audit" \
  --trailer "Mallet-Run-Id: <run-id>" \
  --trailer "Mallet-Audited-Manifest: .mallet/audits/<run-id>.json" \
  --trailer "Mallet-Mode: pr"
```

### 6. Confirm Incremental Skip & Optional Manifest Compaction
```bash
python3 <mallet>/tools/mallet.py scan \
  --lens bug-audit \
  --path src/ \
  --repo "$TARGET" \
  --state-dir "$STATE"

# After many runs, compact superseded manifests for a lens into one latest snapshot:
python3 <mallet>/tools/mallet.py audit-compact \
  --lens bug-audit \
  --repo "$TARGET" \
  --state-dir "$STATE"
```
`src/parser.py` is now `up_to_date` and automatically skipped until its git blob SHA changes.

---

## Walkthrough 2: Continuous Metric Grinder Cycle (`metric-grind`)

Use this loop for continuous quantitative optimization (`metric-grind`, `math-proof`) where each iteration runs in a fresh Ralph context.

### 1. Lock the Immutable Evaluator & Initialize the Experiment Ledger
```bash
export TARGET=/path/to/target-repo
export STATE=/tmp/mallet-state
export RUN_ID=opt-20261212

python3 <mallet>/tools/mallet.py init --repo "$TARGET" --state-dir "$STATE"

# Lock verifier + oracle, restrict edits to src/**, and pin compiler env vars
python3 <mallet>/tools/mallet.py verify-lock create \
  --run-id "$RUN_ID" \
  verifier.sh tests/oracle_test.py \
  --allow-mutable "src/**" \
  --lock-env CFLAGS RUSTFLAGS PYTHONOPTIMIZE \
  --repo "$TARGET" \
  --state-dir "$STATE"

# Create disk-backed Ralph experiment ledger
python3 <mallet>/tools/mallet.py experiment init \
  --run-id "$RUN_ID" \
  --metric ops_per_sec \
  --direction maximize \
  --plateau-threshold 5 \
  --island main \
  --repo "$TARGET" \
  --state-dir "$STATE"
```

### 2. Run One Fresh-Context Hypothesis Iteration
1. Check current `best_score`, streak, and escalation state:
   ```bash
   python3 <mallet>/tools/mallet.py experiment status \
     --run-id "$RUN_ID" \
     --repo "$TARGET" \
     --state-dir "$STATE"
   ```
2. Apply one focused optimization under `src/`.
3. Verify lock integrity (checks locked files, uncommitted + committed diffs since `baseline_commit`, and locked env vars):
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock check \
     "$STATE/locks/$RUN_ID.lock.json" \
     --repo "$TARGET" \
     --state-dir "$STATE"
   ```
4. Collect ≥ 5 interleaved A/B runs (`A, B, A, B, ...`) into `/tmp/baseline.json` and `/tmp/candidate.json` and run the statistical noise gate:
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock compare \
     --baseline /tmp/baseline.json \
     --candidate /tmp/candidate.json \
     --min-runs 5 \
     --min-effect-pct 2.0
   ```

### 3. Commit on Win (or Revert on Loss) & Record to Ledger
```bash
# On IMPROVED + green oracle: commit, then record keep
python3 <mallet>/tools/mallet.py experiment record \
  --run-id "$RUN_ID" \
  --score 14250.0 \
  --status keep \
  --commit "$(git -C "$TARGET" rev-parse --short HEAD)" \
  --island main \
  --hypothesis "Replace linear scan with hash lookup in hot loop" \
  --repo "$TARGET" \
  --state-dir "$STATE"

# Check overall dashboard & plateau recommendation
python3 <mallet>/tools/mallet.py status --repo "$TARGET" --state-dir "$STATE"
```
If `experiment status` reports `plateau_triggered: true`, follow `recommended_escalation` (`tier1_prior_art` → `tier2_island_branch` → `tier3_stop_and_log`).
