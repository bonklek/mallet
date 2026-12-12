---
name: mallet-prose-audit
description: Deterministically hillclimb READMEs, specs, runbooks, API docs, and agent instructions using upfront contracts, unweighted multi-metric clarity scoring, precision-calibrated rules, and strict meaning-preservation gates.
---

# Mallet Prose & Documentation Audit

## 1. Trigger & Scope

- **Trigger**: Tightening high-leverage technical prose — `README.md`, architecture specs, operational runbooks, API reference docs, and agent instruction files (`AGENTS.md`, `SKILL.md`) — to maximize clarity, precision, and token efficiency without losing technical accuracy.
- **Archetype**: Hybrid (incremental `mallet scan` discovery across docs + deterministic multi-metric hillclimbing per document).
- **Scope**: Sentence-length clarity, eliminating ambiguous normative modals and hedge/weasel phrases, replacing murky passive voice where actor accountability matters, fixing unbalanced code fences and broken relative links, and enforcing consistent domain profiles. Exclude creative/marketing copy where stylistic voice intentionally diverges from technical clarity rules.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/prose-and-loc-hillclimbing.md`](../../docs/learnings/prose-and-loc-hillclimbing.md), [`templates/lenses/prose_audit_oracle.py`](../../templates/lenses/prose_audit_oracle.py).

## 2. Pre-flight

1. **Check cross-lens status and scan unaudited or modified documentation files**:
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens prose-audit --path docs/ --repo <target> --limit 10
   ```
2. **Check shared research** for the target repo's house style profile, domain terminology, and previously rejected rewrites:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "prose style docs terminology" --repo <target>
   ```
3. **Establish the One-Shot Upfront Contract BEFORE editing**:
   - Define the target profile constraints upfront (e.g., max sentence length = 28 words, RFC-style normative modals `MUST`/`NEVER`/`REQUIRED`, zero hedge/weasel phrases, balanced code fences) rather than drafting loosely and burning extra tokens in a lint-then-redo loop.
   - Follow **Monotonic Profile Inheritance**: start from base house rules and let domain profiles (e.g., `runbook`, `api-spec`, `agent-skill`) only *tighten* constraints — never silently relax safety or precision rules.
   - Capture the baseline unweighted metrics with [`templates/lenses/prose_audit_oracle.py`](../../templates/lenses/prose_audit_oracle.py):
     ```bash
     python3 <mallet>/templates/lenses/prose_audit_oracle.py <target-doc.md> --json
     ```

## 3. Execution Loop

1. **Select one bounded document** (or 1–3 closely related specs) in a fresh context (Ralph hygiene; see [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md)).
2. **Apply Precision-Calibrated Rules** (never let noisy heuristics trigger churn):
   - **Blocking (`>= 90%` precision)**: Unbalanced code fences, broken relative links, over-limit sentences (`> 28` words), ambiguous normative modals (`"should probably"`, `"could maybe"`), and dropped technical identifiers.
   - **Advisory (`60–90%` precision)**: Hedge/weasel phrases (`"basically"`, `"simply"`, `"obviously"`, `"just"`, `"might possibly"`) and passive constructions — fix when clarity improves without distorting meaning.
   - **Off (`< 60%` precision)**: Subjective readability formulas or collapsed single-number grades that invite Goodharting.
3. **Optimize unweighted multi-metric clarity** in a single disciplined pass:
   - Track each metric separately (`sentence_count`, `mean_sentence_words`, `over_limit_sentences`, `hedge_hits`, `ambiguous_modal_hits`, `unbalanced_code_fences`) — **never** collapse them into one composite grade.
   - Split run-on sentences, state exact actors and conditions, and tighten redundant filler while keeping every technical fact, constraint, unit, flag, and safety caveat intact.
4. **Run the deterministic oracle & meaning-preservation check** comparing before vs. after:
   ```bash
   python3 <mallet>/templates/lenses/prose_audit_oracle.py <after-doc.md> --before <before-doc.md> --json
   ```
5. **Commit on verified win; revert on meaning loss**: If `preserved` is `false` (technical tokens, numbers/units, `MUST`/`NEVER`/`REQUIRED` constraints, or URLs were silently dropped), restore the missing semantics immediately.
6. **3-Tier Plateau Escalation** (when a dense spec resists simplification without losing precision):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check Diátaxis / RFC / technical-spec structuring patterns and `.mallet/research/`.
   - **Tier 2 (Island Branch)**: Restructure a monolithic doc into a crisp table, decision matrix, or layered reference on an isolated branch while preserving every invariant.
   - **Tier 3 (Stop & Log Dead Ends)**: Document intentionally dense legal/spec wording or domain-required phrases in `.mallet/research/` (`dead_ends[]`) and move to the next document.

## 4. Verification Gate

A `prose-audit` change is **ONLY** accepted when ALL of the following hold:
- **Unweighted Multi-Metric Improvement**: Blocking clarity metrics (`over_limit_sentences`, `ambiguous_modal_hits`, `unbalanced_code_fences`) strictly improve or remain at `0`, with zero regressions in other tracked metrics.
- **Strict Meaning-Preservation Anti-Gaming Gate**: `prose_audit_oracle.py --before <orig> --json` reports `preserved: true` — zero technical identifiers, CLI flags, numbers/units, normative `MUST`/`NEVER`/`REQUIRED` constraints, safety caveats, or working code examples were deleted just to pass clarity metrics.
- **Link & Repo Parity**: All relative Markdown links and code examples remain valid, and any repo doc/lint tests pass.
- *(In Generation Mode)*: Filed prose-audit issues include the exact oracle JSON output and pass `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited documentation file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens prose-audit --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and include the unweighted before/after oracle metrics table in the PR/commit summary.
3. **Exit**: Submit the PR (Execution Mode) or validated issue (Generation Mode). Persist house-style profile rules and intentional exceptions in `.mallet/research/` via `mallet research add`.
