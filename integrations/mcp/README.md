# Mallet MCP Server (`mallet-mcp`)

Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server for Mallet. Connect Claude Code, Cursor, Codex, Antigravity, or Gemini CLI directly to Mallet's read, planning, and verification tools without shelling out.

## Client Configuration

Add one entry to your MCP client configuration (`.mcp.json`, `mcp.json`, or `~/.gemini/antigravity/mcp_config.json`):

```json
{
  "mcpServers": {
    "mallet": {
      "command": "mallet-mcp"
    }
  }
}
```

If you have not installed `mallet` with `pip install -e <mallet>`, point directly to the bundled stdio script:

```json
{
  "mcpServers": {
    "mallet": {
      "command": "python3",
      "args": ["/path/to/mallet/tools/mallet_mcp.py"]
    }
  }
}
```

For Zero-Pollution Mode, pass `state_dir` in tool arguments or set `MALLET_STATE_DIR` under `"env"`.

## Exposed Tools (26 Tools: Read, Plan, Verify, and State Mutation)

| Tool | Purpose | Key Parameters |
|---|---|---|
| `mallet_next` | Route the next bounded action under the active policy. | `repo`, `state_dir`, `lens`, `ambition`, `strategy`, `snapshot`, `paths`, `owners` |
| `mallet_autocritique` | Surface structural high-leverage AREAS and policy telemetry. | `repo`, `state_dir`, `ambition`, `strategy`, `snapshot`, `paths`, `owners`, `separate_test_coupling` |
| `mallet_greenfield_scan` | Scan repository negative space for orthogonal capability proposals. | `repo`, `state_dir`, `snapshot` |
| `mallet_status` | Inspect cross-lens coverage, research, locks, experiments, and issue budget. | `repo`, `state_dir`, `snapshot` |
| `mallet_doctor` | Verify Python, git, config schema, state integrity, and locks. | `repo`, `state_dir`, `strict_locks`, `required_locks` |
| `mallet_scan` | List unaudited, modified, or stale files for a lens. | `repo`, `state_dir`, `lens`, `snapshot`, `paths`, `limit` |
| `mallet_research_lookup` | Query shared `evidence[]` and active `dead_ends[]` entries. | `repo`, `state_dir`, `query`, `dead_ends_only` |
| `mallet_verify_lock_check_all` | Check every active SHA-256 verifier lockfile (fail-closed). | `repo`, `state_dir`, `strict`, `required_locks` |
| `mallet_record_audit` | Record audited file SHAs and emit `Mallet-*` commit trailers. | `repo`, `state_dir`, `lens`, `files`, `snapshot`, `summary`, `mode` |
| `mallet_campaign_status` | Return campaign progress summary and next pending milestone. | `repo`, `state_dir`, `campaign_id` |
| `mallet_campaign_update_milestone` | Update a campaign milestone status, outcome, and PR URL. | `repo`, `state_dir`, `campaign_id`, `index`, `status`, `outcome`, `pr_url` |
| `mallet_greenfield_propose` | Record a falsifiable greenfield proposal with spike and kill criteria. | `repo`, `state_dir`, `opportunity_id`, `title`, `archetype`, `why_absent`, `orthogonal_to`, `user_value_hypothesis`, `validation_spike`, `kill_criteria`, `target_lenses` |
| `mallet_meta_measure` | Measure second-order compounding acceleration, rework rate, and leverage opportunities. | `repo`, `state_dir`, `window_commits`, `rework_window_hours` |
| `mallet_meta_compare` | Compare counterfactual compounding windows across two git references. | `repo`, `state_dir`, `before_ref`, `after_ref`, `window_commits`, `rework_window_hours` |
| `mallet_graph_impact` | Compute reverse-dependency impact, impacted tests, and suggested contract rules. | `repo`, `state_dir`, `files`, `max_depth` |
| `mallet_graph_context` | Pack a minimal CoALA working-memory slice with 1-hop neighbors and episodic warnings. | `repo`, `state_dir`, `target`, `budget_lines` |
| `mallet_playbook_verify` | Verify one or all active procedural playbooks and composed prerequisites. | `repo`, `state_dir`, `playbook_id` |
| `mallet_verify_changed` | Run fast graph-impact-selected tests, matching playbooks, and verifier locks for changed files. | `repo`, `state_dir`, `files`, `base_ref`, `max_depth`, `dry_run` |
| `mallet_evolve_frontier` | Inspect the 3D Pareto frontier, promoted candidate, and headroom hint for an evolve archive. | `repo`, `state_dir`, `run_id` |
| `mallet_meta_allocate` | Compute 3-axis exploit/explore/compound portfolio allocation and S-curve jump protocol. | `repo`, `state_dir`, `ambition`, `strategy` |
| `mallet_resources_match` | Detect repository features and rank matching cross-domain exemplar resource packs. | `repo`, `state_dir` |
| `mallet_kickoff` | Run one-command repo onboarding (init, doctor, graph, resources, autocritique, portfolio, next). | `repo`, `state_dir`, `ambition`, `strategy`, `snapshot` |
| `mallet_pulse` | Compute a compact thin-orchestrator goal-loop pulse and spawn/retire recommendations. | `repo`, `state_dir`, `ambition`, `strategy`, `max_active_workers` |
| `mallet_roster_manage` | Manage the elastic worker roster (`list`, `register`, `heartbeat`, or `retire`). | `action`, `repo`, `state_dir`, `worker_id`, `role`, `objective_area`, `assigned_paths`, `made_progress`, `metric_delta`, `summary`, `reason`, `status` |
| `mallet_goal_manage` | Manage Goal Contracts (`status`, `set`, `check`, `step`, `close`, `template_list`, `template_apply`, `history`). | `action`, `repo`, `state_dir`, `goal_id`, `template_id`, `objective`, `criteria`, `max_cycles`, `max_stalled_cycles`, `advance_cycle`, `made_progress`, `timeout`, `limit`, `reason` |
| `mallet_dashboard` | Generate the interactive Mission Control HTML dashboard, Markdown summary, or JSON snapshot. | `repo`, `state_dir`, `output`, `ambition`, `strategy`, `format` |

## Execute registered eval suites

Call the extended `mallet_eval_run` tool with explicit suite IDs. It executes the
shell commands registered for those suites. Inspect commands and run only
suites authorized for this MCP client; the tool returns captured output tails. Use `record: true` to append outcomes to the private state log.

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"mallet_eval_run","arguments":{"repo":".","suite_ids":["eval-core"],"timeout_sec":120,"record":true}}}
```

An unsuccessful suite yields `passed: false` with per-suite return codes.
Invalid arguments return a tool error. List extended tools with
`include_extended: true`.

## Transport Notes

- Uses newline-delimited JSON-RPC 2.0 over stdin and stdout (`protocolVersion: "2024-11-05"`).
- Writes diagnostics to stderr only so stdout stays strictly protocol-clean.
- Returns structured `isError: true` responses on validation failures without crashing the server loop.
