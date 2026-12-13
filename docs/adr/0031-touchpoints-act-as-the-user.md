# ADR 0031: Both touchpoints act as the user

**Status:** Accepted · 2026-12-11 (amends ADRs 0018, 0024, 0026) · amended 2026-12-13 (the web
chat calls the hosted agent, ADR 0032)

**Context:** OpenCode calls models and tools with the contoso user's token; the web chat called
models with a static key (the gateway saw "Open WebUI") behind a lab-admin gate, so tracing,
budgets and login differed per touchpoint. Open WebUI v0.13.3 can send the user's token on its
model connection (`auth_type: system_oauth`).

**Decision:** the web chat signs users in to realm `contoso` directly at `code.lab` (no
oauth2-proxy, no lab-admin) and calls models on listener `web` with their token. `web` admits
only client `open-webui` tokens and adds no prompt. Its default model is the hosted
`contoso-assistant` (ADR 0032), which holds the prompt server-side and calls `/mcp` as the
user; Open WebUI has no tool server and no network path to `/mcp`.

**Consequences:** one identity and trace across OpenCode and the web. Open
WebUI faces the internet behind the contoso login only: fake users without 2FA, accepted for
the lab (brute-force lockout stays). Listener `chat` remains for opted-in kagent agents.

**Enterprise:** one Entra app registration per client, both behind the same APIM policy
(`validate-jwt`, per-user token quota); Conditional Access adds MFA for real users.
