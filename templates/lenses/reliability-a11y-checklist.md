# Reliability & A11y-UX Verification Checklist

Use Section A for `mallet-reliability` and Section B for `mallet-a11y-ux`.

---

## Section A: Reliability Fault-Injection Matrix (`mallet-reliability`)
| Failure Mode | Target Boundary (`file:line`) | Deterministic Fault Injection | Expected Safe Behavior | Repro Test (`FAIL -> PASS`) |
|---|---|---|---|---|
| Peer hangs forever | Network / IPC call | Mocked non-responding peer | Bounded timeout + clean error | |
| Transient 5xx / reset | Retry wrapper | Fail first 2 attempts, succeed 3rd | Bounded jittered retry, idempotent | |
| Mid-write crash | Disk / state persistence | Raise I/O error mid-flush | Atomic temp-file + `os.replace()` | |
| Resource leak | File/socket/lock handle | Force exception inside critical section | Deterministic cleanup (`finally`/RAII) | |

---

## Section B: Accessibility & UX Audit Matrix (`mallet-a11y-ux`)
| Criterion (WCAG 2.1 AA / UX) | Component / Flow | Automated Check | Status (`FAIL -> PASS`) |
|---|---|---|---|
| Keyboard-only navigation (`Tab`, `Enter`, `Esc`, arrows) | | Playwright / Testing Library keyboard test | |
| Semantic roles, accessible names & `aria-*` sync | | `axe-core` / `getByRole` assertion | |
| Color contrast (≥ 4.5:1 text, ≥ 3:1 UI) & focus ring | | Automated contrast / CSS check | |
| Actionable loading, empty & error states (`aria-live` / CLI exit codes) | | Component or CLI snapshot test | |
