#!/usr/bin/env bash
# The guarded paths (ADRs 0023, 0047), the source of truth: a PR changing one waits for the owner's
# `human-approved`. .github/workflows/guard.yml reads this file from the PR's base, so a PR can't
# loosen it for itself. Self-tested in scripts/tests/run.sh.
#
# A component is at <root>/<name>/ or in a slice, <root>/<slice>/<name>/ (ADR 0049).
COMPONENT='(infra|platform|tenants/[^/]+)/([^/]+/)?[^/]+'
# Automation: CI; Renovate's config (it could merge its own PRs); Claude's config, instructions and the ADRs that define this gate; the deploy path;
# Flux, its cluster root and every component's Flux objects (applied as cluster-admin, never seen by
# policy.py); the checks and their exemptions; the owner's own login realm.
AUTOMATION='\.github/|renovate\.json"?$|\.claude/|CLAUDE\.md"?$|docs/adr/(0007|0023|0047)-|deploy/|platform/([^/]+/)?flux/|clusters/'
AUTOMATION+="|$COMPONENT/flux/"
AUTOMATION+='|scripts/(check\.sh|e2e\.sh|render\.sh|policy\.py|install-tools\.sh|lib/)|platform/([^/]+/)?keycloak/manifests/realms/lab-admin\.json"?$'
AUTOMATION+='|([^/]+/)*policy-exemptions"?$'
# Authorization: who may call what (roles, hosted agents' files with their `groups`, MCP servers and tools, the gateway's allowlist), who may
# connect (NetworkPolicies, the flows they may open, the cluster baseline), realm contoso, the guardrail rules.
AUTHORIZATION='tenants/[^/]+/(roles\.yaml"?$|tools/[^/]+$|agents/[^/]+\.yaml"?$)|infra/k3s/manifests/|docs/flows\.yaml"?$'
AUTHORIZATION+="|$COMPONENT/mcp-server\.yaml\"?\$"
AUTHORIZATION+="|$COMPONENT/manifests/network-policies\.yaml\"?\$"
AUTHORIZATION+='|platform/([^/]+/)?keycloak/manifests/realms/(contoso|agents)\.json"?$|platform/([^/]+/)?guardrails/manifests/rules\.yaml"?$'
AUTHORIZATION+='|platform/([^/]+/)?mcp-gateway/manifests/tool-allowlist\.yaml"?$'

# The guarded ones of the changed paths on stdin (one per line; git quotes an unusual name,
# hence the optional quotes; LC_ALL=C: grep drops a name that isn't valid UTF-8 otherwise).
# Not guarded: a tenant's agents/inventory.yaml (skills' owners, kagent agents: their tools reach the guarded allowlist);
# the e2e Flux overlays (`<component>/flux/e2e/`, they reach only the throwaway cluster),
# except what only looks like one: component flux's own e2e/ in slice delivery, a flux/e2e/ inside a
# component's manifests/ or flux/, a policy-exemptions file.
guarded_paths() { paths_in "$AUTOMATION|$AUTHORIZATION"; }

# The authorization ones of them: a PR changing one runs the smoke of the components it changes
# (.github/workflows/ci.yml); any other PR deploys without smoke.
authorization_paths() { paths_in "$AUTHORIZATION"; }

paths_in() { # <regex>
  LC_ALL=C grep -E "^\"?($1)" |
    LC_ALL=C sed -E "\\#^\"?tenants/[^/]+/agents/inventory\.yaml\"?\$#d; /^platform\/delivery\/flux\//b; \\#/(flux|manifests)/(.*/)?flux/e2e/#b; /policy-exemptions$/b; \\#^$COMPONENT/flux/e2e/#d" || true
}
