# ADR 0025: MCP authorization in three levels, with OBO to our own server

- **Status:** Accepted
- **Date:** 2026-11-18
- **Phase:** 6

## Context
Phase 6 adds our own MCP server, `contoso-hr`, next to Rovo behind `/mcp`. Users carry a realm
`contoso` token for `lab-gateway` (ADR 0024). We need to decide who decides what, which token
reaches the server, and how a second target changes availability.

## Options considered
1. Pass the user's gateway token through: simplest, but the server accepts a token not meant
   for it, and any server could replay it to the others.
2. Gateway-only authorization, server trusts the network: no token at the server, no data rules.
3. Three levels plus OBO: the gateway hides and blocks tools by role, exchanges the user's token
   (RFC 8693) for one with `aud: contoso-hr`, and the server validates it and filters rows.

## Decision
Option 3 (spec 2026-11-18, #23–#27):
- Roles: `employee` → Rovo read tools, `get_my_absences`; `manager` or `hr` → `get_team_absences`;
  `hr` or `finance` → `get_salary_bands`. Luis gets the new `manager` role.
- The gateway exchanges through a confidential Keycloak client; Atlassian keeps its service token.
- `contoso-hr` is our own image (Python, official MCP SDK, PyJWT) on GHCR, pinned by digest, and
  validates issuer, audience and signature itself.
- `lab-mcp` is `FailOpen`: one target down hides its tools, the others keep working.

## Consequences
- Revocation lags by the access token lifetime (≤ 5 min); offline validation, no introspection.
- A server outage shows up as missing tools, not as an error: watch it in traces.
- First image build pipeline in the repo (guarded workflow, owner-approved).

## Enterprise takeaway
Entra app roles drive tool visibility at the MCP gateway (APIM); OBO mints a token per
downstream API; each API validates its own audience and applies data rules. Never forward the
caller's token to a backend it wasn't issued for.
