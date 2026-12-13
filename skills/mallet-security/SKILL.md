---
name: mallet-security
description: Incrementally audit unaudited or modified files for security vulnerabilities and broken trust boundaries, prove each finding with a PoC test, and harden the code.
---

# Mallet Security

## 1. Trigger & Scope

- **Trigger**: Hardening a repository's attack surface, auditing auth/crypto/input-parsing/IPC boundaries, or resolving validated `security` issues.
- **Archetype**: Exhaustible / Discovery.
- **Scope**: Injection (SQL, command, template, path traversal), authn/authz bypass, SSRF, unsafe deserialization, secret/token leakage, cryptographic misuse, privilege escalation, DoS/resource exhaustion, and unsafe dependency/sandbox boundaries.
- **Reference**: [`docs/audit-provenance.md`](../../docs/audit-provenance.md), [`docs/learnings/ralph-mode.md`](../../docs/learnings/ralph-mode.md), [`templates/lenses/threat-model-starter.md`](../../templates/lenses/threat-model-starter.md).

## 2. Pre-flight

1. **Check cross-lens status and scan for unaudited or modified files** (use `--path` to scope to a monorepo subtree):
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py scan --lens security --path src/ --repo <target> --limit 10
   ```
   Prioritize entrypoints, auth middleware, parsers, file/shell/network wrappers, and serialization boundaries.
2. **Require a grounded threat model before proposing edits**:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "security threat-model auth" --repo <target>
   ```
   - Confirm a grounded **threat model** exists in `.mallet/research/` (untrusted input surfaces, trust boundaries, attacker model, sensitive assets).
   - If none exists yet, **stop and define one first** using [`templates/lenses/threat-model-starter.md`](../../templates/lenses/threat-model-starter.md). Persist it via `mallet research add` before auditing or filing findings so you do not flag non-exploitable or out-of-scope issues.
3. **Verify baseline test suite passes** before making edits.

## 3. Execution Loop

1. **Map trust boundaries** across one bounded batch of files in a fresh context (Ralph hygiene): identify untrusted inputs, privilege transitions, secret handling, and external sinks.
2. **Trace concrete exploit paths**: Follow untrusted data from source to sink. Do not file theoretical "defense-in-depth" noise without a concrete threat model or reachable violation.
3. **Write a local, self-contained PoC regression test FIRST**:
   - Confirm the test demonstrates the vulnerability (fails against the vulnerable code, e.g., allows unauthorized access, path escape, or injection).
4. **Implement defense-in-depth, root-cause remediation**:
   - Prefer structural fixes (parameterized queries, allowlists, canonical path containment checks, constant-time comparisons, strict schema validation) over brittle regex blocklists.
5. **Re-run the PoC test and full test suite**; verify the exploit is blocked and legitimate inputs still work.
6. **3-Tier Plateau Escalation** (if an exploit path or safe remediation is unclear after 2–3 attempts):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check OWASP/CWE guidance, framework security primitives, and `.mallet/research/`.
   - **Tier 2 (Island Branch)**: Prototype a stricter boundary redesign (e.g., capability token or parser rewrite) on an isolated branch.
   - **Tier 3 (Stop & Log Dead Ends)**: Document unverified hypotheses or architectural limitations in `.mallet/research/` (`dead_ends[]`) and move on cleanly.

## 4. Verification Gate

A `security` fix is **ONLY** accepted when ALL of the following hold:
- **PoC Test Failing → Passing**: An automated test reproduces the exploit or boundary violation before the fix and passes after the fix.
- **Boundary Integrity**: Fix enforces the invariant at the trust boundary (not via ad-hoc caller-side sanitization) and introduces no new bypasses.
- **Zero Regressions**: Existing test suite passes and no secrets/credentials are logged or committed.
- *(In Generation Mode)*: Filed security issues include threat model, affected boundary, and repro evidence. Validate them via `python3 <mallet>/tools/mallet.py issue validate <issue-file> --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>`.

## 5. Provenance & Multiplayer Exit

1. **Record every audited file** (fixed and verified-clean):
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens security --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Commit with `Mallet-*` trailers** and stage `.mallet/audits/<run-id>.json`.
3. **Exit**: Land the PR (Execution Mode) or publish the validated issue (Generation Mode). Persist threat-model assumptions and rejected exploit hypotheses in `.mallet/research/` via `mallet research add`.
