# Threat Model Starter (`mallet-security`)

Copy and fill this template before running a `security` audit, and persist its canonical summary in `.mallet/research/` via `mallet research add --id security/threat-model ...`.

## 1. Protected Assets
- **Secrets & Credentials**: (e.g., API keys, signing keys, session tokens, DB credentials)
- **Integrity-Critical Data**: (e.g., billing ledger, RBAC policy, audit logs, build artifacts)
- **Availability-Critical Paths**: (e.g., public ingestion endpoint, auth service, worker queue)

## 2. Trust Boundaries & Untrusted Input Surfaces
| Boundary / Entrypoint | File(s) | Untrusted Input | Expected Validation / Authz Invariant |
|---|---|---|---|
| HTTP API / RPC | `src/api/...` | Headers, query, JSON body | Authenticated principal + tenant isolation |
| File / Archive Parser | `src/parser/...` | Uploaded bytes / paths | Canonical path containment + bounded memory |
| Subprocess / Shell / SQL | `src/exec/...` | User-supplied identifiers | Parameterized args (never shell interpolation) |
| Outbound HTTP / Webhooks | `src/net/...` | User-configured URLs | SSRF allowlist + block private IP ranges |

## 3. Attacker Capabilities (In-Scope vs. Out-of-Scope)
- **In-Scope**: (e.g., unauthenticated remote caller, authenticated low-privilege tenant, malicious file upload)
- **Out-of-Scope / Accepted Risks**: (e.g., local root compromise, physical access)

## 4. PoC Verification Command
```bash
# Command that runs local, self-contained security regression tests:
<insert test command>
```
