# ADR 0026: The hosted chat signs users in to realm contoso

**Status:** Accepted · 2026-11-19 (amends ADR 0018)

**Context:** Open WebUI trusted `X-Forwarded-Email` from oauth2-proxy (lab-admin), so the
gateway saw "Open WebUI", never the user, and `/mcp` rules and the OBO exchange couldn't apply.

**Decision:** Open WebUI signs the user in to realm `contoso` (native OIDC, confidential client
`open-webui`, PKCE) and calls `/mcp` with that user's access token (`system_oauth`).
oauth2-proxy (lab-admin + TOTP) stays as the gate in front. The trusted header is dropped:
v0.13.3 rejects a user whose email differs from it, so the two can't coexist.

**Consequences:** two logins on the phone. After the contoso session ends (SSO idle 30 min),
tool turns fail until the user signs in again; Open WebUI never falls back to a shared
credential. An explicit sign-out takes up to ~5 min (10 min token, refreshed at < 5 min left).
Models stay on listener `chat` with the static key.

**Enterprise:** a thin client carrying the user's Entra token to the gateway (Entra app
registration for the chat; Conditional Access as the outer gate).
