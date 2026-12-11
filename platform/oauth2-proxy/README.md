# oauth2-proxy

Login in front of the hosted chat (identity-aware edge, like Entra App Proxy / Easy Auth).
`code.lab.xmunoz.dev` → public-gateway → oauth2-proxy (`agents`) → Open WebUI. agentgateway
v1.7.0 has no browser-login policy, hence this. Deps: `public-gateway`, `open-webui`.

- OIDC code flow + PKCE S256 against realm `lab-admin`, client `opencode-web` (password + TOTP).
- No hairpin: `--skip-oidc-discovery`; browser uses the public login URL, redeem/JWKS go to
  `keycloak.identity.svc:8080`. It has no network path to the public entry.
- Cookie `__Host-oauth2_proxy`: host-only (code.lab, no subdomain), `Secure`/`HttpOnly`/`SameSite=Lax`,
  12 h, refreshed every 4 min (access token is 5 min); Keycloak's SSO session (idle 30 min, max 10 h) ends it first.
- Sets `X-Forwarded-Email` etc. and strips client copies (Open WebUI ignores them: it signs the
  user in to realm `contoso` itself, ADR 0026). No session: pages → 302 login, `/api/*`,
  `/ws/*` → 401.
- The smokes' browser on the public path (lab-admin login with TOTP enrolment) is `Browser` in
  `scripts/lib/smoke.py`.
- The HTTPRoute `public-gateway-code` ships here (+ ReferenceGrant in `agents`).
- Egress only to Keycloak and Open WebUI. Taking `code.lab` off: empty `manifests/`.

**Secret** (owner): `agents/oauth2-proxy`, keys `client-secret` (= Keycloak `keycloak-clients`),
`cookie-secret` (32 bytes). After rotation: restart the Deployment (logs everyone out).

Docs: https://oauth2-proxy.github.io/oauth2-proxy/configuration/providers/keycloak_oidc (7.15)
