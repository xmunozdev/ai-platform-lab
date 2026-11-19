# ADR 0018: Open WebUI, not OpenCode, as the hosted chat

**Status:** Accepted · 2026-11-11 (supersedes the hosted OpenCode in ADR 0016; login amended
by ADR 0026)

**Context:** OpenCode's server API runs shell commands, PTYs and local MCP servers for any
logged-in client, whatever its tool config. A coding agent is a shell by design.

**Decision:** Open WebUI (slim, SQLite, fits 8 GB; LibreChat needs MongoDB) in `agents`:
gateway aliases only, SearXNG web search, no code execution or plugins, env-only config. Login
stays at the edge: oauth2-proxy sets `X-Forwarded-Email`, and only it may reach Open WebUI.

**Consequences:** searches leave via SearXNG untraced until search is an MCP tool (Phase 6).
Phase 6 must get the user's token to the gateway (revisit Open WebUI native OIDC then).

**Enterprise:** don't host coding agents as a shared chat; the chat UI is a thin untrusted
client, the edge and gateways authorize.
