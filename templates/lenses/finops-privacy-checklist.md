# FinOps & Privacy Audit Checklist (`finops-grind` / `privacy-audit`)

Shared reference matrix for cost-efficiency grinding (`mallet-finops-grind`) and PII/privacy boundary auditing (`mallet-privacy-audit`).

---

## Part A — FinOps Unit-Cost Attribution & Guardrails (`finops-grind`)

### 1. Define & Lock the Unit-Cost Metric

- [ ] Express cost per meaningful business/engineering unit (e.g., `usd_per_1k_requests`, `tokens_per_task`, `ci_seconds_per_pr`, `gb_egress_per_job`), never raw unnormalized spend.
- [ ] Lock the pricing table / cost model and workload fixture via `mallet verify-lock create` so cost reductions cannot be gamed by shrinking the workload or altering unit prices.

### 2. Cost-Reduction Levers & Quality Guardrails

| Cost Driver | Candidate Optimization | Mandatory Non-Regression Guardrail |
| --- | --- | --- |
| LLM / AI API tokens | Prompt compaction, prefix caching, model tiering, batch API | Held-out eval accuracy / pass rate stays ≥ baseline |
| Compute / CI minutes | Incremental caching, test sharding, right-sizing, early-fail | Zero skipped security/regression tests |
| Storage / Logs / Metrics | Retention tiers, cardinality caps, sampling, compression | Compliance retention floor & incident debuggability preserved |
| Network / Egress | Regional colocation, CDN caching, payload compression | p95 latency & error rate stay within SLA |

- [ ] Compare baseline vs. candidate with `mallet verify-lock compare` and record in `mallet experiment record`.

---

## Part B — Privacy & PII Boundary Audit Matrix (`privacy-audit`)

### 1. PII Inventory & Sink Tracing

Trace every sensitive field (`email`, `phone`, `ssn`, `ip_address`, `auth_token`, `session_id`, `dob`, `geo`, `device_id`, `free_text_pii`) across all egress sinks:

| Sink / Boundary | Audit Question | Pass Criteria |
| --- | --- | --- |
| Application logs & exception traces | Are request bodies, headers (`Authorization`, `Cookie`), or user structs interpolated raw? | Allowlisted structured fields only; automated redaction verified by unit test |
| Analytics & telemetry events | Are raw emails, IPs, or user-generated text sent to third-party trackers? | Pseudonymized/hashed IDs only; gated by user consent state |
| Caches, queues & temp files | Does PII persist unencrypted or without TTL in Redis, S3, or `/tmp`? | Bounded TTL, encryption at rest, no cross-tenant cache key leakage |
| LLM / external API prompts | Is customer PII forwarded to external endpoints without redaction/DPA? | Redaction/scrubbing middleware enforced before egress |
| Database retention & deletion | Does user deletion (GDPR/CCPA "right to erasure") cascade or anonymize across all tables, backups, and search indexes? | Verified end-to-end deletion test leaves zero orphaned PII |
| Cookies & consent | Are non-essential cookies/trackers blocked before explicit opt-in? | Default-deny prior to consent; `HttpOnly`, `Secure`, `SameSite` on session cookies |

### 2. Provenance & Exit

- [ ] File high-severity leaks via `mallet issue create --lens privacy-audit --priority P0` (without embedding real production PII in issue text!).
- [ ] Emit `Mallet-*` trailers via `mallet record-audit --lens privacy-audit` or `mallet record-audit --lens finops-grind`.
