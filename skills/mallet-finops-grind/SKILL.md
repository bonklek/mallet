---
name: mallet-finops-grind
description: Continuously optimize cloud compute, storage, egress, CI runner minutes, and LLM token spend against a locked unit-cost benchmark without violating latency or quality SLOs.
---

# Mallet FinOps Cost Grind

## 1. Trigger & Scope

- **Trigger**: Cutting recurring unit costs — LLM input/output tokens per task, CI pipeline minutes, cloud compute/autoscaling waste, object-storage/log volume, or cross-AZ/egress traffic.
- **Archetype**: Hybrid / Continuous Metric Grinder (locks a reproducible unit-cost + SLO oracle and grinds cost downward).
- **Scope**: Prompt/context compaction, caching (KV/prompt/HTTP/build), batching, right-sized model routing, CI job deduplication/caching, compression/log sampling, and idle-resource elimination. Never cut cost by silently degrading accuracy, reliability, or latency SLOs.
- **Reference**: [`docs/learnings/expanded-domains.md`](../../docs/learnings/expanded-domains.md), [`docs/learnings/token-roi-and-stopping.md`](../../docs/learnings/token-roi-and-stopping.md), [`templates/lenses/finops-privacy-checklist.md`](../../templates/lenses/finops-privacy-checklist.md).

## 2. Pre-flight

1. **Define and lock the unit-cost + SLO verifier** (using Section A of [`templates/lenses/finops-privacy-checklist.md`](../../templates/lenses/finops-privacy-checklist.md)):
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock create \
     --run-id <run-id> \
     cost_verifier.sh tests/slo_oracle_test.py \
     --allow-mutable "src/**" ".github/workflows/**" \
     --repo <target>
   python3 <mallet>/tools/mallet.py verify-lock check .mallet/locks/<run-id>.lock.json --repo <target>
   ```
2. **Initialize or inspect the experiment ledger** (`--direction minimize` on unit cost, e.g., `usd_per_1k_req`, `tokens_per_task`, `ci_runner_seconds`):
   ```bash
   python3 <mallet>/tools/mallet.py experiment list --status active --repo <target>
   python3 <mallet>/tools/mallet.py experiment init \
     --run-id <run-id> \
     --metric <cost-metric> \
     --direction minimize \
     --plateau-threshold 5 \
     --island main \
     --repo <target>
   ```
3. **Check shared research** for prior cost-attribution models, SLO floors, and rejected optimizations:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "finops cost tokens ci" --repo <target>
   ```

## 3. Execution Loop

1. **Attribute baseline unit cost** in a fresh context (Ralph hygiene): break down the #1 cost driver (e.g., redundant prompt prefixes, uncached CI dependencies, oversized polling loops, verbose uncompressed logs).
2. **Form one falsifiable cost-reduction hypothesis** with an explicit SLO floor (e.g., "Enabling prompt prefix caching + trimming duplicate context cuts `tokens_per_task` by ≥30% while keeping eval pass rate ≥ baseline").
3. **Implement the focused optimization** touching only `--allow-mutable` paths.
4. **Run the locked verifier atomically & statistical comparison**:
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock run .mallet/locks/<run-id>.lock.json --timeout 300 --repo <target>
   python3 <mallet>/tools/mallet.py verify-lock compare \
     --baseline /tmp/baseline_cost.json \
     --candidate /tmp/candidate_cost.json \
     --min-runs 5 \
     --min-effect-pct 2.0
   ```
5. **Commit on Win / Revert on Loss & Record to Ledger**:
   - Record `keep` on verified unit-cost reduction with green SLO oracle; otherwise revert, record `revert`, and log the dead end in `.mallet/research/`.
6. **3-Tier Plateau Escalation** (driven by `mallet experiment status --run-id <run-id>`):
   - **Tier 1 (`tier1_prior_art`)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to survey caching, batching, compression, or tiered-routing techniques.
   - **Tier 2 (`tier2_island_branch`)**: Fork an island branch for structural cost redesign (e.g., async batch API or precomputed index) and compare via `mallet experiment diff`.
   - **Tier 3 (`tier3_stop_and_log`)**: Close the experiment cleanly and log remaining cost floors in `.mallet/research/`.

## 4. Verification Gate

A `finops-grind` change is **ONLY** accepted when ALL of the following hold:
- **Lock Integrity**: `mallet verify-lock check` / `verify-lock run` passes before and after the change.
- **Verified Unit-Cost Reduction**: Reproducible before/after cost delta passes `verify-lock compare` (`IMPROVED`, not noise).
- **SLO & Quality Floor Preserved**: Correctness, accuracy/eval score, and p95 latency SLOs remain at or above baseline (zero silent quality degradation).

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens finops-grind --files <paths...> --mode pr --repo <target>
   ```
2. **Generate a PR-ready cost summary & close the ledger when finished**:
   ```bash
   python3 <mallet>/tools/mallet.py experiment summary --run-id <run-id> --format markdown --repo <target>
   python3 <mallet>/tools/mallet.py experiment close --run-id <run-id> --status completed --reason "<cost reduction summary>" --repo <target>
   ```
3. **Commit with `Mallet-*` trailers** and log any cost-vs-quality dead ends in `.mallet/research/` via `mallet research add`.
