---
name: mallet-a11y-ux
description: Incrementally audit UI components, CLI UX, and user flows for WCAG accessibility violations, keyboard navigation gaps, contrast defects, and broken error/loading states.
---

# Mallet Accessibility & UX

## 1. Trigger & Scope

- **Trigger**: Improving frontend accessibility (WCAG 2.1 AA), keyboard-only usability, screen-reader semantics, responsive layout, or CLI/user-facing ergonomics, or resolving validated `a11y-ux` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Audit semantic HTML/ARIA roles and labels, keyboard focus order, focus traps, visible focus indicators, and color contrast ratios. Also check form validation, error announcements (`aria-live`), loading/empty/error states, and clear CLI help/error messages. Exclude subjective aesthetic redesigns without a concrete usability or WCAG criterion.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md), [`templates/lenses/reliability-a11y-checklist.md`](../../templates/lenses/reliability-a11y-checklist.md).

## 2. Pre-flight

1. **Check cross-lens status and scan for unaudited or modified UI/UX files** (use `--path` to scope to a monorepo subtree):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens a11y-ux --path src/ --repo <target> --limit 10
   ```
   Focus on interactive components, forms, dialogs/modals, navigation bars, themes/tokens, and CLI entrypoints.
2. **Check shared research** for design-system tokens, browser support targets, and previously documented UX decisions:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "a11y ux wcag keyboard" --repo <target>
   ```
3. **Confirm baseline UI/component test suite and linter pass**.

## 3. Execution Loop

1. **Pick one bounded component or user flow** in a fresh context (Ralph hygiene).
2. **Audit against objective accessibility & UX criteria** (guided by Section B of [`templates/lenses/reliability-a11y-checklist.md`](../../templates/lenses/reliability-a11y-checklist.md)):
   - Keyboard-only traversal (`Tab`, `Shift+Tab`, `Enter`, `Space`, `Escape`, arrow keys for composite widgets).
   - Accessible names, landmark roles, heading hierarchy, and `aria-*` state synchronization (`aria-expanded`, `aria-invalid`, `aria-describedby`).
   - Color contrast (≥ 4.5:1 normal text, ≥ 3:1 large text/UI components) and reduced-motion respect.
   - Actionable error, empty, and loading states (for both GUI and CLI).
3. **Write or run an automated accessibility/UX check FIRST**:
   - Use repo-native tooling (`axe-core`, `jest-axe`, Playwright accessibility assertions, Testing Library `getByRole`/keyboard tests, or CLI output snapshot tests) and confirm the violation is caught before fixing.
4. **Implement the semantic fix** (prefer native HTML elements like `<button>`/`<a>`/`<dialog>` over hand-rolled `div` ARIA hacks).
5. **Re-run automated a11y checks and component/E2E tests**; verify the violation is resolved with zero visual/functional regressions.
6. **3-Tier Plateau Escalation** (if a complex widget or third-party component blocks compliance):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to consult WAI-ARIA Authoring Practices Guide (APG) patterns and `.mallet/research/`.
   - **Tier 2 (Island Branch)**: Prototype replacing an inaccessible custom widget with a native or APG-compliant primitive on an isolated branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Document third-party/platform constraints in `.mallet/research/` (`dead_ends[]`) and move to the next component.

## 4. Verification Gate

An `a11y-ux` fix is **ONLY** accepted when ALL of the following hold:
- **Automated A11y / UX Check Passing**: Concrete automated test (e.g., `axe` violation cleared, keyboard/focus test passing, or CLI error-flow test passing) failed before and passes after.
- **Objective Criterion Met**: Change maps to a specific WCAG 2.1 AA criterion, WAI-ARIA APG pattern, or concrete broken user flow.
- **Zero Functional Regressions**: Full UI/unit test suite passes and pointer + keyboard interactions both work cleanly.
- *(In Generation Mode)*: Filed issues cite the WCAG/UX criterion, affected component/flow, and repro check. Validate them via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited UI/UX file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens a11y-ux --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Submit the PR (Execution Mode) or validated issue (Generation Mode). Record design-system a11y invariants or third-party dead ends in `.mallet/research/` via `mallet research add`.
