#!/usr/bin/env bash
# Which PRs Automerge (.github/workflows/automerge.yml) may merge: a head branch of this repo
# (not a fork's) named claude/<…> (Claude's work) or portal/<…> (the hub portal's forms, ADR 0029).
# Source scripts/lib/guarded.sh too (owner_hold uses it). Self-tested in scripts/tests/run.sh.
automerge_branch() {  # <branch> <is cross-repository: true|false>
  [[ "$2" == false && "$1" =~ ^(claude|portal)/[^/] ]]
}

# Changed paths (stdin, one per line) that can change an agent's answers: such a PR runs the
# golden sets (CI job `evals`) and Automerge requires that check too.
eval_gated() {
  grep -qE '^(platform/(catalog|([^/]+/)?(agentgateway|mcp-gateway))/|(platform|tenants/[^/]+)/([^/]+/)?[^/]+/mcp-server\.yaml$|tenants/[^/]+/((agents|workflows|evals)/|tools/[^/]+$|roles\.yaml$))'
}

# Why Automerge must leave a PR to the owner; prints nothing when it may merge. Changed paths on stdin.
# Guard runs from the PR's own workflow files, so its green proves nothing when the PR changes .github/:
# the owner merges those. Any other guarded path needs the label here too, whatever Guard says.
owner_hold() {  # <human-approved by the owner: true, or why not> <files the PR changes> <files listed>
  local files; files="$(cat)"
  if [[ -z "$files" || -z "$2" || "$2" != "$3" ]]; then echo "changed files not listed in full (${3:-0} of ${2:-?})"
  elif LC_ALL=C grep -qE '^"?\.github/' <<<"$files"; then echo "changes .github/: the owner merges it"
  elif [[ "$1" != true && -n "$(guarded_paths <<<"$files")" ]]; then echo "guarded paths without the owner's human-approved: $1"; fi
}

# The image workflows a merged PR's changed paths (stdin) must start: Automerge's merge triggers no
# `push` run. Covers each workflow's `on.push.paths` (scripts/tests/run.sh checks that).
image_workflows() {
  local files wf re; files="$(cat)"
  while read -r wf re; do
    grep -qE "$re" <<<"$files" && echo "$wf"
  done <<'EOF'
contoso-hr-image.yml ^tenants/contoso/systems/(contoso-hr/(app/|manifests/contoso-hr\.yaml$)|fake-contoso/hr/)
hub-portal-image.yml ^platform/experience/hub-portal/(app/|manifests/hub-portal\.yaml$)
penpot-mcp-image.yml ^tenants/contoso/tools/penpot-mcp/app/
web-search-image.yml ^platform/tools/web-search/(app/|manifests/web-search\.yaml$)
EOF
  return 0
}
