# Mallet Configuration Reference (`.mallet/config.json`)

This file lives at `<state-dir>/config.json` (by default `<repo>/.mallet/config.json`, or `<MALLET_STATE_DIR>/config.json` in Zero-Pollution mode). It is created by `mallet init` (or `mallet init --detect --ambition high`) and can be managed safely via `mallet ambition set|set-path|rm-path`.

## Control-Plane Resolution Flow

```mermaid
flowchart LR
    TIER["default_ambition + strategy"] --> OVER["ambition_policy (repo overrides)"]
    OVER --> PATH["path_policies (most-specific glob)"]
    PATH --> CLI["CLI overrides (--ambition / --strategy)"]
    DEPS["contract_dependencies + default_snapshot"] --> SCAN["mallet scan & status"]
    CLI --> NEXT["mallet next & autocritique"]
    SCAN --> NEXT
```

Mallet resolves policy left to right from tier preset to path overlay and CLI flags, combining snapshot and contract-dependency rules to drive `mallet scan` and `mallet next`.

## Complete Example

<details>
<summary>Complete .mallet/config.json Example (click to expand)</summary>

```json
{
  "version": 1,
  "default_lenses": ["architecture", "efficiency", "ci-perf", "security", "bug-audit"],
  "default_snapshot": "head",
  "min_lens_version": 1,
  "max_open_issues": 15,
  "default_ambition": "high",
  "ambition_policy": {
    "strategy": "speed",
    "min_impact_tier": "major",
    "min_blast_radius": "subsystem",
    "require_campaign": true,
    "require_quantified_north_star": true,
    "allow_breaking_refactor": true,
    "allow_public_api_break": false,
    "allow_schema_migration": true,
    "allow_new_dependencies": true,
    "max_files_per_pr": 40,
    "required_gates": ["tests", "verify_lock"],
    "min_churn_90d": 2,
    "min_file_loc": 100,
    "plateau_escalation_after": 2,
    "max_consecutive_incremental": 3,
    "allow_greenfield": true,
    "exploration_ratio": 0.15
  },
  "path_policies": {
    "packages/billing/**": {
      "tier": "conservative",
      "strategy": "hardening",
      "max_files_per_pr": 3,
      "allow_public_api_break": false
    },
    "packages/search/**": {
      "tier": "moonshot",
      "strategy": "speed"
    }
  },
  "contract_dependencies": {
    "packages/api/**": ["packages/shared/schema.ts", "openapi/*.yaml"]
  },
  "ignore_patterns": [
    ".mallet/**",
    ".git/**",
    "**/node_modules/**",
    "**/dist/**",
    "**/build/**"
  ]
}
```

</details>

## Key-by-Key Reference

| Key | Type | Default | Description |
|---|---|---|---|
| `default_lenses` | `string[]` | `["bug-audit", "efficiency"]` | Default lens rotation queue when `--lens`/`--lenses` is omitted. Auto-populated by `mallet init --detect`. |
| `default_snapshot` | `"head" \| "worktree"` | `"head"` | Default snapshot mode for `scan`, `status`, `next`, and `record-audit`. Use `"worktree"` for agents accumulating local edits before committing. |
| `min_lens_version` | `int` | `1` | Minimum `lens_version` required for audited files to count as `up_to_date` in `scan`, `status`, and `next`. Raising this invalidates older audits. |
| `max_open_issues` | `int` | `15` | Backpressure budget cap for `mallet issue budget-check` and `mallet next --mode issue-only`. |
| `default_ambition` | `"conservative" \| "standard" \| "high" \| "moonshot"` | `"standard"` | Base ambition tier preset. Legacy `"ambition"` key is also honored when `default_ambition` is absent. |
| `ambition_policy` | `object` | `{}` | Repo-wide overrides on top of `default_ambition`. Managed via `mallet ambition set`. |
| `path_policies` | `Record<glob, object>` | `{}` | Glob-keyed monorepo overlays (most-specific matching glob wins). Managed via `mallet ambition set-path` / `rm-path` and inspected with `mallet ambition explain --path <p>`. |
| `contract_dependencies` | `Record<glob, glob[]>` | `{}` | Opt-in dependency-aware audit invalidation: when any listed contract file's blob SHA changes, dependent files are reopened as `stale_dependency` in `scan`, `status`, and `next`. |
| `tracker` | `object` | `{"adapter": "auto"}` | Pure-planning ticket tracker settings (`adapter`, `create_cmd`, `default_labels`, `linear_team`, `jira_project`) used by `mallet plan`. |
| `ignore_patterns` | `string[]` | built-in list | Repo-relative globs excluded from scanning and profiling (combined with optional `.malletignore`). |

## Ambition Tier Presets

| Knob | `conservative` | `standard` | `high` | `moonshot` |
|---|---|---|---|---|
| `min_impact_tier` | `incremental` | `incremental` | `major` | `breakthrough` |
| `min_blast_radius` | `file` | `file` | `subsystem` | `repo` |
| `require_campaign` | `false` | `false` | `true` | `true` |
| `require_quantified_north_star` | `false` | `false` | `true` | `true` |
| `allow_breaking_refactor` | `false` | `false` | `true` | `true` |
| `allow_public_api_break` | `false` | `false` | `false` | `true` |
| `allow_schema_migration` | `false` | `false` | `true` | `true` |
| `allow_new_dependencies` | `false` | `false` | `true` | `true` |
| `max_files_per_pr` | `5` | `15` | `40` | `null` (unlimited) |
| `required_gates` | `["tests"]` | `["tests"]` | `["tests", "verify_lock"]` | `["tests", "verify_lock", "benchmark_delta"]` |
| `min_churn_90d` | `0` | `0` | `2` | `5` |
| `min_file_loc` | `0` | `0` | `100` | `300` |
| `plateau_escalation_after` | `3` | `3` | `2` | `1` |
| `max_consecutive_incremental` | `null` | `null` | `3` | `0` |
| `allow_greenfield` | `false` | `false` | `true` | `true` |
| `exploration_ratio` | `0.0` | `0.05` | `0.15` | `0.35` |
| `compounding_ratio` | `0.0` | `0.05` | `0.15` | `0.25` |

## Orthogonal Strategy Profiles (`--strategy`)

| Strategy | Prioritized Lenses | Autocritique AREA Boost |
|---|---|---|
| `balanced` | Uses tier preset | Unchanged |
| `speed` | `efficiency`, `ci-perf`, `query-perf`, `size-mem-grind`, `metric-grind` | CI/verification oracles → monolith decomposition → prior art |
| `hardening` | `security`, `reliability`, `bug-audit`, `fuzz-pbt`, `formal-verify`, `mutation-test` | Cross-lens blind spots → co-change contracts → verification oracles |
| `modernize` | `architecture`, `compat-audit`, `prior-art`, `efficiency` | Monolith decomposition → co-change contracts → prior art |
| `cost` | `finops-grind`, `ci-perf`, `efficiency`, `size-mem-grind` | CI/verification oracles → blind spots → prior art |

When `--strategy` (or `MALLET_STRATEGY`) is set on `mallet next` or any of the 6 loop/integration wrappers without `--lens`, `mallet` selects the strategy's preferred default lens automatically. Passing `--lens` explicitly always overrides that default.

## Monorepo Ownership, Detection & Operational Gates

- **`CODEOWNERS` Scoping (`--owner <@team>`)**: Repeatable `--owner` filters `mallet scan`, `mallet next`, `mallet autocritique`, and all 6 loop/integration wrappers (`MALLET_OWNER` env fallback) to matching `CODEOWNERS` paths.
- **Workspace & Local CI Detection**: `mallet autocritique` inspects `package.json`, `pnpm-workspace.yaml`, `Cargo.toml`, and `go.work` to list `workspace_packages` and scans repo scripts for `local_ci_entrypoints`.
- **Preflight & Reporting (`doctor` / `report`)**: `mallet doctor` validates Control Plane v2 `ambition_policy`, `contract_dependencies`, and `CODEOWNERS` rules. `mallet report` renders Control Plane v2 policy and Campaigns while redacting local home paths in Markdown and HTML outputs.
- **Strict Lock Enforcement**: `mallet verify-lock check-all --strict` fails closed with `EMPTY_LOCK_CONTRACT` whenever zero lockfiles exist in the target state directory.
- **Exploration Dial & Greenfield Discovery (`mallet greenfield`)**: `allow_greenfield` (strict `bool`) and `exploration_ratio` (float in `[0.0, 1.0]`) control periodic negative-space exploration in `mallet next`. When `allow_greenfield` is `true` and completed exploitation campaigns reach the cadence threshold, `mallet next` routes to `run_greenfield_discovery`. Use `mallet greenfield scan|propose|list|promote|reject` (guided by [`skills/mallet-greenfield/SKILL.md`](../skills/mallet-greenfield/SKILL.md)) to validate orthogonal 1-PR spikes or log rejected ideas as dead ends.
- **Meta-Compounding Acceleration (`compounding_ratio` & `mallet meta measure`)**: `compounding_ratio` (float in `[0.0, 1.0]`) sets the target share of second-order substrate upgrades. Run `mallet meta measure --repo .` (or `mallet next --lens compounding`) to compare recent vs. prior commit windows. It tracks 48h DORA `rework_rate_pct` and ranks `meta_leverage_opportunities` (see [`docs/learnings/compounding-and-meta-hillclimbing.md`](learnings/compounding-and-meta-hillclimbing.md)).

## Tracker Configuration (`tracker`)

Configure `tracker` in `.mallet/config.json` so `mallet plan detect|generate|publish` targets the repository's native issue tracker without editing code.

| Key | Type | Default | Description |
|---|---|---|---|
| `adapter` | `"auto" \| "github" \| "linear" \| "papertiger" \| "jira" \| "local-json" \| "custom"` | `"auto"` | Tracker adapter. `"auto"` detects `.papertiger/`, GitHub remotes (`gh`), Linear, or Jira, falling back to `"local-json"`. |
| `create_cmd` | `string \| string[] \| null` | `null` | Bring-your-own CLI command template used when `adapter` is `"custom"`. |
| `default_labels` | `string[]` | `[]` | Default labels attached to every published ticket. |
| `linear_team` | `string \| null` | `null` | Linear team key or ID used by the `linear` adapter and MCP `save_issue` payloads. |
| `jira_project` | `string \| null` | `null` | Jira project key used by the `jira` adapter. |

```json
{
  "tracker": {
    "adapter": "auto",
    "create_cmd": null,
    "default_labels": ["mallet", "tech-debt"],
    "linear_team": "ENG",
    "jira_project": "PLAT"
  }
}
```

## Eval Suites, Locked Splits & Extended MCP Bridge

- **7-Category Eval Matrix & Execution (`mallet eval run`)**: Register executable suites under `<state-dir>/evals/` covering all 7 categories (`mallet eval matrix`). Execute them directly with `mallet eval run [--suite ID...] [--all] [--category C] [--kind K] [--timeout N] [--record] [--format text|json]`.
- **Locked Holdout Splits**: Partition datasets with `mallet eval split --split-id <id>` and enforce zero train/val/test leakage with `mallet eval check-splits --split-id <id> --lock-test`. A split ID binds one partition: repeating the same inputs, seed, and ratios returns the original manifest without rewriting its lock or reuse history. Use a new split ID when any part of that partition changes. Mallet dogfoods this workflow across its own 7-category eval matrix and locked docs holdout split.
- **Extended MCP Bridge Tools**: `mallet-mcp` exposes 4 extended control-plane tools (`mallet_eval_matrix`, `mallet_eval_check_splits`, `mallet_plan_detect`, `mallet_golf_score`) via `tools/call` and `tools/list` when `include_extended=true`.
