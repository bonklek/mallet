# AGENTS.md — Mallet Router

Use this file as a **routing table**. Do not load every skill or doc upfront; read only the skill(s) required for your current assignment.

## Before committing or publishing

1. Start from the current remote base. After a history rewrite, reapply
   reviewed edits on a clean branch. Never merge the old history or push stale tags.
2. Set `MALLET_STATE_DIR` to a private directory outside Git **before** running
   Mallet on private work. Keep logs, dumps, manifests and local rules there.
   Use portable `state://` references for approved audit trailers. Keep private
   project names, identifiers and machine details out of filenames, commands,
   notes, issues and PRs. Use synthetic fixtures, including in privacy tests.
3. Stage named paths only. Review `git diff --cached` including deletions and
   generated files. Run the owner's private identifier scan on tracked and staged
   content, including scanners and their rules. Verify `git var GIT_AUTHOR_IDENT`
   and `git var GIT_COMMITTER_IDENT` use the approved alias and no-reply email.
4. For a shared verifier lock, require `repo_root` to be `.` and inspect all
   nested paths and command arguments. Regenerate unsafe output at its source.
   Never hand-edit a locked verifier. Run the index check below from the repo root.
5. Before pushing, repeat the privacy and identity checks. Inspect every outgoing
   commit with `git log -p` over the publication range, including author metadata,
   messages and trailers. Review release archives separately. Local hooks are
   absent in fresh clones. Stop on missing checks, errors or matches. Never
   bypass hooks. If private data entered history, pause pushes and notify the
   owner privately. A later deletion leaves older commits accessible.

```sh
python3 - <<'PYTHON'
import json, subprocess
def git(*args):
    return subprocess.check_output(["git", *args])
for path in git("ls-files", "-z", "--", ".mallet/locks/*.lock.json").split(b"\0"):
    if path and json.loads(git("show", ":" + path.decode())).get("repo_root") != ".":
        raise SystemExit("Unsafe lock root. Stop publication and review locally.")
PYTHON
```

## Non-Negotiable Invariants

1. **Check readiness, policy, next action & scope first**: Onboard with `mallet init --detect --repo <target>` and `mallet doctor --repo <target>`. Inspect policy via `mallet ambition explain --repo <target>`. Start each fresh turn with `mallet next --ambition high --repo <target>` or `mallet autocritique --repo <target>`. Invoke `mallet` via `pip install -e <mallet>`, `uvx --from <mallet> mallet`, or `python3 <mallet>/tools/mallet.py`. Run `scan --lens <lens> --repo <target>` before auditing files and `research lookup` before exploring a topic. Never re-audit unchanged files, retry logged `dead_ends[]`, or waste tokens on marginal micro-nits below your active `ambition_policy` floor. Periodically compact long-running audit manifests with `mallet audit-compact --lens <lens>`.
2. **Never edit locked verifiers**: For metric grinding, run `verify-lock check` before and after changes. Mutating the evaluator is an immediate failure.
3. **One bounded task per fresh context**: Follow Ralph hygiene ([`docs/learnings/ralph-mode.md`](docs/learnings/ralph-mode.md)). Commit on verified win; revert on loss; log dead ends in `.mallet/research/`.
4. **Always emit provenance**: Run `record-audit` and include the `Mallet-*` git trailers on every completed audit/PR commit ([`docs/audit-provenance.md`](docs/audit-provenance.md)).
5. **Respect the 3-tier plateau escalation**: When progress stalls: (1) Prior-Art Research (`mallet-prior-art`) → (2) Island Branch (isolated structural hypothesis) → (3) Stop & Log Dead Ends.
6. **Zero-Pollution Mode (`--state-dir`)**: In repos that disallow `.mallet/` in-tree, pass `--state-dir PATH` (or set `MALLET_STATE_DIR=PATH`) to every `mallet.py` command. Use an owner-only directory outside any checkout for private state. Never push private state on a separate branch.
7. **Reporting Friction & Feature Requests (Privacy-Safe)**: Report Mallet bugs, friction, or feature requests on `bonklek/mallet` via `gh issue create --repo bonklek/mallet --label bug|enhancement`. Strictly redact before filing: NEVER include private repo names, proprietary code, internal URLs, user data, local `$HOME` paths, tokens, or emails. Always sanitize into minimal synthetic reproduction steps.

## Route by Goal

| If you need to... | Read this skill |
|---|---|
| Run the thin-orchestrator goal loop (`mallet pulse`, elastic roster, Summary Envelopes) | [`skills/mallet-goal-loop/SKILL.md`](skills/mallet-goal-loop/SKILL.md) |
| Onboard a new target repository or pick a lens | [`skills/mallet-bootstrap/SKILL.md`](skills/mallet-bootstrap/SKILL.md) |
| Zoom out to surface 3–5 structural 10x AREAS (no micro-nits) | [`skills/mallet-autocritique/SKILL.md`](skills/mallet-autocritique/SKILL.md) |
| Discover orthogonal negative-space capabilities (`mallet greenfield`) | [`skills/mallet-greenfield/SKILL.md`](skills/mallet-greenfield/SKILL.md) |
| Accelerate second-order velocity and cut rework (`mallet meta measure`) | [`skills/mallet-compounding/SKILL.md`](skills/mallet-compounding/SKILL.md) |
| Turn an AREA into a tracked multi-milestone campaign (`mallet campaign`) | [`skills/mallet-campaign/SKILL.md`](skills/mallet-campaign/SKILL.md) |
| Generate deduplicated backlog tickets without editing code (`mallet plan`) | [`skills/mallet-ticket-planner/SKILL.md`](skills/mallet-ticket-planner/SKILL.md) |
| Coordinate a swarm between Issues and PRs | [`skills/mallet-multiplayer/SKILL.md`](skills/mallet-multiplayer/SKILL.md) |
| Find and fix real bugs with repro tests | [`skills/mallet-bug-audit/SKILL.md`](skills/mallet-bug-audit/SKILL.md) |
| Cut user-facing latency, startup time, or memory hotspots | [`skills/mallet-efficiency/SKILL.md`](skills/mallet-efficiency/SKILL.md) |
| Survey external prior art or log non-duplicated findings | [`skills/mallet-prior-art/SKILL.md`](skills/mallet-prior-art/SKILL.md) |
| Continuously grind a scalar benchmark metric | [`skills/mallet-metric-grind/SKILL.md`](skills/mallet-metric-grind/SKILL.md) |
| Audit and fix security vulnerabilities & trust boundaries | [`skills/mallet-security/SKILL.md`](skills/mallet-security/SKILL.md) |
| Strengthen weak tests via mutation testing | [`skills/mallet-mutation-test/SKILL.md`](skills/mallet-mutation-test/SKILL.md) |
| Simplify coupling, dead abstractions, or module boundaries | [`skills/mallet-architecture/SKILL.md`](skills/mallet-architecture/SKILL.md) |
| Harden retries, timeouts, crash recovery, and error paths | [`skills/mallet-reliability/SKILL.md`](skills/mallet-reliability/SKILL.md) |
| Fix accessibility (WCAG), keyboard nav, and UX regressions | [`skills/mallet-a11y-ux/SKILL.md`](skills/mallet-a11y-ux/SKILL.md) |
| Formally verify invariants (TLA+, Kani, Verus, Lean 4, Dafny) | [`skills/mallet-formal-verify/SKILL.md`](skills/mallet-formal-verify/SKILL.md) |
| Synthesize and check mathematical proofs in Lean 4 | [`skills/mallet-math-proof/SKILL.md`](skills/mallet-math-proof/SKILL.md) |
| Discover edge-case bugs via property-based testing & fuzzing | [`skills/mallet-fuzz-pbt/SKILL.md`](skills/mallet-fuzz-pbt/SKILL.md) |
| Grind prompt, eval, or agent-harness scores on locked held-out suites | [`skills/mallet-eval-grind/SKILL.md`](skills/mallet-eval-grind/SKILL.md) |
| Meta-evaluate, blind-test, and calibrate evaluators (`mallet eval`) | [`skills/mallet-meta-eval/SKILL.md`](skills/mallet-meta-eval/SKILL.md) |
| Shrink binary, JS bundle, Docker image size, RSS memory, or cold start | [`skills/mallet-size-mem-grind/SKILL.md`](skills/mallet-size-mem-grind/SKILL.md) |
| Optimize SQL/ORM queries, `EXPLAIN ANALYZE` plans, indexes, and N+1s | [`skills/mallet-query-perf/SKILL.md`](skills/mallet-query-perf/SKILL.md) |
| Audit API backward compatibility and zero-downtime DB migrations | [`skills/mallet-compat-audit/SKILL.md`](skills/mallet-compat-audit/SKILL.md) |
| Cut cloud, CI runner, storage, or LLM token unit costs under SLO floors | [`skills/mallet-finops-grind/SKILL.md`](skills/mallet-finops-grind/SKILL.md) |
| Audit PII log/telemetry leaks, retention/deletion, and consent boundaries | [`skills/mallet-privacy-audit/SKILL.md`](skills/mallet-privacy-audit/SKILL.md) |
| Speed up CI critical-path wall-clock time without dropping checks | [`skills/mallet-ci-perf/SKILL.md`](skills/mallet-ci-perf/SKILL.md) |
| Audit and tighten prose, READMEs, specs, and agent instructions without losing meaning | [`skills/mallet-prose-audit/SKILL.md`](skills/mallet-prose-audit/SKILL.md) |
| Craft visual-first READMEs with Diátaxis navigation and 3-minute quickstarts | [`skills/mallet-readme-explainer/SKILL.md`](skills/mallet-readme-explainer/SKILL.md) |
| Explain complex algorithms, math, and architectures visually before formalism | [`skills/mallet-visual-explainer/SKILL.md`](skills/mallet-visual-explainer/SKILL.md) |
| Cut dead code, duplicate abstractions, and monolith LOC without dropping tests | [`skills/mallet-loc-reduction/SKILL.md`](skills/mallet-loc-reduction/SKILL.md) |
| Minimize program byte count under a locked test oracle (`mallet golf`) | [`skills/mallet-code-golf/SKILL.md`](skills/mallet-code-golf/SKILL.md) |

## Deep Reference (Load Only When Needed)

- Configuration & control-plane schema reference: [`docs/config-reference.md`](docs/config-reference.md)
- System model, archetypes, and dual-mode state machine: [`docs/architecture.md`](docs/architecture.md)
- Git trailers, `refs/notes/mallet`, and blob-SHA scanning: [`docs/audit-provenance.md`](docs/audit-provenance.md)
- Research dedup format and dead-end schema: [`docs/remispec-research-format.md`](docs/remispec-research-format.md)
- Runnable demos & harness integrations: [`examples/README.md`](examples/README.md), [`integrations/README.md`](integrations/README.md)
- Harness learnings:
  - [`docs/learnings/ralph-mode.md`](docs/learnings/ralph-mode.md)
  - [`docs/learnings/astra-persistent-mode.md`](docs/learnings/astra-persistent-mode.md)
  - [`docs/learnings/yukon-regents-hills.md`](docs/learnings/yukon-regents-hills.md)
  - [`docs/learnings/metric-grinders.md`](docs/learnings/metric-grinders.md)
  - [`docs/learnings/formal-verification.md`](docs/learnings/formal-verification.md)
  - [`docs/learnings/math-proof-harnesses.md`](docs/learnings/math-proof-harnesses.md)
  - [`docs/learnings/benchmarks-and-evals.md`](docs/learnings/benchmarks-and-evals.md)
  - [`docs/learnings/token-roi-and-stopping.md`](docs/learnings/token-roi-and-stopping.md)
  - [`docs/learnings/ambition-and-work-generation.md`](docs/learnings/ambition-and-work-generation.md)
  - [`docs/learnings/compounding-and-meta-hillclimbing.md`](docs/learnings/compounding-and-meta-hillclimbing.md)
  - [`docs/learnings/security-and-sandboxing.md`](docs/learnings/security-and-sandboxing.md)
  - [`docs/learnings/multi-agent-coordination.md`](docs/learnings/multi-agent-coordination.md)
  - [`docs/learnings/orchestrator-goal-loop.md`](docs/learnings/orchestrator-goal-loop.md)
  - [`docs/learnings/expanded-domains.md`](docs/learnings/expanded-domains.md)
  - [`docs/learnings/ci-optimization.md`](docs/learnings/ci-optimization.md)
  - [`docs/learnings/prose-and-loc-hillclimbing.md`](docs/learnings/prose-and-loc-hillclimbing.md)
  - [`docs/learnings/exemplar-driven-critique.md`](docs/learnings/exemplar-driven-critique.md)
  - [`docs/learnings/self-dogfooding-report.md`](docs/learnings/self-dogfooding-report.md)
  - [`docs/learnings/code-golf.md`](docs/learnings/code-golf.md)
  - [`docs/learnings/meta-evaluation.md`](docs/learnings/meta-evaluation.md)
