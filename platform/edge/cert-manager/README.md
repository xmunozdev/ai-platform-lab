# cert-manager

Let's Encrypt certificates for `public-gateway` via **HTTP-01** through the Gateway (the DNS
provider has no API). Own namespace `cert-manager` (cluster-wide rights, ACME key). Like a Front
Door managed certificate. Deps: `infra/k3s`, `agentgateway-crds`.

- `config.gatewayAPI.enabled: true`; CRDs kept on uninstall.
- Issuers and the Certificate live in `platform/edge/public-gateway`. Solver pods (10m/32Mi,
  100m/64Mi) run in `platform` during a challenge.
- The controller self-checks the token before asking Let's Encrypt, so it needs egress :80 to
  public IPs, the public-gateway proxy and its ServiceLB pods (all three paths happen).
- e2e issues from Pebble instead of Let's Encrypt.
- No owner Secrets; no email registered.

Docs: https://cert-manager.io/docs/ (v1.21: usage/gateway, configuration/acme/http01)
