# ADR 0033: Public admin console and model API

**Status:** Accepted · 2026-12-12 · amends ADRs 0012 (laptop access over the SSH tunnel), 0016 (only realm logins public)

**Context:** the owner wants to manage Keycloak and use OpenCode from anywhere (phone, other
networks) without the SSH tunnel, which ADR 0012 made the only way to the model API and the
Keycloak console.

**Decision:** public-gateway routes two more surfaces, each behind the product's own login:
- `api.lab.xmunoz.dev` → `lab-gateway` listener `http` (models, `/mcp`): a Strict realm-contoso
  JWT, users' budgets; CI's eval identities get 403 there (they keep `auth.lab/eval`).
- `auth.lab.xmunoz.dev/admin` and `/realms/master` → Keycloak: the console and realm `master`,
  protected like `lab-admin` (TOTP on the owner's admin, brute-force lockout, Configure OTP for new
  users), set by the master setup Job, which signs in as client `lab-bootstrap` (client
  credentials) since the admin password alone no longer works.

Rejected: a VPN or Tailscale (a client on every device, and the phone), keeping the tunnel only
(no phone access), an IP allowlist (no stable source address on mobile).

**Consequences / accepted risk:** the console, the admin REST API and the model API are
reachable from the internet; their protection is Keycloak's login (password + TOTP, lockout)
and the gateway's JWT check, not the network. A leaked `lab-bootstrap` secret is full admin of
every realm until rotated. Anyone can lock the owner's admin for up to 15 min with wrong
passwords (temporary lockout); `lab-bootstrap` still works then. Conditional OTP: a master user
without TOTP signs in with a password alone, so the setup Job names any such user. The loopback
NodePorts stay as a fallback.

**Enterprise:** Entra admin portal behind Conditional Access (MFA) and APIM with a public
hostname and `validate-jwt`, instead of a jump host.
