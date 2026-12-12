#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-metric-grind-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"
RUN_ID="grind-demo"
LOCKFILE="$STATE_DIR/locks/${RUN_ID}.lock.json"
SAMPLES_JSON="$TMP_ROOT/samples.json"
BASELINE_JSON="$TMP_ROOT/baseline.json"
CANDIDATE_JSON="$TMP_ROOT/candidate.json"

echo "==> Creating isolated demo repo in $REPO_DIR"
mkdir -p "$REPO_DIR"
cp -R "$SCRIPT_DIR/src" "$SCRIPT_DIR/bench.py" "$SCRIPT_DIR/verifier.sh" "$REPO_DIR/"
chmod +x "$REPO_DIR/verifier.sh"

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: unoptimized text search kernel"

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet verify-lock create (lock verifier.sh & bench.py; allow only src/*.py)"
python3 "$MALLET_CLI" verify-lock create \
  --run-id "$RUN_ID" \
  --command "./verifier.sh --runs 5 --out $SAMPLES_JSON" \
  --metric-direction minimize \
  --allow-mutable "src/*.py" \
  --min-runs 5 \
  --min-effect-pct 2.0 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  verifier.sh bench.py

echo "==> 3. mallet verify-lock check (pre-edit verification)"
python3 "$MALLET_CLI" verify-lock check "$LOCKFILE" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 4. mallet experiment init"
python3 "$MALLET_CLI" experiment init \
  --run-id "$RUN_ID" \
  --metric query_batch_ms \
  --direction minimize \
  --plateau-threshold 3 \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 5. Running immutable verifier atomically on baseline via mallet verify-lock run"
python3 "$MALLET_CLI" verify-lock run "$LOCKFILE" --repo "$REPO_DIR"
cp "$SAMPLES_JSON" "$BASELINE_JSON"
BASELINE_MEDIAN="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["median_ms"])' "$BASELINE_JSON")"

echo "==> 6. Recording baseline in experiment ledger (median=${BASELINE_MEDIAN} ms)"
python3 "$MALLET_CLI" experiment record \
  --run-id "$RUN_ID" \
  --score "$BASELINE_MEDIAN" \
  --status keep \
  --hypothesis "Baseline linear scan re-tokenizing docs per query" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 7. Applying optimization to src/indexer.py (inverted index)"
cat <<'PYEOF' > "$REPO_DIR/src/indexer.py"
"""Optimized multi-term text search kernel using an inverted index."""

from __future__ import annotations

import re
from typing import Sequence

_WORD_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Extract lowercase alphanumeric tokens from ``text``."""
    return _WORD_RE.findall(text.lower())


def search_corpus(docs: Sequence[str], queries: Sequence[Sequence[str]]) -> list[list[int]]:
    """Build an inverted index once and intersect posting sets per query."""
    index: dict[str, set[int]] = {}
    for doc_id, doc in enumerate(docs):
        for tok in set(_WORD_RE.findall(doc.lower())):
            postings = index.get(tok)
            if postings is None:
                index[tok] = {doc_id}
            else:
                postings.add(doc_id)

    results: list[list[int]] = []
    for query in queries:
        if not query:
            results.append([])
            continue
        postings_list = [index.get(t.lower()) for t in query]
        if any(p is None for p in postings_list):
            results.append([])
            continue
        # Intersect starting from the smallest posting set
        postings_list.sort(key=len)  # type: ignore[arg-type]
        common = set(postings_list[0])  # type: ignore[arg-type]
        for p in postings_list[1:]:
            common.intersection_update(p)  # type: ignore[arg-type]
            if not common:
                break
        results.append(sorted(common))
    return results
PYEOF

git -C "$REPO_DIR" add src/indexer.py
git -C "$REPO_DIR" commit -q -m "Optimize search_corpus with inverted index"

echo "==> 8. Running immutable verifier atomically on candidate via mallet verify-lock run (pre/post lock + mutable allowlist check)"
python3 "$MALLET_CLI" verify-lock run "$LOCKFILE" --repo "$REPO_DIR"
cp "$SAMPLES_JSON" "$CANDIDATE_JSON"
CANDIDATE_MEDIAN="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["median_ms"])' "$CANDIDATE_JSON")"

echo "==> 10. mallet verify-lock compare (median+MAD+IQR statistical verdict)"
python3 "$MALLET_CLI" verify-lock compare \
  --baseline "$BASELINE_JSON" \
  --candidate "$CANDIDATE_JSON" \
  --min-runs 5 \
  --min-effect-pct 2.0 \
  --direction minimize

echo "==> 11. Recording winning candidate in experiment ledger (median=${CANDIDATE_MEDIAN} ms)"
python3 "$MALLET_CLI" experiment record \
  --run-id "$RUN_ID" \
  --score "$CANDIDATE_MEDIAN" \
  --status keep \
  --hypothesis "Build inverted index once and intersect smallest posting sets first" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 12. mallet experiment status & PR-ready markdown summary"
python3 "$MALLET_CLI" experiment status \
  --run-id "$RUN_ID" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" experiment summary \
  --run-id "$RUN_ID" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format markdown

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
