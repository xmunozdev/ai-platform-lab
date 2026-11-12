# ADR 0002: agentgateway as the single gateway for models, MCP and A2A (no LiteLLM)

- **Status:** Accepted
- **Date:** 2026-11-01
- **Phase:** 2

## Context
Free model tiers are tiny and return 429s often. We need automatic failover across providers,
plus an MCP gateway with authorization and token exchange for later phases.

## Options considered
1. LiteLLM (models) + agentgateway (MCP): best free-tier pooling and spend UI; two gateways.
2. agentgateway only: priority-group failover, evicts backends on 5xx/429 (honors `Retry-After`)
   when a health policy is configured; also MCP federation, CEL authz, JWT validation,
   token exchange (RFC 8693, Entra OBO). One front door.

## Decision
Option 2. Fall back to LiteLLM behind agentgateway only if free-provider failover proves unreliable.

## Consequences
- Failover is **off by default**: we must configure a health policy (e.g.
  `response.code >= 500 || response.code == 429`). Update #107: a hung provider sends no
  response, so failover also needs a backend timeout and `!has(response.code) ||` in the condition.
- Docs examples are mostly Kubernetes mode → matches our k3s setup.
- Some features (e.g., gateway-issued OBO tokens with `act` claim) may be Enterprise-only; verify.

## Enterprise takeaway
Model and tool traffic converging on one control plane (like APIM AI Gateway handling LLM, MCP, A2A).
