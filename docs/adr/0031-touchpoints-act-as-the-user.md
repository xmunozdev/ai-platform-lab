# ADR 0031: Both touchpoints act as the user

**Status:** Accepted · 2026-12-11 (amends ADRs 0018, 0024, 0026)

**Context:** OpenCode calls models and tools with the contoso user's token; the web chat called
models with a static key (the gateway saw "Open WebUI") behind a lab-admin gate, so tracing,
budgets and login differed per touchpoint. Open WebUI v0.13.3 can send the user's token on its
model connection (`auth_type: system_oauth`).

**Decision:** the web chat signs users in to realm `contoso` directly at `code.lab` (no
oauth2-proxy, no lab-admin) and calls models and `/mcp` on listener `http` with their token.
Its assistant prompt travels with the client (Open WebUI default model params, generated from
the catalog), as OpenCode's agents do. Rejected: the gateway adding the prompt per caller.

**Consequences:** one identity, trace and (per-user) budget across OpenCode and the web. Open
WebUI faces the internet behind the contoso login only: fake users without 2FA, accepted for
the lab (brute-force lockout stays). Listener `chat` remains for opted-in kagent agents.

**Enterprise:** one Entra app registration per client, both behind the same APIM policy
(`validate-jwt`, per-user token quota); Conditional Access adds MFA for real users.
