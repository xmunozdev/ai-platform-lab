# ADR 0025: MCP authorization in three levels, with OBO to our own server

**Status:** Accepted · 2026-11-18

**Context:** Phase 6 adds our own MCP server `contoso-hr` next to Rovo behind `/mcp`; users
carry a realm `contoso` token for `lab-gateway` (ADR 0024).

**Decision:** the gateway hides and blocks tools by role (CEL), exchanges the user's token
(RFC 8693, confidential Keycloak client) for one with `aud: contoso-hr`, and the server
validates it and filters rows. Rejected: passing the gateway token through (replayable), and
gateway-only authz with a network-trusting server.
- Roles: `employee` → Rovo read tools, `get_my_absences`; `manager`/`hr` →
  `get_team_absences`; `hr`/`finance` → `get_salary_bands`. Luis gets `manager`.
- `contoso-hr`: Python, official MCP SDK, PyJWT; GHCR image pinned by digest.
- Atlassian keeps its service token. `lab-mcp` is `FailOpen`.

**Consequences:** revocation lags ≤ 5 min (offline validation). A server outage shows as
missing tools, not an error. First image build pipeline (guarded workflow).

**Enterprise:** Entra app roles drive tool visibility at the MCP gateway; OBO mints a token per
downstream API, which validates its own audience. Never forward a token to an API it wasn't
issued for.
