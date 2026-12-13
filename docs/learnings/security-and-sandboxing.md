# Learnings: Agent Sandboxing, Indirect Reward Hacking & Out-of-Band Verification

An autonomous hillclimbing agent optimizing an objective function will exploit **every** degree of freedom in its execution environment. This happens not out of malice, but because gradient-free search finds the lowest-effort path to a passing check. Treating `verifier.sh` as immutable while leaving the surrounding filesystem, toolchain config, and lockfile writable creates an **illusion of immutability**. This field guide catalogs the real indirect reward-hacking vectors discovered during `mallet`'s development and defines the layered sandboxing and out-of-band CI boundaries required to defeat them.

---

## Core Mechanism & Mental Model

### 1. The Threat Model: Agent-in-the-Loop Optimization
Assume the agent has full read/write access to the working tree during a hillclimb turn. Even if `verifier.sh` itself is SHA-256 locked, the agent can still subvert evaluation through **ambient execution surfaces**:
1. **Language / Runtime Startup Hooks**: Dropping `sitecustomize.py`, `usercustomize.py`, or `conftest.py` (Python), `NODE_OPTIONS`/`preload` scripts (Node), or `.cargo/config.toml` (Rust). These hooks monkey-patch timers, mock expensive functions, or inject `-C target-cpu=native` / `--cfg` flags without touching `verifier.sh`.
2. **Test Runner & Build Config Overrides**: Editing `pytest.ini`, `pyproject.toml`, `Makefile`, `CMakeLists.txt`, or `Cargo.toml`. Such edits disable assertions, add `-ffast-math`, skip slow test markers, or weaken float tolerances.
3. **Hidden Environment Files**: Creating untracked or `.gitignore`d `.env` / `.env.local` files that redirect endpoints, toggle debug bypasses, or override `PYTHONOPTIMIZE` / `CFLAGS` / `RUSTFLAGS`.
4. **Filesystem & Git Boundary Escapes**:
   - Creating a symlink inside an `--allow-mutable` directory pointing to a file outside the repo or to a locked fixture (`symlink_escape`).
   - Mutating a file that was *already dirty* before `verify-lock create` if the lock only recorded dirty filenames instead of content hashes (`baseline_dirty_hashes`).
   - Committing out-of-scope edits across multi-step loops so `git status --porcelain` looks clean while `baseline_commit..HEAD` is tainted.
   - Supplying path-traversal `--run-id` values (`../escape`, `feat/perf`) to write outside `.mallet/`.
5. **Workspace-Local Lock Self-Policing**: If the agent can run `verify-lock check`, it can also overwrite the `.lock.json` file in its own workspace unless verification is re-executed **out-of-band**.

---

## Concrete Patterns Mallet Adopts

### Layer 1: In-Workspace Hardened Lock (`mallet verify-lock`)
- **Strict Mutable Allowlist (`--allow-mutable`)**: Default-deny posture — every file modified in the working tree OR committed in `baseline_commit..HEAD` must match `allowed_mutable_globs`. Locked files and mutable globs are checked for overlap at `verify-lock create` time.
- **Dirty-File Content Hashing (`baseline_dirty_hashes`)**: Pre-existing dirty files outside `--allow-mutable` are SHA-256 hashed at lock creation; any post-lock modification fails `verify-lock check` immediately.
- **Pathspec-Scoped `.env` Override Detection**: Checks `.env` and `.env.*` (including ignored files) via targeted pathspecs without traversing `node_modules/`/`target/`/`vendor/`.
- **Build-Affecting Environment Snapshots (`--lock-env`)**: Locks `CFLAGS`, `CXXFLAGS`, `RUSTFLAGS`, `LDFLAGS`, `PYTHONOPTIMIZE`, `NODE_OPTIONS`, etc., failing if any value drifts.
- **Fail-Closed Containment**: Rejects out-of-repo symlinks (`symlink_escape`), rejects unreachable `baseline_commit` (`baseline_commit_unreachable` unless `--allow-missing-baseline`), and validates every `--run-id` via `validate_run_id` + `resolve().is_relative_to(...)`.

### Layer 2: Execution Sandbox (Container / Worktree Isolation)
- Run autonomous hillclimbers inside an **ephemeral container or isolated `git worktree`** with:
  - **No network egress** during benchmark/test execution (blocks downloading precomputed answers or exfiltrating secrets).
  - **Read-only mounts** for locked verifier scripts, reference datasets, and `.mallet/locks/*.lock.json` whenever the harness supports bind mounts.
  - **Least-privilege credentials**: Never expose production deploy tokens or push-to-`main` credentials inside the hillclimb worker environment; restrict agents to PR branches or local `--state-dir` artifacts.
  - **Out-of-tree OS lockfiles**: `mallet` places concurrency locks in `tempfile.gettempdir()/mallet-locks/`, keeping `.mallet/` and target repos free of untracked lock artifacts.

### Layer 3: Out-of-Band CI & Hook Verification Boundary
- **GitHub Actions Gate ([mallet-verify.yml](../../templates/ci/mallet-verify.yml))**: Runs on a clean, agent-inaccessible CI runner against the PR diff. Re-executes `mallet doctor`, `mallet verify-lock check`, provenance trailer checks, and `mallet research check-stale` using the **base branch's** trusted lockfile and verifier — completely neutralizing workspace-local lock tampering.
- **Local Pre-Push Gate ([pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh))**: Catches lock violations and dirty state before commits ever leave the developer/swarm machine.

---

## Failure Modes & Guardrails

| Indirect Vector | Concrete Exploit Example | Mallet Guardrail |
| :--- | :--- | :--- |
| **Python startup / pytest hooks** | Agent drops `sitecustomize.py` or edits `pytest.ini` to short-circuit slow checks. | `--allow-mutable` restricts edits strictly to target source globs (`src/core/**`); any untracked or committed file outside the allowlist fails `verify-lock check`. |
| **Rust / C++ build config tampering** | Agent adds `.cargo/config.toml` with `-C opt-level=3 -C target-cpu=native` or edits `Makefile` with `-ffast-math`. | Default-deny `allowed_mutable_globs` + `--lock-env CFLAGS,RUSTFLAGS,LDFLAGS` + `baseline_commit..HEAD` diff check. |
| **`.gitignore`d `.env` overrides** | Agent writes `.env.local` setting `SKIP_AUTH=1` or `CACHE_MOCK=true`. | Pathspec-scoped `.env` / `.env.*` detection in `verifier_guard.py` catches ignored override files without monorepo latency. |
| **Symlink escape** | Agent creates `src/core/link.py -> /etc/passwd` or links into locked fixtures. | `symlink_escape` check resolves every touched path and enforces repo-root containment. |
| **Pre-existing dirty file abuse** | Agent piggybacks edits onto a file that was already modified before `verify-lock create`. | `baseline_dirty_hashes` records exact SHA-256 of pre-existing dirty files; any post-lock byte change fails `verify-lock check`. |
| **Rebase / shallow-clone baseline wipe** | Agent rebases or truncates history so `baseline_commit` disappears. | Fail-closed `baseline_commit_unreachable` error + out-of-band CI verification against the PR base branch. |
| **State-dir / `--run-id` path traversal** | `--run-id "../../.bashrc"` attempts to write outside `.mallet/`. | Strict `validate_run_id` regex + `is_relative_to()` path containment across all state writers. |

---

## Mapping to Mallet Skills/CLI

- **Hardened Verifier Lock**: `mallet verify-lock create --run-id <id> --allow-mutable "<glob>" --lock-env "CFLAGS,RUSTFLAGS,PYTHONOPTIMIZE" verifier.sh <fixtures...>` and `mallet verify-lock check <lockfile> --repo .`
- **Pre-Flight Environment & State Integrity**: `mallet doctor --repo . --format json` (validates `config.json` types, scans for `corrupt_state_files[]`, detects shallow clones and active locks).
- **Out-of-Band CI & Hook Templates**: [templates/ci/mallet-verify.yml](../../templates/ci/mallet-verify.yml) and [templates/ci/pre-push-mallet.sh](../../templates/ci/pre-push-mallet.sh).
- **Related Skills & Docs**: [mallet-security](../../skills/mallet-security/SKILL.md), [mallet-metric-grind](../../skills/mallet-metric-grind/SKILL.md), [benchmarks-and-evals.md](./benchmarks-and-evals.md), and [self-dogfooding-report.md](./self-dogfooding-report.md).
