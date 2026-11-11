# ADR 0016: Public HTTPS entry with Keycloak login for a hosted OpenCode chat

- **Status:** Accepted (amends ADR 0010: inbound is SSH plus 80/443 to `public-gateway`);
  the hosted OpenCode is superseded by ADR 0018 (Open WebUI)
- **Date:** 2026-11-10
- **Phase:** 3b

## Context
The owner wants OpenCode from the phone over 5G, as a web-search chat, on `xmunoz.dev`
(Squarespace DNS: no API, can't move to Cloudflare). OpenCode can run shell commands and edit
files, so a reachable OpenCode is a remote shell unless the runtime forbids it.

## Options considered
1. Cloudflare Tunnel + Access: no inbound port, but needs the zone on Cloudflare. Not possible.
2. Tailscale: no public surface, end-to-end encrypted; the owner prefers a plain URL.
3. Public 443 + OIDC login + a locked-down hosted OpenCode. Chosen by the owner.

## Decision
- A second Gateway `public-gateway` is the only public entry (:443, :80 for ACME and redirect).
  `lab-gateway`, the model API, Keycloak admin and the k3s API stay private.
- One issuer `https://auth.lab.xmunoz.dev` for every client. Realm `lab-admin`: owner only, no
  self-registration, TOTP required, brute-force lockout. Only `/realms/lab-admin/` and static
  resources are public; the admin console is reached through the SSH tunnel.
- oauth2-proxy does the browser login (v1.7.0 has no OIDC policy in Kubernetes mode).
- OpenCode web runs chat-only: shell and edit denied in a read-only config, sharing off,
  non-root, read-only root FS, no SA token, no keys. `websearch` (Exa, no key) and `webfetch`
  allowed. Egress: `lab-gateway` plus public 443 with private ranges excluded.
- Let's Encrypt via cert-manager HTTP-01; A records only (k3s is IPv4 single-stack).

## Consequences
- k3s ServiceLB binds host ports before ufw: exposure = which Service is a LoadBalancer. Deploy
  checks from the internet that only 22, 80, 443 answer and `/admin` is not served.
- The pod's internet egress is an exfiltration path after a prompt injection. Accepted with
  fake data and no shell. **Exit:** when search is an MCP tool behind agentgateway (Phase 6),
  drop the pod's internet egress. Searches go to Exa, untraced, until then.
- Keycloak moves from Phase 5 to 3b; Phase 5 adds realm `contoso` and JWT checks.

## Enterprise takeaway
Public access = identity-aware edge (Front Door/App Gateway + Entra, MFA) in front of a
hosted runtime whose capabilities are cut at the runtime, not just in the UI. Keep the edge
and the internal AI gateway separate, and one issuer for every client.
