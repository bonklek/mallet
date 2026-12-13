---
name: mallet-privacy-audit
description: Incrementally audit codebases for PII leakage in logs and telemetry, missing retention or deletion paths, consent/cookie violations, and secret boundary leaks.
---

# Mallet Privacy Audit

## 1. Trigger & Scope

- **Trigger**: Auditing logging, analytics/telemetry, error reporting, storage retention, user-deletion/export flows, consent/cookie handling, or secret-handling boundaries, or resolving validated `privacy-audit` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Unredacted PII (emails, phones, IPs, tokens, SSNs, free-text user payloads) written to logs, crash reporters, traces, or third-party analytics. Also cover missing TTL/retention enforcement or orphaned records during account deletion (GDPR/CCPA right-to-erasure), pre-consent tracking cookies/beacons, and secret/PII persistence in caches or debug dumps.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/expanded-domains.md`](../../docs/learnings/expanded-domains.md), [`templates/lenses/finops-privacy-checklist.md`](../../templates/lenses/finops-privacy-checklist.md).

## 2. Pre-flight

1. **Check cross-lens status and scan unaudited or modified files** (prioritize logging, telemetry, auth/profile, storage, and export/delete paths):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens privacy-audit --path src/ --repo <target> --limit 10
   ```
2. **Require a grounded data-classification & PII sink inventory**:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "privacy pii telemetry retention" --repo <target>
   ```
   - If none exists yet, document the repo's PII categories, permitted sinks, and retention/deletion requirements using Section B of [`templates/lenses/finops-privacy-checklist.md`](../../templates/lenses/finops-privacy-checklist.md). Persist it via `mallet research add`.
3. **Confirm baseline test suite passes** before making edits.

## 3. Execution Loop

1. **Select one bounded data-flow boundary** (e.g., request logger, crash/trace exporter, deletion job, or consent gate) in a fresh context (Ralph hygiene).
2. **Trace PII sources to sinks** using Section B of [`templates/lenses/finops-privacy-checklist.md`](../../templates/lenses/finops-privacy-checklist.md):
   - Inspect structured log fields, exception messages, HTTP header dumps, analytics events, and DB foreign-key cascades on user deletion.
3. **Write a deterministic privacy regression test FIRST**:
   - Feed synthetic sentinel PII (e.g., `alice@example.invalid`, `Bearer secret-token-123`) through the target path. Assert it **does NOT appear** in captured logs/telemetry/caches (or that user deletion purges all linked tables/artifacts). Confirm the test **fails** on current code.
4. **Implement structural privacy remediation**:
   - Prefer allowlisted structured logging/redaction middleware, cascade/tombstone deletion, strict retention TTLs, and consent-gated telemetry wrappers over ad-hoc per-callsite string stripping.
5. **Re-run the privacy regression test and full test suite**.
6. **3-Tier Plateau Escalation** (if PII flows through third-party SDKs or legacy storage):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check SDK scrubbing hooks (`before_send`, OpenTelemetry processors) and `.mallet/research/`.
   - **Tier 2 (Island Branch)**: Prototype a centralized redaction/scrubber layer or deletion pipeline on an isolated branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Document third-party/platform limitations in `.mallet/research/` (`dead_ends[]`) and move on.

## 4. Verification Gate

A `privacy-audit` fix is **ONLY** accepted when ALL of the following hold:
- **Sentinel PII / Deletion Test Failing → Passing**: An automated test proved sentinel PII leaked (or survived deletion/fired without consent) before the fix. After the fix, it is completely redacted/purged/gated.
- **Structural Boundary Enforcement**: Remediation operates at the sink/middleware/schema boundary so new callers inherit protection automatically.
- **Zero Regressions**: Existing unit/integration tests pass and operational debugging signals (non-PII IDs, error codes) remain intact.
- *(In Generation Mode)*: Filed privacy issues cite the PII source, sink, and repro test. Validate via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited file**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens privacy-audit --files <paths...> --scope-type <file|subsystem> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Submit the PR (Execution Mode) or validated issue (Generation Mode). Persist data-classification rules and accepted exceptions in `.mallet/research/` via `mallet research add`.
