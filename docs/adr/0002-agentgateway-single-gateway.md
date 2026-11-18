# ADR 0002: agentgateway as the single gateway for models, MCP and A2A

**Status:** Accepted · 2026-11-01

**Context:** free tiers 429 often → need cross-provider failover; later an MCP gateway with
authz and token exchange.

**Decision:** agentgateway only (failover, MCP federation, CEL, JWT, RFC 8693). Rejected
LiteLLM + agentgateway (two gateways). LiteLLM behind it only if failover proves unreliable.

**Consequences:** failover is off by default: needs a health policy, a backend timeout and
`!has(response.code)`. Some features (gateway-issued OBO with `act`) may be Enterprise-only.

**Enterprise:** model and tool traffic on one control plane (APIM AI Gateway).
