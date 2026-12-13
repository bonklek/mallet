---
name: mallet-multiplayer
description: Coordinate a swarm of agents using Mallet's Dual-Mode state machine (Issues <-> PRs), validated issue schemas, non-duplicated research, and continuous grinder isolation.
---

# Mallet Multiplayer Protocol

## 1. Trigger & Scope

- **Trigger**: Two or more agents (or sequential autonomous sessions) are improving the same target repository via Mallet.
- **Scope**: Work claiming, Dual-Mode transitions between **Execution Mode (PRs)** and **Generation Mode (Issues)**, duplicate prevention, and continuous-grinder isolation.
- **Reference**: [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/yukon-regents-hills.md`](../../docs/learnings/yukon-regents-hills.md).

## 2. Pre-flight

1. **Identify active lens and archetype**:
   - Check whether the active lens is **Exhaustible / Discovery** or a **Continuous Metric Grinder** (`metric-grind`, `math-proof`).
2. **Inspect shared research** so you never re-investigate a solved topic or retry a logged dead end:
   ```bash
   python3 <mallet>/tools/mallet.py research lookup "<lens-or-module>" --repo <target>
   ```
3. **Check work queue, live forge issues & open PRs, and incremental scan**:
   - For Exhaustible lenses: export live open issues AND open PRs from the target repo's forge (e.g., GitHub via `gh`). Inspect unified cross-lens health with `mallet status --forge-json`, and run the mandatory issue-cap backpressure check before entering Generation Mode:
     ```bash
     gh issue list --state open --json number,title,body,labels,assignees,url > /tmp/open_issues.json
     gh pr list --state open --json number,title,headRefName,files,url > /tmp/open_prs.json
     python3 <mallet>/tools/mallet.py status --forge-json /tmp/open_issues.json --repo <target>
     python3 <mallet>/tools/mallet.py issue list --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>
     python3 <mallet>/tools/mallet.py issue budget-check --forge-json /tmp/open_issues.json --repo <target>
     ```
     When working offline without a remote forge, omit `--forge-json` / `--prs-json` to check local `.mallet/issues/`. If the open-issue cap is hit, **halt Generation Mode** or flip strictly to Execution Mode / PRs. Otherwise, run:
     ```bash
     python3 <mallet>/tools/mallet.py scan --lens <lens> --repo <target> --limit 10
     ```
   - For Continuous Metric Grinders: verify lock integrity instead of scanning for issues:
     ```bash
     python3 <mallet>/tools/mallet.py verify-lock check <lockfile> --repo <target>
     ```
   - **Zero-Pollution Mode**: If the target repo forbids `.mallet/` in-tree, pass `--state-dir PATH` to every `mallet.py` command so `git status --porcelain` stays clean. You may also export `MALLET_STATE_DIR=PATH` (e.g., a sibling worktree on orphan branch `mallet-state`).

## 3. Execution Loop

Follow the Dual-Mode state machine ([`docs/architecture.md`](../../docs/architecture.md#3-multiplayer-dual-mode-state-machine)):

1. **Branch by Archetype**:
   - **If Continuous Metric Grinder**: Stay in **Metric Grind Mode**. Do **NOT** flip to issue generation when an issue queue is empty. Coordinate workers by assigning disjoint hypotheses, parameter regions, or island branches (or disjoint helper lemmas in `math-proof`).
   - **If Exhaustible / Discovery**:
     - **Queue > 0 → Execution Mode (Issues → PRs)**: Follow the **Claim-before-Code Lease Protocol**:
       1. Refresh `/tmp/open_prs.json` via `gh pr list --state open --json number,title,headRefName,files,url > /tmp/open_prs.json`. Then acquire a bounded claim lease (fails non-zero with `LEASE_HELD` or `OPEN_PR_COLLISION` if another worker or open PR overlaps):
          ```bash
          python3 <mallet>/tools/mallet.py issue claim <issue-file> --worker <worker-id> --lease-minutes 60 --prs-json /tmp/open_prs.json --repo <target>
          ```
          (Pass `--force-expired` only to reclaim a lease whose TTL has expired.)
       2. Load the matching lens skill, fix the issue, pass its Verification Gate, submit the PR, and release the lease:
          ```bash
          python3 <mallet>/tools/mallet.py issue release <issue-file> --worker <worker-id> --pr-url <pr-url> --repo <target>
          ```
     - **Queue == 0 → Automatic Flip to Generation Mode (Code → Issues)**:
       1. Refresh `/tmp/open_issues.json` via `gh issue list --state open --json number,title,body,labels,assignees,url > /tmp/open_issues.json`. Then run `python3 <mallet>/tools/mallet.py issue budget-check --forge-json /tmp/open_issues.json --repo <target>`. If the cap is reached, **do not file new issues** — halt Generation Mode or flip back to draining PRs/issues.
       2. Run `mallet scan --lens <lens> --limit N` and claim a disjoint batch of `never_audited`, `modified_since_audit`, or `stale_lens_version` files. Audit them using the lens skill and file validated issues (or record a clean audit). Once validated issues are filed, workers flip back to Execution Mode.
     - **Queue == 0 AND `scan` returns 0 files**: Lens is exhausted. Advance to the next configured lens or stop cleanly.
2. **Ralph Hygiene**: One issue or one bounded scan batch per fresh agent context. Never accumulate unrelated changes across tasks.
3. **3-Tier Plateau Escalation**:
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to check `.mallet/research/` and external SOTA before repeating failed fixes.
   - **Tier 2 (Island Branch)**: For contested architectural or optimization hypotheses, spin up an isolated island branch so other workers are not blocked.
   - **Tier 3 (Stop & Log Dead Ends)**: Abandon stalled issues/hypotheses cleanly, log `dead_ends[]` with commit SHA and root cause in `.mallet/research/`, and pick the next claimable task.

## 4. Verification Gate

- **In Generation Mode (Filing Issues)**:
  - `python3 <mallet>/tools/mallet.py issue budget-check --forge-json /tmp/open_issues.json --repo <target>` MUST pass before filing any new issue (prevents maintainer DoS / issue spam).
  - Use `mallet issue create` to scaffold schema-valid issues with deterministic fingerprints (`<lens>-<sha256[:12]>`) and duplicate/overlap checks. Enforce the anti-triviality impact floor (`--impact-tier`, `--min-impact`, failing closed with `ISSUE_TOO_MARGINAL` on low-ROI nits):
    ```bash
    python3 <mallet>/tools/mallet.py issue create \
      --lens <lens> \
      --title "<concise defect title>" \
      --scope <file1> <file2> \
      --evidence "<failing test or profiler evidence>" \
      --acceptance "<measurable acceptance criteria>" \
      --verify-cmd "<exact verification command>" \
      --priority P1 \
      --impact-tier major \
      --blast-radius subsystem \
      --expected-reward "<quantified expected win>" \
      --min-impact major \
      --repo <target>
    ```
  - Every issue MUST pass schema, impact-floor, duplicate-fingerprint, overlapping-scope, and open-PR collision validation before being published:
    ```bash
    python3 <mallet>/tools/mallet.py issue validate <issue-file> --min-impact major --forge-json /tmp/open_issues.json --prs-json /tmp/open_prs.json --repo <target>
    ```
    Required fields: `Lens`, `Scope`, `Evidence`, `Acceptance Criteria`, `Verification Command`, `Fingerprint`. Unvalidated or speculative issues are rejected.
- **In Execution Mode (Landing PRs)**: Every PR MUST satisfy its lens skill's Verification Gate with zero regressions. Examples include a failing→passing repro test, before/after profile, or locked verifier win.
- **No Claim Collisions (Claim-before-Code)**: Never write code for an issue without first verifying no open PR touches the same files and holding an active, unexpired claim lease.

## 5. Provenance & Multiplayer Exit

1. **Record audit provenance**:
   ```bash
   python3 <mallet>/tools/mallet.py record-audit --lens <lens> --files <paths...> --mode <pr|issue> --repo <target>
   ```
2. **Attach `Mallet-*` trailers** (`Mallet-Version`, `Mallet-Lens`, `Mallet-Run-Id`, `Mallet-Audited-Manifest`, `Mallet-Mode`) to the commit (or `refs/notes/mallet`) so all peers immediately skip unchanged files on their next `mallet scan`.
3. **Update `.mallet/research/`** with any new `evidence[]` or `dead_ends[]` via `mallet research add` before releasing your claim and starting a fresh context.
