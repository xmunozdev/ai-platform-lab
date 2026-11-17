# ADR 0024: Gateway authentication: contoso JWT on `http`, a keyed `chat` listener

- **Status:** Accepted
- **Date:** 2026-11-17
- **Phase:** 5

## Context
`lab-gateway` trusted the network: any pod with the client label, and the laptop tunnel, could
call models and `/mcp`. Phase 5's goal is that identity comes from the token. Open WebUI can only
send a static key (OPENAI_API_KEYS), and its users sign in to realm `lab-admin`, not `contoso`.

## Options considered
1. JWT on the one listener for everyone, Open WebUI included: needs a token broker in front of
   Open WebUI or a service-account client in `contoso`; per-user identity is lost anyway.
2. JWT (Strict) on `http`; a second listener `chat` with a static key, reachable only by Open
   WebUI (NetworkPolicy). Two credentials, each where it fits.
3. Permissive JWT: tokens checked only when present; no real boundary.

## Decision
Option 2. `http`: issuer `https://auth.lab.xmunoz.dev/realms/contoso`, audience `lab-gateway`,
JWKS from Keycloak's Service in-cluster (the controller fetches it and pushes keys to the proxy;
ReferenceGrant in `identity`). `chat`: `apiKeyAuthentication` from Secret `lab-gateway-chat-key`.
Retry and timeout cover both listeners; tracing covers the Gateway.

## Consequences
- The gateway now depends on Keycloak (deps, Flux `dependsOn`). If the JWKS can't be fetched,
  `http` fails closed (401). A key rotation can 401 new tokens for up to 5 min (`cacheDuration`).
- v1.7.0 allows 60 s clock leeway on `exp`; the proxy drops the token before calling upstream.
- Every smoke that calls `http` mints Marta's token (`platform/keycloak/contoso-token.sh`).
- The controller's `lab.ai/keycloak-client` label admits it to all of Keycloak :8080 (admin API
  included), like the other clients; NetworkPolicies can't filter by path.
- Hosted chat has no per-user identity at the gateway yet: the key is a service credential.

## Enterprise takeaway
APIM `validate-jwt` against Entra's JWKS for user-facing APIs; a subscription key (or managed
identity) for a first-party app, scoped to that app by network and by key. Never a silent
Permissive mode at the policy enforcement point.
