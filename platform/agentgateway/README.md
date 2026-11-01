# agentgateway

**Phase:** 2, 5, 6 · **Status:** not started

The single front door for model, MCP and A2A traffic.

- Phase 2: model aliases (`coder`, `fast`, `judge`), priority-group failover, health policy evicting on 5xx/429.
- Phase 5: JWT validation (Keycloak issuer, audience, JWKS).
- Phase 6: MCP federation, CEL `mcpAuthorization` rules, token exchange (RFC 8693) to backend MCP servers.

**Enterprise mapping:** AI gateway + MCP gateway (PEP). See ADR 0002.

## Install
TODO (filled in during Phase 2, 5, 6, with pinned versions)

## Verify
TODO: exact commands + expected output

## Resources
Requests/limits: TODO
