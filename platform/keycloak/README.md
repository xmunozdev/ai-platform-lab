# Keycloak

**Phase:** 3b (realm `lab-admin`), 5 (realm `contoso`, token exchange) · **Status:** built (#79, #20)

The lab's identity provider, in `identity` with its own Postgres (ADR 0016, #79). Its own database
rather than the planned shared one in `platform`: the IdP's data stays inside the `identity`
namespace, its quota and its NetworkPolicies, and it is live before anything else needs Postgres. One issuer for
every client (phone, laptop, pods): `https://auth.lab.xmunoz.dev`. Realm `lab-admin` is for the
owner only and is imported from Git (no users, no secrets in the file): no self-registration,
TOTP required, brute-force lockout, and one client `opencode-web` for oauth2-proxy (#82). The
admin console is reachable only through the SSH tunnel.

**Enterprise mapping:** Phase 2 security, the identity provider (`docs/architecture.md` §4): Entra
ID at work. The realm file is like app registrations as code; people come from HR (here: the
owner, by hand). Realm `contoso` is the fake tenant: realm = Entra tenant, `lab-cli` = an app
registration for a public client, realm roles = app roles. RFC 8693 token exchange comes in #26.

## How it works

- **Image** `quay.io/keycloak/keycloak:26.8.2` (digest-pinned), production mode: `start
  --import-realm`. Server guides (they track the latest 26.x; checked against 26.8.2):
  [hostname](https://www.keycloak.org/server/hostname),
  [import](https://www.keycloak.org/server/importExport),
  [database](https://www.keycloak.org/server/db), [all options](https://www.keycloak.org/server/all-config).
- **Build options at boot.** `db`, `health-enabled` and `cache` are build options. The stock image
  isn't built with them, so `start` re-augments itself at each boot (~7 s on k3d, writes into
  `/opt/keycloak/lib`): that is why the root filesystem stays writable. A custom optimized image
  would fix that but means building and pinning our own image; not worth it here.
- **Postgres** `postgres:18.6-alpine3.24` (digest-pinned), Keycloak only, data on PVC
  `keycloak-postgres` (1Gi, `local-path`, RWO). From 18 the image keeps data under
  `/var/lib/postgresql/18/`, so the volume mounts at `/var/lib/postgresql`. Fake data only, no backup.
- **Both Deployments are `Recreate`**: a rolling update would run two Keycloaks (2Gi of limits) and
  break the 1.5Gi identity quota. A deploy that changes Keycloak means ~1 min of login downtime.

### Options

| Group | Env | Value / why |
|---|---|---|
| Database | `KC_DB`, `KC_DB_URL_HOST`, `KC_DB_URL_DATABASE`, `KC_DB_USERNAME` | `postgres`, `keycloak-postgres`, `keycloak`, `keycloak` |
| | `KC_DB_PASSWORD` | Secret `keycloak-db` key `password` |
| | `KC_DB_POOL_MAX_SIZE` | `10` (Postgres allows 30) |
| Node | `KC_CACHE` | `local`: one node, no cluster discovery |
| | `KC_HEALTH_ENABLED` | `true`: probes on the management port 9000 |
| HTTP | `KC_HTTP_ENABLED` | `true`: plain HTTP in the cluster; TLS ends at `public-gateway` (#80) or the SSH tunnel |
| Hostname | `KC_HOSTNAME` | `https://auth.lab.xmunoz.dev`: every token and discovery doc carries this issuer, whatever URL the client used |
| | `KC_HOSTNAME_ADMIN` | `http://localhost:8081`: the admin console's URLs point at the tunnel |
| | `KC_HOSTNAME_BACKCHANNEL_DYNAMIC` | `true`: in-cluster clients get token/JWKS URLs on the host they called (the Service) |
| Proxy | `KC_PROXY_HEADERS`, `KC_PROXY_TRUSTED_ADDRESSES` | `xforwarded`, `10.42.0.0/16` (pods). #80's proxy must overwrite `X-Forwarded-*`, never pass a client's through |
| Admin | `KC_BOOTSTRAP_ADMIN_USERNAME` / `_PASSWORD` | Secret `keycloak-admin` keys `username` / `password` |
| Realm | `OPENCODE_WEB_CLIENT_SECRET` | Secret `keycloak-clients` key `opencode-web-client-secret`; fills `${OPENCODE_WEB_CLIENT_SECRET}` in the realm file at import |
| | `CONTOSO_ANA_PASSWORD`, `_LUIS_`, `_MARTA_` | Secret `keycloak-contoso-users` keys `ana`, `luis`, `marta`; fill the users' passwords in the contoso realm file at import |
| JVM | `JAVA_OPTS_KC_HEAP` | `-XX:MaxRAMPercentage=50 -XX:InitialRAMPercentage=25`: the default 70% leaves too little non-heap room in 1Gi |

### Realm `lab-admin` (`manifests/realms/lab-admin.json`)

- `registrationAllowed=false`, `resetPasswordAllowed=false` (no mail server), `rememberMe=false`,
  `sslRequired=external`.
- Brute force: on, 5 failures, then waits from 60 s up to 15 min (temporary lockout, so you can't
  lock yourself out for good).
- OTP: TOTP, SHA-1, 6 digits, 30 s (what authenticator apps support). `CONFIGURE_TOTP` is a
  **default required action**: every new user must enrol TOTP at the first login.
- Required actions: the file lists only `CONFIGURE_TOTP`, `UPDATE_PASSWORD`, `UPDATE_PROFILE`,
  `VERIFY_PROFILE` (when the array is present, only those are registered). No passkeys, email
  verification or account deletion: one owner, TOTP.
- Client `opencode-web` (oauth2-proxy, #82): confidential (`client-secret`), standard flow only
  (implicit, direct grants, service accounts, device and CIBA grants, token exchange off), redirect
  URI exactly `https://code.lab.xmunoz.dev/oauth2/callback`, no web origins.
- No users: the owner creates their own user in the console (Verify issue #84).

### Realm `contoso` (`manifests/realms/contoso.json`)

- Fake users (full profile, so no `VERIFY_PROFILE` at login): `ana` (`hr`, `employee`), `luis`
  (`finance`, `employee`), `marta` (`employee`). Passwords are `${CONTOSO_*_PASSWORD}` placeholders;
  Keycloak hashes them at import. Not optional env refs: an unset variable would stay a literal
  `${...}` password.
- `registrationAllowed=false`, `resetPasswordAllowed=false`; brute force as `lab-admin`. No MFA
  (fake users). Access token 5 min, SSO idle 30 min, SSO max 10 h.
- Client `lab-cli`: public, standard flow only, PKCE `S256`, redirect URI `http://127.0.0.1/*`
  (Keycloak ignores the port of a loopback redirect, RFC 8252, so any local port works), no web
  origins. Mapper `oidc-audience-mapper` adds `aud: lab-gateway` to access tokens.
- `fullScopeAllowed=false` plus a scope mapping to `hr`, `finance`, `employee`: the token carries
  only those, not `default-roles-contoso`, `offline_access` or `uma_authorization`.
- No `clientScopes` array in the file: it would replace Keycloak's built-in scopes (`basic`,
  `roles`, `profile`, …), and the token would lose `realm_access`.

A browser login, from the laptop (any free port; the code ends up in the address bar):

```text
https://auth.lab.xmunoz.dev/realms/contoso/protocol/openid-connect/auth?client_id=lab-cli&response_type=code&scope=openid&redirect_uri=http%3A%2F%2F127.0.0.1%3A8765%2Fcb&code_challenge=<S256 of a verifier>&code_challenge_method=S256
```

### Realm drift (known limit)

`--import-realm` **skips a realm that already exists**. On the VM the realm is imported once, on
the first boot (`contoso` on the first boot that has it). After that, a change to a realm file or a rotated `keycloak-clients` secret
does **not** reach Keycloak (the pod restarts, because the ConfigMap name changes, but import
skips). Nothing flags the drift on the VM (smokes run on k3d only); compare in the console. Until a reconcile step
exists (#92), apply the change in the admin console too, or delete the realm and restart
Keycloak (loses the owner's user and TOTP).

**Upgrades are one-way.** Keycloak migrates its database schema on a version bump. Reverting the
image pin afterwards is not a safe rollback: restore the PVC, or wipe it and redo the owner's user.

## Install

Flux applies it (#140, ADR 0021): `flux/sync.yaml` is Kustomization `keycloak` (`dependsOn`
`infra-k3s`, `agentgateway-crds` = `deps`; path `manifests/`; `wait: true`, `timeout: 12m`, since
both Deployments are Recreate and Keycloak's first boot is slow; `deletionPolicy: Orphan`). PVC
`keycloak-postgres` carries `kustomize.toolkit.fluxcd.io/prune: disabled`: deleting it would
delete every realm and user. `flux/e2e/` only switches the source to the k3d OCI artifact. On the
VM, `lab-root` applies it from `main` and `install.sh` and `smoke.sh` run on k3d only (ADR 0022).

`install.sh` (e2e, or a VM without Flux-managed keycloak yet):

1. e2e only: applies `e2e/` (fake Secrets, smoke helper policies).
2. `check-secrets.sh identity`: stops with a pointer to #78 if a Secret or key is missing.
3. `../agentgateway/check-nodeports.sh`: stops unless kube-proxy binds NodePorts to 127.0.0.1
   only (#51), so NodePort 30081 is never public.
4. `flux_apply platform/keycloak` (up to 13 min): applies the Flux objects and waits until
   Kustomization `keycloak` is Ready at the current revision.

Flux applies whatever the Secrets and node args are, so `smoke.sh` repeats both preflights.

### Job `keycloak-master-frontend-url` (#140 AC2)

Sets realm `master`'s frontend URL to `http://localhost:8081` (see Admin console), which used to be
a `kcadm` exec in `install.sh`. A server option can't do it: `KC_HOSTNAME_ADMIN` moves only the
console and the admin API, and master's endpoints follow the realm's frontend URL, otherwise
`KC_HOSTNAME` ([hostname docs](https://www.keycloak.org/server/hostname), read while 26.8 was
current; the page has no versioned copy). `frontendUrl` is
a realm attribute in Postgres, and `--import-realm` skips master because it already exists.

- `curlimages/curl` (a JVM `kcadm` wouldn't fit the identity quota): waits for Keycloak, signs in
  as the `keycloak-admin` user (env from the Secret, passed to curl on stdin, never on a command
  line; the log has status lines only), and PUTs the attribute only if it differs, then reads it back.
- `kustomize.toolkit.fluxcd.io/force: enabled`: Flux recreates it when its spec changes (Job
  templates are immutable). No `ttlSecondsAfterFinished`, so it runs once per spec, not on every
  reconcile, and restarts nothing.
- It fails if the admin password is wrong, and keeps Kustomization `keycloak` (and what depends on
  it) not Ready. Fix the Secret, then delete the Job; Flux recreates it within 10 min. Do the same
  after restoring or wiping the database.

## Admin console (through the tunnel)

Service `keycloak-nodeport` is NodePort `30081` → Keycloak 8080. The node binds NodePorts to
loopback only, so from the laptop:

```bash
ssh -N -L 8081:127.0.0.1:30081 <you>@<vm>
```

then open `http://localhost:8081/admin/` and sign in with the `keycloak-admin` credentials
(`lab tunnel` opens 8080 and 8081 together, #83). The console traffic reaches Keycloak from the
node (`10.42.0.1`), the source the `keycloak` NetworkPolicy admits.

The console signs in through realm `master`. `KC_HOSTNAME_ADMIN` moves only the console page and
the admin API; master's own login endpoints would still use `KC_HOSTNAME`. keycloak-js loads its
third-party-cookie iframe from there, so the console showed "Timeout when waiting for 3rd party
check iframe message" (#96). Job `keycloak-master-frontend-url` therefore gives master the frontend URL
`http://localhost:8081`: the whole admin plane (login, tokens, console) lives on the tunnel, and
master's issuer is `http://localhost:8081/realms/master`. `lab-admin` keeps
`https://auth.lab.xmunoz.dev`.

`KC_HOSTNAME_ADMIN` does not stop Keycloak serving the console on `auth.lab.xmunoz.dev`: #80's
public route must forward `/realms/lab-admin/` (and the theme resources) only, never `/admin`.

Keycloak 26 calls the bootstrap admin *temporary*. If you replace it with a permanent admin, keep
Secret `keycloak-admin` pointing at a working master admin: the frontend-URL Job and the VM smoke
checks sign in with it, so a stale Secret fails every deploy.

## Verify

`smoke.sh` on k3d (ADR 0022): pins, limits and production mode; issuer through the Service;
`lab-admin` settings and client auth; the admin console only on the tunnel; NetworkPolicies with
controls; Flux readiness and no restarts on reconcile; realm `contoso`: a smoke-only direct-grant
copy of `lab-cli` gets Marta's, Ana's and Luis's tokens (issuer, `aud`, 5 min, exact roles), and a
wrong password is refused (control: the right one). On the VM, read-only: `kubectl` over the owner's
SSH tunnel (namespace `identity`).

`contoso-token.sh` is sourced by the smokes that call `lab-gateway`'s `http` listener (#22): the
same kind of smoke-only `lab-cli` copy (5 min and 10 s tokens), deleted on exit.

ReferenceGrants (`manifests/reference-grants.yaml`): `public-gateway-auth` (HTTPRoutes in
`platform` → Service `keycloak`, #80) and `agentgateway-jwks` (AgentgatewayPolicy in `platform` →
Service `keycloak`, so `lab-gateway`'s controller can fetch realm `contoso`'s JWKS, #22).

## NetworkPolicies (`manifests/network-policies.yaml`)

| From | To | Port |
|---|---|---|
| Keycloak (`app=keycloak`) | Postgres | 5432 |
| the node (`10.42.0.1`: SSH tunnel → NodePort 30081) | Keycloak | 8080 |
| pods labelled `lab.ai/keycloak-client=true` in `identity`, `platform`, `agents` (#80 proxy, #82 oauth2-proxy, #22 agentgateway controller) | Keycloak | 8080 |
| Keycloak | Postgres only (plus DNS from `infra/k3s`) | 5432 |

`keycloak-clients` gives labelled pods in `identity` egress to Keycloak; clients in other
namespaces ship their own egress rule. Postgres has no egress.

## Resources

| Container | Requests | Limits | Measured (k3d, after start) |
|---|---|---|---|
| keycloak | 500m / 512Mi | 1500m / 1Gi | 251m / 556Mi |
| wait-for-postgres (init, Keycloak image) | 10m / 16Mi | 50m / 32Mi | — |
| postgres | 50m / 64Mi | 500m / 256Mi | 16m / 26Mi |
| frontend-URL Job (runs once, then Completed) | 10m / 16Mi | 100m / 32Mi | — |

1280Mi of the 1536Mi identity quota; the rest fits the smoke probes. Measure on the VM with
`kubectl top` (over the SSH tunnel) and update `docs/architecture.md` §7.

## Secrets (created by the owner on the VM, #78, #170)

| Secret (ns `identity`) | Keys | Used by |
|---|---|---|
| `keycloak-admin` | `username`, `password` | bootstrap admin of the master realm; Job `keycloak-master-frontend-url` |
| `keycloak-db` | `password` | Postgres (initdb) and Keycloak |
| `keycloak-clients` | `opencode-web-client-secret` | client `opencode-web` (same value as `agents/oauth2-proxy` `client-secret`) |
| `keycloak-contoso-users` (#170) | `ana`, `luis`, `marta` | the fake users' passwords in realm `contoso` |

Rotation: `keycloak-db` is read by initdb on an empty volume only. To rotate it, run
`ALTER USER keycloak PASSWORD '…'` in the Postgres pod, then update the Secret and restart
Keycloak. `keycloak-clients`: see Realm drift; regenerate the secret in the console and set the
same value in both Secrets. `keycloak-contoso-users`: import reads it once; change a password in
the console too (Realm drift).
