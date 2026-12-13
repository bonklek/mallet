# Learnings: Ambition, Work Generation & Anti-Triviality (`Autocritique → Campaign → Impact Floor`)

Left to default file-by-file scanning, autonomous coding swarms reliably degenerate into **low-ROI nitpicking**. They rename variables, add redundant defensive checks, or squeeze 0.8% out of a cold helper function while a 10x architectural, algorithmic, or reliability win sits untouched. Raising agent ambition from 1% lint to 10x structural improvements requires **explicit zoom-out phases, persistent multi-step campaigns, and a hard anti-triviality floor**.

---

## Core Mechanism & Mental Model

### Why File-Level Autonomous Loops Collapse Into Marginal Nits
1. **Local-Scope Anchoring**: Handing a fresh-context worker a single file from `mallet scan` shrinks its hypothesis space to that file's AST. Cross-subsystem bottlenecks (wrong data representation, missing caching layer, serialized CI DAG, unverified protocol invariant) are invisible from inside one leaf module.
2. **Easy-Win Bias (Verification Path of Least Resistance)**: In a Ralph loop rewarded for "clean commit + passing tests," a trivial 5-line nit completes in 1 turn with near-zero risk. By contrast, a subsystem-wide improvement takes 4–6 coordinated PRs and requires real design thought. Without a structural floor, greedy agents gravitate toward the cheapest passing diff.
3. **Missing North-Star Continuity**: Without a durable multi-PR objective on disk, every fresh iteration starts from scratch and invents a disconnected micro-task instead of compounding toward a breakthrough outcome.

### The Three-Stage High-Ambition Loop

```
┌─────────────────────────────────────────────────────────────────────────┐
│ 1. ZOOM OUT: Autocritique (mallet-autocritique)                         │
│    AREAS-only strategic critic — forbids single-file nits; surfaces     │
│    3–5 structural AREAS (architecture, 10x perf, CI, security, FV).     │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ 2. SPECIFY: Campaign (mallet-campaign + mallet campaign init)           │
│    Turns one AREA into a measurable North Star + ordered, verifiable    │
│    milestones in .mallet/campaigns/<id>.json + major/breakthrough issues│
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ 3. EXECUTE & GATE: High-Ambition Routing + Impact Floor                 │
│    - mallet next --ambition high -> advance_campaign (or run_autocritique)
│    - mallet issue create/validate --min-impact major -> rejects nits    │
│      fail-closed with ISSUE_TOO_MARGINAL                                │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## Concrete Patterns Mallet Adopts

1. **Automated Strategic Profiling (`mallet autocritique` + `mallet-autocritique`)**:
   - Strictly separates **high-level opportunity discovery** from coding. `mallet autocritique --repo <target>` deterministically computes stack/monorepo/oracle detection, subsystem leverage rollups (LOC, 90d churn, monoliths ≥ 500 LOC, uncovered lenses), and single-pass git co-change coupling pairs. It emits 3–5 concrete candidate **AREAS** with ready-to-run `mallet campaign init` commands (also embedded as `details.strategic_dossier` inside `mallet next --ambition high|moonshot`).
2. **Persistent Multi-Step Campaigns (`mallet campaign`)**:
   - Stored atomically in `.mallet/campaigns/<campaign-id>.json` (schema: [campaign.schema.json](../../schemas/campaign.schema.json)) and surfaced in `mallet status`.
   - Captures `title`, `area`, measurable `north_star`, `impact_tier` (`breakthrough | major | incremental`), `blast_radius` (`repo | subsystem | file`), `lenses[]`, and `target_paths[]`. It also tracks ordered `milestones[]` (each with its own `lens`, executable `verify_cmd`, `issue_ref`, `status`, `pr_url`, and `outcome`).
   - Preserves **Ralph hygiene** without sacrificing ambition: the *campaign* is multi-PR and repo-wide, while each *milestone* remains a bounded, verifiable single-turn unit of work.
3. **4-Tier Mechanical Ambition Ladder, Strategy Profiles & Per-Path Overlays (`mallet ambition`)**:
   - Rather than a binary switch, Mallet compiles **4 ambition tiers** (`conservative | standard | high | moonshot`) and **5 orthogonal strategy profiles** (`balanced | speed | hardening | modernize | cost`). It combines them with **risk envelopes** (`allow_public_api_break`, `allow_schema_migration`, `allow_new_dependencies`, `max_files_per_pr`, `required_gates`) and **glob-keyed monorepo `path_policies`** into concrete mechanical gates (see [config-reference.md](../config-reference.md)):
     - **`require_quantified_north_star`**: `campaign init` fails closed with `NORTH_STAR_NOT_QUANTIFIED` if `--north-star` lacks a numeric, comparative, or zero-defect target.
     - **`min_impact_tier` & `min_blast_radius`**: enforced fail-closed across `campaign init` (`CAMPAIGN_IMPACT_TOO_LOW`, `CAMPAIGN_BLAST_RADIUS_TOO_NARROW`), `issue create`/`validate` (`ISSUE_TOO_MARGINAL`, `ISSUE_BLAST_RADIUS_TOO_NARROW`), `autocritique` AREA filtering, and `next` campaign/issue selection.
     - **`min_churn_90d` & `prioritize_lenses`**: skips cold `never_audited` files and reorders lens queues by tier and strategy.
     - **Anti-Drift Auto-Ratchet (`max_consecutive_incremental`)**: automatically forces `run_autocritique` after N consecutive file-level audits.
     - **`plateau_escalation_after`**: tightens `mallet experiment init` plateau thresholds (`2` in `high`, `1` in `moonshot`).
     - **`mallet ambition explain --path <p>`**: prints the exact provenance of every gate (`preset -> strategy -> repo_override -> path_overlay:<glob> -> cli_override`).
4. **Anti-Triviality Impact & Blast-Radius Floors**:
   - Issues carry `impact_tier` (`breakthrough | major | incremental`), `blast_radius` (`repo | subsystem | file`), `expected_reward`, and optional `campaign_id` ([hillclimb-task.schema.json](../../schemas/hillclimb-task.schema.json)).
   - `mallet issue create` and `mallet issue validate` inherit the effective path-aware `ambition_policy` floors (or explicit `--min-impact`), failing closed with `ISSUE_TOO_MARGINAL` or `ISSUE_BLAST_RADIUS_TOO_NARROW` on low-value nits.
   - `mallet issue list` ranks `breakthrough > major > incremental` alongside `P0 > P1 > P2` so high-reward work always drains first.

---

## Failure Modes & Guardrails

| Failure Mode | How It Manifests | Mallet Guardrail |
| :--- | :--- | :--- |
| **Local-scope anchoring (nitpick loops)** | Swarm files 15 single-file style or minor defensive-check PRs while ignoring a 10x subsystem bottleneck. | `default_ambition: "high"` (`mallet next --ambition high`) routes to `run_autocritique` + `advance_campaign`; `min_impact_tier: "major"` rejects marginal issues with `ISSUE_TOO_MARGINAL`. |
| **Impact-tier inflation (gaming labels)** | Agent stamps `impact_tier: "breakthrough"` on a 3-line typo fix to bypass `min_impact_tier`. | Require concrete `blast_radius` (`repo` / `subsystem`), falsifiable `expected_reward`, and executable `Verification Command` / `verify_cmd`; reject mismatched claims in independent verification / PR review. |
| **Unbounded mega-PRs (losing Ralph hygiene)** | Ambitious agent tries to rewrite 40 files in one context window and breaks the build. | Decompose every campaign AREA into 3–6 discrete, independently verifiable milestones (`mallet campaign add-milestone`), landing one clean PR per fresh-context turn. |
| **Zombie / abandoned campaigns** | A stalled campaign stays `active` forever, blocking `mallet next --ambition high` from rotating to fresh AREAS. | Surface active campaigns in `mallet status` and `mallet campaign list`; close finished or pivoted campaigns cleanly with `mallet campaign close --campaign-id <id> --status completed|abandoned --reason ...` and log `dead_ends[]` in `.mallet/research/`. |
| **Speculative architecture without proof** | Campaign pursues a grand rewrite that fails to move any real metric or user outcome. | Every campaign requires a falsifiable `north_star` metric/invariant and a locked verifier or end-to-end repro gate before closing as `completed`. |

---

## Mapping to Mallet Skills/CLI

- **Strategic Critic Skill**: [mallet-autocritique](../../skills/mallet-autocritique/SKILL.md) (AREAS-only strategic discovery).
- **Campaign Specifier Skill**: [mallet-campaign](../../skills/mallet-campaign/SKILL.md) (AREA → north star → verifiable milestones).
- **Onboarding & Multiplayer**: [mallet-bootstrap](../../skills/mallet-bootstrap/SKILL.md) and [mallet-multiplayer](../../skills/mallet-multiplayer/SKILL.md).
- **CLI Commands**:
  - `mallet init --detect --ambition high --repo <target>`
  - `mallet autocritique [--path PREFIX...] [--ambition TIER] [--strategy STRATEGY] --format json`
  - `mallet ambition show|explain|set|set-path|rm-path`
  - `mallet next --ambition high --strategy speed --format json` (`advance_campaign` / `run_autocritique`)
  - `mallet campaign init --campaign-id <id> --title <t> --area <a> --north-star <ns> --impact-tier major --blast-radius subsystem`
  - `mallet campaign add-milestone|update-milestone|status|list|close`
  - `mallet issue create --impact-tier major --blast-radius subsystem --expected-reward "..." --campaign-id <id> --min-impact major ...`
  - `mallet issue validate <issue-file> --min-impact major`
- **Companion Guides**: [config-reference.md](../config-reference.md), [token-roi-and-stopping.md](./token-roi-and-stopping.md), [ralph-mode.md](./ralph-mode.md), and [astra-persistent-mode.md](./astra-persistent-mode.md).
