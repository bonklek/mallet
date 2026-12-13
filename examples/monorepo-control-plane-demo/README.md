# Monorepo Control Plane Demo (`monorepo-control-plane-demo`)

A zero-dependency sandbox demonstrating Mallet's Control Plane v2 features on a synthetic two-package monorepo in `--state-dir` zero-pollution mode.

## What `run_demo.sh` Demonstrates

1. **Monorepo Scaffolding**: Creates an isolated git repo with `package.json` workspaces (`packages/*`), `packages/core`, `packages/web`, `tools/ci/check.py`, and `.github/CODEOWNERS` (`@team-core`, `@team-web`).
2. **Strategic Autocritique**: Runs `mallet autocritique --strategy hardening --format text`. Verifies workspace discovery, `tools/ci/check.py` detection, and `mallet ambition set-path` recommendations.
3. **Path-Scoped Ambition**: Applies `mallet ambition set-path "packages/core/**" --tier high` in external state.
4. **CODEOWNERS Scoping**: Runs `mallet scan --owner @team-core --lens security`. Confirms only `@team-core` files appear and `@team-web` files stay excluded.
5. **Strict Lock-All Enforcement**: Locks `tools/ci/check.py` and runs `mallet verify-lock check-all --strict --require-lock ci-guard`. Confirms empty-contract lockfiles fail closed with `EMPTY_LOCK_CONTRACT`.

## Run

```bash
./examples/monorepo-control-plane-demo/run_demo.sh
```
