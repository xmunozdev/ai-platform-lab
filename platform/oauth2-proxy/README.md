# oauth2-proxy

**Phase:** 3b · **Status:** built (#82)

The login in front of the hosted chat (ADRs 0016, 0018). `https://code.lab.xmunoz.dev` goes from
`public-gateway` to oauth2-proxy in `agents`. oauth2-proxy runs the OIDC code flow with PKCE
against Keycloak realm `lab-admin` (password + TOTP). Only logged-in requests reach Open WebUI,
and they carry `X-Forwarded-Email` from the session. agentgateway v1.7.0 has no browser-login
policy in Kubernetes mode (its CRD has only `jwtAuthentication`, `basicAuthentication`,
`apiKeyAuthentication` and `extAuth`), so oauth2-proxy runs the login.

**Enterprise mapping:** Phase 2 security, the identity-aware public edge (`docs/architecture.md`
§4): Entra Application Proxy, or Front Door / App Gateway with Entra login (Easy Auth). The app
behind it trusts a header that only the proxy can set, and the network decides who can connect
(here, NetworkPolicies).

## How it works

- **Image** `quay.io/oauth2-proxy/oauth2-proxy:v7.15.6` (digest-pinned; distroless, uid 65532).
  Docs: [keycloak-oidc provider](https://oauth2-proxy.github.io/oauth2-proxy/configuration/providers/keycloak_oidc)
  and [flags](https://oauth2-proxy.github.io/oauth2-proxy/configuration/overview) (7.15.x). The
  flags were also checked against the pinned image's `--help`.
- **Provider:** `keycloak-oidc`, client `opencode-web` (the realm file in `platform/keycloak`),
  issuer `https://auth.lab.xmunoz.dev/realms/lab-admin`, `--code-challenge-method=S256`.
  - Keycloak checks the PKCE verifier whenever a challenge was sent, but the client doesn't
    require one (no `pkce.code.challenge.method`). Requiring it is a realm change (follow-up).
  - The provider decodes the access token without checking it and checks the ID token's `aud`
    (`opencode-web`), so the realm needs no audience mapper.
- **No hairpin (AC5):** `--skip-oidc-discovery`.
  - The browser goes to the public `--login-url`.
  - `--redeem-url` and `--oidc-jwks-url` are on `keycloak.identity.svc:8080`.
  - The ID token's issuer is still checked against the public URL.
  - oauth2-proxy has no network path to the public entry at all.
- **Session (AC1):** an encrypted cookie `_oauth2_proxy` (split into `_0`, `_1` when large), set
  `Secure`, `HttpOnly`, `SameSite=Lax`, `Domain=code.lab.xmunoz.dev`, `--cookie-expire=12h`.
  - A session ends when its access token expires (Keycloak: 5 min) unless refreshed, so
    `--cookie-refresh=4m` refreshes it in the background.
  - Each refresh re-saves the cookie, so its 12 h `Expires` moves forward. The hard cap is
    Keycloak's SSO limits: idle 30 min, max 10 h. Those are Keycloak defaults, not pinned in the
    realm file yet (follow-up).
  - Logout from Keycloak is out of scope.
- **Headers (AC2):** `--pass-user-headers` sets `X-Forwarded-User`, `-Email`,
  `-Preferred-Username` and `-Groups` from the session. `--skip-auth-strip-headers` deletes a
  client's copies of them first.
  - No token or basic auth goes upstream, so Open WebUI's own `Authorization: Bearer` passes
    through.
  - Open WebUI reads only `X-Forwarded-Email` (`platform/open-webui`).
- **No session (AC3):** `/` and other pages answer 302 to Keycloak with no button page
  (`--skip-provider-button`). `/api/*` and `/ws/*` answer 401 `{}` (`--api-route`).
- **Route:** HTTPRoute `public-gateway-code` in `platform` (ships here, `manifests/route.yaml`),
  `code.lab.xmunoz.dev`, every path, to Service `oauth2-proxy:4180`. A ReferenceGrant in `agents`
  allows that one Service (ADR 0015).
  - The route sets `X-Forwarded-Proto`/`-Host` and drops a client's `X-Forwarded-For`, `-Prefix`
    and `-Uri`.
  - oauth2-proxy trusts `X-Forwarded-*` only from the pod CIDR (`--trusted-proxy-ip`).
- **Who can log in:** any user of realm `lab-admin` with a verified email (only the owner
  exists). Open WebUI makes `owner@lab.xmunoz.dev` admin and any other email `pending`, so your
  Keycloak user needs that email with *Email verified* on (#84).

### Network (NetworkPolicies, on top of the `agents` and `platform` default-deny)

| From | To | Port | Policy |
|---|---|---|---|
| `public-gateway` proxy (`platform`) | oauth2-proxy | 4180 | `oauth2-proxy` (ingress), `public-gateway-to-oauth2-proxy` (platform, egress) |
| oauth2-proxy (`lab.ai/keycloak-client`) | Keycloak in `identity` | 8080 | `oauth2-proxy`; Keycloak admits the label |
| oauth2-proxy (`lab.ai/chat-client`) | Open WebUI | 8080 | `oauth2-proxy`; Open WebUI admits the label |

Nothing else, in either direction: no internet, no lab-gateway, no public entry. These policies
are guarded paths (`needs-human`).

## Secrets

| Secret | Namespace | Keys | Created by |
|---|---|---|---|
| `oauth2-proxy` | agents | `client-secret` (Keycloak client `opencode-web`, same value as `keycloak-clients`), `cookie-secret` (32 bytes, encrypts the session cookie) | owner, on the VM (#78) |

`check-secret.sh` (names only) fails with this pointer if it is missing: `install.sh` runs it
first in e2e, and `smoke.sh` on every deploy, since Flux applies regardless (#141 AC4).
After a rotation: `kubectl -n agents rollout restart deployment/oauth2-proxy` on the VM (a new
cookie secret logs everyone out). e2e uses a fake Secret in `e2e/`, matching Keycloak's fake one.

## Install

Deps: `platform/public-gateway` (and through it Keycloak) and `platform/open-webui`.
Flux applies it (#141, ADR 0021): Kustomization `oauth2-proxy` (`flux/sync.yaml`, `dependsOn`
public-gateway, open-webui = `deps`) applies `manifests/` (NetworkPolicies, Deployment, Service,
route, ReferenceGrant) with `wait: true` and an HTTPRoute ResolvedRefs health check. On the VM,
`lab-root` applies it and `deploy.sh` only smokes it. `install.sh` (e2e):

1. Apply `e2e/` (fake Secret, a smoke helper policy).
2. `check-secret.sh agents`.
3. Apply the Flux objects (`flux/e2e`) and wait until they are Ready at the pushed revision.

Re-running changes nothing. To take `code.lab` off, empty `manifests/` in a PR (`resources: []`):
Flux prunes the route and `code.lab` answers 404.

## Verify

`smoke.sh` (one check per AC of #82). "The browser" is a hostNetwork curl pod that calls the
LoadBalancer IP, like the internet does. In e2e it trusts Pebble's intermediate.

- AC1: pinned image, ready, requests/limits, hardening, Secret refs, the provider and cookie
  flags. The CSRF cookie's attributes; e2e also the session cookie's, with lifetime ≤ 12 h.
- AC2: route Accepted with refs resolved; upstream and header flags. e2e: logged in, a sign-in
  with `X-Forwarded-Email: intruder@contoso.example` lands as the session's user.
- AC3: `/` → 302 to the auth endpoint with `client_id=opencode-web`, a `code_challenge` and S256.
  API paths → 401 `{}` even with a forged header; other paths → 302.
- AC4 (e2e): `kcadm` creates a throwaway user with email `owner@lab.xmunoz.dev` and
  `CONFIGURE_TOTP`. The browser logs in, enrols TOTP with a code computed from the page's
  `totpSecret` and lands on Open WebUI signed in as admin. A chat on `fast` gets the mock's reply.
  A second login with a wrong TOTP stays on Keycloak's OTP page and gets no session. The user is
  deleted on exit (Keycloak's smoke expects none).
- AC5: the redeem/JWKS flags. A probe with oauth2-proxy's policy can't reach the LoadBalancer
  IP or `auth.lab` on 443 (the node can, as the control). The e2e login redeems through the Service.
- AC6: a probe with oauth2-proxy's labels reaches Keycloak and Open WebUI (controls). It can't
  reach lab-gateway, SearXNG, the collector, Postgres, the API server or `1.1.1.1:443`. A probe
  with the public-gateway label reaches oauth2-proxy (control), an unlabelled one can't. e2e:
  oauth2-proxy also rejects a pod whose own egress allows it.

On the VM, AC4 (and the logged-in parts of AC1, AC2) are SKIP: the owner's login is #84.

## Resources

| Container | Requests | Limits | Measured |
|---|---|---|---|
| oauth2-proxy | 10m / 32Mi | 200m / 64Mi | ~6Mi idle on k3d. Measure on the VM. |
