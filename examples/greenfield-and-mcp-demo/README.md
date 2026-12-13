# Greenfield Discovery & Native MCP Demo (`greenfield-and-mcp-demo`)

A zero-dependency sandbox demonstrating Mallet's orthogonal Greenfield Discovery engine and native JSON-RPC 2.0 MCP stdio server (`tools/mallet_mcp.py`) in `--state-dir` zero-pollution mode.

## What `run_demo.sh` Demonstrates

1. **Greenfield Negative-Space Scan**: Runs `mallet greenfield scan` on a minimal Python repo to discover absent orthogonal archetypes.
2. **Propose & Promote**: Proposes an `adversarial-simulation` opportunity and promotes it via `mallet greenfield promote` into a `breakthrough/repo` campaign.
3. **Propose & Reject**: Proposes an out-of-fit GUI wizard and rejects it via `mallet greenfield reject`, logging a dead end in `.mallet/research/`.
4. **Live MCP Stdio Handshake**: Speaks newline-delimited JSON-RPC 2.0 directly to `python3 tools/mallet_mcp.py`. Verifies `initialize`, `tools/list`, and `tools/call` for `mallet_greenfield_scan` and `mallet_status`.

## Run

```bash
./examples/greenfield-and-mcp-demo/run_demo.sh
```
