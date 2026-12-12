---
name: mallet-campaign
description: Convert a strategic AREA from mallet-autocritique into a tracked multi-step Mallet campaign with a measurable north star, ordered milestones, and high-impact issues passing min_impact_tier.
---

# Mallet Campaign Specifier (AREA → North-Star Milestones)

## 1. Trigger & Scope

- **Trigger**: Translating a high-leverage AREA from [`mallet-autocritique`](../mallet-autocritique/SKILL.md) into a structured, multi-milestone execution plan tracked in `.mallet/campaigns/`.
- **Archetype**: Strategic Work-Specification (Meta-Skill — bridges `mallet-autocritique` to concrete lens execution and `mallet-multiplayer`).
- **Scope**: Defining a measurable `north_star`, initializing a tracked campaign (`mallet campaign init`), decomposing it into 2–6 concrete milestones (`mallet campaign add-milestone`), and scaffolding `major` or `breakthrough` issues that pass the repository's `min_impact_tier` floor.
- **Reference**: [`docs/architecture.md`](../../docs/architecture.md), [`docs/learnings/ambition-and-work-generation.md`](../../docs/learnings/ambition-and-work-generation.md), [`schemas/campaign.schema.json`](../../schemas/campaign.schema.json).

## 2. Pre-flight

1. **Inspect active campaigns, open issues, and shared research** so you do not duplicate an in-flight campaign:
   ```bash
   python3 <mallet>/tools/mallet.py status --repo <target>
   python3 <mallet>/tools/mallet.py campaign list --repo <target>
   python3 <mallet>/tools/mallet.py issue list --repo <target>
   python3 <mallet>/tools/mallet.py research lookup "" --repo <target>
   ```
2. **Confirm the source AREA** has `subsystem` or `repo` blast radius and a quantifiable `major` or `breakthrough` expected reward.

## 3. Execution Loop

1. **Initialize the campaign** with a clear `north_star`, `impact_tier` (`breakthrough` or `major`), `blast_radius` (`repo` or `subsystem`), target lenses, and target paths:
   ```bash
   python3 <mallet>/tools/mallet.py campaign init ...
   ```
2. **Decompose into 2–6 ordered milestones** (each milestone must be completable in 1–2 Ralph fresh-context iterations and paired with an explicit lens and verification command):
   ```bash
   python3 <mallet>/tools/mallet.py campaign add-milestone ...
   ```
3. **Scaffold high-impact issues** (enforcing `--min-impact major` so marginal nits are rejected fail-closed with `ISSUE_TOO_MARGINAL`):
   ```bash
   python3 <mallet>/tools/mallet.py issue create \
     --lens <lens> \
     --title "<milestone title>" \
     --scope <files...> \
     --evidence "<baseline metric or architectural tension>" \
     --acceptance "<measurable milestone exit criterion>" \
     --verify-cmd "<exact verification command>" \
     --priority P0 \
     --impact-tier major \
     --blast-radius subsystem \
     --expected-reward "<quantified expected win>" \
     --campaign-id <campaign-id> \
     --min-impact major \
     --repo <target>
   ```
4. **Track milestone progress** across fresh-context iterations via `mallet next --ambition high` (which automatically emits `action: "advance_campaign"` while milestones remain `pending` or `in_progress`) and update milestones upon PR landing:
   ```bash
   python3 <mallet>/tools/mallet.py campaign update-milestone ...
   ```
5. **3-Tier Plateau Escalation** (if a campaign milestone stalls):
   - **Tier 1 (Prior-Art Research)**: Run [`mallet-prior-art`](../mallet-prior-art/SKILL.md) to unlock a stronger structural approach.
   - **Tier 2 (Island Branch)**: Fork an isolated branch to test an alternative milestone decomposition without discarding prior landed milestones.
   - **Tier 3 (Stop & Log Dead Ends)**: Close or pause the blocked campaign cleanly (`mallet campaign close`), log the blocker in `.mallet/research/` (`dead_ends[]`), and return to `mallet-autocritique` for the next AREA.

## 4. Verification Gate

A campaign is **ONLY** ready for execution when ALL of the following hold:
- **Valid Campaign Ledger**: `mallet campaign status` reports an `active` campaign conforming to [`schemas/campaign.schema.json`](../../schemas/campaign.schema.json) with a quantifiable `north_star` and ≥ 2 concrete milestones.
- **Anti-Triviality Impact Floor Passed**: Every scaffolded issue passes `mallet issue validate <issue-file> --min-impact major --repo <target>` (zero `ISSUE_TOO_MARGINAL` rejections).
- **Deterministic Routing**: `mallet next --ambition high --repo <target>` emits `action: "advance_campaign"` pointing at the first pending milestone.

## 5. Provenance & Multiplayer Exit

1. **Advance milestones via lens skills & [`mallet-multiplayer`](../mallet-multiplayer/SKILL.md)**, recording each landed PR with `mallet record-audit` + `Mallet-*` trailers and updating the campaign via `mallet campaign update-milestone`.
2. **Close the campaign when the north star is achieved**:
   ```bash
   python3 <mallet>/tools/mallet.py campaign close ...
   ```
3. **Log campaign outcomes and dead ends** in `.mallet/research/` via `mallet research add` before triggering the next [`mallet-autocritique`](../mallet-autocritique/SKILL.md) cycle.
