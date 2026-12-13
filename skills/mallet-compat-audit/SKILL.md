---
name: mallet-compat-audit
description: Incrementally audit API contracts, serialization schemas, CLI flags, and database migrations for breaking backward-compatibility changes and unsafe rollbacks.
---

# Mallet Compatibility & Migration Audit

## 1. Trigger & Scope

- **Trigger**: Auditing public APIs, RPC/Protobuf/OpenAPI/GraphQL schemas, CLI flags, config formats, or database migrations before release or after schema changes, or resolving validated `compat-audit` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Wire-format breaking changes (removed/renamed fields, narrowed enums, changed defaults or field numbers) and non-backward-compatible REST/GraphQL/CLI changes. Also cover unsafe single-step DB migrations (dropping/renaming live columns, lock-heavy table rewrites, missing expand-and-contract phases) and untested rollback paths.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/expanded-domains.md`](../../docs/learnings/expanded-domains.md), [`templates/lenses/compat-migration-checklist.md`](../../templates/lenses/compat-migration-checklist.md).

## 2. Pre-flight

1. **Check cross-lens status and scan unaudited or modified contract/migration files** (use `--path` to scope to schemas, API handlers, or migrations):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens compat-audit --path src/ --repo <target> --limit 10
   ```
2. **Check shared research** for documented deprecation policies, supported client versions, and accepted breaking-change windows:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "compat migration api schema" --repo <target>
   ```
3. **Confirm baseline test suite and schema/migration checks pass** on `HEAD`.

## 3. Execution Loop

1. **Select one bounded API surface or migration sequence** in a fresh context (Ralph hygiene), guided by [`templates/lenses/compat-migration-checklist.md`](../../templates/lenses/compat-migration-checklist.md).
2. **Diff against the last released contract / N-1 version**:
   - Check wire compatibility (old client → new server AND new client → old server during rolling deploys).
   - Check DB migrations for expand-and-contract safety: additive schema first, dual-write/backfill second, destructive cleanup only in a subsequent release.
   - Check lock duration on large tables (e.g., `CREATE INDEX CONCURRENTLY`, nullable/defaulted columns).
3. **Write a failing compatibility or migration-rollback reproduction test FIRST**:
   - Replay a captured N-1 payload against the new parser/handler, or run `migrate up -> seed N-1 data -> migrate down -> migrate up`. Confirm the breaking change fails before fixing.
4. **Implement the backward-compatible remediation** (additive field with default, alias/shim, expand-and-contract split, or safe rollback script).
5. **Re-run the compatibility repro test and full test suite**.
6. **3-Tier Plateau Escalation** (if a breaking contract change appears unavoidable):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to survey versioning/expand-and-contract patterns (Protobuf wire rules, OpenAPI diffing, zero-downtime migration patterns).
   - **Tier 2 (Island Branch)**: Prototype a versioned endpoint or dual-read/dual-write shim on an isolated branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Document why backward compatibility cannot be preserved without a major-version bump in `.mallet/research/` (`dead_ends[]`) and move on.

## 4. Verification Gate

A `compat-audit` change is **ONLY** accepted when ALL of the following hold:
- **Contract / Rollback Repro Failing → Passing**: Automated N-1 payload replay, schema-diff check (`buf breaking`, `oasdiff`, golden fixture), or migration up/down test failed before the fix and passes after.
- **Rolling-Deploy Safety**: Both old-reader/new-writer and new-reader/old-writer transitions succeed without data loss or lock-outage hazards.
- **Zero Regressions**: Existing test suite passes cleanly.
- *(In Generation Mode)*: Filed issues cite the exact breaking symbol/migration and N-1 repro command. Validate via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited contract/migration file** (use `--scope-type subsystem` when auditing cross-file client/server or migration/model boundaries):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens compat-audit --files <paths...> --scope-type <file|subsystem> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Submit the PR (Execution Mode) or validated issue (Generation Mode). Record compatibility policies and intentional major-version dead ends in `.mallet/research/` via `mallet research add`.
