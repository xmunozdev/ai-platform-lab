# public-gateway

**Phase:** 3b · **Status:** built (#80) · **Decision:** ADR 0016

The lab's only public entry. It is a second agentgateway Gateway in `platform`, with its own
proxy (Deployment and Service `public-gateway`). The Service is a LoadBalancer on :80/:443.

- **:443 (`https`)** terminates TLS with a Let's Encrypt certificate for `auth.lab.xmunoz.dev` and
  `code.lab.xmunoz.dev` (cert-manager, [`platform/cert-manager`](../cert-manager/README.md)).
- **:80 (`http`)** serves only ACME HTTP-01 challenges and answers everything else with a 301
  to `https://` (same host, path and query).
- **`auth.lab.xmunoz.dev`** routes only `/realms/lab-admin…`, `/realms/contoso…` (#20) and `/resources…` to
  Keycloak.
  `/admin`, `/realms/master` and every other path return 404, because nothing routes them.
- **`code.lab.xmunoz.dev`**: every path goes to oauth2-proxy, whose route ships in
  [`platform/oauth2-proxy`](../oauth2-proxy/README.md) (#82). Without it, 404; the smoke expects either.
- **The model API is not here.** `lab-gateway` stays ClusterIP with the loopback NodePort, and
  `/v1/*` on this gateway is 404 (on `code.lab`: the login's 302/401).

**Enterprise mapping:** Phase 2 security, the public edge (`docs/architecture.md` §4): Front
Door or App Gateway with a managed certificate, kept separate from the internal AI gateway
(APIM, `lab-gateway`). Because it's a separate proxy with its own config, a mistake on the edge
can't expose the model API.

## How it works

- `manifests/gateway.yaml`:
  - AgentgatewayParameters `public-gateway`: sized like `lab-gateway`, LoadBalancer with
    `allocateLoadBalancerNodePorts: false` (no NodePorts), IPv6 off, and the pod label
    `lab.ai/keycloak-client=true`, which Keycloak's NetworkPolicy admits.
  - The Gateway, with listeners `http` and `https` (Secret `public-gateway-tls`).
- `manifests/routes.yaml`:
  - The redirect route on `http`. cert-manager's solver route for a token (exact host and Exact
    path) is more specific, so it wins.
  - The `auth` route on `https`, which **sets** `X-Forwarded-Proto: https`,
    `X-Forwarded-Host: auth.lab.xmunoz.dev` and `X-Forwarded-Port: 443`. Keycloak runs with
    `proxy-headers=xforwarded` and dynamic backchannel URLs, so its discovery shows
    `https://auth.lab.xmunoz.dev/...` endpoints. The headers are set, not appended, so a client
    can't choose them (smoke sends spoofed ones). A client's `X-Forwarded-For` and
    `X-Forwarded-Prefix` are removed.
  - Gateway API prefixes match whole segments, so `/realms/lab-adminX` doesn't match.
  - agentgateway rejects non-normalized paths (`..`, `%2e%2e`, `;`) with a 400 before routing,
    so traversal tricks never reach Keycloak.
  - The cross-namespace backend is allowed by `platform/keycloak/manifests/reference-grants.yaml`
    (ADR 0015).
- `manifests/certificate.yaml`: one Certificate for both names. A self-signed placeholder is
  served while the first order runs (`issue-temporary-certificate`).
- `manifests/issuers.yaml`: ClusterIssuers `letsencrypt-staging` and `letsencrypt-prod`, with an
  HTTP-01 `gatewayHTTPRoute` solver on `public-gateway`'s `http` listener and `serviceType:
  ClusterIP`. No email.
- **Staging first, then production.** The first VM deploy used `letsencrypt-staging` (not
  browser-trusted, but it spares the production rate limits while the path is new). Once it was
  green, `issuerRef` moved to `letsencrypt-prod` and cert-manager re-issued. Keep staging for
  experiments; the Deploy workflow verifies the chain whenever the Certificate names prod.

### Exposure

k3s ServiceLB binds the node's :80/:443 for this Service, ahead of ufw, so ufw is not the
control. Which Service is a LoadBalancer is the control. `smoke.sh` asserts this is the only
LoadBalancer in the cluster, and the Deploy workflow checks from the internet: SSH, 80 and 443
answer; 6443, 10250, the NodePorts and in-cluster ports don't; `http://auth…/` redirects with a
301; `https://auth…/admin/` is 404; the certificate covers both names.

**Rollback caveat:** `deploy.sh` doesn't prune. A rolled-back release leaves this Gateway, and
so :80/:443, in place.

## Network (on top of the platform default-deny + DNS)

| Pods | Direction | Peer | Port |
|---|---|---|---|
| proxy | ingress | anyone (the internet via ServiceLB) | 80, 443 (pod ports) |
| proxy | egress | agentgateway controller (xDS) | 9978 |
| proxy | egress | Keycloak in `identity` (admits it by `lab.ai/keycloak-client`) | 8080 |
| proxy | egress | HTTP-01 solver pods | 8089 |
| proxy | egress | oauth2-proxy in `agents` (policy `public-gateway-to-oauth2-proxy`, ships with [`platform/oauth2-proxy`](../oauth2-proxy/README.md)) | 4180 |
| solver pods | ingress | proxy only; no egress | 8089 |

No internet egress, and no path to `lab-gateway`, the OTel collector or Postgres.

## Install

Flux applies it (#141, ADR 0021). `flux/sync.yaml` is Kustomization `public-gateway`
(`dependsOn` agentgateway, cert-manager, keycloak = `deps`) with path `manifests/`. The controller
creates the proxy Deployment at runtime, outside the inventory, so the Kustomization has
`wait: false` and explicit health checks: Gateway Programmed, Deployment `public-gateway`
Available, Certificate `public-gateway-tls` Ready (timeout 10m; the first issuance goes through
the proxy). On the VM, `lab-root` applies it and `deploy.sh` only smokes it. `install.sh` (e2e)
applies the Flux objects and waits until they are Ready at the pushed revision.

**e2e** runs its stand-ins before the Flux objects (#141 AC3); the VM has none of them
(`flux_check.py` fails if a listed component's `e2e/` object is in the VM build):

- **Pebble**, Let's Encrypt's ACME test server, in `cert-manager`, validating on port 80
  (`e2e/`). `flux/e2e` patches the Certificate's issuer to `pebble`.
- A `coredns-custom` ConfigMap (`public-gateway.server`) in `kube-system` that resolves both names
  to the LoadBalancer IP, as DNS does on the VM. It is written before the Service exists: on the
  one-node k3d cluster ServiceLB's IP is the node's InternalIP (smoke checks they match). Pebble
  and cert-manager's self-check then take the internet's path: node IP, ServiceLB (or
  kube-proxy), listener.

Pebble runs the real HTTP-01 flow through agentgateway, so e2e proves that the solver works with
the agentgateway class. It doesn't just prove that TLS serving works.

## Verify

`smoke.sh` covers #80 AC2–AC6. "The internet" is a hostNetwork curl pod that calls the
LoadBalancer IP with `--resolve`. The checks:

- **AC2:** listeners Programmed, Service type and ports, proxy size, exact 301 `Location`s.
- **AC3:** Certificate and ClusterIssuer Ready. The leaf served for each name equals the
  Secret's `tls.crt` (only the certificate is read, never `tls.key`). Its issuer is Pebble in
  e2e and Let's Encrypt on the VM.
- **AC4:** discovery issuer and https token endpoint. The login page and every `/resources`
  asset it loads answer 200; these are the controls. Then 404s for `/admin`, `/realms/master`,
  `/` and others, plus the traversal variants. Realm `contoso`'s login page for `lab-cli` (PKCE,
  loopback redirect) answers 200 (#20).
- **AC5:** `/v1/models` and `/v1/chat/completions` return 404 on every host (on `code.lab`, once
  #82's route exists: 302/401 from the login, never the model API). They answer on
  `lab-gateway`'s loopback NodePort (the control). The Service and NodePort inventory.
- **AC6:** a probe with the proxy's labels reaches Keycloak, a fake solver and xDS (the
  controls). An unlabelled probe can't. The proxy-labelled probe can't reach `lab-gateway`, the
  collector, Postgres or `1.1.1.1:443` (the node can, as the control).

AC7 runs in `.github/workflows/deploy.yml` after each deploy.

```bash
kubectl -n platform get gateway,httproute,certificate public-gateway public-gateway-tls
```

```bash
curl -sI http://auth.lab.xmunoz.dev/
```

```bash
curl -s https://auth.lab.xmunoz.dev/realms/lab-admin/.well-known/openid-configuration | head -c 200
```

## Resources

| Container | Requests | Limits |
|---|---|---|
| proxy | 50m / 64Mi | 500m / 256Mi |
| acmesolver (during a challenge) | 10m / 32Mi | 100m / 64Mi |
| pebble (e2e only, ns cert-manager) | 10m / 32Mi | 200m / 64Mi |

The proxy takes 256Mi of the 1536Mi `platform` quota (idle ~9Mi on k3d). Re-size from `kubectl top` on the VM.

## Secrets

None from the owner. cert-manager writes `platform/public-gateway-tls`.

## Owner steps

If the VM provider has a cloud firewall or security group, open TCP 80 and 443 there. DNS (#78)
must point both names at the VM.

## Docs (pinned version)

- agentgateway 1.7.x: https://agentgateway.dev/docs/kubernetes/latest/ (setup/listeners/https,
  traffic-management/redirect/https, reference/api-kubespec/parameters).
- Gateway API v1.6 HTTPRoute (redirect, header modifier, match precedence):
  https://gateway-api.sigs.k8s.io/reference/spec/.
- cert-manager v1.21: https://cert-manager.io/docs/usage/gateway/ and
  https://cert-manager.io/docs/configuration/acme/http01/.
