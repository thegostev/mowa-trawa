#!/usr/bin/env bash
# Thin wrapper: LAG-1200 voice spike. See voice_smoke.py for the rules and flags.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ ! -x "$REPO_ROOT/.venv/bin/python" ]]; then
    echo "voice_smoke: no .venv at $REPO_ROOT/.venv; run 'make setup' first." >&2
    exit 1
fi
exec "$REPO_ROOT/.venv/bin/python" "$REPO_ROOT/scripts/spike/voice_smoke.py" "$@"
