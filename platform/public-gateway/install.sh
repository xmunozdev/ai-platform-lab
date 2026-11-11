#!/usr/bin/env bash
# Gateway public-gateway in platform (#80, ADR 0016): the lab's only public entry, on :80/:443
# with a Let's Encrypt certificate (cert-manager HTTP-01), serving realm lab-admin's login only.
set -euo pipefail
: "${KUBE_CONTEXT:?}" "${LAB_ENV:?}"
cd "$(dirname "$0")"
k() { kubectl --context "$KUBE_CONTEXT" "$@"; }
apply() { k apply --server-side --field-manager=lab-public-gateway -k "$1"; }
# e2e: Pebble (ACME stand-in) first; the Certificate then comes from e2e/overlay, which is
# manifests/ with issuerRef pebble, and the public names resolve to the LoadBalancer IP (below).
manifests=manifests
if [[ "$LAB_ENV" == e2e ]]; then
  apply e2e/
  k -n cert-manager rollout status deployment/pebble --timeout=120s
  manifests=e2e/overlay
fi
# NetworkPolicies first (same kustomization, listed first), so the proxy starts inside them.
apply "$manifests"
k -n platform wait gateway/public-gateway --for=condition=Programmed --timeout=120s >/dev/null
# The controller creates the proxy Deployment; wait for it to exist, then to roll out.
for _ in $(seq 1 60); do k -n platform get deployment public-gateway >/dev/null 2>&1 && break; sleep 2; done
k -n platform rollout status deployment/public-gateway --timeout=180s
if [[ "$LAB_ENV" == e2e ]]; then
  # The public names resolve to the LoadBalancer IP, as DNS (#78) resolves them to the VM, so
  # Pebble and cert-manager's self-check take the internet's path: node IP, ServiceLB, listener.
  # k3s's CoreDNS loads coredns-custom/*.server (reload within ~1 min); until then the self-check
  # fails and retries, and Pebble is only asked to validate after it passes.
  ip=""
  for _ in $(seq 1 60); do
    ip="$(k -n platform get svc public-gateway -o jsonpath='{.status.loadBalancer.ingress[0].ip}')"
    [[ -n "$ip" ]] && break; sleep 2
  done
  [[ -n "$ip" ]] || { echo "Service public-gateway got no LoadBalancer IP" >&2; exit 1; }
  printf 'auth.lab.xmunoz.dev:53 code.lab.xmunoz.dev:53 {\n  hosts {\n    %s auth.lab.xmunoz.dev code.lab.xmunoz.dev\n  }\n}\n' "$ip" |
    k -n kube-system create configmap coredns-custom --from-file=public-gateway.server=/dev/stdin \
      --dry-run=client -o yaml | k apply --server-side --field-manager=lab-public-gateway -f -
fi
# First issuance: the HTTP-01 challenges go through the proxy started above. A renewal keeps the
# old certificate Ready, so later runs return at once.
k -n platform wait certificate/public-gateway-tls --for=condition=Ready --timeout=300s >/dev/null
