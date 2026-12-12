# Metric Grind Demo (`metric-grind-demo`)

A runnable Python scalar optimization target demonstrating Mallet's continuous metric-grinding workflow: immutable verifier locking, statistical median+MAD+IQR comparison, and persistent experiment ledger tracking.

## Structure

- `src/indexer.py` — An intentionally unoptimized text-indexing and multi-term query search kernel (`search_corpus`). The baseline re-tokenizes every document on every query ($O(|Q| \cdot |D| \cdot |T|)$).
- `bench.py` — Deterministic correctness + wall-clock latency harness (stdlib only). Verifies exact query results against an independent reference checksum and emits JSON samples for `mallet verify-lock compare`.
- `verifier.sh` — Executable immutable correctness+timing oracle wrapping `bench.py`.
- `run_demo.sh` — Copies the project into a temporary git repo, locks `verifier.sh` and `bench.py` via `mallet verify-lock create`, benchmarks the baseline, applies an inverted-index optimization to `src/indexer.py`, verifies lock integrity via `mallet verify-lock check`, compares distributions via `mallet verify-lock compare`, and records outcomes in `mallet experiment`.

## Run

```bash
./examples/metric-grind-demo/run_demo.sh
```
