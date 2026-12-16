#!/usr/bin/env bash
# Run every test that applies to this system. Nothing here downloads a model or touches the mouse and keyboard.
set -euo pipefail
cd "$(dirname "$0")/.."

command -v uv >/dev/null || { echo "uv is needed: https://docs.astral.sh/uv/" >&2; exit 1; }

echo "== Engine"
(cd engine && uv run pytest -q)

echo "== Windows and Linux app (its tests run on every system)"
(cd desktop && uv run pytest -q)

if [ "$(uname)" = "Darwin" ]; then
  echo "== Mac app (build only)"
  swift build --package-path host 2>&1 | tail -1
fi

echo "All passed."
