# public-gateway

The only public entry (ADR 0016): a second agentgateway Gateway in `platform` with its own
proxy, LoadBalancer :80/:443. Separate from `lab-gateway` so an edge mistake can't expose the
model API (like Front Door vs. internal APIM). Deps: `agentgateway`, `cert-manager`, `keycloak`.

- `:443` TLS (Let's Encrypt, one Certificate for all names); `:80` ACME + 301 to https.
- `auth.lab.xmunoz.dev`: only `/realms/lab-admin`, `/realms/contoso`, `/resources` → Keycloak;
  everything else 404. Sets `X-Forwarded-Proto/Host/Port` (set, not appended), drops client
  `X-Forwarded-For/-Prefix`. Non-normalized paths get 400 before routing.
- `code.lab.xmunoz.dev`: route ships with `platform/oauth2-proxy`; `hub.lab.xmunoz.dev` with
  `platform/hub-portal`. A new name needs its DNS record before the merge (HTTP-01).
- `auth.lab.xmunoz.dev/eval` (ADR 0030): `/eval/v1/chat/completions`, `/eval/v1/models`, `/eval/mcp` (prefix stripped) →
  `lab-gateway` listener `eval` (8081), which admits only CI's eval identities. The proxy's
  egress reaches that listener only; `/v1/*` is served nowhere else.
- k3s ServiceLB binds host ports ahead of ufw: "only one LoadBalancer" is the control. The
  Edge check workflow probes it from the internet after each deploy.
- Flux uses `wait: false` + health checks (proxy Deployment is created by the controller).
- e2e: Pebble as ACME and a CoreDNS override so both names resolve to the node.

**Owner:** DNS for every name; open 80/443 in any provider firewall. No Secrets.

```bash
curl -s https://auth.lab.xmunoz.dev/realms/lab-admin/.well-known/openid-configuration | head -c 200
```

Docs: agentgateway 1.7 (setup/listeners/https) · Gateway API v1.6 HTTPRoute ·
cert-manager usage/gateway
