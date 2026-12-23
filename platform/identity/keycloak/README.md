# Keycloak

The lab IdP (stands in for Entra ID), in `identity` with its own Postgres (1Gi PVC). Issuer: `https://auth.lab.xmunoz.dev`,
admin console at `/admin/` (ADR 0033). Deps: `infra/k3s`, `agentgateway-crds`.

## Realms (`manifests/realms/`, imported at first boot only)

- **`contoso`**, the fake tenant, then follows Git: Job `keycloak-realm-contoso` (`manifests/reconcile.py` says what it applies and never touches) applies roles, groups, identity
  providers and clients, with the hosted agents' from `agents.json` (generated). Console edits to a client in the file are overwritten; delete the Job to re-run it.
  Users, realm settings (lifespans, lockout) and all of `lab-admin` still need the console on the VM.
- Business roles are groups (ADR 0046), sent as `groups` in every user token. Users: `ana` (hr, employee), `luis` (finance, employee, developer; Marta's manager),
  `marta` (employee, developer), `platform-admin` (all groups + that realm role).
- Clients: `lab-cli` (public, PKCE), `open-webui`, `lab-gateway-exchange` (OBO to contoso-hr and the agents), one per hosted agent and `workflows` (signed in by service-account token, ADR 0040),
  `jira-digest-agent` and `eval-ci-*` (client credentials; the owner copies the eval secrets to GitHub, ADR 0030). Provider `github` is link-only; only agents with `linkedAccount: github` may read its tokens.
- **`lab-admin`**: the owner only, TOTP required; client `hub-portal`. No users in Git: the owner creates theirs with email `owner@lab.xmunoz.dev`, verified.
- **Revocation lag:** tokens are validated offline, so a removed role works until the access token expires (≤ 5 min; `open-webui` 10). Faster: Users → Sessions → Sign out.
- **Backup:** CronJob `keycloak-backup`, 02:17 UTC, keeps 7 copies on claim `keycloak-backup` (the VM's own disk: losing the VM loses them). Restore, on the VM: `scripts/restore.sh keycloak [copy]`
  (after a data loss name a copy from before it: a week later there is none).

## Gotchas (26.8)

- No `clientScopes` array in realm files: it drops `realm_access` from tokens.
- A new client secret env var is never `optional`: unset, it imports as the literal `${…}`, a password known from Git. Its Secret must exist on the VM before the merge.
- An imported user gets no default roles: without account `manage-account` (`clientRoles`) linking GitHub fails `not_allowed`. The VM's older users need it in the console.
- A new user gets the default actions even when created with that credential (Configure OTP): clear them. A form field sent twice: Keycloak reads the first.
- Federated sign-in reads the cluster's keys on 6443: allow any address (the VM's node IP is public; a private range works only on k3d, else "invalid_client"). No RoleBinding of ours is needed. A realm made before
  26.5 also needs "Signed JWT - Federated": Authentication → duplicate the client flow, add that execution (alternative), bind it to Clients.
- GitHub App: installed on the user's repos with Metadata and Issues (read), Contents and Pull requests (write), never Workflows (ADR 0037); each installation must accept a permission change, else GitHub answers empty, 401 or 403. It reads "Email addresses", else linking
  a private-email user fails. Stored tokens are never refreshed: with expiry on they stop working after 8 h, until a new link.
- Job `keycloak-master-frontend-url` needs `keycloak-bootstrap-client` valid, or every deploy goes not-Ready (fix the Secret, delete the Job). `HTTP 401` on `realms/master`: a console-made
  client lacks scope `kc-admin-api`; add it as a Default client scope, restart Keycloak, delete the Job. It logs master users without TOTP: give them TOTP or delete them.
- Upgrades migrate the DB (no image rollback); `Recreate`, about 1 min down. PKCE is under client Settings → Capability config, not Advanced.

## Secrets (owner, ns `identity`; key `client-secret` unless named)

`keycloak-admin` (`username`, `password`) · `keycloak-db` (`password`: initdb only, rotate with `ALTER USER` first) · `keycloak-contoso-users` (`ana`, `luis`, `marta`, `platform-admin`) ·
`keycloak-gateway-exchange` (= `platform/lab-gateway-exchange`) · `keycloak-open-webui` (= `agents/open-webui-oidc`) · `jira-digest-agent-client` · `keycloak-hub-portal` (= `portal/hub-portal-oauth`) ·
`keycloak-bootstrap-client` (`client-id`, `client-secret`; master, role `admin`) · `keycloak-github-idp` (`client-id`, `client-secret`)

Docs: keycloak.org/server/hostname · /importExport · /all-config · /securing-apps/token-exchange
