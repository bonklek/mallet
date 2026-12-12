#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MALLET_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MALLET_CLI="$MALLET_ROOT/tools/mallet.py"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mallet-sec-mut-demo.XXXXXX")"
trap 'rm -rf "$TMP_ROOT"' EXIT

REPO_DIR="$TMP_ROOT/repo"
STATE_DIR="$TMP_ROOT/mallet-state"

echo "==> Creating isolated demo repo in $REPO_DIR"
mkdir -p "$REPO_DIR"
cp -R "$SCRIPT_DIR/src" "$SCRIPT_DIR/tests" "$REPO_DIR/"

git -C "$REPO_DIR" init -q
git -C "$REPO_DIR" config user.name "Mallet Demo"
git -C "$REPO_DIR" config user.email "demo@mallet.local"
git -C "$REPO_DIR" add .
git -C "$REPO_DIR" commit -q -m "Initial commit: file-serving & auth-token mini-service"

echo "==> Running baseline unit tests (happy paths pass)"
(cd "$REPO_DIR" && python3 -m unittest discover -s tests -v)

echo "==> 1. mallet init (zero-pollution --state-dir)"
python3 "$MALLET_CLI" init --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 2. mallet scan --lens security"
python3 "$MALLET_CLI" scan --lens security --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 3. mallet scan --lens mutation-test"
python3 "$MALLET_CLI" scan --lens mutation-test --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> 4. mallet research add (record threat model finding + dead_end)"
python3 "$MALLET_CLI" research add \
  --id "security/path-containment-and-token-timing" \
  --title "Static asset path containment and constant-time token validation" \
  --summary "resolve_asset_path permits ../../ traversal via os.path.join and verify_api_token uses == instead of hmac.compare_digest." \
  --tags security path-traversal timing-attack \
  --lens security \
  --evidence "resolve_asset_path('/srv/static', '../../etc/passwd') escapes /srv/static without raising ValueError." \
  --source "src/server.py" \
  --dead-end "Rejecting only literal '..' substrings via string check" \
  --reason "Bypassed by symlinks inside base_dir and absolute requested_path arguments passed to os.path.join; must use Path.resolve().is_relative_to()." \
  --watch-files src/server.py \
  --invalidated-when "resolve_asset_path switches to canonical Path.resolve().is_relative_to() containment" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 5. mallet issue create (file P0 security issue for src/server.py)"
python3 "$MALLET_CLI" issue create \
  --lens security \
  --priority P0 \
  --title "Fix path traversal in resolve_asset_path and timing leak in verify_api_token" \
  --scope src/server.py tests/test_server.py \
  --evidence "os.path.join allows ../../ and absolute path escapes; == leaks token prefix timing." \
  --acceptance "Use Path.resolve().is_relative_to(base.resolve()) and hmac.compare_digest with regression & boundary tests." \
  --verify-cmd "python3 -m unittest discover -s tests -v" \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 6. mallet record-audit (record provenance for security and mutation-test lenses)"
python3 "$MALLET_CLI" record-audit \
  --lens security \
  --files src/server.py \
  --summary "Identified path traversal in resolve_asset_path and non-constant-time == in verify_api_token; logged threat model & P0 issue." \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

python3 "$MALLET_CLI" record-audit \
  --lens mutation-test \
  --files tests/test_server.py \
  --summary "Identified surviving boundary mutant (>= to >) in is_rate_limited and missing negative auth/traversal tests." \
  --repo "$REPO_DIR" \
  --state-dir "$STATE_DIR"

echo "==> 7. mallet status (cross-lens coverage, research dead_ends, and open issues)"
python3 "$MALLET_CLI" status --repo "$REPO_DIR" --state-dir "$STATE_DIR"

echo "==> Verifying zero-pollution: target repo working tree must be clean"
DIRTY="$(git -C "$REPO_DIR" status --porcelain)"
if [ -n "$DIRTY" ]; then
  echo "ERROR: target repo was dirtied:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
echo "OK: target repo git status is completely clean."
