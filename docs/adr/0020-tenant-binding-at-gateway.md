# ADR 0020: Tenant binding for SaaS MCP targets lives at the gateway

- **Status:** Accepted
- **Date:** 2026-11-13
- **Phase:** 4

## Context
Atlassian's remote Rovo MCP is multi-site: every tool needs a `cloudId`. An API token isn't
bound to a site, and the agent had no way to know it (#118 verify). Putting the id in prompts
or questions makes every agent author and user know a platform detail, and lets an agent reach
any site the token can see. A future agent-builder UI should only let makers pick connections.

## Options considered
1. Agent looks it up (`getAccessibleAtlassianResources`) each time: generic, but one extra step
   per question, and the model still chooses the site.
2. `cloudId` in the agent prompt: simple, but a tenant detail in every agent, in Git.
3. Gateway sets it: the tenant is connection config. A CEL guardrail on `tools/call`
   (agentgateway v1.7.0 `spec.backend.mcp.guardrails`) writes `arguments.cloudId` on each call.

## Decision
Option 3. The site comes from ConfigMap `atlassian-site` (non-secret), rendered into the gateway
policy at install. *Update (#139):* Flux substitutes it from ConfigMap `flux-system/lab-settings`,
the owner's one ConfigMap for values written into manifests (Flux reads only its own namespace).
The credential stays in Secret `atlassian-mcp`. The gateway **overwrites** the
client's value. Several sites later = one MCP target per site, each with its own credential and
tenant rule, with tool names prefixed per target.

## Consequences
- Agents and golden sets are tenant-agnostic. Switching site is a ConfigMap change plus deploy.
- One rule per connector, not per tool. New Atlassian tools are covered automatically.
- Couples the gateway to Rovo's argument name. The VM smoke does one real `tools/call` per deploy,
  so a rename, a token without scopes or a wrong site fails the deploy instead of passing silently.

## Enterprise takeaway
Split by sensitivity: credentials from a secret store (Key Vault → Secret), tenant ids from a
config store (App Configuration or per-environment GitOps values → ConfigMap). Agents carry
neither. It's the APIM named-values + policy pattern, and how agent builders expose
"connections" to makers.
