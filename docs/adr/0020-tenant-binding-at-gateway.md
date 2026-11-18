# ADR 0020: Tenant binding for SaaS MCP targets lives at the gateway

**Status:** Accepted · 2026-11-13

**Context:** Rovo tools need a `cloudId`; the token isn't bound to a site and agents shouldn't
know or choose it.

**Decision:** a CEL guardrail on `tools/call` overwrites `arguments.cloudId` from ConfigMap
`flux-system/lab-settings` (Flux substitution) and hides it from schemas. Credential stays in
Secret `atlassian-mcp`. More sites later = one MCP target per site with its own credential.

**Consequences:** agents and golden sets are tenant-agnostic; switching site = ConfigMap change.
Couples the gateway to Rovo's argument name.

**Enterprise:** credentials from a secret store, tenant ids from config (APIM named values +
policy); makers pick "connections", never ids.
