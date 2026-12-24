# Learnings: Meta-Evaluation, Blinded Indistinguishability & Calibration

Hillclimbing is only as trustworthy as its evaluator. Meta-evaluation tests the **evaluator itself** so swarms never optimize a broken oracle, overfit a single split, or trigger Goodhart's Law.

## Meta-Evaluation & Calibration Loop

```mermaid
flowchart LR
    SPLIT["1. Deterministic Split (train / val / locked test)"] --> META["2. Meta-Test & Bias Audit (TPR, TNR, kappa, swap/invariance)"]
    META -->|"META_EVAL_FAILED"| FIX["Repair Evaluator & Re-lock"]
    FIX --> META
    META -->|"Pass"| CAL["3. Rogan-Gladen Calibration (true pass rate + 95% CI)"]
    CAL --> BLIND["4. Blinded Pack + Cue Lint (gold vs candidate)"]
    BLIND --> GOOD["5. Blind Score & Goodhart Check"]
    GOOD -->|"Goodhart gap"| FIX
    GOOD -->|"Indistinguishable & calibrated"| SHIP["Trust Eval for Hillclimb"]
```

Every evaluator passes through split isolation, control-corpus meta-testing, bias auditing, Rogan-Gladen calibration, and blinded indistinguishability checks before steering automated iterations.

## The 4 Meta-Eval Probes

1. **Split Isolation (`mallet eval split` & `check-splits --lock-test`)**: Partitions datasets into deterministic `train`, `val`, and SHA-256 locked `test` splits with zero cross-split overlap. JSONL checks fail if the live row inventory no longer matches the split manifest; create a new split ID for changed inputs.
2. **Blinded Indistinguishability & Goodhart Check (`blind-pack`, `blind-lint`, `blind-score`, `goodhart-check`)**: Pairs held-out gold exemplars with candidate outputs under a sealed answer key. `blind-lint` blocks identifying cues and home-path leaks before scoring; `goodhart-check` flags high automated pass rates paired with weak blind parity.
3. **Control-Corpus Meta-Test & Bias Audit (`meta-test`, `bias-check`)**: Runs the evaluator on labeled positive and negative controls to enforce `TPR`, `TNR`, and Cohen's `kappa` floors. `bias-check --swap` detects A/B position bias; `--invariance` detects sensitivity to irrelevant perturbations.
4. **Rogan-Gladen Calibration (`calibrate`)**: Adjusts raw automated pass rates using validated `TPR` and `TNR` to estimate true pass rate and a 95% confidence interval.

A registered eval suite may reference a verifier lock with `--lock-id`.
`mallet eval run` checks that lock before and after running the suite.
A missing lock or failed lock check makes the suite fail; a preflight failure
skips execution. The lock protects its declared files even when several suites use
different commands. A suite without a lock keeps its existing execution path.

## Cross-Domain Applicability

| Domain | Positive Controls (Gold) | Negative Controls (Defects / Gaming) | Meta-Eval Pack / Primary Gate |
| :--- | :--- | :--- | :--- |
| **Code Standards** | Held-out idiomatic repo modules | Over-nested or non-idiomatic modules | `templates/lenses/meta_eval_code_standards.py` + `blind-pack` |
| **Prose / Visual Docs** | Concise visual-first docs | Wall-of-text, filler, or missing diagrams | `templates/lenses/meta_eval_docs.py` (`TPR/TNR >= 0.9`) |
| **Bugs / Security** | Clean verified modules | Seeded `shell=True`, traversal, off-by-one, secrets | `templates/lenses/meta_eval_security_bugs.py` (`kappa`) |
| **Benchmarks** | Real baseline implementation | Constant-return or mutated-output fast stubs | `templates/lenses/meta_eval_anti_gaming.py` (`TNR == 1.0`) |
| **Prompts / RAG** | Held-out verified trajectories | Prompt-injected or unfaithful answers | `eval split` + `meta-test` + `bias-check` + `calibrate` |
| **Code Golf** | Verified minimal solution | Sample-only hardcoded lookup table | `meta_eval_anti_gaming.py` + locked hidden edge cases |

## Research Provenance

- `.mallet/research/evals/meta-evaluation-and-calibration.json`
- `.mallet/research/evals/blinded-indistinguishability-and-goodhart.json`
