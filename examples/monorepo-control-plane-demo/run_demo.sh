#!/usr/bin/env bash
set -euo pipefail

export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-monorepo-cp-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"

echo "==> Scaffolding synthetic 2-package monorepo in $REPO_DIR"
mkdir -p "$REPO_DIR/packages/core/src" "$REPO_DIR/packages/web/src" "$REPO_DIR/tools/ci" "$REPO_DIR/.github"

cat <<'JSONEOF' > "$REPO_DIR/package.json"
{
  "name": "acme-monorepo",
  "private": true,
  "workspaces": [
    "packages/*"
  ],
  "scripts": {
    "check": "python3 tools/ci/check.py"
  }
}
JSONEOF

cat <<'JSONEOF' > "$REPO_DIR/packages/core/package.json"
{
  "name": "@acme/core",
  "version": "1.0.0"
}
JSONEOF

cat <<'PYEOF' > "$REPO_DIR/packages/core/src/auth.py"
"""Core authentication & token verification module."""

from __future__ import annotations

import hmac


def verify_signature(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided, expected)
PYEOF

cat <<'JSONEOF' > "$REPO_DIR/packages/web/package.json"
{
  "name": "@acme/web",
  "version": "1.0.0"
}
JSONEOF

cat <<'JSEOF' > "$REPO_DIR/packages/web/src/app.js"
export function renderStatus(ok) {
  return ok ? "healthy" : "degraded";
}
JSEOF

cat <<'PYEOF' > "$REPO_DIR/tools/ci/check.py"
#!/usr/bin/env python3
"""Minimal CI verification script for the synthetic monorepo."""

import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
assert (root / "packages/core/src/auth.py").is_file()
assert (root / "packages/web/src/app.js").is_file()
print("CI CHECK OK")
sys.exit(0)
PYEOF
chmod +x "$REPO_DIR/tools/ci/check.py"

cat <<'EOF' > "$REPO_DIR/.github/CODEOWNERS"
/packages/core/ @team-core
/packages/web/ @team-web
/tools/ci/ @team-core
EOF

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: 2-package monorepo with CODEOWNERS and CI check"

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet autocritique --strategy hardening --format text"
AUTOCRITIQUE_TEXT="$(python3 "$MALLET_CLI" autocritique \
  --strategy hardening \
  --format text \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR")"
printf '%s\n' "$AUTOCRITIQUE_TEXT"

python3 - "$AUTOCRITIQUE_TEXT" <<'PYEOF'
import sys
out = sys.argv[1]
assert "packages/core" in out, f"Expected packages/core in autocritique output:\n{out}"
assert "packages/web" in out, f"Expected packages/web in autocritique output:\n{out}"
assert "tools/ci/check.py" in out, f"Expected tools/ci/check.py in autocritique output:\n{out}"
assert "mallet ambition set-path" in out, f"Expected ambition set-path hint in autocritique output:\n{out}"
print("OK: autocritique detected workspace packages, tools/ci/check.py, and ambition set-path recommendations.")
PYEOF

echo "==> 3. mallet ambition set-path \"packages/core/**\" --tier high"
python3 "$MALLET_CLI" ambition set-path "packages/core/**" \
  --tier high \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 4. mallet scan --owner @team-core --lens security (CODEOWNERS scoping)"
python3 "$MALLET_CLI" scan \
  --owner "@team-core" \
  --lens security \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

SCAN_JSON="$(python3 "$MALLET_CLI" scan \
  --owner "@team-core" \
  --lens security \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json)"

python3 - "$SCAN_JSON" <<'PYEOF'
import json, sys
data = json.loads(sys.argv[1])
paths = [item["path"] for item in data.get("files", [])]
assert any(p.startswith("packages/core/") for p in paths), f"Expected packages/core/ files, got {paths}"
assert not any(p.startswith("packages/web/") for p in paths), f"Unexpected @team-web file in @team-core scan: {paths}"
print(f"OK: --owner @team-core scoped strictly to {len(paths)} @team-core file(s): {paths}")
PYEOF

echo "==> 5. mallet verify-lock create & check-all --strict --require-lock (valid lock)"
python3 "$MALLET_CLI" verify-lock create \
  --run-id ci-guard \
  --command "python3 tools/ci/check.py" \
  --allow-mutable "packages/**" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  tools/ci/check.py

python3 "$MALLET_CLI" verify-lock check-all \
  --strict \
  --require-lock ci-guard \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 6. Verifying fail-closed rejection of an empty-contract lockfile (EMPTY_LOCK_CONTRACT)"
cat <<'JSONEOF' > "$STATE_DIR/locks/empty-bad.lock.json"
{
  "version": 1,
  "run_id": "empty-bad",
  "algorithm": "sha256",
  "files": {}
}
JSONEOF

set +e
EMPTY_CHECK_OUT="$(python3 "$MALLET_CLI" verify-lock check-all \
  --strict \
  --require-lock empty-bad \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" \
  --format json 2>&1)"
EMPTY_CHECK_RC=$?
set -e
if [ "$EMPTY_CHECK_RC" -eq 0 ]; then
  echo "ERROR: expected verify-lock check-all to reject empty-contract lockfile!" >&2
  exit 1
fi
python3 - "$EMPTY_CHECK_OUT" <<'PYEOF'
import sys
raw = sys.argv[1]
assert "EMPTY_LOCK_CONTRACT" in raw, f"Expected EMPTY_LOCK_CONTRACT in output, got:\n{raw}"
print("OK: verify-lock check-all rejected empty-contract lockfile with EMPTY_LOCK_CONTRACT.")
PYEOF

rm -f "$STATE_DIR/locks/empty-bad.lock.json"
python3 "$MALLET_CLI" verify-lock check-all \
  --strict \
  --require-lock ci-guard \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR" >/dev/null

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
