# Mallet Research Findings Format (Remispec-Inspired)

`mallet` persists research findings, prior-art discoveries, and failed experiments under `.mallet/research/` inside the target repository. Every Mallet project treats research as a **reusable compounding asset**, never an ephemeral chat artifact. Agents **always run `research lookup` first, never duplicate active findings, and never retry a proven dead end**. Cross-link campaigns and issues to canonical `domain/slug` research IDs so later rounds build directly on prior findings.

See also: [research-claim.schema.json](../schemas/research-claim.schema.json), [mallet-prior-art](../skills/mallet-prior-art/SKILL.md), and [mallet.py](../tools/mallet.py).

---

## 1. Core Invariants

1. **One File Per Canonical Topic (Conflict-Free Sharded Writes + On-Demand Index)**: Each topic lives in one sharded JSON file at `.mallet/research/<domain>/<slug>.json`. It stays backwards-compatible with legacy flat `.mallet/research/*.json` files. `mallet research add` writes **only** `<domain>/<slug>.json` using atomic temp-file + `os.replace()` + `fcntl.flock` locking. Parallel PRs and shared `--state-dir` workers never suffer `INDEX.json` merge conflicts or last-writer-wins corruption. An optional deterministic `.mallet/research/INDEX.json` can be rebuilt on demand via `mallet research reindex`. Never create `topic-v2.json`, `topic-notes.json`, or per-agent scratch files.
2. **Canonical Topic ID (`domain/slug`) & `aliases[]`**:
   - Format: `^[a-z0-9-]+/[a-z0-9-]+$` (lowercase ASCII, hyphen-separated).
   - Examples: `perf/json-streaming-parser`, `concurrency/lockfree-ringbuffer`, `fv/raft-log-matching-inv`, `math/erdos-418-density-bound`.
   - `domain` groups findings by technical area (`perf`, `security`, `architecture`, `fv`, `math`, `reliability`, `a11y`, `prior-art`).
   - `slug` names the specific mechanism, hypothesis, or problem — never a PR number, date, or agent name.
   - `aliases[]` records synonym slugs or alternate terminology (e.g., `["http/stale-revalidation", "swr-cache"]`) so agents using different vocabulary still hit the same canonical entry during `mallet research lookup`.
3. **Append-Only `evidence[]`**: New measurements, citations, benchmark runs, or counterexamples are appended to `evidence[]`. Existing evidence entries are immutable once committed (never silently overwrite historical measurements).
4. **Explicit, Invalidatable `dead_ends[]`**: Every rejected hypothesis, failed optimization, or broken proof tactic MUST be recorded in `dead_ends[]`. Include `tested_at_commit` (commit SHA), `approach`, `failure_reason`, `invalidated_when` (e.g., `{"files_changed": ["src/ws/frame.rs"], "assumption": "MSRV < 1.80"}`), and `status` (`active | stale | revisited`). Swarms check `dead_ends[]` before trying any mutation so failed ideas are never blindly retried. Meanwhile, `mallet research check-stale` flags entries whose `invalidated_when` triggers have tripped so newly viable solutions are not permanently blocked.
5. **Explicit `supersedes` Pointers**: When a new topic replaces an older one (e.g., reframing at a higher abstraction), set `supersedes: ["<old-domain>/<old-slug>"]` on the new file. Transition the old file to `status: "superseded"` with `superseded_by: "<new-domain>/<new-slug>"`.

---

## 2. File Schema & Fields

Each file under `.mallet/research/` conforms to [research-claim.schema.json](../schemas/research-claim.schema.json):

```json
{
  "id": "perf/zero-copy-frame-decode",
  "title": "Zero-copy frame decoding for WebSocket ingress",
  "status": "active",
  "aliases": ["network/ws-zero-copy", "websocket/in-place-unmask"],
  "tags": ["websocket", "parsing", "allocations", "ingress"],
  "summary": "Replace per-frame Vec allocation with ring-buffer slice borrowing; cuts p99 ingress latency by 38%.",
  "claims": [
    "Frame header parsing does not require heap allocation when payload fits within the 64 KiB read buffer.",
    "Unmasking in-place via 8-byte XOR chunks is safe because the read buffer is exclusively owned by the connection task."
  ],
  "evidence": [
    {
      "timestamp": "2026-12-11T17:10:00Z",
      "source": "benchmark",
      "commit_sha": "a1b2c3d4e5f6",
      "detail": "cargo bench ws_decode: 142.3 us -> 88.1 us (-38.1%), 0 heap allocs/frame.",
      "artifact": "benches/ws_decode.rs"
    },
    {
      "timestamp": "2026-12-11T17:25:00Z",
      "source": "prior-art",
      "commit_sha": "a1b2c3d4e5f6",
      "detail": "fastwebsockets (denoland) uses 8-byte aligned XOR unmasking with fallback for unaligned tails.",
      "artifact": "https://github.com/denoland/fastwebsockets"
    }
  ],
  "dead_ends": [
    {
      "timestamp": "2026-12-11T16:40:00Z",
      "tested_at_commit": "9f8e7d6c5b4a",
      "approach": "SIMD AVX2 unmasking via unsafe intrinsics",
      "failure_reason": "Regressed p50 by +6% on typical <128B frames due to alignment setup overhead and broke aarch64 builds.",
      "invalidated_when": {
        "files_changed": ["src/ws/frame.rs", "Cargo.toml"],
        "assumption": "Typical frame payload < 128B or target_arch lacks portable std::simd"
      },
      "status": "active"
    }
  ],
  "supersedes": [],
  "superseded_by": null,
  "applied_in": []
}
```

### Field Reference

| Field | Type | Mutability | Description |
| :--- | :--- | :--- | :--- |
| `id` | `string` (`domain/slug`) | Immutable | Primary key; maps 1:1 to filename. |
| `title` | `string` | Editable | Concise human-readable title. |
| `status` | `enum` | Lifecycle | One of `active`, `superseded`, `rejected`, `applied`. |
| `aliases` | `string[]` | Append/Refine | Synonym slugs or alternate domain terms matched by `mallet research lookup` and `INDEX.json`. |
| `tags` | `string[]` | Append/Refine | Lowercase keywords used for overlap-based deduplication. |
| `summary` | `string` | Editable | Current synthesized conclusion (1–3 sentences). |
| `claims` | `string[]` | Editable | Falsifiable technical assertions backed by `evidence[]`. |
| `evidence[]` | `object[]` | **Append-only** | Timestamped observations (`benchmark`, `profile`, `prior-art`, `counterexample`, `proof`, `audit`). |
| `dead_ends[]` | `object[]` | **Append-only** | Failed approaches with `tested_at_commit`, `approach`, `failure_reason`, `invalidated_when` (`files_changed` / `assumption`), and `status` (`active \| stale \| revisited`). |
| `supersedes` | `string[]` | Append-only | Topic IDs that this entry replaces. |
| `superseded_by` | `string \| null` | Set on transition | Topic ID that replaced this entry (required when `status == "superseded"`). |
| `applied_in` | `string[]` | Append-only | Commit SHAs or PR URLs where this finding was shipped. |

---

## 3. Status Lifecycle

```
                ┌──────────────┐
      ┌────────►│   applied    │  (shipped in code; commit SHA in applied_in[])
      │         └──────────────┘
      │
┌─────┴──────┐  ┌──────────────┐
│   active   ├─►│  superseded  │  (replaced by newer topic; superseded_by set)
└─────┬──────┘  └──────────────┘
      │
      │         ┌──────────────┐
      └────────►│   rejected   │  (disproved; reason captured in dead_ends[])
                └──────────────┘
```

- **`active`**: Current working knowledge or actionable opportunity not yet fully applied.
- **`applied`**: Implemented and verified in the repository (`applied_in[]` must be non-empty). Still readable for future audits and dead-end avoidance.
- **`superseded`**: Replaced by a better-scoped or updated topic (`superseded_by` must reference an existing topic ID).
- **`rejected`**: Hypothesis disproved by profiling, counterexample, or verifier failure. Never delete rejected files — keeping them prevents future swarms from rediscovering and retrying the same bad idea.

---

## 4. Exact Deduplication Workflow

Every agent MUST run this exact protocol before creating or updating a research entry:

### Step 1: Mandatory Pre-Flight Lookup

Before researching or mutating code, query existing findings by keywords, tags, or domain:

```bash
python3 <mallet>/tools/mallet.py research lookup "<keywords or topic>" --repo .
```

The CLI scans sharded `.mallet/research/<domain>/<slug>.json` files (and legacy flat files) directly. Calling it with `""`, `"*"`, or `--all` lists all entries sorted by `updated_at` desc; otherwise it matches by:
1. Exact `id` match (`domain/slug`).
2. `aliases[]` match (cross-terminology semantic dedup).
3. Normalized `slug` / `title` token overlap.
4. `tags[]` intersection (Jaccard/overlap check).

To detect dead ends whose underlying files or age assumptions have changed, run:

```bash
python3 <mallet>/tools/mallet.py research check-stale --max-age-days 90 --repo .
```

`research check-stale` runs `git diff <tested_at_commit>..HEAD` against each `dead_ends[].invalidated_when.files_changed` list and checks age thresholds. It flags matching entries as `stale` so swarms can safely reconsider previously blocked approaches. To close the loop atomically without hand-editing JSON (preserving file locking and schema integrity), transition a dead end via:

```bash
python3 <mallet>/tools/mallet.py research update-dead-end <domain/slug> --index 0 --status revisited --note "Re-tested after MSRV bump" --repo .
```

Generate a deterministic `.mallet/research/INDEX.json` on demand with `python3 <mallet>/tools/mallet.py research reindex --repo .`. `research add` intentionally avoids touching `INDEX.json` to eliminate PR merge conflicts across concurrent workers.

### Step 2: Decision Tree

- **Match found (same underlying mechanism or question)**:
  - **DO NOT** create a new file.
  - Check `dead_ends[]` first. If your planned approach matches a logged dead end and the underlying constraint has not changed, **abort that approach** and pivot.
  - If you have new benchmark numbers, prior-art links, or counterexamples, **append** to `evidence[]` on the existing topic.
  - If your attempt failed, **append** to `dead_ends[]` with the commit SHA and concrete failure reason.
  - If you shipped the fix, transition `status` to `"applied"` and append the commit SHA to `applied_in[]`.
- **Related match found, but your finding invalidates or reframes it**:
  - Create the new canonical topic with `supersedes: ["<old-id>"]`.
  - Update the old topic to `status: "superseded"` and `superseded_by: "<new-id>"`.
- **No match found**:
  - Create a new topic via `mallet research add`:

```bash
python3 <mallet>/tools/mallet.py research add \
  --id "perf/zero-copy-frame-decode" \
  --title "Zero-copy frame decoding for WebSocket ingress" \
  --aliases "network/ws-zero-copy,websocket/in-place-unmask" \
  --tags "websocket,parsing,allocations" \
  --watch-files "src/ws/frame.rs" \
  --invalidated-when "Typical frame payload exceeds 128B or portable SIMD stabilizes" \
  --summary "Borrow slices from the 64 KiB read buffer instead of allocating per frame." \
  --repo .
```

Reference the resulting canonical `domain/slug` ID inside any campaign (`mallet campaign init`) or issue (`mallet issue create`) derived from the finding. Future rounds then inherit the full `evidence[]` and `dead_ends[]` chain without re-searching.

### Step 3: Commit With Provenance

Research updates travel in git alongside the PR or in a dedicated research/issue commit. Every future agent in every worktree sees the updated `evidence[]` and `dead_ends[]` automatically via `git pull`.

---

## 5. Anti-Patterns to Reject

| Anti-Pattern | Why It Breaks Swarms | Enforcement |
| :--- | :--- | :--- |
| Dumping findings into chat or ephemeral `/tmp` notes | Lost on the next fresh-context Ralph iteration. | Persist in `.mallet/research/` before ending any turn. |
| Creating `perf/cache-v2.json` alongside `perf/cache.json` | Splits `dead_ends[]` across files; agents retry failed approaches. | `mallet research lookup` + overlap check before `add`. |
| Logging `"didn't work"` in `dead_ends[]` | Next agent assumes it failed due to a typo and retries it. | Require `commit_sha`, exact `approach`, and quantitative/concrete `failure_reason`. |
| Deleting rejected research files | Erases negative knowledge; swarm loops infinitely on seductive bad ideas. | Transition `status` to `"rejected"`, never `rm`. |
| Unfalsifiable claims (`"code could be cleaner"`) | Unverifiable; encourages churn without measurable gain. | Every `claim` must tie to a metric, failing test, or formal invariant. |
