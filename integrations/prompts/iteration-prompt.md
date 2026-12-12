# Mallet Fresh-Context Iteration Prompt

You are executing a single bounded **Mallet** iteration in a fresh context window.

## Session Parameters

- **Mallet Root**: `{{MALLET_ROOT}}`
- **Target Repository**: `{{TARGET_REPO}}`
- **State Directory**: `{{STATE_DIR}}` (`{{STATE_ARGS}}`)
- **Active Lens**: `{{LENS}}`
- **Mode**: `{{MODE}}`
- **Iteration**: `{{ITERATION}}` / `{{MAX_ITERATIONS}}`
- **Worker ID**: `{{WORKER_ID}}`

## Deterministic Router Payload (`mallet next --format json`)

- **Action**: `{{ACTION}}`
- **Reason**: {{REASON}}
- **Targets**:
{{TARGETS}}
- **Recommended Command**: `{{RECOMMENDED_COMMAND}}`

```json
{{NEXT_JSON}}
```

## Non-Negotiable Rules

1. **Load only what you need**: Read `{{MALLET_ROOT}}/AGENTS.md` and the single skill matching the active lens (`{{MALLET_ROOT}}/skills/mallet-{{LENS}}/SKILL.md`, or `mallet-prior-art` for `revisit_dead_ends` / `mallet-metric-grind` for `escalate_experiment`).
2. **Pre-flight research lookup**: Before investigating or editing, run:
   ```bash
   python3 "{{MALLET_ROOT}}/tools/mallet.py" research lookup "{{LENS}}" --repo "{{TARGET_REPO}}" {{STATE_ARGS}}
   ```
   Never retry an active `dead_ends[]` entry.
3. **Never edit locked verifiers**: If lockfiles exist under `{{STATE_DIR}}/locks/`, run `verify-lock check` before and after changes. Mutating any locked file or evaluator is an immediate failure.
4. **Zero-Pollution Mode**: Pass `{{STATE_ARGS}}` (if non-empty) to **every** `mallet` CLI command so the target repository's `git status --porcelain` stays clean.
5. **Action dispatch**:
   - `audit_files`: Pick the single highest-priority target from `targets` above, run the lens skill's Verification Gate (repro test, profile, PoC, or formal check), and fix or file a validated issue according to `mode={{MODE}}`.
   - `revisit_dead_ends`: Inspect the stale `dead_ends[]` listed in `targets`, verify whether recent repo changes invalidate the old failure reason, and update status via `mallet research update-dead-end`.
   - `escalate_experiment`: Run `{{RECOMMENDED_COMMAND}}` and execute the recommended 3-tier plateau escalation (`tier1_prior_art` -> `tier2_island_branch` -> `tier3_stop_and_log`).
   - `issue_cap_reached` / `stop`: Do not file new issues or mutate code; summarize state and exit cleanly.
6. **One bounded task, then exit**:
   - **On verified win**: Record provenance with:
     ```bash
     python3 "{{MALLET_ROOT}}/tools/mallet.py" record-audit --lens "{{LENS}}" --files <audited-files...> --mode <pr|issue> --repo "{{TARGET_REPO}}" {{STATE_ARGS}}
     ```
     Attach the emitted `Mallet-*` trailers to your commit message, verify all checks pass, and exit.
   - **On failed hypothesis**: Revert cleanly (`git checkout -- ...`), log the failed approach in `.mallet/research/` via `mallet research add` (including commit SHA and failure reason), and exit.
