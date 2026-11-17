# cert-manager

**Phase:** 3b · **Status:** built (#80) · **Decision:** ADR 0016

cert-manager gets and renews the Let's Encrypt certificate for `public-gateway`
([`platform/public-gateway`](../public-gateway/README.md)). It answers the challenges with
**HTTP-01** through the Gateway itself: Squarespace DNS has no API, so DNS-01 is out. It runs in
its own namespace, `cert-manager`. It holds cluster-wide rights and the ACME account key, so it
stays apart from `platform`.

**Enterprise mapping:** platform infrastructure, certificate lifecycle, like an App Gateway or
Front Door managed certificate (or Key Vault with auto-renewal). Nobody copies key files around,
and renewal is automatic.

## How it works

- Upstream chart `v1.21.3`, CRDs included (`crds.enabled`, kept on uninstall: deleting them
  would delete every Certificate).
- `config.gatewayAPI.enabled: true` turns on the `gatewayHTTPRoute` solver. The Gateway API CRDs
  must exist first, hence the `platform/agentgateway-crds` dep.
- The Issuers and the Certificate live with their user (`platform/public-gateway`).
- For each challenge, cert-manager creates a solver pod, a Service and an HTTPRoute in the
  Certificate's namespace (`platform`). The route attaches to `public-gateway`'s `http`
  listener, and Let's Encrypt fetches the token on port 80. Solver pods get 10m/32Mi requests and
  100m/64Mi limits (controller flags), and are deleted after the challenge.
- Before it asks Let's Encrypt to validate, the controller fetches the token itself (the
  "self-check").
- Leader election stays in `cert-manager` (the chart default is `kube-system`). No Prometheus
  scrape.

## Network (on top of the namespace default-deny + DNS)

| Pods | Direction | Peer | Port |
|---|---|---|---|
| all cert-manager pods | egress | API server (`0.0.0.0/0`, DNAT'd port) | 6443 |
| webhook | ingress | node (`10.42.0.1`, the API server) | 10250 |
| controller | egress | public IPs (private, CGNAT, link-local, loopback excluded): ACME and the self-check | 443, 80 |
| controller | egress | `public-gateway` proxy pods: the self-check when kube-proxy DNATs the public IP | 80 |
| controller | egress | ServiceLB pods of `public-gateway` in `kube-system`: the self-check when k3s's hostPort rule takes the packet | 80 |

## Install

Flux applies it (#138, ADR 0021).

- `flux/sync.yaml` is Kustomization `cert-manager`: `dependsOn: infra-k3s, agentgateway-crds`
  (= `deps`), `wait: true`, `deletionPolicy: Orphan`.
- Its path `flux/release/` holds:
  - `manifests/` (the NetworkPolicies);
  - ConfigMap `cert-manager-values`, generated from `values.yaml` (still the one copy of the
    values; label `reconcile.fluxcd.io/watch` upgrades the release when it changes);
  - OCIRepository `cert-manager-chart` at the `chart.env` pin;
  - HelmRelease `cert-manager`: release `cert-manager` in `cert-manager` as before, so
    helm-controller adopted the existing release. Upgrade remediation is a rollback, drift
    detection is on. Its readiness includes the startupapicheck Job, which proves the webhook
    answers. CRDs: `crds.keep` (values) keeps them on uninstall.
- `install.sh` applies the Flux objects (`flux/e2e` on k3d) and waits for them. On the VM,
  `lab-root` applies them from `main` and its `install.sh` runs on k3d only.

Flux's controllers are cluster-admin (ADR 0021). The chart's CRDs, ClusterRoles and webhook
configurations need no new rights.

## Verify

`smoke.sh` covers #80 AC1:

- the namespace baseline;
- the release and the three Deployments on `v1.21.3`;
- requests and limits on every pod, including the solver flags;
- the Gateway API config;
- the webhook: it denies a Certificate with a 1-minute duration and admits a valid one
  (server-side dry runs);
- a probe with cert-manager's label reaches the API server, and an unlabelled one can't.

Issuance itself is checked in `platform/public-gateway` (AC3). In e2e, issuance uses Pebble.

```bash
kubectl -n cert-manager get pods
```

```bash
kubectl get clusterissuer
```

```bash
kubectl -n platform get certificate,certificaterequest,order,challenge
```

## Resources

| Container | Requests | Limits |
|---|---|---|
| controller | 10m / 64Mi | 200m / 128Mi |
| cainjector | 10m / 48Mi | 200m / 128Mi |
| webhook | 10m / 32Mi | 100m / 64Mi |
| startupapicheck (Job, at install) | 10m / 32Mi | 100m / 64Mi |
| acmesolver (platform, during a challenge) | 10m / 32Mi | 100m / 64Mi |

320Mi of the 768Mi `cert-manager` quota, plus the Job at install. Idle on k3d: controller ~28Mi,
cainjector ~21Mi, webhook ~11Mi. Re-size from `kubectl top` on the VM.

## Secrets

None from the owner. cert-manager creates the ACME account keys itself (`cert-manager/
letsencrypt-{staging,prod}-account`) and the TLS Secret (`platform/public-gateway-tls`). No email
is registered with Let's Encrypt.

## Docs (pinned version)

cert-manager v1.21: https://cert-manager.io/docs/ (installation/helm, usage/gateway,
configuration/acme/http01, cli/controller). Chart values:
https://artifacthub.io/packages/helm/cert-manager/cert-manager/1.21.3.
