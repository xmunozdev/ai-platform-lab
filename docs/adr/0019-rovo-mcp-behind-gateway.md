# ADR 0019: Rovo MCP behind the gateway with a read-only service token

**Status:** Accepted · 2026-11-12

**Context:** direct OAuth from OpenCode would leave a token on the laptop, untraced and
uncontrolled. At work people sign in once and the platform reaches the SaaS.

**Decision:** Rovo MCP federated behind `lab-gateway` `/mcp`; the gateway injects a read-only
scoped API token (Secret). Read-only is layered: gateway CEL allowlist (the control), token
scopes, Atlassian admin toggles, agent file. Fake data seeded with a separate 1-day write token.

**Consequences:** every caller acts as the owner's account until per-user identity and token
exchange (Phases 5–6). MCP calls traced, metadata only. Token rotates every 90 days (owner).

**Enterprise:** connectors are platform-held least-privilege service credentials behind one MCP
gateway; shared identity is the honest interim before per-user OBO.
