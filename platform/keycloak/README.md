# Keycloak

The lab IdP (stands in for Entra ID), in `identity` with its own Postgres (1Gi PVC, no backup).
Issuer for everyone: `https://auth.lab.xmunoz.dev`. Deps: `infra/k3s`, `agentgateway-crds`.

## Realms (`manifests/realms/`, imported at first boot)

Realm `contoso` then follows Git: Job `keycloak-realm-contoso` (`manifests/reconcile.py`) applies its
realm roles and clients (settings, `${…}` secrets, protocol mappers, scope mappings, service-account
roles) whenever the file or script changes. It never touches users, passwords, TOTP or linked
accounts, never deletes a client or role, and leaves clients not in the file alone. Console edits to
a client in the file are overwritten on the next run (delete the Job to re-run it now).

- **`lab-admin`**: owner only, TOTP required, brute-force lockout, no self-registration.
  Client `hub-portal` (hub.lab's oauth2-proxy), confidential, PKCE S256 required. SSO idle
  30 min / max 10 h: the real cap on a hub.lab session (oauth2-proxy's refresh fails once it
  ends). No users in Git: the owner creates theirs with email `owner@lab.xmunoz.dev`, verified.
- **`contoso`**: fake tenant. Users `ana` (hr, employee), `luis` (finance, employee, manager of
  Marta), `marta` (employee), `platform-admin` (the four + role `platform-admin`: Open WebUI
  admin, no model budget). Public client `lab-cli` (PKCE S256, loopback redirect, `aud:
  lab-gateway, lab-gateway-exchange`, the four roles + `platform-admin`). Token 5 min, SSO idle
  30 min / max 10 h.
  OBO: confidential `lab-gateway-exchange` exchanges a user's token for `aud: contoso-hr` or
  `contoso-assistant`. Confidential `contoso-assistant` (the hosted agent, ADR 0032) exchanges a
  user's `aud: contoso-assistant` token for `aud: lab-gateway, lab-gateway-exchange`; token 5 min.
  Confidential `open-webui` (chat sign-in): as `lab-cli`, plus claim `roles`; token 10 min.
  Confidential `jira-digest-agent`: client credentials only, its service account has role
  `agent-jira-digest` only, `aud: lab-gateway`, token 5 min (an agent's identity, like an Entra SP).
  Confidential `eval-ci-employee` (role `employee`) and `eval-ci-hr` (`employee`, `hr`): CI's
  eval identities, client credentials only, `aud: lab-gateway, lab-gateway-exchange`, token 5
  min. No secret in Git: Keycloak generates it; the owner copies it to GitHub (ADR 0030).
- **Revocation lag:** the gateway validates tokens offline, so a removed role still works until
  the user's access token expires (≤ 5 min; contoso-hr's exchanged token is cached as long).
  The next token (refresh or login) carries the new roles. Faster: end the user's SSO session
  (console Users → Sessions → Sign out) so no new token is issued; or shorten the token lifetime.

## Gotchas (26.8)

- `realms/contoso.json`'s layout is `catalog/hosted.py`'s (it rewrites the file): after a hand
  edit, run it, or the catalog tests call the file stale.

- `--import-realm` **skips existing realms**: `contoso`'s clients and roles follow Git through
  the reconcile Job; its users and realm settings (lifespans, lockout), and all of `lab-admin`
  (the VM's predates `hub-portal`), still need the console.
  Console steps name the realm (top-left dropdown). PKCE is client Settings → Capability config
  → PKCE Method (shown with Standard flow on), not the Advanced tab.
- A new client secret env var is never `optional`: an unset one imports as the literal `${…}`, a
  password known from Git. Its Secret must exist on the VM before the merge (Recreate: else down).
- Upgrades migrate the DB (no image rollback). Both Deployments are `Recreate` (1.5Gi quota):
  ~1 min downtime.
- Root FS stays writable: the stock image re-augments build options at each boot.
- No `clientScopes` array in realm files (it would drop `realm_access` from tokens).
- Admin console at `https://auth.lab.xmunoz.dev/admin/` (ADR 0033). Job
  `keycloak-master-frontend-url` sets up realm `master` (frontend URL = the public host,
  lab-admin's brute-force lockout, Configure OTP for new users) as client `lab-bootstrap` (client
  credentials): Secret `keycloak-bootstrap-client` must stay valid or every deploy goes not-Ready
  (fix the Secret, delete the Job). A master user without TOTP signs in with a password alone: the
  Job logs `WARNING … has no TOTP` for each; give them TOTP or delete them.
- The admin API (26.8) takes only tokens with scope `kc-admin-api`: a master client made in the
  console lacks it (Job `PUT realms/master: HTTP 401`). Add it to `lab-bootstrap` as a Default
  client scope (or a `client_scope_client` row in Postgres), restart Keycloak, delete the Job.
- `KC_BOOTSTRAP_ADMIN_*` (user and client) apply only when master is created (first boot, e2e).
- A form field sent twice: Keycloak reads the first (a smoke's wrong password replaces, never appends).
- New users get default actions even when created with that credential (Configure OTP): clear them.

## Secrets (owner, ns `identity`)

| Secret | Keys |
|---|---|
| `keycloak-admin` | `username`, `password` |
| `keycloak-db` | `password` (initdb only; rotate with `ALTER USER` first) |
| `keycloak-contoso-users` | `ana`, `luis`, `marta`, `platform-admin` |
| `keycloak-gateway-exchange` | `client-secret` (= `platform/lab-gateway-exchange`) |
| `keycloak-open-webui` | `client-secret` (= `agents/open-webui-oidc`) |
| `keycloak-<agent>` per hosted agent (`keycloak-contoso-assistant`) | `client-secret` (= `agents/<agent>-client`; `catalog/hosted.py` adds it to `check-secrets.sh`) |
| `jira-digest-agent-client` | `client-secret` (the agent's client secret) |
| `keycloak-hub-portal` | `client-secret` (= `portal/hub-portal-oauth` `client-secret`) |
| `keycloak-bootstrap-client` | `client-id`, `client-secret` (master client, service account role `admin`) |

Docs: keycloak.org/server/hostname · /importExport · /all-config · /securing-apps/token-exchange
