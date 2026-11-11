# ADR 0018: Open WebUI, not OpenCode, as the hosted chat

- **Status:** Accepted (supersedes the hosted-OpenCode part of ADR 0016)
- **Date:** 2026-11-11
- **Phase:** 3b

## Context
ADR 0016 planned OpenCode web as the phone chat, with shell and edit denied in its config.
The #81 spike showed that this denial covers only the model's tools. OpenCode 1.19.5's own server API
still runs commands for any logged-in client: `POST /session/{id}/shell`, local MCP servers via
`POST /mcp`, `/pty`, and `PATCH /config`. A coding agent is a shell by design.

## Options considered
1. OpenCode plus an nginx path denylist in front: works, but each upgrade can add a route around it.
2. Build our own chat: most UX learning, least platform learning; chat features are commodity.
3. An open-source chat UI: Open WebUI (one pod, SQLite) or LibreChat (stronger agents and MCP,
   but needs MongoDB). Chosen: Open WebUI, which fits the 8 GB VM.

## Decision
- Open WebUI (pinned, slim image) in `agents` is the hosted chat. Models: the `lab-gateway` aliases only (no Ollama).
  Web search: an in-cluster SearXNG, no key (the slim image refuses DuckDuckGo, #88); it is
  the only pod with internet egress. Code execution, plugins, direct connections, sharing,
  image generation, update checks and telemetry are off; env is the only config.
- Login stays at the edge: oauth2-proxy (Keycloak `lab-admin`, MFA, ADR 0016) sets
  `X-Forwarded-Email`, and Open WebUI trusts it. Its own login form and signup are off.
  A NetworkPolicy lets only oauth2-proxy reach Open WebUI, so nothing else can spoof the header.
  The admin is fixed: `owner@lab.xmunoz.dev`, created at first start, the owner's Keycloak email.
- History is kept in SQLite on a 1Gi local-path PVC. Fake data only, no backup.
- OpenCode stays the laptop coding agent (ADR 0017). The host `code.lab.xmunoz.dev`, the
  Keycloak client `opencode-web` and the #78 Secrets keep their names, so #78 isn't redone.

## Consequences
- Server-side Python (Tools, Functions) is off (`ENABLE_PLUGINS=false`) until Phase 6's MCP tools.
- Searches leave via SearXNG, untraced. **Exit:** search as an MCP tool behind agentgateway (P6).
- Phase 6 connects Open WebUI to the federated MCP endpoint. The user's token then has to reach
  the gateway: revisit Open WebUI's native OIDC (dropping or keeping oauth2-proxy) at that point.

## Enterprise takeaway
Don't host coding agents as a shared chat. Use (or buy) a chat UI as a thin, untrusted client:
the identity-aware edge logs the user in, and the AI gateway and MCP gateway authorize every call.
