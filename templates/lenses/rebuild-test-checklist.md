# Rebuild Test Checklist (`mallet-architecture`)

Apply this checklist to a bounded subsystem (1–5 files) before proposing any structural refactor.

## 1. The Rebuild Test Question
> *"If we were rebuilding this subsystem from scratch today with full knowledge of current requirements, would this abstraction, indirection layer, or module split exist?"*

- **Target Subsystem / Files**: `<list files>`
- **Current Structural Smell** (check all that apply):
  - [ ] Circular import / bidirectional module dependency
  - [ ] Single-caller pass-through wrapper or dead abstraction layer
  - [ ] Duplicated source of truth / diverging state machines
  - [ ] Leaky boundary (callers reach into internal representation or bypass invariants)
  - [ ] God file/function mixing unrelated I/O and pure domain logic

## 2. Public Contract & Blast-Radius Check
- **Public APIs / Wire Formats That Must Remain Unchanged**: `<list symbols/schemas>`
- **Direct Callers Audited**: `<list caller paths>`

## 3. Net Simplification Evidence (Before vs. After)
| Metric | Before | After |
|---|---|---|
| Files / Abstraction Layers | | |
| Import Cycles | | |
| Cross-Module Fan-Out | | |
| Lines of Glue / Boilerplate | | |

## 4. Verification Gate
- [ ] Full build + typecheck + unit/integration suite passes with zero regressions.
- [ ] Diff strictly reduces conceptual surface area (no speculative new abstractions).
