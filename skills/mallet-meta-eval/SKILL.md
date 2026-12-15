---
name: mallet-meta-eval
description: Audit and calibrate evaluators themselves using 7x7 eval taxonomy coverage, train/val/test split locking, blinded indistinguishability Goodhart checks, control-corpus meta-tests, bias audits, and Rogan-Gladen calibration.
---

# Mallet Meta-Evaluation (`mallet eval`)

## 1. Trigger & Scope

- **Trigger**: Auditing, hardening, or calibrating an automated evaluator (test oracle, linter, benchmark script, or LLM-as-judge) before trusting it to steer a hillclimb loop.
- **Archetype**: Evaluator Verification & Calibration (Meta-Skill — governs every continuous and hybrid lens).
- **Core Rule**: Never trust an uncalibrated proxy or single-split dev score. Prove that the evaluator discriminates real improvements from regressions and gaming stubs first.
- **Reference**: [`docs/learnings/meta-evaluation.md`](../../docs/learnings/meta-evaluation.md), [`skills/mallet-eval-grind/SKILL.md`](../mallet-eval-grind/SKILL.md), [`docs/learnings/benchmarks-and-evals.md`](../../docs/learnings/benchmarks-and-evals.md).

## 2. Pre-flight (Taxonomy, Registration & Coverage Matrix)

1. **Inspect the 7x7 Category × Kind taxonomy, execute registered suites, and check matrix coverage**:
   ```bash
   python3 <mallet>/tools/mallet.py eval taxonomy --format text
   python3 <mallet>/tools/mallet.py eval list --repo <target> --format json
   python3 <mallet>/tools/mallet.py eval matrix --repo <target> --format text
   python3 <mallet>/tools/mallet.py eval validate --repo <target> --format json
   python3 <mallet>/tools/mallet.py eval run --all --timeout 120 --record --repo <target> --format json
   ```
   Filter execution with `--suite <id>`, `--category <cat>`, or `--kind <kind>` when running targeted checks. Mallet dogfoods this workflow with 7 executable suites covering all 7 categories and a locked docs holdout split under `.mallet/evals/`.
   Over MCP (`mallet-mcp`), agents can invoke extended bridge tools (`mallet_eval_matrix`, `mallet_eval_check_splits`, `mallet_plan_detect`, `mallet_golf_score`) via `tools/call` and discover them via `tools/list` with `include_extended=true`.
2. **Check prior eval dead ends** so you never repeat uncalibrated judges or leaky splits:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "evals" --repo <target>
   ```

## 3. Execution Loop (4 Meta-Eval Probes)

1. **Probe 1 — Deterministic Split Isolation (`split` & `check-splits`)**:
   - Create stratified `train`/`val`/`test` manifests and lock the held-out test split:
     ```bash
     python3 <mallet>/tools/mallet.py eval split --split-id <id> --inputs <files...> --seed 42 --repo <target> --format json
     python3 <mallet>/tools/mallet.py eval check-splits --split-id <id> --lock-test --repo <target> --format json
     ```
2. **Probe 2 — Blinded Indistinguishability & Goodhart Check**:
   - Pair held-out gold exemplars with candidate artifacts, lint for identifying cues, score blind guesses, and detect proxy divergence:
     ```bash
     python3 <mallet>/tools/mallet.py eval blind-pack --gold <gold_dir> --candidates <cand_dir> --output <pack_dir> --pack-id <id> --repo <target>
     python3 <mallet>/tools/mallet.py eval blind-lint --pack <pack_dir> --format json
     python3 <mallet>/tools/mallet.py eval blind-score --pack-id <id> --guesses <guesses.json> --repo <target> --format json
     python3 <mallet>/tools/mallet.py eval goodhart-check --auto-scores <auto.json> --blind-result <blind.json> --format json
     ```
3. **Probe 3 — Control-Corpus Meta-Test & Bias Audit (`meta-test` & `bias-check`)**:
   - Measure `TPR`, `TNR`, and Cohen's `kappa` against labeled positive/negative controls so rubber-stamp evaluators fail closed (`META_EVAL_FAILED`):
     ```bash
     python3 <mallet>/tools/mallet.py eval meta-test --eval-cmd "<cmd>" --controls <controls.json> --min-kappa 0.8 --min-tpr 0.9 --min-tnr 0.9 --repo <target> --format json
     python3 <mallet>/tools/mallet.py eval bias-check --swap --results-ab <ab.json> --results-ba <ba.json> --format json
     python3 <mallet>/tools/mallet.py eval bias-check --invariance --baseline-scores <base.json> --perturbed-scores <pert.json> --format json
     ```
   - Reuse built-in cross-domain packs under `templates/lenses/`: `meta_eval_code_standards.py`, `meta_eval_docs.py`, `meta_eval_security_bugs.py`, and `meta_eval_anti_gaming.py`.
4. **Probe 4 — Rogan-Gladen Calibration (`calibrate`)**:
   - Compute bias-corrected true pass rate and 95% confidence interval before reporting gains:
     ```bash
     python3 <mallet>/tools/mallet.py eval calibrate --raw-pass-rate <p> --n <N> --tpr <tpr> --tnr <tnr> --format json
     ```
5. **3-Tier Plateau Escalation** (when an evaluator fails meta-eval or shows a Goodhart gap):
   - **Tier 1 (Diagnostic Controls)**: Add targeted negative controls and adversarial stubs that expose the exact failure mode.
   - **Tier 2 (Rubric / Oracle Redesign)**: Replace noisy proxies with deterministic checks or decomposed binary predicates; re-run `meta-test` and `bias-check`.
   - **Tier 3 (Stop & Log Dead Ends)**: Halt downstream hillclimbing on broken oracles and record the failed proxy in `.mallet/research/`.

## 4. Verification Gate

An evaluator is **ONLY** cleared for hillclimbing when ALL of the following hold:
- **Zero Split Leakage**: `mallet eval check-splits --split-id <id> --lock-test` exits `0`.
- **Control Discrimination Passed**: `mallet eval meta-test` meets `min_kappa`, `min_tpr`, and `min_tnr` floors, and `bias-check` passes swap and invariance bounds.
- **Zero Cue Leakage & No Goodhart Gap**: `mallet eval blind-lint` reports zero leaks and `goodhart-check` confirms automated scores align with blinded parity.
- **Calibrated Reporting**: Reported pass rates include Rogan-Gladen adjusted estimates and 95% confidence intervals from `mallet eval calibrate`.

## 5. Provenance & Multiplayer Exit

1. **Validate and execute all registered suites**: Run `mallet eval validate --repo <target>` and `mallet eval run --all --record --repo <target>`. Inspect `mallet eval matrix --repo <target>` for remaining blind spots.
2. **Record audit provenance**: Run `mallet record-audit --lens meta-eval --files <eval_files...> --mode pr --repo <target>` and attach `Mallet-*` trailers.
3. **Log evaluator dead ends**: Persist rejected rubrics or gaming vectors in `.mallet/research/` via `mallet research add`.
