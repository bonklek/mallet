# Learnings: Ambition, Work Generation & Anti-Triviality (`Autocritique → Campaign → Impact Floor`)

Left to default file-by-file scanning, autonomous coding swarms reliably degenerate into **low-ROI nitpicking**: renaming variables, adding redundant defensive checks, or squeezing 0.8% out of a cold helper function while a 10x architectural, algorithmic, or reliability win sits untouched. Raising agent ambition from 1% lint to 10x structural improvements requires **explicit zoom-out phases, persistent multi-step campaigns, and a hard anti-triviality floor**.

---

## Core Mechanism & Mental Model

### Why File-Level Autonomous Loops Collapse Into Marginal Nits
1. **Local-Scope Anchoring**: Handing a fresh-context worker a single file from `mallet scan` shrinks its hypothesis space to that file's AST. Cross-subsystem bottlenecks (wrong data representation, missing caching layer, serialized CI DAG, unverified protocol invariant) are invisible from inside one leaf module.
2. **Easy-Win Bias (Verification Path of Least Resistance)**: In a Ralph loop rewarded for "clean commit + passing tests," a trivial 5-line nit completes in 1 turn with near-zero risk, whereas a subsystem-wide improvement takes 4–6 coordinated PRs and requires real design thought. Without a structural floor, greedy agents gravitate toward the cheapest passing diff.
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

1. **AREAS-Only Strategic Critique (`mallet-autocritique`)**:
   - Strictly separates **high-level opportunity discovery** from coding. When no active campaign exists, the agent zooms out across repository purpose, architecture, hottest subsystems, test/CI critical paths, and external prior art to propose 3–5 structural **AREAS** with 5x–10x leverage.
2. **Persistent Multi-Step Campaigns (`mallet campaign`)**:
   - Stored atomically in `.mallet/campaigns/<campaign-id>.json` (schema: [campaign.schema.json](../../schemas/campaign.schema.json)) and surfaced in `mallet status`.
   - Captures `title`, `area`, measurable `north_star`, `impact_tier` (`breakthrough | major | incremental`), `blast_radius` (`repo | subsystem | file`), `lenses[]`, `target_paths[]`, and ordered `milestones[]` (each with its own `lens`, executable `verify_cmd`, `issue_ref`, `status`, `pr_url`, and `outcome`).
   - Preserves **Ralph hygiene** without sacrificing ambition: the *campaign* is multi-PR and repo-wide, while each *milestone* remains a bounded, verifiable single-turn unit of work.
3. **High-Ambition Turn Routing (`mallet next --ambition high`)**:
   - Configurable repo-wide via `.mallet/config.json` (`default_ambition: "high"`) or per-invocation via `--ambition high`:
     - If an active campaign has a `pending` or `in_progress` milestone, `mallet next` emits `action: "advance_campaign"` with the exact milestone and `recommended_command` — prioritizing north-star execution over random file scanning.
     - If no active campaign and no `P0`/`breakthrough`/`major` claimable issue exists, `mallet next` emits `action: "run_autocritique"` pointing directly to [mallet-autocritique](../../skills/mallet-autocritique/SKILL.md) and `mallet campaign init`.
4. **Anti-Triviality Impact Floor (`min_impact_tier`)**:
   - Issues carry `impact_tier` (`breakthrough | major | incremental`), `blast_radius` (`repo | subsystem | file`), `expected_reward`, and optional `campaign_id` ([hillclimb-task.schema.json](../../schemas/hillclimb-task.schema.json)).
   - Setting `min_impact_tier: "major"` in `.mallet/config.json` (or passing `--min-impact major` to `mallet issue create` / `mallet issue validate`) fails closed with **`ISSUE_TOO_MARGINAL`** on any low-value nit, forcing the agent to consolidate or escalate into a structural AREA / `mallet campaign`.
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
  - `mallet next --ambition high --format json` (`advance_campaign` / `run_autocritique`)
  - `mallet campaign init --campaign-id <id> --title <t> --area <a> --north-star <ns> --impact-tier major --blast-radius subsystem`
  - `mallet campaign add-milestone|update-milestone|status|list|close`
  - `mallet issue create --impact-tier major --blast-radius subsystem --expected-reward "..." --campaign-id <id> --min-impact major ...`
  - `mallet issue validate <issue-file> --min-impact major`
- **Companion Guides**: [token-roi-and-stopping.md](./token-roi-and-stopping.md), [ralph-mode.md](./ralph-mode.md), and [astra-persistent-mode.md](./astra-persistent-mode.md).
