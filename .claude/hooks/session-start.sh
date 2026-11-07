#!/usr/bin/env bash
# Make fresh cloud sessions ready for the throwaway cluster (ADR 0009). Laptop sessions skip it.
set -uo pipefail
cd "$CLAUDE_PROJECT_DIR" || exit 0
if [[ "${CLAUDE_CODE_REMOTE:-}" == "true" ]]; then
  ./scripts/install-tools.sh >&2 || echo "install-tools.sh failed; e2e will not run until fixed." >&2
fi
echo "AI Platform Lab: read CLAUDE.md first. Branch: $(git branch --show-current)."
