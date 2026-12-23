---
name: mallet-eval-grind
description: Continuous metric-grinding lens for prompts, RAG pipelines, rubrics, and agent harnesses against cryptographically locked held-out eval suites using mallet verify-lock, mallet experiment, and Pareto/island branching.
---

# `mallet-eval-grind`

Iteratively hillclimb prompt templates, retrieval parameters, tool-use scaffolds, and agent harnesses against a **cryptographically locked eval suite** while preventing prompt overfitting, rubric gaming, and cost/latency regressions.

See [docs/learnings/expanded-domains.md](../../docs/learnings/expanded-domains.md) and [docs/learnings/metric-grinders.md](../../docs/learnings/metric-grinders.md) for anti-overfitting and Pareto-frontier guardrails.

---

## 1. Trigger & Scope

Invoke this lens (**Continuous Metric Grinder** archetype) when optimizing measurable AI/agent quality metrics:

- **System prompts, tool descriptions & few-shot examples** (pass@k, exact match, rubric score, JSON schema adherence)
- **RAG & search pipelines** (Recall@k, MRR, NDCG, citation faithfulness)
- **Agent harnesses & routing policies** (task success rate, tool-error recovery, token/cost efficiency)

**Hard rule:** Never optimize directly on a single public dev set without a **locked held-out / validation split** and a **cost/latency guardrail**.

---

## 2. Pre-flight (Kind × Category, Meta-Eval & Lock Suite)

Before hillclimbing a prompt or harness, validate the evaluator itself using [`mallet-meta-eval`](../mallet-meta-eval/SKILL.md) and [`docs/learnings/meta-evaluation.md`](../../docs/learnings/meta-evaluation.md):

```bash
# 0. Inspect 7x7 Category x Kind coverage, lock train/val/test splits, and meta-test the judge
python3 <mallet>/tools/mallet.py eval matrix --repo . --format text
python3 <mallet>/tools/mallet.py eval split --split-id <run-id> --inputs evals/dataset.jsonl --seed 42 --repo .
python3 <mallet>/tools/mallet.py eval check-splits --split-id <run-id> --lock-test --repo .
python3 <mallet>/tools/mallet.py eval meta-test --eval-cmd "bash evals/verifier.sh" --controls evals/controls.json --repo .
```

Calibrate any imperfect LLM-as-judge with `mallet eval calibrate --raw-pass-rate <p> --n <N> --tpr <tpr> --tnr <tnr>` before accepting a win.

```bash
# 1. Check prior prompt/harness dead ends so you never retry failed prompt variants
python3 <mallet>/tools/mallet.py research lookup "eval-grind" --repo .
python3 <mallet>/tools/mallet.py research lookup "" --dead-ends-only --repo .

# 2. Adapt templates/lenses/eval-grind-verifier.sh and LOCK the verifier + eval dataset
python3 <mallet>/tools/mallet.py verify-lock create \
  evals/verifier.sh evals/heldout.jsonl \
  --run-id <run-id> \
  --command "bash evals/verifier.sh" \
  --metric-direction maximize \
  --allow-mutable "prompts/**" "src/agent/**" \
  --lock-env EVAL_MODEL EVAL_TEMPERATURE EVAL_SEED \
  --repo .

# 3. Initialize the persistent Ralph-mode experiment ledger
python3 <mallet>/tools/mallet.py experiment init \
  --run-id <run-id> \
  --metric eval_pass_rate \
  --direction maximize \
  --plateau-threshold 5 \
  --island main \
  --repo .
```

Use [templates/lenses/eval-grind-verifier.sh](../../templates/lenses/eval-grind-verifier.sh) as the starting evaluator contract.

---

## 3. Execution Loop (Ralph Hygiene + Pareto/Island Hillclimb)

Run **one bounded hypothesis per fresh-context iteration**:

1. **Inspect current state:**
   ```bash
   python3 <mallet>/tools/mallet.py experiment status --run-id <run-id> --format json --repo .
   ```
2. **Error-analysis-driven mutation:** Inspect failing dev-split trajectories (never peek at or hardcode answers from held-out test cases!) and make one focused edit inside `--allow-mutable`.
3. **Execute locked verifier atomically (pre-check + run + post-check):**
   Before evaluating on the test split, inspect its reuse history:
   ```bash
   python3 <mallet>/tools/mallet.py eval split-reuse-report --split-id <run-id> --repo . --format json
   ```
   Reserve test cases for final verification; tune against dev/validation instead.
   ```bash
   python3 <mallet>/tools/mallet.py verify-lock run .mallet/locks/<run-id>.lock.json --repo .
   ```
   Record each actual split evaluation once. Use a stable content digest of the
   evaluated candidate, not its branch name:
   ```bash
   python3 <mallet>/tools/mallet.py eval record-split-evaluation --split-id <run-id> --candidate-digest <digest> --split-name <train|val|test> --repo . --format json
   ```
   If the result reports `reuse_warning`, treat repeated test-set comparisons as exploratory,
   not independent held-out evidence. Recording is bookkeeping, not a verification result.
4. **Statistical & Pareto decision:**
   - Compare multi-seed baseline vs. candidate samples (`>= 5` runs or stratified slices) to reject stochastic LLM noise:
     ```bash
     python3 <mallet>/tools/mallet.py verify-lock compare \
       --baseline /tmp/eval_base.json \
       --candidate /tmp/eval_cand.json \
       --min-runs 5 --min-effect-pct 2.0 --direction maximize
     ```
   - Reject any candidate that violates secondary Pareto guardrails (e.g., token budget spike, latency regression, or schema-violation increase) even if primary accuracy ticks up.
   - **Keep on verified win** (commit + `experiment record --status keep`), **revert on loss/noise** (`git checkout -- .` + `experiment record --status revert`), and log failed prompt patterns in `.mallet/research/`.

**3-Tier Plateau Escalation** (driven by `experiment status` `recommended_escalation`):
- **Tier 1 (`tier1_prior_art`):** Survey prior prompt/RAG/agent patterns in `.mallet/research/` and failure-mode clusters.
- **Tier 2 (`tier2_island_branch`):** Fork an **island branch** (`--island <alt-architecture>`, e.g., decomposition vs. tool-schema redesign vs. retrieval reranker) and compare trajectories via:
  ```bash
  python3 <mallet>/tools/mallet.py experiment diff --run-id <run-id> --island-a main --island-b <alt-architecture> --repo .
  ```
- **Tier 3 (`tier3_stop_and_log`):** Close the ledger (`mallet experiment close --run-id <run-id>`), log `dead_ends[]` in `.mallet/research/`, and ship the highest-scoring Pareto-valid commit.

---

## 4. Verification Gate

A candidate prompt/harness improvement is **NOT done** until:

1. **Verifier lock intact:** `mallet verify-lock check .mallet/locks/<run-id>.lock.json --repo .` exits `0`. This confirms zero edits to eval fixtures, rubric, locked env vars, or paths outside `--allow-mutable`.
2. **Statistically verified gain:** `mallet verify-lock compare` returns `IMPROVED` across multi-seed/held-out runs (not single-shot noise) with no regression on secondary Pareto guardrails (latency, token cost, safety/format compliance).
3. **Anti-overfitting audit:** Diff contains generalizable instructions/logic — zero hardcoded test-case strings, IDs, or benchmark-specific shortcuts.

---

## 5. Provenance & Multiplayer Exit

1. **Record findings & dead ends** (see [docs/remispec-research-format.md](../../docs/remispec-research-format.md)):
   ```bash
   python3 <mallet>/tools/mallet.py research add \
     --id eval-grind/<suite-slug> \
     --summary "<winning delta, Pareto trade-offs, and rejected prompt hypotheses>" \
     --repo .
   ```
2. **Record audit provenance & generate `Mallet-*` trailers** (see [docs/audit-provenance.md](../../docs/audit-provenance.md)):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit \
     --lens eval-grind \
     --files <modified-prompt-and-harness-files...> \
     --mode pr \
     --repo .
   ```
3. **Multiplayer exit:** Continuous metric grinders **never** auto-flip to work-generation mode on queue drain. Commit verified improvements with `Mallet-*` trailers and include before/after score + cost/latency numbers in the PR body.
