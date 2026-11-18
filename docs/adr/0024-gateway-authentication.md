# ADR 0024: Gateway authentication

**Status:** Accepted · 2026-11-17

**Context:** `lab-gateway` trusted the network. Open WebUI can only send a static key, and its
users are in realm `lab-admin`, not `contoso`.

**Decision:** listener `http`: Strict JWT, issuer `…/realms/contoso`, audience `lab-gateway`,
JWKS fetched in-cluster by the controller (ReferenceGrant in `identity`). Listener `chat`:
`apiKeyAuthentication` from Secret `lab-gateway-chat-key`, reachable only by Open WebUI.
Rejected: one JWT listener for all (needs a token broker), Permissive JWT (no boundary).

**Consequences:** the gateway depends on Keycloak; no JWKS → `http` fails closed. Key rotation
can 401 new tokens for up to 5 min. 60 s `exp` leeway. Smokes calling `http` mint Marta's token
(`platform/keycloak/contoso-token.sh`). Hosted chat has no per-user identity yet.

**Enterprise:** APIM `validate-jwt` against Entra for user APIs; a scoped key or managed
identity for a first-party app. Never a silent Permissive mode at the PEP.
