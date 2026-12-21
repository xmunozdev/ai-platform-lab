#!/usr/bin/env bash
# Static check of the MCP tool rules. No cluster needed.
#   check-allowlist.sh [--names] [file]   (file: manifests/tool-allowlist.yaml)
# Fails unless the file's one MCP authorization policy is action: Allow and every one of its
# matchExpressions is exactly
#   mcp.tool.name in ["<tool>", …] && <who>
# where <who> is `has(jwt.groups) && jwt.groups.exists(g, g in ["<group>", …])`, or
# `has(jwt.realm_access) && jwt.realm_access.roles.exists(r, r in ["<role>", …])`, or both in parentheses joined by `||`,
# optionally followed by `&& !(jwt.azp in ["<agent>", …])` (hosted agents refused the tools) or
# `&& jwt.azp in ["<agent>", …]` (only those hosted agents may call them),
# and no listed tool starts with a write verb, except WRITE_OK's (platform/catalog/mcp.py WRITE_TOOLS: their
# branch is checked by the guardrail in tenant-binding.yaml), each only in a rule of its own kind that
# ends with `&& jwt.azp in [...]`. Any other shape (an `||`, a rule without roles, a
# Deny rule) fails too, so the rules can't be widened around this check.
# --names prints every listed tool, one per line (smoke compares tools/list with them).
set -euo pipefail
names_only=0
[[ "${1:-}" == --names ]] && { names_only=1; shift; }
f="${1:-$(dirname "$0")/manifests/tool-allowlist.yaml}"
WRITE='^(create|edit|update|delete|add|transition|manage|move|copy|archive|set|upload|merge|push|fork)'
WRITE_OK='^(create_branch|create_or_update_file|push_files|create_pull_request)$'
die() { echo "check-allowlist: $f: $*" >&2; exit 1; }
[[ -r "$f" ]] || die "not readable"

# The file holds one policy: one `action:` and one `matchExpressions:` list.
(($(grep -c 'matchExpressions:' "$f") == 1)) || die "needs exactly one matchExpressions list"
if (($(grep -cE '^[[:space:]]*action:' "$f") != 1)) || ! grep -qE '^[[:space:]]*action:[[:space:]]*Allow[[:space:]]*$' "$f"; then
  die "needs exactly one policy, with action: Allow"
fi
# The matchExpressions block: the lines after it that are indented deeper than it.
block="$(awk '/matchExpressions:/ { i = match($0, /[^ ]/); on = 1; next }
  on && /[^[:space:]]/ { if (match($0, /[^ ]/) <= i) exit; print }' "$f")"
expr="$(tr -d ' \t\n' <<<"$block")"
name='"[A-Za-z][A-Za-z0-9_]*"' role='"[a-z]+(-[a-z]+)*"'
grp="has\(jwt\.groups\)&&jwt\.groups\.exists\(g,gin\[$role(,$role)*\]\)"
rls="has\(jwt\.realm_access\)&&jwt\.realm_access\.roles\.exists\(r,rin\[$role(,$role)*\]\)"
rule="-(\|-?)?mcp\.tool\.namein\[$name(,$name)*\]&&($grp|$rls|\($grp\|\|$rls\))(&&(!\(jwt\.azpin\[$role(,$role)*\]\)|jwt\.azpin\[$role(,$role)*\]))?"
[[ "$expr" =~ ^($rule)+$ ]] ||
  die "each rule must be: mcp.tool.name in [\"<tool>\", …] && <groups and/or realm roles>; got: $expr"

mapfile -t names < <(grep -oE 'mcp\.tool\.namein\[[^]]*\]' <<<"$expr" | grep -oE '"[^"]*"' | tr -d '"')
((${#names[@]})) || die "empty allowlist"
dups="$(printf '%s\n' "${names[@]}" | sort | uniq -d)"
[[ -z "$dups" ]] || die "listed twice: $dups"
bad="$(printf '%s\n' "${names[@]}" | grep -iE "$WRITE" | grep -vE "$WRITE_OK" || true)"
[[ -z "$bad" ]] || die "write tools outside ADR 0037's four in the allowlist: $(tr '\n' ' ' <<<"$bad")"
# Each rule (split at its `- |-`) that names a WRITE_OK tool names only those and requires an agent.
while read -r one; do
  [[ -n "$one" ]] || continue
  mapfile -t ts < <(grep -oE 'mcp\.tool\.namein\[[^]]*\]' <<<"$one" | grep -oE '"[^"]*"' | tr -d '"')
  w="$(printf '%s\n' "${ts[@]}" | grep -cE "$WRITE_OK" || true)"
  ((w == 0)) && continue
  ((w == ${#ts[@]})) || die "a rule mixes write and read tools: ${ts[*]}"
  [[ "$one" =~ \&\&jwt\.azpin\[[^]]*\]$ ]] || die "write tools without an agent clause (jwt.azp in [...]): ${ts[*]}"
done <<<"${expr//-|-/$'\n'}"
if ((names_only)); then printf '%s\n' "${names[@]}"
else
  nw="$(printf '%s\n' "${names[@]}" | grep -cE "$WRITE_OK" || true)"
  echo "check-allowlist: $((${#names[@]} - nw)) read tools and $nw branch-guarded write tools, each behind a role"
fi
