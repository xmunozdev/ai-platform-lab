# ADR 0019: Atlassian Rovo MCP behind the gateway with a read-only service token

- **Status:** Accepted (changes the Phase 4 plan: no direct OAuth from OpenCode)
- **Date:** 2026-11-12
- **Phase:** 4 (identity per user arrives in 5–6)

## Context
Phase 4 planned OpenCode → Rovo MCP directly with Atlassian OAuth in the browser. Employees
don't do a per-tool OAuth dance at work. They sign in once, and the platform reaches the SaaS.
A direct connection also leaves a credential on the laptop and the tool calls untraced.

## Options considered
1. Direct OAuth from OpenCode: fast to build, but a per-user token cache on the laptop, no
   platform control, untraced.
2. Rovo MCP federated behind `lab-gateway` at `/mcp`, with a read-only scoped API token as a
   Kubernetes Secret that the gateway injects. Clients hold nothing.

## Decision
Option 2. Read-only is enforced in four places:
- the gateway allowlist of read tools (CEL on `mcp.tool.name`), which is the control;
- the token's read-only scopes;
- Atlassian admin toggles for the write tool groups, if the Free plan offers them;
- the agent file, as convenience.

Fake data is seeded by the owner with a separate write token that expires after one day.

## Consequences
- Every caller acts as the token's account (the owner) until per-user identity (Phase 5) and
  token exchange (Phase 6). "My tickets" means the owner's tickets.
- MCP calls are traced at the gateway, metadata only (ADR 0014).
- Pulls the remote-server half of #24 into Phase 4; tool names must stay stable when Phase 6
  adds contoso-hr.
- The token expires after 90 days; rotating it is an owner step.

## Enterprise takeaway
Connectors are platform-held service credentials (Key Vault / managed identity behind APIM),
scoped to the least privilege, behind one MCP gateway. Per-user OBO comes when the SaaS
supports it. A shared service identity is the honest interim, and it's documented as such.
