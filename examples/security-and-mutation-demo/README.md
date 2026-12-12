# Security & Mutation Testing Demo (`security-and-mutation-demo`)

A small, realistic Python file-serving and auth-token mini-service demonstrating Mallet's `security` and `mutation-test` lenses together with research dead-end tracking and multiplayer issue creation in zero-pollution `--state-dir` mode.

## Structure

- `src/server.py` — Minimal static-asset & API-token service containing two intentional security vulnerabilities and a rate-limit helper:
  1. **Security Flaw #1 — Path Traversal (`resolve_asset_path`)**: Joins `base_dir / requested_path` using naive `os.path.join` without canonicalizing symlinks or checking containment (`is_relative_to`), allowing `../../etc/passwd` escapes.
  2. **Security Flaw #2 — Timing Side-Channel (`verify_api_token`)**: Compares secret tokens with `==` instead of `hmac.compare_digest`, leaking prefix match timing.
  3. **Boundary Logic (`is_rate_limited`)**: Checks `request_count >= max_requests`, where the baseline test suite never tests the exact boundary (`request_count == max_requests`), allowing a `>=` → `>` mutant to survive.
- `tests/test_server.py` — Passing `unittest` suite that only covers happy paths (leaving both security vulnerabilities and boundary mutants undetected).
- `run_demo.sh` — Copies the project into an isolated temp git repo and exercises `mallet init`, `scan --lens security`, `scan --lens mutation-test`, `research add` (threat model + `dead_ends[]`), `issue create`, `record-audit`, and `status` with `--state-dir`.

## Run

```bash
./examples/security-and-mutation-demo/run_demo.sh
```
