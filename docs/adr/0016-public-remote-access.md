# ADR 0016: Public HTTPS entry with Keycloak login

**Status:** Accepted · 2026-11-10 (hosted chat: ADR 0018; amends ADR 0010; public admin and API: ADR 0033)

**Context:** chat from the phone over 5G on `xmunoz.dev` (DNS has no API; Cloudflare not
possible; owner prefers a URL over Tailscale).

**Decision:**
- `public-gateway` is the only public entry (:443 + :80 for ACME/redirect). Model API,
  Keycloak admin and k3s API stay private.
- One issuer `https://auth.lab.xmunoz.dev`; realm `lab-admin` owner-only with TOTP; only the
  realm login and resources are public.
- oauth2-proxy does the browser login. Let's Encrypt via cert-manager HTTP-01; IPv4 only.

**Consequences:** ServiceLB binds host ports before ufw, so exposure = which Service is a
LoadBalancer; the Edge check probes from the internet. Keycloak moved from Phase 5 to 3b.

**Enterprise:** identity-aware edge (Front Door + Entra, MFA), separate from the internal AI
gateway; one issuer for every client.
