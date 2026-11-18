# Keycloak

The lab IdP (stands in for Entra ID), in `identity` with its own Postgres (1Gi PVC, no backup).
Issuer for everyone: `https://auth.lab.xmunoz.dev`. Deps: `infra/k3s`, `agentgateway-crds`.

## Realms (`manifests/realms/`, imported at first boot)

- **`lab-admin`**: owner only, TOTP required, brute-force lockout, no self-registration.
  Client `opencode-web` (oauth2-proxy, confidential). No users in Git: the owner creates theirs
  with email `owner@lab.xmunoz.dev`, verified.
- **`contoso`**: fake tenant. Users `ana` (hr, employee), `luis` (finance, employee), `marta`
  (employee). Public client `lab-cli` (PKCE S256, loopback redirect, `aud: lab-gateway`, only
  the three roles). Access token 5 min, SSO idle 30 min / max 10 h.

## Gotchas (26.8)

- `--import-realm` **skips existing realms**: later realm-file or client-secret changes don't
  reach the VM. Change them in the console too, or delete the realm (loses the owner's user).
- Upgrades migrate the DB: reverting the image is not a rollback.
- Both Deployments are `Recreate` (two Keycloaks would break the 1.5Gi quota): ~1 min downtime.
- Root FS stays writable: the stock image re-augments build options at each boot.
- No `clientScopes` array in realm files (it would drop `realm_access` from tokens).
- Admin console only via the tunnel (`localhost:8081`, NodePort 30081 on loopback). Job
  `keycloak-master-frontend-url` sets master's frontend URL to it; it signs in with
  `keycloak-admin`, so that Secret must stay valid or every deploy goes not-Ready (fix the
  Secret, delete the Job).
- `public-gateway` must never route `/admin` or `/realms/master`.

## Secrets (owner, ns `identity`)

| Secret | Keys |
|---|---|
| `keycloak-admin` | `username`, `password` |
| `keycloak-db` | `password` (initdb only; rotate with `ALTER USER` first) |
| `keycloak-clients` | `opencode-web-client-secret` (= `agents/oauth2-proxy` `client-secret`) |
| `keycloak-contoso-users` | `ana`, `luis`, `marta` |

Docs: https://www.keycloak.org/server/hostname · /importExport · /all-config
