#!/usr/bin/env bash
# Static check of the read-only tool allowlist (#115 AC3). No cluster needed.
#   check-allowlist.sh [--names] [file]   (file: manifests/tool-allowlist.yaml)
# Fails unless the file's one MCP authorization rule is exactly
#   action: Allow, matchExpressions: [mcp.tool.name in ["<tool>", …]]
# and no listed name starts with a write verb. A rule of any other shape (an `||`, a second
# expression, a Deny rule) fails too, so the list can't be widened around this check.
# --names prints the listed names, one per line (smoke compares tools/list with them).
set -euo pipefail
names_only=0
[[ "${1:-}" == --names ]] && { names_only=1; shift; }
f="${1:-$(dirname "$0")/manifests/tool-allowlist.yaml}"
WRITE='^(create|edit|update|delete|add|transition|manage|move|copy|archive|set|upload)'
die() { echo "check-allowlist: $f: $*" >&2; exit 1; }
[[ -r "$f" ]] || die "not readable"

# The file holds one rule: one `action:` and one `matchExpressions:` list with one item.
(($(grep -c 'matchExpressions:' "$f") == 1)) || die "needs exactly one matchExpressions list"
if (($(grep -cE '^[[:space:]]*action:' "$f") != 1)) || ! grep -qE '^[[:space:]]*action:[[:space:]]*Allow[[:space:]]*$' "$f"; then
  die "needs exactly one rule, with action: Allow"
fi
# The matchExpressions block: the lines after it that are indented deeper than it.
block="$(awk '/matchExpressions:/ { i = match($0, /[^ ]/); on = 1; next }
  on && /[^[:space:]]/ { if (match($0, /[^ ]/) <= i) exit; print }' "$f")"
expr="$(tr -d ' \t\n' <<<"$block")"
name='"[A-Za-z][A-Za-z0-9_]*"'
[[ "$expr" =~ ^-(\|-?)?mcp\.tool\.namein\[$name(,$name)*\]$ ]] ||
  die "the rule must be one expression: mcp.tool.name in [\"<tool>\", …]; got: $expr"

mapfile -t names < <(grep -oE '"[^"]*"' <<<"$block" | tr -d '"')
((${#names[@]})) || die "empty allowlist"
dups="$(printf '%s\n' "${names[@]}" | sort | uniq -d)"
[[ -z "$dups" ]] || die "listed twice: $dups"
bad="$(printf '%s\n' "${names[@]}" | grep -iE "$WRITE" || true)"
[[ -z "$bad" ]] || die "write tools in the read-only allowlist: $(tr '\n' ' ' <<<"$bad")"
if ((names_only)); then printf '%s\n' "${names[@]}"
else echo "check-allowlist: ${#names[@]} read tools, none starts with a write verb"; fi
