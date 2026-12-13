---
name: mallet-reliability
description: Audit and harden error handling, timeouts, retries, idempotency, resource cleanup, and crash recovery using fault-injection reproduction tests.
---

# Mallet Reliability

## 1. Trigger & Scope

- **Trigger**: Hardening production resilience, eliminating flaky or silent failure modes, auditing I/O and distributed boundaries, or resolving validated `reliability` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Missing timeouts on network/IPC/disk calls, non-idempotent retries, unjittered retry storms, and leaked file descriptors/locks/goroutines/connections. Also cover partial-write corruption (missing atomic rename/fsync), unhandled backpressure, and unclean shutdown/crash recovery.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md), [`templates/lenses/reliability-a11y-checklist.md`](../../templates/lenses/reliability-a11y-checklist.md).

## 2. Pre-flight

1. **Check cross-lens status and scan for unaudited or modified files** (use `--path` to scope to a monorepo subtree):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens reliability --path src/ --repo <target> --limit 10
   ```
   Prioritize I/O wrappers, network clients, storage/persistence layers, background workers, and queue consumers.
2. **Check shared research** for SLOs, retry budgets, and prior incident/dead-end notes:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "reliability timeout retry recovery" --repo <target>
   ```
3. **Verify baseline test suite passes** cleanly and deterministically.

## 3. Execution Loop

1. **Pick one bounded I/O or state-persistence path** in a fresh context (Ralph hygiene).
2. **Enumerate realistic failure injections** (guided by Section A of [`templates/lenses/reliability-a11y-checklist.md`](../../templates/lenses/reliability-a11y-checklist.md)):
   - Peer hangs indefinitely (missing timeout/deadline propagation).
   - Transient 5xx / `EAGAIN` / network reset mid-stream (retry amplification or duplicate side effect).
   - Process crash mid-write (truncated or corrupted state file).
   - Resource exhaustion (unclosed handles, unbounded queues/buffers).
3. **Write a deterministic fault-injection reproduction test FIRST**:
   - Inject the fault (mocked timeout, forced mid-write failure, simulated retry, closed socket). Confirm the test **fails** on the current code (hangs, corrupts state, leaks, or duplicates side effects).
4. **Implement the resilience fix**:
   - Add bounded timeouts/context cancellation, exponential backoff with jitter + retry budget, idempotency keys, atomic write-temp-and-rename, or deterministic cleanup (`defer`/`try-finally`/RAII).
5. **Re-run the fault-injection test and full test suite**; verify deterministic pass without introducing test flakiness.
6. **3-Tier Plateau Escalation** (if a failure mode cannot be deterministically reproduced or safely bounded):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check battle-tested resilience patterns (circuit breakers, WAL/atomic-rename, structured concurrency) and `.mallet/research/`.
   - **Tier 2 (Island Branch)**: Build a small fault-injection harness or state-machine refactor on an isolated branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Revert partial edits, log untestable external failure constraints in `.mallet/research/` (`dead_ends[]`), and move on.

## 4. Verification Gate

A `reliability` fix is **ONLY** accepted when ALL of the following hold:
- **Fault-Injection Repro Failing → Passing**: A deterministic automated test reproduces the failure mode before the fix and passes cleanly after the fix.
- **Bounded & Deterministic**: New tests do not rely on brittle long wall-clock sleeps; timeouts/retries are bounded and configurable.
- **Zero Regressions**: Existing test suite passes with no leaked resources or new flakiness.
- *(In Generation Mode)*: Filed reliability issues include the failure scenario, affected boundary, and repro command. Validate via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens reliability --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Submit the PR (Execution Mode) or validated issue (Generation Mode). Record resilience invariants and dead ends in `.mallet/research/` via `mallet research add`.
